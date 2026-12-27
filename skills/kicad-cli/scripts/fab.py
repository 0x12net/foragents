#!/usr/bin/env python3
"""Production files of a hardware repository, identical to kici kicadRelease.sh.

Port of https://github.com/0x12net/kici scripts/kicadRelease.sh (kici commit 4ad90db).
kici is the source of truth: when it changes, change this file to match.

Differences from kici, by design:
- the version is the commit: files are built from `git archive <commit>`, the
  `vV.V.V-VVV` placeholder and file names get the short commit hash;
- the project is never modified: version substitution happens in a copy;
- 3D models come from the local KiCad configuration (kici: MODELS3D_REPOS download).

Ahead of kici (4ad90db lacks them; make the same change there, then drop this note):
- CPL: `--exclude-dnp`, so DNP parts are not in the placement file;
- gerbers: `--check-zones`, so a stale zone fill is refilled (in memory) before plotting;
- gerbers: inner layers from In7.Cu on (prefixes 32-55) are in the zip, kici deletes them;
- CPL and BOM: only the header line is renamed, kici also changes "Ref", "Side"… inside part names;
- CPL: a correction table without a final line break does not merge with the next one; without the team's table
  (network, broken file) no `_cpl_fix.csv` is made and the run fails.

Exit codes: 0 all files made, 1 a FAILED list or nothing built, 2 wrong input, git or kicad-cli missing.
"""
import argparse
import fnmatch
import http.client
import io
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3] / "shared")]
from script_runtime import die, run as run_main  # noqa: E402
from kicad import DATA, check_flatpak_paths, find_cli  # noqa: E402

PLACEHOLDER = "vV.V.V-VVV"
CORRECTION_URL = "https://raw.githubusercontent.com/0x12net/metadata/refs/heads/main/correction_cpl_jlc.csv"
CPL_CORRECTOR = Path(__file__).resolve().parent / "kici" / "cplCorrector.py"
OPTIONS = {
    "s": "schematic pdf", "p": "board top/bottom pdf", "d": "3D model step",
    "g": "gerber + drill zip (generic + rezonit)", "c": "placement csv with corrections",
    "a": "assembly pdf", "b": "BOM csv", "i": "interactive HTML BOM", "l": "legend pdf",
}
GERBER_ORDER = [  # kicadRelease.sh mvopt: layer -> fab stack prefix
    ("User_1", "11"), ("User_2", "12"), ("User_3", "13"), ("User_4", "14"), ("User_5", "15"),
    ("F_Paste", "20"), ("F_Silkscreen", "21"), ("F_Mask", "22"), ("F_Cu", "25"),
    ("In1_Cu", "26"), ("In2_Cu", "27"), ("In3_Cu", "28"), ("In4_Cu", "29"), ("In5_Cu", "30"), ("In6_Cu", "31"),
    *((f"In{n}_Cu", str(n + 25)) for n in range(7, 31)),
    ("B_Cu", "56"), ("B_Mask", "60"), ("B_Silkscreen", "61"), ("B_Paste", "62"), ("Edge_Cuts", "95"),
    ("User_6", "96"), ("User_7", "97"), ("User_8", "98"), ("User_9", "99"),
    ("User_Comments", ""), ("User_Drawings", ""),
]
failures = []
VERBOSE = False


def run(argv, label, env=None):
    """Run a step; tool output only with --verbose or on failure (last lines)."""
    sys.stdout.flush()
    if VERBOSE:
        rc = subprocess.run(argv, env=env).returncode
    else:
        r = subprocess.run(argv, env=env, capture_output=True, text=True)
        rc, log = r.returncode, (r.stdout + r.stderr).splitlines()
        notes = [ln for ln in log if re.search(r"warn|error|not found|failed", ln, re.I)]
        for ln in (log[-15:] if rc else notes[:20]):
            print(f"  | {ln}")
    if rc:
        failures.append(f"{label} (exit {rc})")
    return rc


def git(repo, *args, binary=False):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=not binary)
    if r.returncode:
        die(f"git {' '.join(args)}: {r.stderr if not binary else r.stderr.decode()}")
    return r.stdout if binary else r.stdout.strip()


def kicad(*args):
    argv, flatpak = find_cli()
    if flatpak:
        check_flatpak_paths([a for a in args if a.startswith("/")])
    return run(argv + list(args), f"kicad-cli {' '.join(args[:3])}")


def gs_merge(out, inputs):
    if not shutil.which("gs"):
        failures.append(f"ghostscript (gs) not found: {out.name} not merged")
        return
    run(["gs", "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite", f"-sOutputFile={out}", *map(str, inputs)],
        "ghostscript")


def rename_columns(path, pairs):
    """Each pair in turn: the first match in the header line."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    for a, b in pairs:
        lines[:1] = [ln.replace(a, b, 1) for ln in lines[:1]]
    path.write_text("".join(lines), encoding="utf-8")


def zip_dir(src, dest):
    """`cd src && zip -r dest *`: files in C-locale glob order."""
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(p for p in src.iterdir() if not p.name.startswith(".")):
            z.write(f, f.name)


def fetch_corrections(source, dest):
    """The team's correction table -> dest; False (and a failure) without a usable one."""
    try:
        if source.startswith(("http://", "https://")):
            with urllib.request.urlopen(source, timeout=30) as r:
                dest.write_bytes(r.read())
        else:
            shutil.copyfile(source, dest)
    except (OSError, http.client.HTTPException) as e:
        failures.append(f"correction table {source}: {e}; no _cpl_fix.csv (--corrections <path>)")
        return False
    first = dest.read_text(encoding="utf-8").splitlines()[:1]
    if first and first[0].split() and "Designator" in first[0].split()[0]:
        print("INFO: File 'correction_cpl_jlc.csv' consistent")
        return True
    failures.append(f"correction table {source} is broken (no Designator column); no _cpl_fix.csv")
    return False


def merge_corrections(sources):
    """One table from several, their header lines dropped."""
    rows = [ln for src in sources for ln in src.read_text(encoding="utf-8").splitlines()[1:] if ln]
    return "\n".join(["Designator,Package,Mid X,Mid Y,Rotation", *rows]) + "\n"


def build(opt, d, prj, name, out, corrections=None):
    """corrections: the team's table, None to do without one, False when it is missing by a fault."""
    sch, pcb = str(d / f"{prj}.kicad_sch"), str(d / f"{prj}.kicad_pcb")
    o = lambda suffix: str(out / f"{name}{suffix}")  # noqa: E731
    if opt == "s":
        print("------------------- SCH [PDF] ------------------- ")
        kicad("sch", "export", "pdf", sch, "-o", o("_sch.pdf"), "-n")
    elif opt == "p":
        print("------------------- PCB [PDF] ------------------- ")
        common = ["--ibt", "--ev", "--drill-shape-opt", "2"]
        kicad("pcb", "export", "pdf", pcb, "-l", "F.Paste,F.Cu,F.Silkscreen,F.Courtyard,Edge.Cuts", *common,
              "--bg-color", "#000000", "-o", o("_pcb_t.pdf"))
        kicad("pcb", "export", "pdf", pcb, "-l", "B.Paste,B.Cu,B.Silkscreen,B.Courtyard,Edge.Cuts", *common,
              "--bg-color", "#000000", "-o", o("_pcb_b.pdf"))
        kicad("pcb", "export", "pdf", pcb, "-l", "In1.Cu,In2.Cu,In3.Cu,In4.Cu,In5.Cu,In6.Cu", "--cl", "Edge.Cuts",
              *common, "--mode-multipage", "--bg-color", "#000000", "-o", o("_pcb_layers.pdf"))
        parts = [Path(o("_pcb_t.pdf")), Path(o("_pcb_layers.pdf")), Path(o("_pcb_b.pdf"))]
        gs_merge(Path(o("_pcb.pdf")), [p for p in parts if p.exists()])  # no inner layers: no _pcb_layers.pdf
        for p in parts:
            p.unlink(missing_ok=True)
    elif opt == "d":
        print("------------------- 3D [STEP] ------------------- ")
        kicad("pcb", "export", "step", pcb, "-o", o(".step"), "--grid-origin", "--no-dnp", "--subst-models",
              "--include-silkscreen", "--include-soldermask")
    elif opt == "g":
        print("-------------------- GBR+DRL -------------------- ")
        g = out / "gerber"
        g.mkdir(parents=True, exist_ok=True)
        kicad("pcb", "export", "gerbers", pcb, "-o", f"{g}/", "--no-protel-ext", "--ev", "--use-drill-file-origin",
              "--check-zones")
        kicad("pcb", "export", "drill", pcb, "-o", f"{g}/", "--format", "excellon", "--excellon-zeros-format",
              "decimal", "--excellon-oval-format", "alternate", "-u", "mm", "--generate-map", "--map-format",
              "gerberx2", "--drill-origin", "plot")
        for layer, num in GERBER_ORDER:
            f = g / f"{prj}-{layer}.gbr"
            if f.exists():
                f.rename(g / f"{num + '_' if num else ''}{name}_{layer.replace('_', '-')}.gbr")
        for src, dst in ((f"{prj}.drl", f"{name}.drl"), (f"{prj}-drl_map.gbr", f"{name}_drl-map.gbr"),
                         (f"{prj}-job.gbrjob", f"{name}_job.gbrjob")):
            if (g / src).exists():
                (g / src).rename(g / dst)
        for f in g.glob(f"{prj}-*.gbr"):
            f.unlink()
        zip_dir(g, out / f"{name}.zip")
        for f in g.iterdir():
            if fnmatch.fnmatch(f.name, "*job.gbrjob") or f.name.endswith(("drl-map.gbr", "User-Comments.gbr",
                                                                           "User-Drawings.gbr")):
                f.unlink()
        zip_dir(g, out / f"{name}_rezonit.zip")
        shutil.rmtree(g)
    elif opt == "c":
        print("------------------- CPL [CSV] ------------------- ")
        cpl = Path(o("_cpl.csv"))
        kicad("pcb", "export", "pos", pcb, "-o", str(cpl), "--side", "both", "--format", "csv", "--units", "mm",
              "--use-drill-file-origin", "--exclude-dnp")
        if not cpl.exists():
            return
        rename_columns(cpl, [("Ref", "Designator"), ("PosX", "Mid X"), ("PosY", "Mid Y"), ("Rot,", "Rotation,"),
                             ("Side", "Layer")])
        if corrections is False:  # a CPL without the team's rotations must not look ready
            return
        found = [src for src in (corrections, d / "correction_cpl_local.csv") if src and src.exists()]
        for src in found:
            print(f"INFO: Found {src}")
        corr = d / f"correction_cpl_{name}.csv"
        corr.write_text(merge_corrections(found), encoding="utf-8")
        run([sys.executable, "-I", str(CPL_CORRECTOR), str(cpl), str(corr), "-o", o("_cpl_fix.csv")], "cplCorrector")
        corr.unlink()
    elif opt == "a":
        print("------------------- ASM [PDF] ------------------- ")
        args = ["--cl", "User.Drawings", "--cdnp", "--ev", "--ibt", "--black-and-white", "--drill-shape-opt", "0"]
        kicad("pcb", "export", "pdf", pcb, "-o", o("_asm_t.pdf"), "-l", "F.Fab,Edge.Cuts", *args)
        kicad("pcb", "export", "pdf", pcb, "-o", o("_asm_b.pdf"), "-l", "B.Fab,Edge.Cuts", *args, "-m")
        parts = [Path(o("_asm_t.pdf")), Path(o("_asm_b.pdf"))]
        gs_merge(Path(o("_asm.pdf")), parts)
        for p in parts:
            p.unlink(missing_ok=True)
    elif opt == "b":
        print("------------------- BOM [CSV] ------------------- ")
        bom = Path(o("_bom.csv"))
        kicad("sch", "export", "bom", sch, "-o", str(bom), "--preset", "general", "--format-preset", "CSV")
        if bom.exists():
            rename_columns(bom, [('"Value"', "Comment"), ('"Reference"', "Designator")])
    elif opt == "i":
        print("------------------ IBOM [HTML] ------------------ ")
        ibom = shutil.which("generate_interactive_bom.py") or shutil.which("generate_interactive_bom")
        if not ibom:
            failures.append("InteractiveHtmlBom (generate_interactive_bom.py) not in PATH: iBOM skipped")
            return
        env = {**__import__("os").environ, "INTERACTIVE_HTML_BOM_NO_DISPLAY": "true"}
        run([ibom, pcb, "--highlight-pin1", "selected", "--checkboxes", "Sourced,Placed",
                        "--bom-view", "left-right", "--layer-view", "F", "--no-browser", "--dest-dir", str(out),
                        "--name-format", name, "--sort-order", "C,R,L,D,U,Y,X,F,SW,A,~,HS,CNN,J,P,NT,MH",
                        "--extra-data-file", pcb, "--show-fields", "mpn,Value,Coefficient,Voltage,Footprint",
                        "--group-fields", "Value,Coefficient,Voltage,Footprint"], "iBOM", env=env)
    elif opt == "l":
        print("------------------- Legend [PDF] ---------------- ")
        dest = Path(o("_legend"))
        kicad("pcb", "export", "pdf", pcb, "-o", str(dest), "-l",
              "User.Comments,User.Drawings,User.1,User.2,User.3,User.4,User.5,User.6,User.7,User.8,User.9",
              "--cl", "Edge.Cuts", "--ibt", "--drill-shape-opt", "0", "--mode-multipage", "--theme", "KiCad Classic")
        if dest.is_dir():
            (dest / f"{prj}.pdf").rename(o("_legend.pdf"))
            dest.rmdir()
        elif dest.exists():  # a single page is written as a file, not a directory
            dest.rename(o("_legend.pdf"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo", nargs="?", default=".", help="hardware repository (default: current dir)")
    for k, v in OPTIONS.items():
        ap.add_argument(f"-{k}", dest="opts", action="append_const", const=k, help=v)
    ap.add_argument("--all", action="store_true", help="what the release workflow builds: -s -p -d -g -c -a -b -i -l")
    ap.add_argument("--commit", default="HEAD", help="commit to build (default HEAD)")
    ap.add_argument("--out", help="output dir (default <repo>/build, like kici)")
    ap.add_argument("--dirs", default="hardware*", help="project dir glob (KIPRJ_DIR_ARRAY)")
    ap.add_argument("--project", default="main", help="project name (KIPRJ_NAME)")
    ap.add_argument("--repo-name", help="name prefix of files (PRJ_REPO; default: origin repo name)")
    ap.add_argument("--corrections", default=CORRECTION_URL,
                    help="global CPL correction table, URL or path (CORRECTIONCPLURL); 'none' to skip")
    ap.add_argument("--verbose", action="store_true", help="full tool output (default: warnings and errors only)")
    a = ap.parse_args()
    global VERBOSE
    VERBOSE = a.verbose
    opts = list(OPTIONS) if a.all else (a.opts or [])
    if not opts:
        ap.error("choose outputs (-s -p -d -g -c -a -b -i -l) or --all")

    root = Path(git(a.repo, "rev-parse", "--show-toplevel"))
    commit = git(root, "rev-parse", "--short", f"{a.commit}^{{commit}}")
    url = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"], capture_output=True, text=True)
    repo_name = a.repo_name or (re.sub(r"\.git$", "", url.stdout.strip().rstrip("/").split("/")[-1].split(":")[-1])
                                if url.returncode == 0 else root.name)
    if a.commit == "HEAD" and git(root, "status", "--porcelain", "--", *[a.dirs]):
        print(f"WARN: uncommitted changes in {a.dirs} are NOT in the output: building commit {commit}")

    work = DATA / "fab" / f"{repo_name}_{commit}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        make(a, opts, root, commit, repo_name, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if failures:
        print("\nFAILED:\n  " + "\n  ".join(failures))
        sys.exit(1)


def make(a, opts, root, commit, repo_name, work):
    with tarfile.open(fileobj=io.BytesIO(git(root, "archive", "--format=tar", commit, binary=True))) as t:
        t.extractall(work, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))  # Python 3.12, backports

    dirs = sorted(p for p in work.glob(a.dirs) if p.is_dir())
    for d in [d for d in dirs if not (d / f"{a.project}.kicad_pro").exists()]:
        print(f"WARN: Skip folder {d.name}")
        dirs.remove(d)
    if not dirs:
        failures.append(f"nothing built: no {a.dirs}/{a.project}.kicad_pro in commit {commit} (--dirs, --project)")
        return
    out = Path(a.out).resolve() if a.out else root / "build"
    out.mkdir(parents=True, exist_ok=True)
    corrections = None
    if "c" in opts and a.corrections != "none":
        corrections = work / "correction_cpl_jlc.csv"
        if not fetch_corrections(a.corrections, corrections):
            corrections = False

    for d in dirs:
        for f in d.glob("*.kicad_*"):
            f.write_text(f.read_text(encoding="utf-8").replace(PLACEHOLDER, commit), encoding="utf-8")

    for opt in opts:
        for d in dirs:
            build(opt, d, a.project, f"{repo_name}_{d.name}_{commit}", out, corrections)

    print(f"\nCommit {commit} -> {out}")
    for f in sorted(out.iterdir()):
        print(f"  {f.name}")


if __name__ == "__main__":
    run_main(main)

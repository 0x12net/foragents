#!/usr/bin/env python3
"""kicad-cli helper: find the binary, run ERC/DRC, summarize JSON reports.

Read-only: never writes into the project; reports go to the foragents .local/kicad/.
"""
import argparse
import collections
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

DATA = Path(os.environ.get("CLAUDE_PLUGIN_DATA")
           or Path(__file__).resolve().parents[3] / ".local") / "kicad"
FLATPAK_ID = "org.kicad.KiCad"
NATIVE_PATHS = [  # common install locations outside PATH
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
    *sorted(Path("C:/Program Files/KiCad").glob("*/bin/kicad-cli.exe"), reverse=True),
]


def find_cli():
    """Return (argv prefix, is_flatpak)."""
    env = os.environ.get("KICAD_CLI")
    if env:
        argv = shlex.split(env)
        return argv, argv[0] == "flatpak"
    exe = shutil.which("kicad-cli")
    if exe:
        return [exe], False
    for p in NATIVE_PATHS:
        if Path(p).is_file():
            return [str(p)], False
    if shutil.which("flatpak") and subprocess.run(
        ["flatpak", "info", FLATPAK_ID], capture_output=True
    ).returncode == 0:
        return ["flatpak", "run", f"--command=kicad-cli", FLATPAK_ID], True
    sys.exit("ERROR: kicad-cli not found. Install KiCad or set KICAD_CLI to the command.")


def check_flatpak_paths(paths):
    """Flatpak KiCad sees only $HOME (and /media): /tmp inside the sandbox is private."""
    home = Path.home().resolve()
    for p in paths:
        rp = Path(p).resolve()
        if home not in rp.parents and rp != home:
            sys.exit(f"ERROR: flatpak kicad-cli cannot access {rp}: keep inputs and outputs under {home}.")


def run_cli(args, quiet=False, capture_err=False):
    """Run kicad-cli; return exit code, or (exit code, stderr) with capture_err."""
    argv, flatpak = find_cli()
    if flatpak:
        check_flatpak_paths([a for a in args if os.sep in a or a.startswith(".")])
    sys.stdout.flush()
    env = dict(os.environ, LC_ALL="C.UTF-8")  # English violation descriptions
    r = subprocess.run(argv + args, env=env, text=True,
                       stdout=subprocess.DEVNULL if quiet else None,
                       stderr=subprocess.PIPE if capture_err else None)
    if capture_err:
        sys.stderr.write(r.stderr)
        return r.returncode, r.stderr
    return r.returncode


def resolve_project(path):
    """PATH: project dir, .kicad_pro, .kicad_sch or .kicad_pcb -> (sch, pcb), missing ones are None."""
    p = Path(path).resolve()
    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        if not pros:
            sys.exit(f"ERROR: no .kicad_pro in {p}")
        main = [x for x in pros if x.stem == "main"]
        if len(pros) > 1 and not main:
            sys.exit(f"ERROR: several projects in {p}: {', '.join(x.name for x in pros)}; pass one")
        p = (main or pros)[0]
    elif not p.exists():  # kicad-cli would leave an empty <name>.kicad_prl behind
        sys.exit(f"ERROR: {p} does not exist")
    sch, pcb = p.with_suffix(".kicad_sch"), p.with_suffix(".kicad_pcb")
    return (sch if sch.exists() else None), (pcb if pcb.exists() else None)


def load(report):
    with open(report, encoding="utf-8") as f:
        d = json.load(f)
    kind = "ERC" if "sheets" in d else "DRC"
    groups = {}  # section -> list of (violation, sheet path)
    if kind == "ERC":
        groups["violations"] = [(v, s.get("path", "/")) for s in d["sheets"] for v in s["violations"]]
    else:
        for key in ("violations", "unconnected_items", "schematic_parity"):
            if key in d:
                groups[key] = [(v, "") for v in d[key]]
    return kind, d, groups


def fmt_item(it, units):
    pos = it.get("pos")
    at = f" @({pos['x']:g}, {pos['y']:g}){units}" if pos else ""
    return f"{it.get('description', '')}{at}"


def summarize(report, severity=None, vtype=None, limit=20):
    kind, d, groups = load(report)
    units = d.get("coordinate_units", "")
    print(f"{kind} {d.get('source')} (KiCad {d.get('kicad_version')}, {d.get('date')})")
    ignored = d.get("ignored_checks")
    if isinstance(ignored, list) and ignored:
        print(f"Ignored checks (severity 'ignore' in project): {', '.join(i['key'] for i in ignored)}")
    worst = 0
    for section, items in groups.items():
        for v, _ in items:  # excluded in the GUI: count apart, never as errors
            if v.get("excluded"):
                v["severity"] = "exclusion"
        sev = collections.Counter(v["severity"] for v, _ in items)
        worst = max(worst, 1 if sev.get("error") else 0)
        head = ", ".join(f"{n} {s}" for s, n in sev.most_common()) or "none"
        print(f"\n[{section}] {head}")
        sel = [(v, sh) for v, sh in items
               if (not severity or v["severity"] == severity) and (not vtype or v["type"] == vtype)]
        if vtype:  # full list of one type
            for v, sh in sel[:limit]:
                where = f" [{sh}]" if sh and sh != "/" else ""
                print(f"  {v['severity']}: {v['description']}{where}")
                for it in v.get("items", []):
                    print(f"      {fmt_item(it, units)}")
            if len(sel) > limit:
                print(f"  ... {len(sel) - limit} more (--limit)")
            continue
        by_type = collections.defaultdict(list)
        for v, sh in sel:
            by_type[(v["severity"], v["type"])].append(v)
        order = sorted(by_type.items(), key=lambda kv: (kv[0][0] != "error", -len(kv[1])))
        for (s, t), vs in order[:limit]:
            ex = vs[0]
            first = fmt_item(ex["items"][0], units) if ex.get("items") else ""
            print(f"  {s:8} {len(vs):5}  {t}: {ex['description']}" + (f" | e.g. {first}" if first else ""))
        if len(order) > limit:
            print(f"  ... {len(order) - limit} more types (--limit)")
    return worst


PROJECT_SUFFIXES = (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_sym", ".kicad_mod", ".kicad_dru",
                    ".kicad_prl", ".pretty")


def write_reason(args):
    """Why this kicad-cli call writes KiCad design files, or None."""
    words = [x for x in args if not x.startswith("-")]
    if "upgrade" in words[:2]:
        return f"'{' '.join(words[:2])}' rewrites files in place"
    if words[:2] == ["pcb", "import"]:
        return "'pcb import' writes a .kicad_pcb"
    if "--save-board" in args:
        return "'--save-board' saves the board"
    for i, x in enumerate(args):
        val = x.split("=", 1)[1] if x.startswith("--output=") else (
            args[i + 1] if x in ("-o", "--output") and i + 1 < len(args) else None)
        if val and val.rstrip("/").endswith(PROJECT_SUFFIXES):
            return f"output {val} is a KiCad design file"
    return None


def cmd_cli(a):
    args = a.args[1:] if a.args[:1] == ["--"] else a.args
    reason = write_reason(args)
    if reason and not a.allow_write:
        print(f"REFUSED: {reason}. Only with the user's explicit permission: add --allow-write.")
        return 2
    return run_cli(args, quiet=a.quiet)


def cmd_check(a):
    sch, pcb = resolve_project(a.path)
    do_erc = a.erc or not a.drc
    do_drc = a.drc or not a.erc
    name = (sch or pcb).parent.name
    out = Path(a.out).resolve() if a.out else DATA / name
    out.mkdir(parents=True, exist_ok=True)
    worst = 0
    runs = []
    if do_erc:
        if not sch:
            print("WARN: no schematic, ERC skipped")
        else:
            runs.append(("erc", ["sch", "erc", str(sch)]))
    if do_drc:
        if not pcb:
            print("WARN: no board, DRC skipped")
        else:
            extra = ([] if a.no_parity or not sch else ["--schematic-parity"]) + (["--refill-zones"] if a.refill_zones else [])
            runs.append(("drc", ["pcb", "drc", *extra, str(pcb)]))
    for tag, base in runs:
        rpt = out / f"{tag}.json"
        cmd = base[:2] + ["--format", "json", "--severity-all", "--units", "mm", "-o", str(rpt)] + base[2:]
        rpt.unlink(missing_ok=True)  # a stale report must not pass for a fresh one
        rc, err = run_cli(cmd, quiet=True, capture_err=True)
        if rc != 0 or not rpt.exists():
            print(f"ERROR: kicad-cli {tag} failed (exit {rc}): {base[-1]}")
            return 3
        print(f"--- {rpt}")
        worst = max(worst, summarize(rpt, limit=a.limit))
        if "Failed to fetch schematic netlist" in err:
            print("ERROR: schematic parity was NOT checked (netlist failed): empty [schematic_parity] means nothing")
            worst = max(worst, 1)
        print()
    return worst


def cmd_summary(a):
    return summarize(a.report, a.severity, a.type, a.limit)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("cli", help="run kicad-cli (native or flatpak) with the given arguments")
    p.add_argument("--quiet", action="store_true", help="drop stdout (pcb render prints hundreds of lines)")
    p.add_argument("--allow-write", action="store_true",
                   help="allow upgrade, import, --save-board, output to KiCad design files (user permission only)")
    p.add_argument("args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_cli)

    p = sub.add_parser("which", help="print the kicad-cli command and version")
    p.set_defaults(func=lambda a: print(shlex.join(find_cli()[0])) or run_cli(["version"]))

    p = sub.add_parser("check", help="ERC + DRC (with schematic parity) to JSON, print a summary")
    p.add_argument("path", help="project dir, .kicad_pro, .kicad_sch or .kicad_pcb")
    p.add_argument("--erc", action="store_true", help="ERC only")
    p.add_argument("--drc", action="store_true", help="DRC only")
    p.add_argument("--no-parity", action="store_true", help="DRC without schematic parity")
    p.add_argument("--refill-zones", action="store_true", help="refill zones in memory before DRC (file untouched)")
    p.add_argument("--out", help=f"report dir (default {DATA}/<project dir name>)")
    p.add_argument("--limit", type=int, default=20, help="max violation types per section")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("summary", help="summarize an ERC/DRC JSON report")
    p.add_argument("report")
    p.add_argument("--severity", choices=["error", "warning", "exclusion"])
    p.add_argument("--type", help="list every violation of this type with items and positions")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_summary)

    a = ap.parse_args()
    sys.exit(a.func(a) or 0)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Official KiCad library tooling and local KiCad paths.

kicad-library-tools (official footprint/symbol generators and KLC checkers) is cloned
into the data dir at a pinned commit; the footprint generators run in a venv
next to it. Also finds kicad-cli, the installed official libraries and the libraries
listed in KiCad's global (and project) library tables.

  klt.py status                 # what is installed, where
  klt.py setup --yes            # clone (~30 MB) + venv: only with the user's permission
  klt.py setup --3d --yes       # + CadQuery for 3D models (~1.7 GB on disk): only with permission

Source: shared/klt.py at the repository root. The copies in skills/*/scripts/ are written by
tools/sync_shared.py: edit the source, then run it.
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path


def _data_dir():
    """--data=<dir> anywhere in argv (SKILL.md passes ${CLAUDE_PLUGIN_DATA}: Bash commands never get it as a
    variable), else $CLAUDE_PLUGIN_DATA, else the plugin's standard data dir, the same path Claude Code
    gives the plugin (scripts run by hand, tests, a skill outside the plugin). Taken out of argv and put
    into the environment, so scripts imported later (klt) and child processes use the same dir."""
    for i, arg in enumerate(sys.argv[1:], 1):
        if arg.startswith("--data="):
            del sys.argv[i]
            if arg[7:]:  # empty: the skill runs outside a plugin, ${CLAUDE_PLUGIN_DATA} expanded to ""
                os.environ["CLAUDE_PLUGIN_DATA"] = arg[7:]
            break
    if os.environ.get("CLAUDE_PLUGIN_DATA"):
        return Path(os.environ["CLAUDE_PLUGIN_DATA"])
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return config / "plugins" / "data" / "foragents-0x12net"  # <plugin>-<marketplace>: plugin.json, marketplace.json


DATA = _data_dir()
KLT_URL = "https://gitlab.com/kicad/libraries/kicad-library-tools.git"
KLT_COMMIT = "5d921087f483d1523fe1995bcd16a40d4e426a62"  # verified 2026-12-13 with KiCad 10.0.8
KLT = DATA / "kicad-library-tools"
VENV = DATA / "kicad-library-tools-venv"
OUT = DATA / "kicad-lib"  # generated footprints, symbols, renders
FLATPAK_ID = "org.kicad.KiCad"
KV = "10"  # KiCad major version: ${KICAD10_*} variables, config/kicad/10.0


def die(msg, code=2):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


# ---------- kicad-library-tools ----------

def klt_commit():
    if not (KLT / ".git").exists():
        return None
    r = subprocess.run(["git", "-C", str(KLT), "rev-parse", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip() or None


def venv_python():
    p = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return p if p.exists() else None


def venv_state():
    """(generators import from this KLT clone, cadquery version or None); (False, None) without a venv.
    A venv made before the data dir moved still imports the old clone: setup reinstalls it."""
    py = venv_python()
    if not py:
        return False, None
    r = subprocess.run([str(py), "-c", "import generators.tools.definitions as d, importlib.util as u\n"
                        "print(d.__file__)\nimport importlib.metadata as m\n"
                        "print(m.version('cadquery') if u.find_spec('cadquery') else '')"],
                       capture_output=True, text=True)
    lines = r.stdout.splitlines()
    ok = r.returncode == 0 and len(lines) == 2 and (KLT / "src").resolve() in Path(lines[0]).resolve().parents
    return ok, (lines[1] or None) if len(lines) == 2 else None


def require_klt(venv=False, cad=False):
    """Exit with a hint unless the tools (with venv: the generator venv; with cad: CadQuery) are set up."""
    if not klt_commit():
        die(f"kicad-library-tools not found in {KLT}. Run `klt.py setup --yes` "
            "after the user allows the download (~30 MB).")
    if venv or cad:
        ok, cq = venv_state()
        if not ok:
            die(f"generator venv in {VENV} missing or pointing to another clone. Run `klt.py setup --yes`.")
        if cad and not cq:
            die("CadQuery not installed: 3D models need `klt.py setup --3d --yes` "
                "(~1.7 GB on disk) after the user allows it.")
    if klt_commit() != KLT_COMMIT:
        print(f"WARNING: kicad-library-tools is at {klt_commit()[:10]}, scripts were verified "
              f"with {KLT_COMMIT[:10]}", file=sys.stderr)
    return KLT


def setup(yes, cad=False):
    if not yes:
        die("downloads kicad-library-tools (~30 MB) into " + str(KLT) +
            " and installs its Python dependencies into a venv" +
            (", plus CadQuery for 3D models (~1.7 GB on disk)" if cad else "") +
            ". Run with --yes after the user allows it.")
    DATA.mkdir(parents=True, exist_ok=True)
    if klt_commit() != KLT_COMMIT:
        if not (KLT / ".git").exists():
            subprocess.run(["git", "init", "-q", str(KLT)], check=True)
            subprocess.run(["git", "-C", str(KLT), "remote", "add", "origin", KLT_URL], check=True)
        subprocess.run(["git", "-C", str(KLT), "fetch", "-q", "--depth", "1", "--filter=blob:none",
                        "origin", KLT_COMMIT], check=True)
        subprocess.run(["git", "-C", str(KLT), "checkout", "-q", "--force", KLT_COMMIT], check=True)
    if not venv_python():
        if shutil.which("uv"):
            subprocess.run(["uv", "venv", "-q", str(VENV)], check=True)
        else:
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
    py = str(venv_python())
    if shutil.which("uv"):
        subprocess.run(["uv", "pip", "install", "-q", "--python", py, "-e", str(KLT)], check=True)
    else:
        subprocess.run([py, "-m", "pip", "install", "-q", "-e", str(KLT)], check=True)
    if cad:
        pip = ["uv", "pip", "install", "-q", "--python", py] if shutil.which("uv") else [py, "-m", "pip", "install", "-q"]
        subprocess.run(pip + ["cadquery"], check=True)
    print(f"kicad-library-tools {KLT_COMMIT[:10]} in {KLT}\nvenv {VENV}")


# ---------- kicad-cli ----------

def find_cli():
    """Return (argv prefix, is_flatpak)."""
    env = os.environ.get("KICAD_CLI")
    if env:
        argv = shlex.split(env)
        return argv, argv[0] == "flatpak"
    exe = shutil.which("kicad-cli")
    if exe:
        return [exe], False
    for p in ["/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
              *sorted(Path("C:/Program Files/KiCad").glob("*/bin/kicad-cli.exe"), reverse=True)]:
        if Path(p).is_file():
            return [str(p)], False
    if shutil.which("flatpak") and subprocess.run(["flatpak", "info", FLATPAK_ID],
                                                  capture_output=True).returncode == 0:
        return ["flatpak", "run", "--command=kicad-cli", FLATPAK_ID], True
    die("kicad-cli not found. Install KiCad or set KICAD_CLI to the command.")


def run_cli(args):
    """Run kicad-cli quietly; return (code, stdout+stderr)."""
    argv, flatpak = find_cli()
    if flatpak:  # the sandbox sees only $HOME
        home = Path.home().resolve()
        for a in args:
            if os.sep in a and "=" not in a and home not in Path(a).resolve().parents:
                die(f"flatpak kicad-cli cannot access {a}: keep files under {home}")
    r = subprocess.run(argv + args, capture_output=True, text=True, env=dict(os.environ, LC_ALL="C.UTF-8"))
    return r.returncode, r.stdout + r.stderr


def cli_vars():
    """-D options for kicad-cli: flatpak kicad-cli does not define the official 3D model dir."""
    _, flatpak = find_cli()
    var = OFFICIAL_VARS["3dmodels"]
    return ["-D", f"{var}={FLATPAK_LIB}/3dmodels"] if flatpak and not os.environ.get(var) else []


def svg_to_png(svg, png, width=900):
    """Convert with rsvg-convert or ImageMagick; return png path or None."""
    if shutil.which("rsvg-convert"):
        cmd = ["rsvg-convert", "-w", str(width), "-b", "white", str(svg), "-o", str(png)]
    elif shutil.which("magick"):
        cmd = ["magick", "-background", "white", "-density", "300", str(svg), "-resize", f"{width}x", str(png)]
    else:
        return None
    return png if subprocess.run(cmd, capture_output=True).returncode == 0 else None


# ---------- installed libraries ----------

OFFICIAL_VARS = {"footprints": f"KICAD{KV}_FOOTPRINT_DIR", "symbols": f"KICAD{KV}_SYMBOL_DIR",
                 "3dmodels": f"KICAD{KV}_3DMODEL_DIR"}
FLATPAK_LIB = "/app/extensions/Library"  # official libraries as the flatpak sandbox sees them


def official_dir(kind):
    """kind: 'footprints', 'symbols' or '3dmodels'. Directory of the installed official library."""
    var = OFFICIAL_VARS[kind]
    if os.environ.get(var):
        return Path(os.environ[var])
    flat = {"footprints": "Footprints", "symbols": "Symbols", "3dmodels": "Packages3D"}[kind]
    cands = [Path("/usr/share/kicad") / kind, Path("/usr/local/share/kicad") / kind,
             Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport") / kind,
             *sorted(Path("C:/Program Files/KiCad").glob(f"*/share/kicad/{kind}"), reverse=True)]
    for root in [Path("/var/lib/flatpak"), Path.home() / ".local/share/flatpak"]:
        cands += sorted(root.glob(f"runtime/{FLATPAK_ID}.Library.{flat}/*/stable/active/files/{kind}"))
    for c in cands:
        if c.is_dir():
            return c
    return None


def config_dir():
    cands = [Path.home() / f".var/app/{FLATPAK_ID}/config/kicad/{KV}.0",
             Path.home() / f".config/kicad/{KV}.0",
             Path.home() / f"Library/Preferences/kicad/{KV}.0"]
    if os.environ.get("APPDATA"):
        cands.append(Path(os.environ["APPDATA"]) / f"kicad/{KV}.0")
    return next((c for c in cands if c.is_dir()), None)


def path_vars(project=None):
    """${VAR} values: KiCad's environment vars, official dirs, KIPRJMOD, then the shell environment."""
    v = {}
    cfg = config_dir()
    if cfg and (cfg / "kicad_common.json").exists():
        try:
            v.update((json.loads((cfg / "kicad_common.json").read_text()).get("environment") or {}).get("vars") or {})
        except (ValueError, OSError):
            pass
    for kind, var in OFFICIAL_VARS.items():
        d = official_dir(kind)
        if d:
            v.setdefault(var, str(d))
    if project:
        v["KIPRJMOD"] = str(Path(project).resolve())
    v.update({k: val for k, val in os.environ.items() if k in v or k.startswith("KICAD") or k.endswith("_DIR")})
    return v


def expand(s, vars):
    return re.sub(r"\$\{(\w+)\}", lambda m: vars.get(m.group(1), m.group(0)), s)


LIB_RE = re.compile(r'\(lib\s+\(name\s+"?([^")]+)"?\)\s*\(type\s+"?([^")]+)"?\)\s*\(uri\s+"?([^")]+)"?\)')


def libraries(kind, project=None):
    """[(nickname, path)] of 'footprints' (.pretty dirs) or 'symbols' (.kicad_sym files):
    the official library, then the global table, then the project table (later wins)."""
    ext = ".pretty" if kind == "footprints" else ".kicad_sym"
    table = "fp-lib-table" if kind == "footprints" else "sym-lib-table"
    vars = path_vars(project)
    libs = {}
    off = official_dir(kind)
    if off:
        for p in sorted(off.glob("*" + ext)):
            libs[p.name[: -len(ext)]] = p
    tables = [config_dir() / table] if config_dir() else []
    if project:
        tables.append(Path(project) / table)
    for t in tables:
        if not t.exists():
            continue
        for name, typ, uri in LIB_RE.findall(t.read_text(encoding="utf-8")):
            if typ.lower() != "kicad":  # nested "Table" = the official library, already added
                continue
            p = Path(expand(uri, vars))
            if p.exists():
                libs[name] = p
    return sorted(libs.items(), key=lambda kv: kv[0].lower())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup", help="clone kicad-library-tools and create the venv")
    s.add_argument("--yes", action="store_true", help="confirm the download")
    s.add_argument("--3d", dest="cad", action="store_true", help="also install CadQuery for 3D models (~1.7 GB)")
    st = sub.add_parser("status", help="show tools, kicad-cli, libraries")
    st.add_argument("--project", help="KiCad project dir: include its lib tables")
    a = ap.parse_args()
    if a.cmd == "setup":
        setup(a.yes, a.cad)
        return
    c = klt_commit()
    print(f"kicad-library-tools: {KLT if c else 'not installed'} {c[:10] if c else ''}"
          f"{'' if not c or c == KLT_COMMIT else ' (not the verified commit ' + KLT_COMMIT[:10] + ')'}")
    ok, cq = venv_state()
    print(f"generator venv: {VENV if ok else ('not installed' if not venv_python() else 'BROKEN (other clone): setup --yes')}")
    print(f"3D models (CadQuery): {cq or 'not installed (setup --3d --yes, ~1.7 GB)'}")
    print(f"kicad-cli: {' '.join(find_cli()[0])}")
    print(f"data dir: {DATA}  (--data=, else CLAUDE_PLUGIN_DATA, else the plugin's standard data dir)")
    print(f"output dir: {OUT}")
    for kind in ("footprints", "symbols"):
        libs = libraries(kind, a.project)
        off = official_dir(kind)
        own = [n for n, p in libs if not off or off not in p.parents]
        print(f"{kind}: official {off or 'not found'}; {len(libs)} libraries; "
              f"non-official: {', '.join(own) or 'none'}")
    for k, val in sorted(path_vars(a.project).items()):
        print(f"${{{k}}} = {val}")


if __name__ == "__main__":
    main()

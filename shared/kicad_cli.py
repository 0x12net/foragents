"""Finds kicad-cli (PATH, $KICAD_CLI, standard folders, flatpak) and a Python with pcbnew, checks the paths a flatpak can
see. For the scripts that call them. Stdlib only.
"""
import os
import shlex
import shutil
import subprocess
from pathlib import Path

from script_runtime import die

FLATPAK_ID = "org.kicad.KiCad"


def find_cli():
    """(argv prefix of kicad-cli, is_flatpak)."""
    env = os.environ.get("KICAD_CLI")
    if env:
        argv = shlex.split(env)
        if not argv or not shutil.which(argv[0]):
            die(f"KICAD_CLI: no such command: {env}")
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


def find_python():
    """(argv prefix of a Python that has KiCad's pcbnew, is_flatpak). A kicad-cli in PATH may be a wrapper around the
    flatpak, so each native Python is asked."""
    if env := os.environ.get("KICAD_PYTHON"):
        argv = shlex.split(env)
        return argv, argv[:1] == ["flatpak"]
    found = ["/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3",
             *map(str, sorted(Path("C:/Program Files/KiCad").glob("*/bin/python.exe"), reverse=True)),
             "/usr/bin/python3"]
    test = "import importlib.util, sys; sys.exit(not importlib.util.find_spec('pcbnew'))"
    for p in found:
        if Path(p).is_file() and subprocess.run([p, "-c", test], capture_output=True).returncode == 0:
            return [p], False
    if shutil.which("flatpak") and subprocess.run(["flatpak", "info", FLATPAK_ID], capture_output=True).returncode == 0:
        return ["flatpak", "run", "--command=python3", FLATPAK_ID], True
    die("no Python with KiCad's pcbnew found. Install KiCad or set KICAD_PYTHON to its Python.")


def check_flatpak_paths(paths):
    """Flatpak KiCad sees only $HOME and removable drives: /tmp inside the sandbox is private."""
    home = Path.home().resolve()
    seen = [home, Path("/media"), Path("/run/media")]
    for p in paths:
        rp = Path(p).resolve()
        if not any(d == rp or d in rp.parents for d in seen):
            die(f"flatpak kicad-cli cannot access {rp}: keep inputs and outputs under {home}.")

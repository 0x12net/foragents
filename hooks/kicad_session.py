#!/usr/bin/env python3
"""SessionStart hook: in a KiCad repository, add the team's KiCad rules to the agent's context; in a repository that
is a KiCad library, the skills for its parts.

Reads the hook input (JSON with `cwd`) on stdin; prints nothing elsewhere.
Stdlib only, read-only, no network: it runs at the start of every session.
"""
import json
import os
import sys
from pathlib import Path

SKIP = {".git", ".local", "build", "node_modules", "__pycache__", ".venv", "venv"}
DEPTH = 2  # cwd and two levels below: repo/hardware*/main.kicad_pro
UP = 3     # parents checked when the session starts inside a project

CONTEXT = """This is a KiCad hardware repository (projects: {projects}).
Load the skill foragents:kicad-project before changing KiCad files, answering design questions or reviewing; the project's own AGENTS.md/CLAUDE.md overrides it. File layout, git, versions, README: foragents:kicad-repository. Drawing in or reviewing a schematic: foragents:kicad-schematic. Placing parts on the board: foragents:kicad-pcb-place. Stackup, fab design rules, net classes, impedance: foragents:kicad-fab. Key rules:
- Change .kicad_sch/.kicad_pcb/.kicad_pro/.kicad_dru only when the user asked; otherwise say what to change in the KiCad GUI.
- Before editing a KiCad file as text, look for ~<file>.lck next to it: if it is there, ask the user to save and close the file in KiCad; afterwards run the kicad-cli check.
- No `upgrade` commands, no design-rule changes to silence DRC.
- Do not create tags, releases or branches, do not push: the user releases by pushing tag vA.B.C on main."""


LIBRARY = """This is a KiCad library (found: {libraries}).
Load the skill foragents:kicad-footprint for footprints, 3D models and whole parts, foragents:kicad-symbol for symbols, before adding, changing or checking a part; the library's own AGENTS.md/CLAUDE.md overrides them. Key rules:
- Look for an existing part first; an installed part keeps its pads, pins and origin: finished projects use it.
- Do not create tags, releases or branches, do not push, unless the library's rules or the user say so."""
LIB_ENDS = (".pretty", ".kicad_symdir", ".kicad_sym")


def find_libraries(cwd):
    """KiCad libraries in cwd or one level below (lib/My.pretty), or the library that cwd is or lies in."""
    inside = [d for d in (cwd, cwd.parent) if d.suffix in LIB_ENDS]
    if inside:
        return inside
    try:
        top = sorted(cwd.iterdir())
        below = [x for d in top if d.is_dir() and not d.is_symlink() and d.name not in SKIP
                 and not d.name.startswith(".") and d.suffix not in LIB_ENDS for x in d.iterdir()]
    except OSError:
        return []
    return [x for x in top + sorted(below) if x.suffix in LIB_ENDS]


def find_projects(cwd, depth=DEPTH, up=UP):
    """Paths of *.kicad_pro below cwd (up to `depth` levels) or, if none, in its parents."""
    found = []
    stack = [(cwd, 0)]
    while stack:
        d, level = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            if e.is_file() and e.name.endswith(".kicad_pro"):
                found.append(Path(e.path))
            elif e.is_dir(follow_symlinks=False) and level < depth and e.name not in SKIP \
                    and not e.name.startswith("."):
                stack.append((e.path, level + 1))
    if not found:
        for parent in list(cwd.parents)[:up]:
            found = sorted(parent.glob("*.kicad_pro"))
            if found:
                break
    return sorted(found)


def main():
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        data = {}
    cwd = Path(data.get("cwd") or os.getcwd())
    projects = find_projects(cwd)
    found = projects or find_libraries(cwd)
    if not found:
        return
    names = []
    for p in found[:8]:
        try:
            names.append(p.name if p == cwd else str(p.relative_to(cwd)))
        except ValueError:
            names.append(str(p))
    more = f" and {len(found) - 8} more" if len(found) > 8 else ""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": CONTEXT.format(projects=", ".join(names) + more) if projects
        else LIBRARY.format(libraries=", ".join(names) + more)}}))


if __name__ == "__main__":
    main()

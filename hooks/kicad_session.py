#!/usr/bin/env python3
"""SessionStart hook: in a KiCad repository, add the team's KiCad rules to the agent's context.

Reads the hook input (JSON with `cwd`) on stdin; prints nothing outside KiCad repositories.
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
Load the skill foragents:kicad-project before changing KiCad files, answering design questions or reviewing; the project's own AGENTS.md/CLAUDE.md overrides it. Key rules:
- Change .kicad_sch/.kicad_pcb/.kicad_pro/.kicad_dru only when the user asked; otherwise say what to change in the KiCad GUI.
- Before editing a KiCad file as text, ask the user to save and close it in KiCad; afterwards run the kicad-cli check.
- No `upgrade` commands, no design-rule changes to silence DRC.
- Do not create tags, releases or branches, do not push: the user releases by pushing tag vA.B.C on main."""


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
    if not projects:
        return
    names = []
    for p in projects[:8]:
        try:
            names.append(str(p.relative_to(cwd)))
        except ValueError:
            names.append(str(p))
    more = f" and {len(projects) - 8} more" if len(projects) > 8 else ""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": CONTEXT.format(projects=", ".join(names) + more)}}))


if __name__ == "__main__":
    main()

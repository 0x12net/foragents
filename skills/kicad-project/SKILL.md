---
name: kicad-project
description: Creates KiCad projects and gives the team rules for changing and reviewing a design. Use for a new board or device ("new KiCad project", "create a hardware repo", "set up a project for a 4-layer board"), to port a design from another EDA ("port this EasyEDA project to KiCad", "convert the Altium board"), and for work on the schematic or board in a repository with a .kicad_pro ("change the board", "move this part", "prepare the board for order", "review my PCB"), to see how other projects wire a part ("find a schematic with TPS54331 on GitHub", "how do others connect this chip", "reference circuit for a USB-C sink"), before editing KiCad files or giving design advice; points to the skill for each specific task.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/shared/*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/skills/kicad-fab/scripts/*)
---

# KiCad project

New projects, and the team rules for the design itself: what the agent may change and how, libraries, fields, style. Specific tasks go to other skills (Workflow, step **Hand over**).

## Terms

- **`<data>`**: the plugin's data dir, `${CLAUDE_PLUGIN_DATA}`, else `~/.claude/plugins/data/foragents-0x12net`; working copies go there, not into the repository.

## Rules

### Actions

1. **KiCad files are the designer's.** Change `.kicad_sch`, `.kicad_pcb`, `.kicad_pro`, `.kicad_dru` only when asked; otherwise say what to change in the GUI (sheet, reference, position, value).
2. **Close before editing**: before editing a KiCad file as text or with pcbnew, look for `~<file>.lck` next to it (open in KiCad: the editor overwrites the edit on its next save). Lock there: ask the user to save and close it. No lock: edit without asking. After: `check` (kicad-cli); a user who had it open reopens it or uses File → Revert, never saves from the old session.
3. **No format upgrades**: no `* upgrade`, no saving with another KiCad version, unless asked: the diff hides the real change.
4. **Design rules follow the fab**: `main.kicad_dru`, board setup and net classes follow this project's fab; never change them to silence DRC; report the violation. Setting them: kicad-fab.
5. **Libraries**: parts from the project's library tables. A new part goes to the shared library in those tables; to `hardware*/localLib.*` if it makes sense only in this project (board-specific shape) or there is no shared one. Report the choice; ask only when several shared libraries fit equally.
6. **No tags, releases, branches or push**: the user releases (kicad-repository).

### Result

7. **Symbol fields** on the schematic: `mpn` (manufacturer part number) required on every fitted part; `lcsc` (LCSC number) desirable; `Comments` for analogs. Parts not to be fitted: `DNP` only. BOM: the preset `general` in `main.kicad_pro` (CI and `fab.py -b` use it); keep it, do not export BOM with ad-hoc field lists.
8. **Style**: the existing design's style first; new work and reviews: [style.md](references/style.md).

## Tools

Commands below are short: `x.py …` stands for `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py --data="${CLAUDE_PLUGIN_DATA}" …`. Always run the full form: permissions and the data dir depend on it.

In `${CLAUDE_PLUGIN_ROOT}/shared/` instead of this skill's `scripts/`: `github.py`.

In `${CLAUDE_PLUGIN_ROOT}/skills/kicad-fab/scripts/` instead of this skill's `scripts/`: `fabsetup.py`.

New projects: Python stdlib, no network, lengths in mm.

```sh
# Stackups to choose from
fabsetup.py stackups --layers 4 --thickness 1.6 --no-charge
# Plan of a new repository: values, impedances, files. Add --write to create them
create.py <dir> --stackup JLC04161H-7628 --interfaces USB,CAN --description "<one line>"
# Only <name>.kicad_pro/_sch/_pcb/_dru in <dir>, for a repository of another layout
create.py <dir> --stackup JLC04161H-7628 --interfaces none --project-only --name <name>
```

Example circuits on GitHub. Python stdlib; network: api.github.com, raw.githubusercontent.com; `circuit` needs kicad-cli. `search` needs `GITHUB_TOKEN`, the user's own, in the environment or in `<data>/secrets.env`, which the user writes; never read, write or print that file.

```sh
github.py search TPS54331 --kind sch [--repo owner/repo]   # by content
github.py repos TPS54331   # no token: by name, description, README
github.py grep owner/repo TPS54331 [--kind sch]   # no token: inside one repository; files owner/repo lists its KiCad files
github.py get owner/repo hardware/main.kicad_sch   # or the file's github.com link -> <data>/github/
github.py circuit <file>.kicad_sch TPS54331 [--pdf]   # pins, nets, parts around it
```

Exit codes of `github.py`: 0 done, 1 nothing found, 2 no token, network, request limit or wrong input. Of `create.py`: 0 done, 1 files exist already (nothing written), 2 wrong input.

## Workflow

### New project

1. **Create** by [create.md](references/create.md): questions, plan, files, check.
2. **Port** from another EDA: after that, [port.md](references/port.md).

### Existing project

1. **Read the project**: find the `.kicad_pro` files, read `README.md` (`## Note:`, `## JLCPCB order:`, older: `## Production:`) and the project's `AGENTS.md`/`CLAUDE.md`: project rules override this skill.
2. **Hand over** specific tasks to their skill:

   | Task | Skill |
   |---|---|
   | File layout, git, version, README, changelog | kicad-repository |
   | Stackup, fab design rules, net classes, impedance | kicad-fab |
   | ERC/DRC, render, BOM, gerbers, local release build | kicad-cli |
   | Circuit on a sheet: parts, wires, labels; schematic review | kicad-schematic |
   | Placement of parts on the board: new, changed, judged | kicad-pcb-place |
   | New, changed or checked symbol | kicad-symbol |
   | New, changed or checked footprint, 3D model | kicad-footprint |
   | BOM check, part numbers in the schematic, part choice, stock, price, alternatives | kicad-bom |

3. **Questions and reviews**: answer from the files (kicad-cli: render, netlist, PDF); cite sheet and reference; reviews against [style.md](references/style.md).
4. **Example circuits** of other projects, on request or when the datasheet leaves the circuit open: [circuits.md](references/circuits.md).
5. **Changes**: rule **Close before editing**; `check` before and after, compare counts; go through Rules → Result for what the change touched.

## Report

What changed (sheet, references), check result, GUI steps for the user, version bump and changelog line (kicad-repository), Result items not met and why. A new or ported project: the report of its reference.

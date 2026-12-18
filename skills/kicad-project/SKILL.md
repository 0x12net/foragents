---
name: kicad-project
description: Team rules for working in a KiCad hardware repository - layout (hardware*/main.*), which files the agent may change and how, versions vA.B.C[-DDD], branches and releases, libraries, README and changelog, schematic and PCB style. Use for any task in a repository with a .kicad_pro ("change the schematic", "move this part", "add a connector", "update the changelog", "prepare the board for order", "review my schematic or PCB"), before editing KiCad files or giving design advice.
---

# KiCad project

## Terms

- **Hardware dir**: `hardware*/`, one KiCad project per board; several = boards of one product.

## Repository layout

| Path | Content |
|---|---|
| `hardware*/main.kicad_pro`, `main.kicad_sch` (+ sheets `*.kicad_sch`), `main.kicad_pcb` | The project. The top sheet is `main` |
| `hardware*/main.kicad_dru` | Design rules of the fab chosen for this project |
| `hardware*/correction_cpl_local.csv` | Local placement (CPL) corrections, on top of the team's global table |
| `hardware*/localLib.pretty`, `localLib.kicad_sym` | Local library: parts used only by this project. Fixed name |
| `calc/`, `research/`, `docs/`, `assets/`, `firmware/` | Calculations, datasheets and notes, documentation, mechanical 3D for KiCad, small firmware |
| `build/` | Generated production files |
| `README.md`, `AGENTS.md`, `LICENSE` | |

Not in git: `*.kicad_prl`, any `*.kicad_pro` other than `main.kicad_pro`, `build/`. Do not add them.

## Requirements

1. **KiCad files are the designer's.** Change `.kicad_sch`, `.kicad_pcb`, `.kicad_pro`, `.kicad_dru` only when asked; otherwise say what to change in the GUI (sheet, reference, position, value).
2. **Before editing a KiCad file as text or with pcbnew**: the user saves and closes it in KiCad (an open editor overwrites it on the next save; open now = `~<file>.lck` next to it); after: `check` (kicad-cli), the user reopens it or uses File → Revert, never saves from the old session.
3. **No format upgrades**: no `* upgrade`, no saving with another KiCad version, unless asked: the diff hides the real change.
4. **Design rules** (`main.kicad_dru`, board setup, net classes) follow this project's fab: never change them to silence DRC; report the violation.
5. **Libraries**: parts from the project's library tables. A new part: the team's shared library, or `hardware*/localLib.*` if only this project needs it; the owner chooses, ask.
6. **Symbol fields** on the schematic: `mpn` (manufacturer part number) required on every fitted part; `lcsc` (LCSC number) desirable; `Comments` for analogs. Parts not to be fitted: `DNP` only. BOM: the template's preset `general` in `main.kicad_pro` (CI and `fab.py -b` use it); keep it, do not export BOM with ad-hoc field lists.
7. **Version** `vA.B.C[-DDD]`, one for all boards of the repository:
   - MAJOR: the board is no longer compatible (connectors, mounting, function).
   - MINOR: a change of the schematic or PCB, including a part that is not a full parametric equivalent.
   - PATCH: BOM, P/N or specification only (a resistor with the same R, V, W, case).
   - `-DDD` (order Issue number): changes for one order, in branch `vA.B.C-DDD`; the base version stays.
   - The board silkscreen carries the base version `vA.B.C`; the placeholder `vV.V.V-VVV` on board and sheets is replaced by CI.
8. **Git**: one branch `main` (KiCad files do not merge: people split files, not branches). Never resolve a KiCad merge conflict as text without the user. The agent creates no tags, releases or branches and does not push. **Release**: the user pushes tag `vA.B.C` on `main`, CI builds the files; boards are ordered only from the latest stable tag.
9. **README**: `# <project code>` and a short description, board photo, `## Production:` (thickness, colour, finish, layers, via plating…), `## Features:`, `## Pinout:`, `## Note:`, `## Changelog:` with `### vA.B.C` sections, newest first, one change per line.
10. **New file and directory names**: Latin camelCase starting lowercase, no spaces or special characters; `-` inside one name, `_` between independent parts (`freeCad-asm3_v0.3`). Keep inherited names.
11. **Style**: the existing design's style first; new work and reviews: [style.md](references/style.md).

## Which skill

| Task | Skill |
|---|---|
| New project from the template | kicad-project-create |
| ERC/DRC, render, BOM, gerbers, local release build | kicad-cli |
| New or checked symbol | kicad-symbol-create |
| New or checked footprint, 3D model | kicad-footprint-create |
| Part choice, stock, price, alternatives | jlcpcb-parts-search |

## Workflow

1. Find the hardware dirs and read `README.md` (`## Note:`, `## Production:`) and the project's `AGENTS.md`/`CLAUDE.md`: project rules override this skill.
2. Questions and reviews: answer from the files (kicad-cli: render, netlist, PDF); cite sheet and reference.
3. Changes: `check` before and after, compare counts.
4. Report: what changed (sheet, references), check result, GUI steps for the user, version bump (requirement 7) and changelog line.

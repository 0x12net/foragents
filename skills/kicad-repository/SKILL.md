---
name: kicad-repository
description: Describes how a KiCad hardware repository is organised - which file lies where (hardware*/main.*, docs, research, build, local libraries), what is kept out of git, file names, versions vA.B.C[-DDD], branch, tags and releases, README and changelog. Use when a file must be found, added, renamed or moved in a repository with a .kicad_pro ("where do I put the datasheet", "what is in this repo", "put the files in order"), or for its git and documentation ("update the changelog", "which version number is next", "write the README", "what goes to git").
---

# KiCad repository

The repository around a KiCad design: files, git, versions, documentation. A new repository, and the schematic and board themselves: kicad-project.

## Terms

- **Hardware dir**: `hardware*/`, one KiCad project per board; several = boards of one product.

## Rules

### Actions

1. **Git**: one branch `main` (KiCad files do not merge: people split files, not branches). The one exception: an order branch `vA.B.C-DDD` (rule **Version**), made by the user. Never resolve a KiCad merge conflict as text without the user. The agent creates no tags, releases or branches and does not push.
2. **Release**: the user pushes tag `vA.B.C` on `main`, CI builds the files; boards are ordered only from the latest stable tag.
3. **Move with references**: a sheet, library or 3D model is named inside other files (`.kicad_sch`, `.kicad_pcb`, `fp-lib-table`, `sym-lib-table`). Search for the old name before a move or rename, list what changes, and do it only when asked: a broken path shows up only when somebody opens the project.

### Result

4. **Layout**:

    | Path | Content |
    |---|---|
    | `hardware*/main.kicad_pro`, `main.kicad_sch` (+ sheets `*.kicad_sch`), `main.kicad_pcb` | The project. The top sheet is `main` |
    | `hardware*/main.kicad_dru` | Design rules of the fab chosen for this project |
    | `hardware*/localLib.pretty`, `localLib.kicad_sym` | Local library: parts used only by this project. Fixed name |
    | `research/` | Datasheets and notes |
    | `docs/` | Documentation and calculations; impedances in `impedance.md` |
    | `firmware/` | Small firmware |
    | `build/` | Generated production files |
    | `README.md`, `AGENTS.md` | `LICENSE` only if the owner asked for one |

5. **Not in git**: `*.kicad_prl`, any `*.kicad_pro` other than `main.kicad_pro`, `build/`: personal or generated.
6. **Version** `vA.B.C[-DDD]`, one for all boards of the repository:
   - MAJOR: the board is no longer compatible (connectors, mounting, function).
   - MINOR: a change of the schematic or PCB, including a part that is not a full parametric equivalent.
   - PATCH: BOM, P/N or specification only (a resistor with the same R, V, W, case).
   - `-DDD` (order Issue number): changes for one order, in branch `vA.B.C-DDD` that the user makes; the base version stays.
   - The board silkscreen carries the base version `vA.B.C`; the placeholder `vV.V.V-VVV` on board and sheets is replaced by CI.
7. **README**, for somebody who has the board in hand or wants to order it. Sections in this order, headings as written:

   | Section | Content |
   |---|---|
   | `# <project code>` | One or two sentences: what it is, what for, what it connects to. Then the board from the top and from the bottom, side by side: `docs/boardTop.png`, `docs/boardBottom.png` (kicad-cli, Board pictures), made again before every release |
   | `## Features:` | Main parts, supply (range, current, protection), interfaces, size and mounting, limits: one line each, with numbers |
   | `## Pinout:` | For each connector that leaves the board `### J1: <port>`, the part and its mating part, a table pin, name, function. Between boards also pitch, mounting, shroud and latch, cable |
   | `## Note:` | Jumpers, LEDs, first power-up, programming, known errors, parts soldered by hand |
   | `## JLCPCB order:` | The options to choose in the order form, names and values as in the form, in its order. They match the board: layers, thickness, copper, stackup code, smallest via. Last the `HS-Code` of the product, for customs: from the owner. Quantity and price belong to the order, not here |
   | `## Changelog:` | `### vA.B.C`, newest first, one change per line |

   Facts from the design files, not guessed. A section without content yet stays as an empty heading and is named in the report; no hints, placeholders or HTML comments in the file. Older repositories call the order section `## Production:`: keep it until the user wants the new form.
8. **New file and directory names**: Latin camelCase starting lowercase, no spaces or special characters; `-` inside one name, `_` between independent parts (`freeCad-asm3_v0.3`). Keep inherited names.

## Workflow

1. **Look first**: list the tracked files, read `README.md` and the project's `AGENTS.md`/`CLAUDE.md`: project rules override this skill.
2. **Another layout** (no `hardware*/main.*`): describe and follow the one that is there; suggest this layout only when the user asks to reorganise.
3. **Do the task**, then go through Rules → Result for what it touched.

## Report

Files added, moved or renamed and the references changed with them; version bump and changelog line; Result items not met and why.

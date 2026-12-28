# AGENTS.md

Rules for this repository, for people and AI agents. Everything in it is in English.

## Project

@CODE@: @ABOUT@

- KiCad 10 project `hardware/main.kicad_pro`, one board, @LAYERS@ copper layers, made and assembled at JLCPCB.
- Stackup and order parameters: `README.md`, section `## JLCPCB order:`. They are what gets ordered: change them together with the board.
- @INTERFACES@

## Structure

| Path | Content |
|---|---|
| `hardware/main.kicad_sch`, `main.kicad_pcb` | Schematic (top sheet) and board; further sheets lie beside them |
| `hardware/main.kicad_dru` | Design rules of the fab |
| `hardware/localLib.kicad_sym`, `localLib.pretty` | Parts used only here; created with the first such part |
| `docs/` | Documentation and calculations |
| `research/` | Datasheets and notes |
| `firmware/` | Small firmware |
| `build/` | Generated production files, not in git |
| `.github/workflows/` | CI: ERC and DRC on push, production files on a version tag |

Folders appear with their first file. New names: Latin camelCase, no spaces.

## Checks

Run both after every change of the design; CI runs the same checks on push. Reports (`*.rpt`) are not in git.

```sh
kicad-cli sch erc --severity-error --exit-code-violations hardware/main.kicad_sch
kicad-cli pcb drc --severity-error --exit-code-violations --schematic-parity hardware/main.kicad_pcb
```

## Design rules

- Every fitted part has the field `mpn`; `lcsc` where JLCPCB assembles it. A part that is not fitted gets the `DNP` attribute, no other mark.
- Limits of the fab: track and clearance in Board Setup → Constraints, the rest in `main.kicad_dru`. Preferred values: net classes. No general width or clearance rule in `main.kicad_dru`: it would replace the class clearance and the tuning profiles. The rules hold recommended values; going down to an absolute limit (comments in the file) is the owner's decision.
- Net classes are assigned by net name (`/*USB*` → `USB`): name the nets accordingly.
- Zones on inner layers: clearance at least 0.2 mm, the fab's recommendation; the inner impedances are calculated with it. DRC does not check it: look at the zone properties.
- Width and gap of an impedance pair follow the tuning profile of its class, layer by layer, and hold only for this stackup with solid ground planes. Stackup, clearance or class changed: calculate again.
- A DRC error is fixed in the design, not by relaxing `main.kicad_dru`, Board Setup or adding an exclusion.
- Keep the text `vV.V.V-VVV` on sheets and silkscreen: CI replaces it with the version.
- Keep the BOM preset `general` in `main.kicad_pro`: the release uses it.

## Do not

- Edit KiCad files while KiCad has them open (`~*.lck` beside them): it overwrites the change on its next save.
- Save the files with another KiCad major version: the format change hides the real diff.
- Resolve a merge conflict in a KiCad file as text. Work on `main` and agree who edits which file.
- Create tags or releases, or push, without the owner's request: a tag `v*` publishes production files.

## Version and changelog

`vA.B.C`, one line per change in `README.md`, `## Changelog:`, newest version first.

- A: the board is no longer compatible (connectors, mounting, function).
- B: schematic or board changed.
- C: only BOM or part numbers, the same parameters and case.

Boards are ordered only from the files of a release.

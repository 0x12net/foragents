---
name: kicad-cli
description: Check and export KiCad projects from the command line with kicad-cli (KiCad 10). Use to run ERC or DRC and triage violations ("check the schematic", "run DRC", "why does CI fail on ERC", "is the board in sync with the schematic"), to prove a schematic change kept the connectivity ("did the symbol swap break any net"), to script board edits with pcbnew Python, to look at a board or schematic (3D render, SVG/PDF, netlist, board stats), to export BOM, position file, gerbers, drill, STEP, or to build release files locally or explain how to make a release.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*)
---

# kicad-cli

## Terms

- **DRC rules**: board setup + `<project>.kicad_dru`.
- **Schematic parity**: DRC section comparing board and schematic; only with `--schematic-parity`.
- **Ignored check**: severity `ignore` in the project; never reported, listed as `ignored_checks`. To review one (the template ignores `silk_*`), run DRC on a copy in `<data>` with that severity set to `error`.
- **Exclusion**: one violation excluded in the GUI; reported only with `--severity-exclusions`/`--severity-all`.
- **`<data>`**: `$CLAUDE_PLUGIN_DATA`, else the foragents `.local/`.

## Requirements

1. **Read-only.** Change project files only when the user asked for that change. `upgrade` commands, `pcb drc --save-board`, `pcb import` rewrite files that merge badly: `kicad.py cli` refuses them and `-o` to a KiCad design file (exit 2); `--allow-write` only after the user allowed that exact command. To fix a violation, tell the user what to change in the GUI (sheet, reference, position); edit the file as text only on request, then `check` again.
2. **Outputs outside the project**: `check` writes to `<data>/kicad/<project dir>/`, other exports go to `<data>/kicad/`. `fab.py` writes `<repo>/build/` (not in git), only when the user asks.
3. **Judge by the report, not the exit code**: ERC/DRC exit 0 with any number of violations unless `--exit-code-violations` (then 5; team CI: `--severity-error`, warnings do not fail). 3: input not loaded.
4. **Production files only after a clean check**: no ERC/DRC errors, no `unconnected_items`, parity reviewed; otherwise warn first.
5. **Exclusions and ignored checks are the designer's decisions**: report them, do not change them.

## `scripts/kicad.py`

Finds kicad-cli (`$KICAD_CLI`, `PATH`, macOS/Windows dirs, flatpak `org.kicad.KiCad`); always call kicad-cli through it.

```sh
python3 ${CLAUDE_SKILL_DIR}/scripts/kicad.py which                     # command + version
# ERC + DRC with parity, all severities; PATH: dir, .kicad_pro/.kicad_sch/.kicad_pcb (main.* preferred)
python3 ${CLAUDE_SKILL_DIR}/scripts/kicad.py check hardware [--drc] [--refill-zones]
# Every item of one type with refs and positions; raw reports only through this (hundreds of KB)
python3 ${CLAUDE_SKILL_DIR}/scripts/kicad.py summary <data>/kicad/hardware/erc.json --type pin_not_driven
# Connectivity of two schematics (.net or project), net names ignored; renames OLD=NEW, OLD.PIN=NEW.PIN apply to A
python3 ${CLAUDE_SKILL_DIR}/scripts/kicad.py netdiff <data>/kicad/before.net hardware HDMI1=J1 HDMI1.20=J1.SH
# Any read-only kicad-cli command; --quiet drops stdout
python3 ${CLAUDE_SKILL_DIR}/scripts/kicad.py cli pcb export stats --format json -o <out>/stats.json hardware/main.kicad_pcb
```

`check`: exit `0` no errors, `1` errors, parity not checked or `.kicad_dru` not loaded, `3` kicad-cli failed; report paths on `--- ` lines. `NOTE: open in KiCad now` (lock files): the GUI holds those files (kicad-project, requirement 2).

`netdiff`: exit `0` identical, `1` differs. Before a schematic refactor (symbol swap, relabel, sheet split) export `before.net` (`cli sch export netlist`); after it, `netdiff` must say identical with only the intended renames.

> [!WARNING]
> - **Flatpak** sees only `$HOME` and `/media`: `/tmp` files "do not exist" (exit 3); the script refuses them. Flatpak and GUI share one config.
> - kicad-cli on a missing input creates an empty `<name>.kicad_prl`; with `cli`, check the path first.
> - DRC checks zone fills **as saved**; `--refill-zones` refills in memory only.
> - One bad rule in `.kicad_dru` (syntax, a property that does not exist such as `A.Parent.Reference`) drops **the whole file** without a message; DRC then uses board setup only. `check` tests it with a probe rule on a copy: `NOT used` is an error, `NOT tested` means the board has no track or hole yet. Rules for one part: `A.memberOfFootprint('J3')`.
> - A custom `clearance` rule replaces the net-class clearance for the pairs its condition matches, even when the class asks for more: the template's `"Minimum Trace Spacing"` matches every track pair, so a class with a larger clearance (mains, HV) gets no error. Reviewing such a class: DRC on a copy in `<data>` without the `clearance` rules, `cli pcb drc --all-track-errors`.
> - DRC reports one violation per track unless `--all-track-errors`: after a fix, `check` again.
> - Without `--schematic-parity` the parity section is empty, not passed. `Failed to fetch schematic netlist` still exits 0; `check` reports it as an error.
> - `lib_symbol_mismatch`/`lib_footprint_mismatch` depend on this machine's libraries; CI differs. Not a design error.
> - ERC positions are mm on the sheet named in `[...]`.

## Python (pcbnew)

For board edits kicad-cli cannot do (replace footprints, move items), only on the user's request (requirement 1). Flatpak: `flatpak run --command=python3 org.kicad.KiCad <script>.py <args>`; the script and the board under `$HOME` (else `--filesystem=<dir>`). Observed in KiCad 10.0.8:

- Delete with `board.Delete(item)`. `board.Remove(item)` hands the object to Python: once its last Python reference is gone, `board.GetTracks()` fails (`'SwigPyObject' object is not iterable`) or the process segfaults; use it only for an item you add back.
- `board.Add(fp)` before `fp.Flip(...)`.
- `FOOTPRINT.RemoveField` does not exist; exit code 139 after `board.Save()` is harmless (the file is written).
- A replaced footprint keeps the symbol link only with `SetPath`, `SetSheetname`, `SetSheetfile` copied from the old one; then `check` (parity).

## Commands (after `kicad.py cli`)

Output is a **directory** for `pcb export gerbers`, `drill`, `svg` (multi-mode), `sch export svg`; a **file** otherwise. Layer names are untranslated (`F.Cu`, `Edge.Cuts`, `In1.Cu`).

| Task | Command |
|---|---|
| See the board | `--quiet pcb render --side top -w 1600 -o <out>/top.png main.kicad_pcb`; isometric: `--rotate '-45,0,45' --perspective` |
| See the schematic | `sch export pdf -o <out>/sch.pdf main.kicad_sch`, read with `pages` (one per sheet; A2/A3: one page at a time). Not SVG: it is text |
| One layer | `pcb export svg --mode-single -l F.Cu,Edge.Cuts -o <file>.svg main.kicad_pcb` |
| Connectivity | `sch export netlist -o <file>.net main.kicad_sch` |
| Board facts | `pcb export stats --format json -o <file>.json` |
| BOM | Team projects: `sch export bom --preset general --format-preset CSV -o <file>.csv main.kicad_sch` (the template's preset, as CI). Without a preset: `--fields 'Reference,Value,Footprint,${QUANTITY},${DNP}' --group-by Value,Footprint` (default: no grouping) |

Single-quote `${…}` fields. Variables: `-D KEY=VALUE`. Variants: `--variant <name>`, `${VARIANT}` in the output path.

## Production files

**Release**: the user pushes tag `vA.B.C` on `main`; CI builds the files and attaches them to the GitHub release. Order files come only from a release. The agent never tags, releases or pushes; asked to release, explain this.

**Local build** (check before a release, or on request): `scripts/fab.py`, a port of the team CI ([kici](https://github.com/0x12net/kici) `kicadRelease.sh`): same files, names, settings; version = short commit hash.

```sh
python3 ${CLAUDE_SKILL_DIR}/scripts/fab.py <repo> --all
# -s sch pdf, -p board pdf, -d step, -g gerber+drill zips, -c placement csv, -a assembly pdf, -b BOM, -i iBOM, -l legend pdf
python3 ${CLAUDE_SKILL_DIR}/scripts/fab.py <repo> -g -c --commit 1a2b3c4
```

- Built from `git archive <commit>`: uncommitted changes are **not** included (the script warns).
- Output `<repo>/build/<repo>_<project dir>_<commit>_*`; full tool output `--verbose`; exit `1` with a `FAILED` list.
- `-c` downloads the team's JLCPCB correction CSV from the `metadata` repo, as CI does (`--corrections <path>|none`). `_cpl_fix.csv` goes to JLCPCB.
- `-g`: `<name>.zip` and `<name>_rezonit.zip` (no job file, drill map, `User.Comments`, `User.Drawings`).
- `-p`, `-a` need ghostscript; `-i` needs `generate_interactive_bom.py` in `PATH`, else skipped. `-d` uses local 3D models: one missing here is missing from the STEP.
- CI only: risk check, stock check, diff. Output equals kici's except dates, STEP entity numbering, zip member order, and two fixes kici does not have yet: DNP parts are left out of the CPL, stale zone fills are refilled before the Gerbers (CI plots the fill as saved: refill and save before tagging).

## Workflow: check

1. `which`; not found: tell the user, install nothing.
2. `check <dir>` (`--refill-zones` if the board has zones not refilled).
3. If `.kicad_dru` is `NOT used`, fix it first: every other DRC count is wrong.
4. Triage, errors first: `unconnected_items` and DRC errors are real defects; parity: board out of date ("Update PCB from Schematic") or field differences; `power_pin_not_driven`: missing `PWR_FLAG` on a supply from a connector or a passive pin. Hundreds of one type in one area: find the single cause (sheet not linked, unfinished part) before listing.
5. `summary --type` for the types that matter. After fixes, `check` again and compare counts.

## Output

KiCad version, then per check:

| Check | Errors | Warnings | Excluded | Main types |
|---|---|---|---|---|
| ERC | 601 | 89 | 0 | pin_not_connected 503, power_pin_not_driven 54 |
| DRC | 0 | 3 | 0 | missing_courtyard 3 |
| Unconnected | 0 | | | |
| Parity | 0 | 205 | 0 | missing_footprint 199 |

Then causes and fixes. Ignored checks in one line; refs and positions only for the violations discussed.

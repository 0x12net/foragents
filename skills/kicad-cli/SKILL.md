---
name: kicad-cli
description: Checks and exports KiCad projects from the command line with kicad-cli (KiCad 10). Use to run ERC or DRC and triage violations ("check the schematic", "run DRC", "why does CI fail on ERC", "is the board in sync with the schematic"), to prove a schematic change kept the connectivity ("did the symbol swap break any net"), to script board edits with pcbnew Python, to look at a board or schematic (3D render, SVG/PDF, netlist, board stats), to make board pictures for a README ("add top and bottom views to the README"), to export BOM, position file, gerbers, drill, STEP, or to build release files locally or explain how to make a release.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*)
---

# kicad-cli

KiCad 10 from the command line: ERC/DRC, connectivity diff, renders and exports, pcbnew Python edits, local release build. One section per task below. Team rules for the design: kicad-project; for files, git and releases: kicad-repository; stackup, design rules, impedance: kicad-fab.

## Terms

- **`<data>`**: the plugin's data dir, `${CLAUDE_PLUGIN_DATA}`, else `~/.claude/plugins/data/foragents-0x12net`.
- **DRC rules**: board setup + `<project>.kicad_dru`.
- **Schematic parity**: DRC section comparing board and schematic; only with `--schematic-parity`.
- **Ignored check**: severity `ignore` in the project; never reported, listed as `ignored_checks`. To review one (team projects ignore `silk_*`), run DRC on a copy in `<data>` with that severity set to `error`.
- **Exclusion**: one violation excluded in the GUI; reported only with `--severity-exclusions`/`--severity-all`.

## Rules

### Actions

1. **Read-only.** Change project files only when the user asked for that change. `upgrade` commands, `pcb drc --save-board`, `pcb import` rewrite files that merge badly, `jobset run` writes anything: `kicad.py cli` refuses them and `-o` to a KiCad design file or into the project folder (exit 2); `--allow-write` only after the user allowed that exact command. To fix a violation, tell the user what to change in the GUI (sheet, reference, position); edit the file as text only on request, then `check` again.
2. **Outputs outside the project**: `check` writes to `<data>/kicad/<repository>_<project dir>_<hash>/`, other exports go to `<data>/kicad/`, so the user's tree stays clean. `fab.py` writes `<repo>/build/` (not in git), only when the user asks.
3. **Exclusions and ignored checks are the designer's decisions**: report them, do not change them.
4. **Production files only after a clean check**: otherwise warn first; files from a failing design get ordered by mistake.
5. **No releases**: never tag, release or push; the user releases ([Production files](#production-files)).

### Result

6. **Judged by the report, not the exit code**: ERC/DRC exit 0 with any number of violations unless `--exit-code-violations` (then 5; team CI: `--severity-error`, warnings do not fail). 3: input not loaded.
7. **The rule file is loaded**: `check` says `.kicad_dru` used; with `NOT used`, every DRC count is wrong.
8. **Parity checked**: without `--schematic-parity` the parity section is empty, not passed (`check` adds it).
9. **Clean** means: no ERC/DRC errors, no `unconnected_items`, parity reviewed.

## Tools

Commands below are short: `x.py …` stands for `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py --data="${CLAUDE_PLUGIN_DATA}" …`. Always run the full form: permissions and the data dir depend on it.

`scripts/kicad.py` finds kicad-cli (`$KICAD_CLI`, `PATH`, macOS/Windows dirs, flatpak `org.kicad.KiCad`); always call kicad-cli through it.

```sh
kicad.py which   # command + version
# ERC + DRC with parity, all severities; PATH: dir, .kicad_pro/.kicad_sch/.kicad_pcb (main.* preferred)
kicad.py check hardware [--drc] [--refill-zones]
# Every item of one type with refs and positions; raw reports only through this (hundreds of KB)
kicad.py summary <report path that check printed> --type pin_not_driven
# Connectivity of two schematics (.net or project), net names ignored; renames OLD=NEW, OLD.PIN=NEW.PIN apply to A
kicad.py netdiff <data>/kicad/before.net hardware HDMI1=J1 HDMI1.20=J1.SH
# Any read-only kicad-cli command; --quiet drops stdout
kicad.py cli pcb export stats --format json -o <out>/stats.json hardware/main.kicad_pcb
```

- `check`: exit `0` no errors, `1` errors, parity not checked or `.kicad_dru` not loaded, `3` kicad-cli failed; report paths on `--- ` lines. `NOTE: open in KiCad now` (lock files): the GUI holds those files (kicad-project, rule **Close before editing**).
- `netdiff`: exit `0` identical, `1` differs, `3` export failed. `~`: a net that kept its name, with only the pins that left (`-`) or joined (`+`); `-` and `+`: whole nets that are gone or new.
- Every command: `2` wrong input or no kicad-cli.

> [!WARNING]
> - **Flatpak** sees only `$HOME` and `/media`: `/tmp` files "do not exist"; the script refuses them (exit 2). Flatpak and GUI share one config.
> - kicad-cli on a missing input creates an empty `<name>.kicad_prl`; with `cli`, check the path first.

## Check (ERC/DRC)

1. `which`; not found: tell the user, install nothing.
2. `check <dir>` (`--refill-zones` if the board has zones not refilled).
3. If `.kicad_dru` is `NOT used`, fix it first (rule **The rule file is loaded**).
4. Triage, errors first: `unconnected_items` and DRC errors are real defects; parity: board out of date ("Update PCB from Schematic") or field differences; `power_pin_not_driven`: missing `PWR_FLAG` on a supply from a connector or a passive pin. Hundreds of one type in one area: find the single cause (sheet not linked, unfinished part) before listing.
5. `summary --type` for the types that matter. After fixes, `check` again and compare counts.

> [!WARNING]
> - DRC checks zone fills **as saved**; `--refill-zones` refills in memory only.
> - One bad rule in `.kicad_dru` (syntax, a property that does not exist such as `A.Parent.Reference`) drops **the whole file** without a message; DRC then uses board setup only. `check` tests it with a probe rule on a copy: `NOT used` is an error, `NOT tested` means the board has no track or hole yet. Rules for one part: `A.memberOfFootprint('J3')`.
> - A custom `clearance` rule replaces the net-class clearance for the pairs its condition matches, even when the class asks for more: `"Minimum Trace Spacing"` of projects from the old team template matches every track pair, so a class with a larger clearance (mains, HV) gets no error. Reviewing such a class: DRC on a copy in `<data>` without the `clearance` rules, `cli pcb drc --all-track-errors`.
> - DRC reports one violation per track unless `--all-track-errors`: after a fix, `check` again.
> - `Failed to fetch schematic netlist` still exits 0; `check` reports it as an error.
> - `lib_symbol_mismatch`/`lib_footprint_mismatch` depend on this machine's libraries; CI differs. Not a design error.
> - ERC positions are mm on the sheet named in `[...]`.

## Connectivity diff

Before a schematic refactor (symbol swap, relabel, sheet split):

1. Export `before.net`: `kicad.py cli sch export netlist -o <data>/kicad/before.net main.kicad_sch`.
2. Make the change.
3. `netdiff <data>/kicad/before.net <project> <renames>` must say identical, with only the intended renames.

## Exports

Commands after `kicad.py cli`. Output is a **directory** for `pcb export gerbers`, `drill`, `svg` (multi-mode), `sch export svg`; a **file** otherwise. Layer names are untranslated (`F.Cu`, `Edge.Cuts`, `In1.Cu`).

| Task | Command |
|---|---|
| See the board | `--quiet pcb render --side top -w 1600 -o <out>/top.png main.kicad_pcb`; isometric: `--rotate '-45,0,45' --perspective` |
| See the schematic | `sch export pdf -o <out>/sch.pdf main.kicad_sch`, read with `pages` (one per sheet; A2/A3: one page at a time). Not SVG: it is text |
| One layer | `pcb export svg --mode-single -l F.Cu,Edge.Cuts -o <file>.svg main.kicad_pcb` |
| Connectivity | `sch export netlist -o <file>.net main.kicad_sch` |
| Board facts | `pcb export stats --format json -o <file>.json` |
| BOM | Team projects: `sch export bom --preset general --format-preset CSV -o <file>.csv main.kicad_sch` (the team's preset, as CI). Without a preset: `--fields 'Reference,Value,Footprint,${QUANTITY},${DNP}' --group-by Value,Footprint` (default: no grouping) |

A picture for the README: [Board pictures](#board-pictures), not a plain render.

Single-quote `${…}` fields. Variables: `-D KEY=VALUE`. Variants: `--variant <name>`, `${VARIANT}` in the output path.

## Board pictures

Top and bottom views for a README. `pcb render` draws the solder mask opaque, so no track is visible with any preset or mask colour; `scripts/boardpic.py` lays the real `F.Cu`/`B.Cu` over the mask areas of the render.

```sh
# -> <data>/kicad/pictures/boardTop.png, boardBottom.png; --quality basic: a quick preview
boardpic.py hardware [--side top|bottom] [--hide <TEXT>] [-D MY_3DMODEL_DIR=<dir>] [-o <dir>]
```

1. Run it. `--hide <TEXT>` leaves out a footprint by its `LIB:NAME`: a carrier board or enclosure drawn as a footprint covers the board. High quality takes a minute or more per side: run it in the background, or one `--side` per call.
2. Open both PNGs: every part has its 3D model (missing: set its path variable with `-D`), tracks end on their pads and vias.
3. On request, put them into the repository (`-o <repo>/docs`) and into the README after the short description:

   ```markdown
   | Top | Bottom |
   |:---:|:---:|
   | <img src="docs/boardTop.png" alt="Board, top view" width="400"> | <img src="docs/boardBottom.png" alt="Board, bottom view" width="400"> |
   ```

4. Tell the user: the pictures do not follow the board, make them again after a change; the version placeholder is visible on them; the copper shade is not the real one (green, on some boards olive).

- Exit `2`: no board, or ImageMagick / `rsvg-convert` missing; `3`: a tool failed.
- The render takes the shape of the board from its outline; exit `3` when the two do not match.
- The copper is the zone fill **as saved**. Works on the default green mask of the render, whatever colour the board is ordered in.

## Board edits (pcbnew)

For board edits kicad-cli cannot do (replace footprints, move items), only on the user's request (rule **Read-only**), and not while `~<file>.lck` lies next to the board: KiCad has it open and would overwrite the edit, so ask the user to save and close it. Flatpak: `flatpak run --command=python3 org.kicad.KiCad <script>.py <args>`; the script and the board under `$HOME` (else `--filesystem=<dir>`). Observed in KiCad 10.0.8:

- Delete with `board.Delete(item)`. `board.Remove(item)` hands the object to Python: once its last Python reference is gone, `board.GetTracks()` fails (`'SwigPyObject' object is not iterable`) or the process segfaults; use it only for an item you add back.
- `board.Add(fp)` before `fp.Flip(...)`.
- `FOOTPRINT.RemoveField` does not exist; exit code 139 after `board.Save()` is harmless (the file is written).
- A replaced footprint keeps the symbol link only with `SetPath`, `SetSheetname`, `SetSheetfile` copied from the old one; then `check` (parity).

## Production files

**Release**: the user pushes tag `vA.B.C` on `main`; CI builds the files and attaches them to the GitHub release. Order files come only from a release. Asked to release, explain this (rule **No releases**).

**Local build** (check before a release, or on request; rule **Production files only after a clean check**): `scripts/fab.py`, a port of the team CI ([kici](https://github.com/0x12net/kici) `kicadRelease.sh`): same files, names, settings; version = short commit hash.

```sh
fab.py <repo> --all
# -s sch pdf, -p board pdf, -d step, -g gerber+drill zips, -c placement csv, -a assembly pdf, -b BOM, -i iBOM, -l legend pdf
fab.py <repo> -g -c --commit 1a2b3c4
```

- Built from `git archive <commit>`: uncommitted changes are **not** included (the script warns).
- Output `<repo>/build/<repo>_<project dir>_<commit>_*`; full tool output `--verbose`; exit `1` with a `FAILED` list, also when nothing was built (another layout: `--dirs`, `--project`); `2` wrong input.
- `-c` downloads the team's JLCPCB correction CSV from the `metadata` repo, as CI does (`--corrections <path>|none`). `_cpl_fix.csv` goes to JLCPCB; it is not made when the team's table cannot be loaded: never send `_cpl.csv` in its place.
- `-g`: `<name>.zip` and `<name>_rezonit.zip` (no job file, drill map, `User.Comments`, `User.Drawings`).
- Needs `git`; `-p`, `-a` need ghostscript; `-i` needs `generate_interactive_bom.py` in `PATH`, else skipped. `-d` uses local 3D models: one missing here is missing from the STEP.
- CI only, in repositories that have these workflows: risk check, stock check, diff. Output equals kici's except dates, STEP entity numbering, zip member order, and the fixes listed at the top of `fab.py`, which kici does not have yet. Before tagging: refill and save the zones (CI plots the fill as saved), and check DNP parts and boards over 8 layers in the CI files.

## Report

For a check: KiCad version, then per check:

| Check | Errors | Warnings | Excluded | Main types |
|---|---|---|---|---|
| ERC | 601 | 89 | 0 | pin_not_connected 503, power_pin_not_driven 54 |
| DRC | 0 | 3 | 0 | missing_courtyard 3 |
| Unconnected | 0 | | | |
| Parity | 0 | 205 | 0 | missing_footprint 199 |

Then causes and fixes. Ignored checks in one line; refs and positions only for the violations discussed.

For a connectivity diff: identical, or the differing nets with the renames applied. For a local build: the files made and the `FAILED` list.

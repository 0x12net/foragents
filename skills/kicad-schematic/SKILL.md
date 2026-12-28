---
name: kicad-schematic
description: Draws in and reviews KiCad 10 schematics - places, replaces, moves and removes parts, wires pins, power symbols and labels in a .kicad_sch from an edit plan, and checks a circuit against the datasheets. Use to change the circuit on a sheet ("replace the switch with a power mux", "add a TVS at the connector", "make this net a power symbol", "tidy the wires", "draw the schematic"), or to review it ("check my schematic", "is this circuit right", "will this supply work").
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/shared/*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/skills/kicad-cli/scripts/*)
---

# KiCad schematic

Changes to the circuit on a sheet, and its review. Part numbers only: kicad-bom. A missing symbol or footprint: kicad-symbol, kicad-footprint. ERC triage and exports: kicad-cli. Project rules, sheet style, new projects: kicad-project.

## Terms

- **Plan**: text file with one edit per line, run by `sch.py edit`: [edit-plan.md](references/edit-plan.md).
- **Stub**: the straight piece of wire between a pin and the first bend or junction.
- **`<data>`**: the plugin's data dir, `${CLAUDE_PLUGIN_DATA}`, else `~/.claude/plugins/data/foragents-0x12net`.

## Rules

### Actions

1. **A review changes nothing**: findings go to the user with references and values. Edit only what the user asked for or agreed to; a proposal is not an agreement.
2. **Closed in KiCad**: the editor overwrites the file on its next save. `edit --write` exits 4 while a lock file is there: prepare and check the copy, ask the user to save and close, then run the same plan again on the file as it is then, because the user may have changed it. Never go around the lock.
3. **Plan, not text edits**: pins are named `U8.7`, so a wire cannot miss a pin by a grid step, and junctions are set by the script. Never guess pin positions from the library.
4. **Datasheet first**: pins, limits and the typical circuit of every new or doubted IC from its datasheet, of the exact part number: the family's sheet may be about another current or polarity.
5. **Whole path before one part**: before a part is replaced or kept, go through everything between the source and the load: what limits, protects and switches there already. A part whose job another one does better goes; a stronger version of it is no improvement.
6. **Whole circuit, not one part**: a new part comes with what its datasheet asks for (capacitors, divider, pull-ups, unused pins), and every part in the changed path is checked for the new voltage and current. Say so before the edit when this adds parts the user did not name.
7. **Reuse**: values and part numbers already in the BOM first, each new line costs money and stock checks (at JLCPCB a loading fee); parts are copied from a similar one on the sheet (`clone`), so fields and text style stay the same.

### Result

8. **Stub**: every wire leaves its pin straight for at least one grid step (1.27 mm) before a bend, junction or power symbol, because a bend on the pin end hides whether it is connected. `check` finds breaches; those that were there before are reported, not redrawn unasked.
9. **Connectivity as intended**: the `nets` part of the report of `edit` shows only the nets the change was about.
10. **ERC**: no findings beyond those from before.
11. **Readable**: no text over text, wires, parts or frame lines (`check` estimates the texts, wires and pin names it does not see: look at the picture); the part stands in the block it belongs to; flow left to right, supplies up, ground down.
12. **Common axes**: parts of a block stand on shared vertical and horizontal lines, because the eye follows them: power symbols of a row at one height, parts above each other (pull-up and the resistor below it) at one X, parts side by side at one Y. Off by a grid step or two for no reason is a fault; texts that would then touch: move the whole column, not one part.
13. **Labels lie on their wire**: the wire runs under the whole text, like an underline, so it is clear what the name belongs to. Free wire at a pin: as long as the text, the label at its free end, turned so that the text runs back towards the pin (pin on the right side of a part: 180; on the left: 0). `check` finds breaches.
14. **Fields line by line**: the visible fields of a part (reference, value, voltage…) stand in one column, one per line, 2.54 mm apart, with the same alignment and the same distance to the symbol as at its neighbours, because uneven gaps read as belonging to different parts. Place them with `fields`, not one by one. `check` finds breaches.
15. **Supplies are power symbols**, signals are labels. A power symbol makes the net global: `/VOUT` becomes `VOUT`; tell the user, since net classes and rules match names.
16. **Names in Latin letters**: a Cyrillic `С` in `USB_CC1` looks the same and is another net. Nets with impedance keep the pattern of their net class.
17. **Field values**: value, footprint, `lcsc`, `mpn` and the fields its neighbours have (voltage, tolerance); not fitted: `dnp`.

## Tools

Commands below are short: `x.py …` stands for `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py --data="${CLAUDE_PLUGIN_DATA}" …`. Always run the full form: permissions and the data dir depend on it.

In `${CLAUDE_PLUGIN_ROOT}/shared/` instead of this skill's `scripts/`: `datasheet.py`.

In `${CLAUDE_PLUGIN_ROOT}/skills/kicad-cli/scripts/` instead of this skill's `scripts/`: `kicad.py`.

```sh
sch.py list main.kicad_sch [--box 90,165,160,200]   # parts, power symbols, labels with positions in mm, y down; with a box also its wires
sch.py pins main.kicad_sch U8 R32   # pin ends, the side they leave the part, wired or not; LIB:NAME: a part not placed yet
sch.py check main.kicad_sch   # rules Stub, Labels lie on their wire, Fields line by line, Readable; exit 1 on findings
sch.py edit main.kicad_sch plan.txt   # -> copy of the project in <data>/kicad/sch/; prints new STYLE findings, changed nets, ERC before and after, a picture of the changed area
sch.py edit main.kicad_sch plan.txt --write   # the file itself; refuses while open in KiCad or with new STYLE findings (--force: only if the user wants it so)
sch.py view main.kicad_sch [--box 90,165,160,200] [-o <file>.png]   # PNG of the sheet or a part of it; path printed
kicad.py check <project> --erc   # ERC with the findings in full; without --erc also DRC and parity
kicad.py cli sch export netlist -o <data>/kicad/main.net <top sheet>   # every net with its pins
datasheet.py <MPN> --lcsc C2040   # PDF into <data>, path printed
```

Exit codes of `sch.py`: 0 done, 1 findings, 2 wrong plan, input or tool missing, 4 open in KiCad. Needs kicad-cli and `pdftoppm` (poppler) for `view`. Network: only `datasheet.py`.

> [!WARNING]
> - One file is one sheet. A sheet used several times: the script refuses new parts, each use needs its own reference.
> - `view` without `-o` always writes the same PNG per sheet: look at it before the next call.
> - `NOT CHECKED` in the report of `edit`: that part failed (kicad-cli, `pdftoppm`), the others hold.
> - A plan is not repeatable on its own result (`U8 exists already`): run it on the original.
> - Symbols come from the user's library tables; a derived one (`extends`) is refused with the name of its base.
> - `--write` prints no nets, ERC or picture: they are those of the copy, if the file did not change in between.
> - A net without a label is named after one of its pins (`Net-(R1-Pad2)`): a new part can rename it, `nets` then shows it gone and new, and a board already routed needs Update PCB from Schematic. A net that matters gets a label.
> - `connectivity identical` also when only names changed: read the `renamed nets` line too.

## Workflow

### Change

1. **Read the sheet**: `view` whole, `list` and `pins` of the area, netlist of the nets concerned. ERC and `check` now, to know the old findings.
2. **Circuit**: by the rules **Datasheet first** and **Whole circuit, not one part**; parts by kicad-bom, a missing symbol by kicad-symbol. What the user has not decided goes into one message with a recommendation.
3. **Place**: a free area near the block, found with `view` and `list --box`. Choose the axes first (rule **Common axes**): take X and Y from the parts already there. Reckon with the stub on both sides of a part: two resistors of a divider need 1.27 mm more between them than their pins.
4. **Plan**: [edit-plan.md](references/edit-plan.md); `edit` without `--write`.
5. **Check the copy** by the report of `edit`: no `STYLE`, only the intended nets, no new ERC finding; open the picture; compare X and Y in `list --box` for parts just off an axis. Texts overlap: move the whole column with `fields`. Repeat until Rules → Result holds.
6. **Write**: the same plan with `--write`, then ERC on the project.

### Review

1. **Automatic checks**: ERC, `check`, `kicad-bom` for stock and part numbers.
2. **Whole netlist** and `view`: every IC against its datasheet, pin by pin.
3. **What ERC does not see**: [review.md](references/review.md).
4. **Report** by weight: what does not work or breaks, before the order, minor. Say what was not checked.

## Report

- Change: parts added, removed and changed with value and LCSC number; changed nets; ERC before and after; decisions made without asking. The user had it open: File → Revert, never save from the old window.
- What only a prototype can show (inrush, ringing, negotiation, heat), and estimates marked as such.
- Review: findings with reference, value, limit and a fix; what was not checked.
- Result items not met and why; the version and changelog line are kicad-repository's.

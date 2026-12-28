---
name: kicad-pcb-place
description: Places the parts of a KiCad 10 board from its schematic and datasheets with a text file of steps, checks the placement against the needs of the circuit and draws it, without routing. Use to place a new or half-placed board ("place the components", "make a placement for this board", "arrange the parts around the converter"), to make a board smaller or use both faces ("make it as compact as possible", "put parts on the bottom side"), to change a finished placement ("move the regulator 3 mm down and leave the rest", "straighten these resistors", "put C12 closer to the pin"), or to judge one ("is the placement good", "is the decoupling close enough", "which parts are in the way of the power path"). Not for routing.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*)
---

# KiCad placement

You decide where parts go, from the schematic and the datasheets, and write it into a text file. `place.py` turns the file into coordinates, checks every step and draws the result. Circuit changes: kicad-schematic. Missing footprints: kicad-footprint. Design rules: kicad-fab. DRC triage: kicad-cli.

## Terms

- **Work folder**: `<data>/kicad/place/<project>/`, printed by `inspect`; holds the text files and the numbered runs. `<data>` is `${CLAUDE_PLUGIN_DATA}`, else `~/.claude/plugins/data/foragents-0x12net`.
- **Needs**: `needs.txt`, what the circuit asks of the placement, each line with its source.
- **Steps**: `layout.txt`, where the parts go; includes the needs.
- **Finding**: a fault that `run` measured. **Problem**: a step that was not possible.
- **Hot loop**: input capacitor, switches and return of a switching converter.

## Rules

### Actions

1. **Copy first**: work on runs in the work folder; they never touch the project. `apply --write` changes the board: only when the user asked for the board itself, after they saw the picture and what is left open, or when they asked for it in advance.
2. **Tracks go only with consent**: moved parts leave their tracks behind, so `--drop-tracks` deletes them all. Ask first and name the number.
3. **Fixed parts stay**: outline, connectors, mounting holes and locked parts that stand on the board keep their places unless the user names them. A wish for a smaller board opens the outline, not the holes and connector edges: ask.
4. **Needs before places**: write `needs.txt` before the first step. The list decides about the result more than the search: what is not written is not checked.
5. **Source for every number**: datasheet and page, or "assumed". Never present your figure as the manufacturer's, and never raise a limit to silence a finding: report the miss. An assumed limit that proves impossible (package, courtyard) may be corrected once, with the reason in its line and in the report.
6. **Steps, not coordinates**: on a new board coordinates belong to connectors, holes and devices. Small parts follow their pins with `pads`, so they stay right when the device moves.
7. **No scripts of your own** for coordinates, gaps or pictures: every one has a command.
8. **Ask once**, before the floorplan, because each of these answers changes all of it. Go through the list and ask what files and request do not say: size (fixed, or as small as possible), mounting, edge and face of each connector, parts on both faces, height limits, isolation distances. Each with a recommended answer. No answer possible: choose, and mark it as an assumption in the file and the report; an isolation distance is not chosen but reported as open.
9. **Changes of the schematic by its skill**: a swap of pins or a removed part is done with kicad-schematic, then `update` brings it to the board.

### Result

10. **Complete**: every part placed, no problem, DRC without errors.
11. **Critical first**: hot loops small, high currents and fast signals short with a free straight way, because everything else can be routed around them.
12. **Findings answered**: each one solved, accepted with a reason (`accept`), or in the report. A reason is measured, not judged by eye: a way on another layer is declared with `via`.
13. **One block, one face**: the parts of a device stand on its face, close to it, not mixed with another block.
14. **Quiet away from loud**: feedback, references and sensors away from inductors and switch nodes.
15. **Straight rows**: equal parts next to each other on one line, where no limit suffers.
16. **Looked at**: the picture shows what numbers do not: a part on the wrong side of its device, wasted room, a part between two isolated areas.

Not faults: connectors that hang over the edge on purpose (`overhang`), `faults of the source board`, unconnected items in DRC, `lib_footprint_mismatch`.

## Tools

Commands below are short: `x.py …` stands for `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py --data="${CLAUDE_PLUGIN_DATA}" …`. Always run the full form: permissions and the data dir depend on it.

```sh
place.py inspect hardware   # work folder, parts, nets, groups framed on the sheet
place.py device hardware U1 U2 [--rot 90] [--face back] [--file layout.txt]   # pins with net, side, position; neighbours on each net
place.py run hardware layout.txt [--crop U1 Q1] [--drc]   # new run: problems, findings with cause, what moved, pictures
place.py size hardware [layout.txt]   # areas, and the rows of parts that hold width and height
place.py sites hardware layout.txt C5 1:U1.4 2:U1.3 [--side left] [--without R8]   # free places as steps, and what blocks a closer one
place.py fill hardware layout.txt R5 R6 D3   # pads steps for parts without a need
place.py keep hardware layout.txt [U1 C1] [--except C12] [--run 3]   # hold parts where they stood in a run
place.py compare hardware layout.txt 1 [7]   # old run, new run: moved parts, solved and new findings, picture
place.py compare hardware layout.txt 6 --with layout2.txt   # run 6 of the old file against the last of the new one
place.py cell hardware layout.txt buck   # a cell for use on another board
place.py apply hardware layout.txt [--run 3]   # project copy in the run folder, with parity
place.py apply hardware layout.txt --write [--drop-tracks]   # the board itself; the old one is kept in the run folder
```

`hardware`: project folder or file. Text files are found by name in the work folder. Exit codes: 0 done, 1 problems or findings are left (the run is complete), 2 wrong input or a tool missing, 4 open in KiCad. Needs KiCad 10 with pcbnew; PNG pictures need `rsvg-convert`, else SVG. No network.

> [!WARNING]
> - Lengths are mm from the top left corner of the outline, y down, on both faces as seen from the front.
> - A run takes 5 to 15 seconds.
> - Each `pads` part takes the best place left: a change moves parts further down in the file. `moved since` names them; hold good groups with `keep`.
> - A `path` finding knows only the straight way, and another layer only with `via`: it is a question, not an error.
> - Courtyards that touch are an overlap for KiCad. Parts with coordinates need 0.01 mm between them.
> - With a flatpak KiCad the project has to lie under the home folder: it does not see `/tmp`.
> - The placement check is no DRC and no proof that the board can be routed.

## Workflow

### New placement

1. **Read**: `inspect`. Divide the parts into blocks: trace both ends of series parts; a shared supply does not tell which device a capacitor belongs to, its place in the drawing does. `device` for every IC, transistor and connector.
2. **Ask** by the rule **Ask once**.
3. **Needs**: [needs.md](references/needs.md). Then `run` with `needs.txt` alone: `not mentioned` lists supply pins, currents and parts without a need. Add what matters. A footprint that KiCad does not know: its `footprint` line goes into `needs.txt`, so that every file has it.
4. **Floorplan** in `layout.txt` ([steps.md](references/steps.md)), beginning with `include needs.txt`: outline and connectors if they are missing, then devices. Follow the power from input to load and the fast signals from connector to device. Turn each device so that its pins face what they connect to; leave room around it. Size open, or parts on both faces: first [compact.md](references/compact.md).
5. **Critical parts**, block by block, first in the file: hot loop, gate drive, supply capacitors, crystals, protection, then feedback and setting parts. `run --crop` after each block and look at the picture. Equal blocks: `cell` and `repeat`.
6. **Rest**: `fill`, then `align` and `grid` for rows.
7. **Check**: `run --drc`, go through Rules → Result. Change the cause: when three capacitors do not fit, move the device. The line after a finding names what to edit. Repeat.
8. **Hand over**: `apply`; `--write` by the rule **Copy first**.

### Change

1. `run` the present state. "The board does not match the schematic": add the step `update`; it works on the copy, and the run names removed parts and changed nets. No `layout.txt` yet: one with only `include needs.txt`; the parts stand as on the board.
2. **Hold**: with a layout file `keep` all parts, `--except` those that shall look for a new place; put the lines into `kept.txt` and `include` it. The old steps stay where they are. Without a layout file the parts of the board stay anyway.
3. One step per wish below it: `move U3 C30 C32 by 0 3`, `align R7 C8 R3 x to C5`. New coordinates for a kept part: change its `place` step and delete its `keep` line. "As far as it goes": `move … by 0 3 fit`; when one small part holds the group back, leave that part out and give it a new place with `--except`.
4. `run`: `moved since` must name the parts of the wishes and no others.
5. A wish that a fixed part prevents: `sites --without` shows what moving that part would give. Do what fits and offer the rest as a second file with its own picture.
6. `compare` with the first run is the proof; then step **Hand over**.

### Smaller

1. [compact.md](references/compact.md): what holds the size, one question about the constraints.
2. New `layout.txt` with `outline`, `start empty` and the old `needs.txt`; then **New placement** from step **Floorplan**.

### Judge

Write the needs, `run` them alone, look at the picture with `--crop` per device. Report findings by weight; change nothing.

## Report

- Picture of the run and, after a change, of `compare`; where the result lies, whether the board was written and where the old one is.
- Needs met and missed: pair, measured, limit, source, reason. Loop areas, blocked ways.
- Changed size, removed parts and texts outside the outline, when a step `outline` or `update` was used.
- Assumptions, accepted findings with reasons, parts that moved although nobody asked.
- Result items not met; what only routing or a prototype can show.

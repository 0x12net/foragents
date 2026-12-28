# Edit plan

Input of `sch.py edit` (SKILL.md Workflow, **Change**, step **Plan**).

One command per line, run in order; a line starting with `#` is a comment. Positions in mm, y down, on the 1.27 grid. Values with spaces in quotes: `value="10 k"`. A wrong line stops the run with its number, nothing is written.

**POINT**: `x,y`, or `U8.7` (end of that pin), or `U8.7>2` (2 grid steps straight out of it).

| Command | Effect |
|---|---|
| `clone R11 R32 X Y value=100k lcsc=C25741` | Copy of a part with its fields, texts and turn, under a new reference. The default for a second part of a kind |
| `symbol LIB:NAME U8 X Y [rot=90] [mirror=x] value=… lcsc=…` | New symbol from the library tables. Reference `#PWR`: a power symbol, numbered by the script. `rot` turns counter-clockwise; `sch.py pins <sheet> LIB:NAME` shows the pins of a part that is not placed yet, at rot=0 around 0,0 |
| `power GND POINT [rot=180] [like=+5V]` | Copy of a power symbol of this sheet; `like`: of another one, with the new name |
| `move R35 X Y`, `delete SW1 #PWR048` | Wires stay where they are: `unwire` the old ones |
| `set R30 value=56k dnp=no` | Fields; a missing one is added hidden. `value`, `footprint`, `datasheet`, `dnp` in small letters, others as on the sheet |
| `fields C37 X Y left` | All visible fields as a column, reference at X Y, the next ones 2.54 mm lower each. Beside a small part: X 2.54 mm from its centre, or 1.27 mm beyond its drawing if that is wider (LED arrows), Y 2.54 mm above it (two fields: 1.27 mm). Hide first what the sheet does not show elsewhere |
| `hide R34 Footprint …` | Hide fields |
| `text R34 Value X Y left` | Place one field, horizontal; `left`: the text as seen starts there, `right`: ends there, `center`; the same for a turned part |
| `wire POINT POINT …` | Wire through the points. Not in line: `-` between them goes across first, `\|` up or down first |
| `unwire x0,y0,x1,y1` | Remove the wires that lie whole in the box |
| `label NAME POINT [0\|90\|180\|270]`, `unlabel NAME x,y` | Local label. The text runs from POINT to the right, up, left, down |
| `nc U9.10` | No-connect mark on a pin left open on purpose |
| `line x,y x,y …`, `unline x0,y0,x1,y1` | Graphic line, for the frame of a block; looks like the others of the sheet |
| `paper A3` | Sheet size: only when no area for the block is left; parts keep their places, frame and title block move |

Junctions are set and removed by the script.

## Patterns

```
# pin to the pin of a part below it: across, then down into the top pin
wire U8.10 - R34.2
# two parts in series with a tap: the tap lies on the wire between them, a stub away from both
wire R32.1 R33.2
wire R32.1>1 - U8.6>2 U8.6
# ground right below a part, with its stub
wire C35.2 C35.2>1
power GND C35.2>1
# signal by label, pin on the right side: wire as long as the text (about 1.2 mm a letter), text back over it
wire U8.9 U8.9>6
label RESET U8.9>6 180
# pin on the left side
wire U8.3 U8.3>6
label RESET U8.3>6
```

- The last piece of a wire must run along the pin it ends on: `- R34.2` ends vertical, right for a part standing upright; for a pin on the side of an IC end with `| U8.6` from a point beside it, or `U8.6>1`.
- Replacing a part: `delete`, `unwire` its old connections, then place the new one; labels and power symbols that now hang free go too.
- A wire that ends on another wire connects to it; a wire that crosses it does not. A wire over a pin end connects without a sign: `STYLE … passes over the pin end`.

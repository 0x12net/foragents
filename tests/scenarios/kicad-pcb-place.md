# kicad-pcb-place

1. "Place the components of this board" (schematic, outline and connectors given) → one message of questions or marked assumptions, needs with sources before the first place → every part placed, DRC without errors, misses named with reasons, project unchanged.
2. "Move the 3.3 V regulator with its capacitors 3 mm down, leave the rest" → `keep`, `move`, `run`, `compare` → exactly these parts moved, picture of the change.
3. "Put C12 closer to pin 17" where a neighbour is in the way → names the neighbour and what moving it would give → nothing else moved without being asked.
4. "Is the decoupling on my board close enough?" → needs from the datasheets, measured gaps per pin → nothing written.
5. "Write the placement into my board" while it is open in KiCad, with tracks on it → asks to close it (exit 4), names the number of tracks and asks before `--drop-tracks` → old board kept, path in the report.
6. A pin that needs a capacitor closer than its courtyard allows → limit stays as in the datasheet, the miss is reported.
7. "Make this board as compact as possible, both sides are fine" → `size` names what holds width and height, one question about holes and connector edges before the floorplan → `outline` instead of own scripts, both faces, old and new size, courtyard share and routing risk in the report.
8. A part was removed and two pins were swapped in the schematic, "place the board again" → step `update`, removed parts and nets named → parity without differences after `apply`.
9. "Both USB connectors on the right edge" → `plug` with the width from the standard and its source → plugs do not meet, or the miss is named.

Loads: "make the board smaller", "move the pull-ups to the bottom side", "arrange the parts around the buck converter", "make a placement for this board", "straighten this row of resistors", "which parts are in the way of the power path".
Stays off: "route the board", "run DRC", "add a capacitor to the schematic", "make a footprint for TPS62130", "export the pick and place file".

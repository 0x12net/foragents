# Compact and two-sided boards

For the step **Floorplan** when the size of the board is open, parts may stand on both faces, or the user asks for a smaller board.

## Rules

- **Limit first**: find what holds the size before moving anything, because parts beside the fullest row change nothing.
- **Constraints are the user's**: mounting holes, the edge of a connector, a dropped or shorter part. Name what each one costs in mm and ask; never drop one silently.
- **One pass**: settle size, faces, holes and connector edges before the critical parts. Each change of these makes a new floorplan.
- **Small is no goal by itself**: a placement that fits can still be impossible to route or too hot. Say so in the report with the numbers.

## Find the limit

1. `size` with the present board or layout. `width is held by …` names the fullest row from edge to edge; its free length is all that this arrangement can give. Areas: courtyards of all parts against both faces together.
2. For the smallest size add up, before placing:
   - along the axis of a fast pair: connector, protection, device, protection, connector in one row;
   - along an edge with connectors: their pitch by the `plug` width, not by their courtyards;
   - the largest parts beside or above each other, turned both ways; parts with holes take room on both faces;
   - an isolation barrier: its width runs through the whole board on every layer.
3. Tell the user what holds width and height, and what each constraint costs: "the four holes cost 7 mm of height". Ask which may go. With an open question take the smallest change of the user's words and name the rest as options.
4. Write `outline W H radius R` with the result. On a board that exists the step replaces the outline: it keeps the top left corner, zones that reached the old edge follow. Texts that it names as outside are moved in KiCad.
5. After the placement `size` again: no free length in the fullest row and no constraint left to ask about is the end.

## What goes to which face

| Part | Face | Reason |
|---|---|---|
| Device with a fast pair, its protection, the pair | One face, that of the connector | Vias and stubs in the pair |
| Bypass capacitors | Face of their device, when its datasheet asks for a way without vias; most do for the smallest value | The via adds inductance to the loop |
| Switching converter with its capacitors and inductor | Either face, as one block | The hot loop stays on one layer |
| Static straps, dividers, pull-ups, indicator resistors | Other face, under their pins | Slow signals tolerate a via |
| Filters and bulk capacitors of a part with holes | Other face, at its pins | The pins reach both faces |
| Feedback divider | Face of its converter | Noise at the feedback node |
| Connectors, indicators, buttons | The face that the user names | Enclosure and cables |
| Heavy or tall parts | One face only, the one soldered last | They can fall off in the second pass; height |

- Look for a quiet place under a device: under a switching inductor or a fast pair stand no sensitive parts.
- Assembly on both faces can need another service class, tooling rails or a minimum size: check the page of the fab, ask, and change the order data of the project with the board.
- Pins of drilled parts stand out on the other face: name it for the enclosure.
- `accept holes J1 J2 "…"` only after the drawing shows that pins and pegs end inside the board, or when one of the two parts is not fitted.

## Steps for dense boards

```
outline 40 25 radius 1                     # replaces the outline of the board
update                                     # parts and nets that the schematic changed
put buck at 8 12                           # a cell on the front
repeat buck for U2 at 30 12 back           # the same as mirror image on the back
row R1 R2 R3 beside U5 left inward align pins          # level with their pins, on the face of U5
row R4 R5 R6 beside U5 left align pins back gap -3     # the same under U5 on the other face
path J1.1 Q1.5 via inner width 2 "5 A"     # needs 2 mm on an inner layer
plug 12.4 J1 J2 "connector standard, largest plug"
```

`pads` steps fill a dense area badly: each part takes the best place and spoils that of the next. Place whole rows with `align pins`, then single parts.

## Report

- Old and new size, what holds width and height now, what would make it smaller and its price.
- `courtyards … % of the board` per face. Above about 70 % on a face (proposal) routing is at risk: name it, with the ways that have no free lane.
- Narrowest `lane_mm` of each high current, measured, not estimated.
- Less copper for the parts that heat: to be measured on the prototype.

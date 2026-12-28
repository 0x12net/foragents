# Steps

The language of `layout.txt`, for the steps **Floorplan**, **Critical parts** and **Rest** of a new placement and for changes. `place.py run --help` lists every form.

Sections: [Example](#example), [Places](#places), [Groups](#groups), [Repeated blocks](#repeated-blocks), [Holding and shifting](#holding-and-shifting), [Order and room](#order-and-room).

## Example

```
include needs.txt
outline 60 40 radius 3                # new board, or another size for the present one
start empty                           # forget the places of the board, except locked parts
gap 0.15                              # between courtyards; without it 0.01
place J1 edge left at 20              # turns its open side to the edge
place H1 at 4 4
place U1 at 30 15 rot 90
place C1 pads 1:U1.8 2:U1.5 side right
place C2 pads 1:U1.8 2:U1.5 side right
row R1 R2 R3 beside U1 top inward
place U5 at 37 12:D6.1                # pin 12 level with D6.1: a pair runs straight
```

## Places

- `pads 1:U1.8 2:U1.5`: the closest free place with pad 1 at pin 8 and pad 2 at pin 5; the rotation follows. It prefers places that meet the `want` limits, keep the `away` distances and leave declared ways free, in this order. A pad on another net is refused. A capacitor over two pins that are not neighbours blocks the pins between them: then name only the supply pin.
- `side right`: the side of the device as seen on the board, after its rotation.
- `at 20 15 center`: the centre of the courtyard instead of the origin.
- `edge left at 20`: 20 mm along that edge. `overhang 1` lets it reach 1 mm over, `gap 2` keeps 2 mm.
- `rot 9:bottom`: turn the part until pin 9 lies on that side. `back`: the other face; parts follow the face of the part they are placed next to.
- A part at a given place is put there even when it overlaps; the check reports it.
- `update`: nets, values and removed parts of the schematic, for a board that is behind it. The run names them.
- `footprint U1 Package_SO:NAME`: another footprint for a part that is not on the board yet. Tell the user: the schematic needs the same change. `library NAME PATH`: a library that is in no library table.

## Groups

- `row R1 R2 beside U1 right inward`: in a line; each part turns the pad it shares with U1 to U1.
- `row … align pins`: each part level with its pin, in the order of the pins; parts that need more room share the lack of it. `back gap -3`: under the device on the other face.
- `grid C18 C19 C20 C26 columns 4 at 20 60 pitch 5`: equal parts in lines and columns; without `pitch` as close as the courtyards allow.
- `align R7 C5 C8 x`: brings placed parts to one vertical line, `y` to a horizontal one; `to U1` names the line. A part that would touch another, miss a limit by more or block a way stays, and the message says why.

## Repeated blocks

```
cell buck                             # arranged around its own origin
  place U1 at 0 0
  place C1 pads 1:U1.5 2:U1.4 side right
  want C1.1 U1.5 1.0 "DS p. 23"
end
put buck at 12 18
repeat buck for U2 at 12 30 [mirror x]
repeat buck for U3 at 12 45 back      # mirror image on the other face
cell supply                           # beside a device that stands already
  place C7 pads 1:U3.1 2:U3.2 side left
end
repeat supply mirror x about U3       # the same on the opposite pins
```

Counterparts are found by nets, footprints and values; `swap C3:C9` names one. `want`, `path` and `loop` lines inside are repeated and checked for each copy. `place.py cell` prints a cell for another board: `include` it there and `repeat`.

## Holding and shifting

- `keep U1 at X Y rot A`: holds a part where a run put it, whatever its own step says. Printed by `place.py keep`; never written by hand. Delete the line to free the part.
- `move U3 C30 C32 by 0 3 [rot 90]`: shifts placed parts as one body, turned around the first one. It works on kept parts and on parts of the board. With `fit` the group goes only as far as nothing gets worse; `moved since` tells how far.
- `after "move …"` in a `keep` line: that step is in the place already and is not applied twice.

## Order and room

- Parts with coordinates and kept parts have their room from the start. `pads` parts take places in the order of the file: the most critical first.
- Place the parts along a declared `path` before their neighbours, which then leave the way free.
- `include` looks beside the file, then in the project folder. A missing file stops the run.
- Parts without a step stand as on the board; without a place they wait below the outline.

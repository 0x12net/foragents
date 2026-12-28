# Needs

What the circuit asks of the placement, for step **Needs** of a new placement and for judging one.

## Find them

Go through every device: supply pins, switch node, bootstrap, feedback, crystals, references, protection, termination, sense lines. Read the layout section of its datasheet (exact part number, whole page with figures); search also for "layout", "decoupling", "input capacitor", "exposed pad", "keep-out". Compare the maker's reference board with this one: layers, planes. Without a datasheet write what is generally known and mark it `assumed`.

- "Close to the pin" is no number: 1 mm between pad edges is the usual choice (proposal), marked as assumed.
- Bypass capacitor: both pads, the supply pin and its ground pin. The only ground is the exposed pad: the supply pin alone.
- Several capacitors on one pin: the smallest value gets the smallest distance.
- Leave out what may stand anywhere: indicators, address straps, pull-ups.

## Write them

```
want C2.1 U2.3 1.0 "TPSxxx p. 23: input capacitor at VIN"     # largest gap between pad edges
want C2.2 U2.1 1.0 "TPSxxx p. 23: and to PGND"
loop C1.1 Q1.5 Q1.3* Q2.5 Q2.1* C1.2 max 60 "TPSxxx p. 9"     # hot loop, mm2; without max it is only measured
path J1.1* Q1.5 Q1.3* L1.1 L1.2 J2.1* "power, 5 A"            # way of a high current or fast signal, pin by pin
path U1.5 J2.1 via inner width 2 "power, 5 A"                # reached by vias; 2 mm have to be free there
plug 12.4 J1 J2 "connector standard"                         # width of the largest mating plug
pair CAN_P CAN_N through J1 D3 L2 U6                          # differential pair and the order of its parts
equal D3 1 2 "DS p. 4"                                        # channels that the schematic may swap
domain field GND_F 24V                                        # nets of an isolated area
domain logic GND 3V3
apart field logic 8 except U6 T1                              # copper distance; parts across the barrier excepted
away 8 U4 from L1 L2 "assumed: magnetic sensor"               # courtyard distance, for sensors and quiet parts
margin 0.3                                                    # courtyards to the outline
accept path R20.1 Q2.4 "track goes around the tab"            # path, pair_path, pair_order or holes that is fine as it is
```

- `Q2.1*`: the nearest pad of Q2 on the net of pad 1, for transistors and tabs with several pads. Not for supply pins that each need a part.
- `path` and `loop` name pins in the order of the current: two neighbours are pads of two parts on one net, or two pins of one part. One `path` for every supply input, output, switch node and gate drive.
- `plug` for every connector at an edge: the width of the largest plug comes from the standard or the maker of the cable, not from the receptacle. The other face is no help, plugs are thicker than the board.
- `width`: from the current, copper weight and allowed heating. Without it a `path` asks only for half the width of the narrower pad, which says little about a high current.
- Isolation distances come from the user or the standard of the product. Unknown: leave the line out and name it as open in the report.
- Both pads of a 0603 or larger part at neighbouring fine-pitch pins cannot be 1 mm away: give the supply pin 1 mm and the ground pin what the length of the part allows.
- After `except` a part causes no isolation finding; its distance stands in the line `isolation` as `least_to_excepted`: look at it.

## What the run answers

| Finding | Usual remedy |
|---|---|
| `gap` | Put the step earlier, another `side`, turn the device, ask `sites` |
| `path` | Move the part aside, turn the device, place the parts of the path before their neighbours; another layer: `via` with `width`, which measures it; another short, wide way on the same face: `accept` and name it |
| `loop` | Input capacitor beside the switches, turn a switch, bring the return pads together |
| `pair_path` | Place the parts of the pair first, name another `side` for the foreign part |
| `pair_order` | Turn a part by 180 degrees or use the other face. With `equal` it says whether a swap in the schematic helps: the user decides |
| `isolation`, `away` | Move the block, not one part. Only declared parts straddle |
| `holes` | Pins of a drilled part on the other face reach under the part: move it, or `accept` when they end inside the board |
| `plug` | More pitch between the connectors, another edge for one, clear the opening |
| `overlap`, `clearance` | Move the device, add `gap` |
| `outside`, `edge` | `margin`; `overhang` only for a connector that shall hang over |
| `requirement` | A line names an unknown net, part or pin |

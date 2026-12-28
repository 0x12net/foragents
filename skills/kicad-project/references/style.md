# Schematic and PCB style

Style for new schematics and boards, and for reviews (SKILL.md rule **Style**; Workflow, step **Questions and reviews**). The existing design's style comes first.

## Schematic

Units: inches, grid 50 mil, set once per project.

### Sheets

- Size A2–A5, the smallest that fits without empty space.
- Signal flows left to right, top to bottom; supplies at the top, ground at the bottom.
- Blocks with names: power, main stages, auxiliary stages.
- Title block: date, revision, name (project code), organisation, drawn by, approved by.
- A stage used more than twice: a hierarchical sheet.
- Hierarchical sheet pins have a signal type.

### Symbols and values

- Standard parts: `R_Small`, `C_Small`, `C_Polarized_Small`, `L_Small`, `D_Small`, `LED_Small`, `D_Schottky_Small`.
- Power symbols only for nets with many connections.
- No text inside a symbol body.
- Critical values shown on the sheet: capacitor voltage, resistor tolerance below 1 %. Fields in the same order on every symbol.

### Nets and wires

- Net labels, not buses; avoid global labels.
- A net split by a series resistor: the second part has the same name with a `_` prefix.
- Different signals do not share a name prefix (it breaks net-class patterns).
- Galvanic isolation: a double graphic line; the domain written as text (`gnd`/`gnda`).
- A wire leaves a pin straight for at least 1 grid step (1.27 mm) before a bend or a junction; no wire meets a pin from the side.
- Parts on common axes, at equal spacing, also across stages.

## PCB

Units: millimetres.

### Setup

- Board top-left corner at absolute (30, 30) mm; grid origin and drill origin there.
- Track widths and drills from net classes when classes are defined.

### Placement

- Components on the grid.
- Decoupling capacitors as close to the supply pins as possible.
- Clearance around mounting holes; milled outlines rounded.
- `H?` and `FID?`: value and reference hidden.

### Routing

- Impedance-controlled nets first; width and gap constant along the path. RF paths calculated, with their own zone and settings.
- A ground via next to every GND pin, placed before routing.
- Tracks enter pads at the centre.
- No track between pads of one part; adjacent pads are not joined directly, the connection leaves the land pattern.
- No 90° corners; no meanders where a layer change works.
- Repeated topology copied with a plugin, not redrawn.
- Reference plane without gaps or windows; signal lines shielded with ground where possible.

### Zones

- Corner rounding from zone settings, not drawn.
- Zone clearance = minimum width, not above the net-class track clearance; on inner layers at least 0.2 mm (JLCPCB recommendation), also where tracks are closer to each other; thermal relief gap from the coarser net class.
- Outline offset from the board edge; simple shapes; no islands; never connected through a track.
- Power zones solid. A thermal relief that starves a connection: a local zone with a smaller or no relief.

### Silkscreen

- References visible, values hidden.
- The smallest size the fab and the lead allow; labels aligned on the part axes.

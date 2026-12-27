# Generator specs

Specs for `fp.py gen <family> spec.yaml` (SKILL.md Workflow, step **Spec**; the 3D keys also for step **Model**). Sections: Values with tolerance, Land pattern from the datasheet, 3D keys, Axes and pin 1, one section per family (`gullwing`, `no_lead`, `grid_array`, `box`).

Specs for `fp.py gen <family> spec.yaml`: one top-level key per footprint, no `default_parameters` (the script sets the library). Read a similar official spec first: `<data>/kicad-library-tools/data/package/<family>/*.yaml`.

## Values with tolerance

Any dimension:

| Form | Example |
|---|---|
| Basic (BSC) value | `body_size_x: 7.00` |
| min .. max | `lead_len: 0.45 .. 0.75` |
| min .. nom .. max | `lead_width: 0.17 .. 0.22 .. 0.27` |
| Nominal + tolerance | `{nominal: 3.0, tolerance: 0.1}` |
| Explicit | `{minimum: 0.31, maximum: 0.51}` (`nominal` optional) |

Keep min/max as printed: the IPC pad calculation uses them.

## Land pattern from the datasheet

Keys that replace the calculated IPC pads (SKILL.md Workflow, step **Compare**), plain numbers in mm:

| Family | Keys |
|---|---|
| `gullwing` | `pad_to_pad_min_x_overwrite`, `pad_to_pad_max_x_overwrite` (inner and outer edge distance of the two rows, both together; quad: `_y` too), `pad_size_y_overwrite` (pad width) |
| `no_lead` | `pad_width`, `pad_length`, `pad_center_to_center_x` (left/right rows), `pad_center_to_center_y` (top/bottom rows) |
| `grid_array` | `pad_diameter` |

## 3D keys (`gen --3d`)

The model generator runs only when the spec has its family's 3D keys; without them `gen --3d` prints `no 3D model made`. Heights: give two of `body_pcb_gap` (A1), `body_height` (A2), `overall_height` (A); the third follows.

| Family | Required | Height taken from |
|---|---|---|
| `gullwing` | two heights + `lead_height` (c, lead thickness) | maximum |
| `no_lead` | `overall_height` (A); `lead_height` optional | nominal |
| `grid_array` | two heights + `ball_diameter` (b) | nominal |

## Axes and pin 1

Pin 1 top-left, counter-clockwise as in the datasheet top view; `x` horizontal, `y` vertical.

- **Dual-row** (SOIC, SSOP, TSSOP, MSOP, SOT): rows left and right. `num_pins_x: 0`, `num_pins_y` = pins per side; `body_size_x` = E1, `overall_size_x` = E (tip to tip), `body_size_y` = D.
- **Quad** (QFP, QFN): `num_pins_x` = pins per top/bottom side, `num_pins_y` = per left/right side.

## Family `gullwing` (SOIC, SSOP, TSSOP, MSOP, QFP, SOT)

Name from `device_type` and dimensions (`MSOP-10_3x3mm_P0.5mm`); the YAML key is ignored. `custom_name_format: 'SOT-23-6'` forces a name.

| Key | Datasheet | Notes |
|---|---|---|
| `size_source` | drawing URL | Goes into `descr` (KLC F9.1): `'https://…/ds.pdf#page=31'` |
| `device_type` | package family | `SOIC`, `TSSOP`, `MSOP`, `LQFP`, … |
| `body_size_x`, `body_size_y` | E1, D (QFP: E1, D1) | Body without leads |
| `overall_size_x` (QFP: also `_y`) | E (QFP: E, D) | **Lead span**: SKILL.md rule **Dimensions: two sources, else ask** |
| `lead_width` | b | |
| `lead_len` | L | |
| `pitch` | e | |
| `num_pins_x`, `num_pins_y` | | See "Axes" |
| `body_pcb_gap`, `body_height`, `overall_height`, `lead_height` | A1, A2, A, c | 3D: two heights + `lead_height` (see "3D keys") |
| `EP_size_x`, `EP_size_y` | D2/E2 of a thermal pad | With `EP_num_paste_pads: [2, 2]` (paste segments) |
| `thermal_vias` | | Only when the owner asks (SKILL.md rule **EP without vias**): `{count: [3, 3], drill: 0.2, paste_via_clearance: 0.1, paste_between_vias: 1, paste_rings_outside: 1}` |
| `hidden_pins: [2]` | missing leads | Pad removed, numbering keeps the gap; name `MSOP-9-10` (KLC F2.4). The usual choice |
| `deleted_pins: [2]` | | Pad removed, the rest **renumbered**; rarely right |
| `compatible_mpns: ['PW0016A']` | vendor package codes | Go into the tags |

Example (MSOP-10, values from a drawing):

```yaml
MSOP-10:
  size_source: 'https://example.com/ds.pdf#page=31'
  device_type: 'MSOP'
  body_size_x: {nominal: 3.0, tolerance: 0.1}
  body_size_y: {nominal: 3.0, tolerance: 0.1}
  overall_size_x: {nominal: 4.9, tolerance: 0.15}
  lead_width: 0.17 .. 0.27
  lead_len: 0.4 .. 0.7
  pitch: 0.5
  num_pins_x: 0
  num_pins_y: 5
  body_pcb_gap: 0.0 .. 0.15
  overall_height: 1.1
  lead_height: 0.09 .. 0.23
```

## Family `no_lead` (QFN, DFN, SON, LGA with peripheral pads)

Name from `device_type`, pin count, EP and dimensions (`QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm`).

| Key | Datasheet | Notes |
|---|---|---|
| `size_source`, `device_type` | | As for gullwing (`QFN`, `DFN`, `WSON`, `VSON`, …) |
| `body_size_x`, `body_size_y` | E, D | |
| `overall_height` | A | Also the 3D switch |
| `lead_width` | b | |
| `lead_len` | L | |
| `pitch`, `num_pins_x`, `num_pins_y` | e | DFN: `num_pins_x: 0` |
| `EP_size_x`, `EP_size_y` | E2, D2 | Omit both when there is no exposed pad |
| `EP_num_paste_pads: [2, 2]` | | Paste segments; copy from an official spec with a similar EP |
| `thermal_vias` | | Only when the owner asks; same keys as gullwing |

## Family `grid_array` (BGA, LGA, CSP)

Name: `<device_type>-<n>_<x>x<y>mm_Layout<cols>x<rows>_P<pitch>mm`. The script moves the result from `Package_<package_type>.pretty` into the `--lib` library.

| Key | Datasheet | Notes |
|---|---|---|
| `size_source`, `device_type` | | `BGA`, `TFBGA`, `VFBGA`, `LFBGA`, `WLCSP` |
| `package_type` | | `BGA`, `LGA` or `CSP` |
| `body_size_x`, `body_size_y` | E, D | Plain numbers |
| `body_pcb_gap`, `overall_height` | A1, A | 3D, with `ball_diameter` |
| `pitch` (or `pitch_x`, `pitch_y`) | e | |
| `layout_x`, `layout_y` | columns, rows | Full grid, including empty positions |
| `ball_diameter`, `ball_type: 'collapsible'` | b | IPC pad size derives from the ball; also the 3D ball |
| `mask_margin` | | Mask opening minus land, per side (UG865 NSMD: (0.50 − 0.40) / 2 = 0.05) |
| `pad_diameter` | | Overrides it with the datasheet's recommended land |
| `row_skips` | depopulated balls | One list per row (all `layout_y`), 1-based skipped columns: `[[4,5,6], [4,5,6], …]`. Count pads with `fp.py show` after |
| `row_names` | | Only when the datasheet skips letters differently from `ABCDEFGHJKLMNPRTUVWY` |

## Family `box` (anything else: connectors, modules, sensors, irregular parts)

You give pads and body; the official code draws Fab, Silk, pin-1 arrow and courtyard. The YAML key **is** the name.

| Key | Notes |
|---|---|
| `description`, `datasheet` | Required; `descr` = `description, datasheet` |
| `tags` | Space-separated |
| `smd_tht` | `smd` or `tht` |
| `size: [w, h]` | Body size, mm |
| `at: [x, y]` | Body top-left corner; centred: `[-w/2, h/2]` |
| `pins` | `[type, number, x, y, size_x, size_y, drill]`, **y up**. `type`: `smd` (roundrect), `tht` (oval), `thtr` (roundrect THT, pin 1), `npth` (number `""`). `size_y: 0` = round/square |
| `courtyard` | Clearance, default 0.25 (SKILL.md rule **Courtyard**) |
| `body_size_tolerance`, `body_position_tolerance` | `[x, y]`, added to the courtyard clearance |
| `automatic_pin1_mark: false` | Non-polarised parts |
| `arrow_points` | `NORTH`/`SOUTH`/`EAST`/`WEST`: where the pin-1 arrow points. Rarely needed: fp.py puts it at a free side of pad `1`/`A1` and keeps this direction if that side is free; `WARNING: no free place`: put it by hand |
| `pad_shape: circle` | fp.py, not the generator: square `smd` pads become circles (round lands in the datasheet) |
| `model_rotate: [x, y, z]` | fp.py: rotation of the 3D model, degrees (z = 90 moves a top-left pin-1 mark to the top-right: clockwise seen from the top; verified with KiCad 10.0.8) |

The generator cuts the top-left F.Fab corner; fp.py moves the cut to the corner of pad `1`, fills the courtyard slots between pads and centres the pin-1 arrow on the pad.

**3D model for a `box` part** with an LGA-like body: a `grid_array` spec with the same body, pitch and `layout`, `package_type: LGA`, `ball_diameter` = land diameter, `body_pcb_gap: 0`, `overall_height`, generated with `--lib` of a scratch library and `--3d`. Its pin-1 mark is at the top-left: swap `x`/`y` and set `model_rotate` when pin 1 of the `box` footprint is elsewhere; check it in `_3d_top.png`. Rename the STEP to the footprint name and delete the scratch library.

Example (SMD connector, 6 × 4 mm body):

```yaml
Vendor_Series_1x04_P1.00mm_Horizontal:
  description: "Vendor Series connector, 4 pins, 1.00mm pitch, SMD, side entry"
  datasheet: "https://example.com/conn.pdf"
  tags: "connector Vendor Series horizontal"
  smd_tht: smd
  courtyard: 0.5
  at: [-3.0, 2.0]
  size: [6.0, 4.0]
  pins: [
    ["smd", "1", -1.5, 2.6, 0.6, 1.2],
    ["smd", "2", -0.5, 2.6, 0.6, 1.2],
    ["smd", "3",  0.5, 2.6, 0.6, 1.2],
    ["smd", "4",  1.5, 2.6, 0.6, 1.2],
    ["smd", "MP", -3.3, -0.5, 1.0, 2.0],
    ["smd", "MP",  3.3, -0.5, 1.0, 2.0]
  ]
```

Pads at `y = 2.6` (y up) end up above the body.

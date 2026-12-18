# CadQuery model (rule 10.4)

For a part no generator models and no vendor STEP exists: LEDs with more than 2 pads, optical parts, odd bodies. Needs `setup --3d`.

## Rules

- Dimensions only from the datasheet drawing (body, heights, pads, castellations), page recorded in the script docstring.
- Axes as KiCad: origin at the body centre, z = 0 on the board, +y = top of the FP (KiCad y negative). Then `check` needs no offset or rotation.
- Script in the data dir (`<data>/kicad-lib/specs/<part>_model.py`), never inside `kicad-library-tools`; run with the venv Python and `-I`:
  `<data>/kicad-library-tools-venv/bin/python -I <script> <data>/kicad-lib/models/<name>.step`
- Export with `cq.Assembly` + `cq.Color(r, g, b, a)` and `asm.save(path, "STEP")` (`asm.export` in newer CadQuery). The library's `export_tools.export` passes only RGB: transparency is lost.
- Tell the owner where the script is: it is the only way to rebuild the model.

> [!NOTE]
> Verified (CadQuery 2.8, KiCad 10): alpha < 1 writes `SURFACE_STYLE_TRANSPARENT` into the STEP and KiCad's 3D viewer shows the part as translucent.

## Colours

| Part | RGBA |
|---|---|
| White substrate / body (LED, ceramic) | 0.90, 0.89, 0.84, 1 |
| Diffused lens (white) | 0.96, 0.96, 0.94, 0.55 |
| Clear lens | 0.95, 0.95, 0.95, 0.3 |
| Gold contacts | 0.85, 0.68, 0.30, 1 |
| Tin contacts | 0.82, 0.82, 0.82, 1 |
| Black plastic (IC) | 0.15, 0.15, 0.15, 1 |
| Dies R / G / B | 0.85, 0.10, 0.10 / 0.10, 0.75, 0.20 / 0.10, 0.25, 0.90 |

LED: dies under the lens where the datasheet top view draws them: they show the orientation through the lens.

## Example: 4-pad chip RGB LED, castellated substrate, lens on top

```python
import sys
import cadquery as cq

L = W = 1.6; H = 0.35; SUB = 0.18            # body, overall height, substrate (datasheet p.1)
PITCH = 0.85; PAD_W = 0.55; PAD_D = 0.4      # pad centres, width, depth
PAD_T = 0.03; CAST_R = 0.12; BAND = 0.15     # contact thickness, castellation radius, substrate strip

pad_xy = [(sx * PITCH / 2, sy * (W / 2 - PAD_D / 2)) for sx in (-1, 1) for sy in (-1, 1)]
cast_xy = [(sx * PITCH / 2, sy * W / 2) for sx in (-1, 1) for sy in (-1, 1)]
box = lambda: cq.Workplane("XY").box(L, W, SUB, centered=(True, True, False))

pads = cq.Workplane("XY").pushPoints(pad_xy).rect(PAD_W, PAD_D).extrude(PAD_T)
cast = cq.Workplane("XY").pushPoints(cast_xy).circle(CAST_R).circle(CAST_R - 0.03).extrude(SUB)
metal = pads.union(cast).intersect(box())
body = box().cut(cq.Workplane("XY").pushPoints(cast_xy).circle(CAST_R).extrude(SUB)).cut(pads)

def die(x, y):
    return cq.Workplane("XY").workplane(offset=SUB).center(x, y).rect(0.2, 0.2).extrude(0.08)

dies = {"r": (-0.3, 0), "g": (0.25, 0.2), "b": (0.25, -0.2)}
lens = cq.Workplane("XY").workplane(offset=SUB).rect(L, W - 2 * BAND).extrude(H - SUB).edges(">Z").fillet(0.04)
for xy in dies.values():
    lens = lens.cut(die(*xy))

asm = cq.Assembly(name="<name>")
asm.add(body, name="body", color=cq.Color(0.90, 0.89, 0.84, 1))
asm.add(metal, name="pins", color=cq.Color(0.85, 0.68, 0.30, 1))
asm.add(lens, name="lens", color=cq.Color(0.96, 0.96, 0.94, 0.55))
for k, rgb in {"r": (0.85, 0.10, 0.10), "g": (0.10, 0.75, 0.20), "b": (0.10, 0.25, 0.90)}.items():
    asm.add(die(*dies[k]), name=f"die_{k}", color=cq.Color(*rgb, 1))
asm.save(sys.argv[1], "STEP")
```

Then `check` with an absolute `--model`: rule 12 as for any model (extent = F.Fab, contacts on pads, orientation in `_3d_top.png`).

# CadQuery model

A model made with CadQuery (the last tier of the source order), and measuring any model for its dimension table (SKILL.md Workflow, steps **Model** and **Check**). For a part no generator models and no vendor STEP exists: LEDs with more than 2 pads, optical parts, odd bodies. Needs `setup --3d`.

Sections: Rules, Measuring, Colours, Example.

## Rules

- Dimensions only from the datasheet drawing (body, heights, pads, castellations), page recorded in the script docstring.
- Shape from the pictures, looked at before drawing: what the drawing leaves out (rear side, bends, lead section, marks) after the photos; in the docstring, the photo each such value came from and that it is scaled, not dimensioned.
- Bent leads: sweep the section along line + arc + line (`cq.Edge.makeThreePointArc`, `Workplane.sweep(path, transition="round")`), not a sphere at the corner.
- Axes as KiCad: origin at the body centre, z = 0 on the board, +y = top of the FP (KiCad y negative). Then `check` needs no offset or rotation.
- Script in the data dir (`<data>/kicad-lib/specs/<part>_model.py`), never inside `kicad-library-tools`; run with the venv Python and `-I`:
  `<data>/kicad-library-tools-venv/bin/python -I <script> <data>/kicad-lib/models/<name>.step`
- Export with `cq.Assembly` + `cq.Color(r, g, b, a)` and `asm.save(path, "STEP")` (`asm.export` in newer CadQuery). The library's `export_tools.export` passes only RGB: transparency is lost.
- Tell the owner where the script is: it is the only way to rebuild the model.

> [!NOTE]
> Verified (CadQuery 2.8, KiCad 10): alpha < 1 writes `SURFACE_STYLE_TRANSPARENT` into the STEP and KiCad's 3D viewer shows the part as translucent.

## Measuring

Exact per-solid extent (`AddOptimal`, not the STEP points) and sections, for the dimension table of step **Check**. Run with the venv Python and `-I`:

```python
import sys, cadquery as cq
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib

def bb(shape):
    b = Bnd_Box(); BRepBndLib.AddOptimal_s(shape.wrapped, b, False, False); return b.Get()

solids = cq.importers.importStep(sys.argv[1]).solids().vals()
for s in solids:                                   # body, each pin, each peg
    print(["%.2f" % v for v in bb(s)])             # x0 y0 z0 x1 y1 z1
body = max(solids, key=lambda s: s.Volume())
slab = cq.Solid.makeBox(60, 60, 0.5, cq.Vector(-30, -30, 0.5))   # z 0.5..1: width under side marks
print(["%.2f" % v for v in bb(body.intersect(slab))])
```

Pin pitch, lead diameter, standoff: from the pin solids' extents. Ribs, marks or bumps on a face widen the overall extent: measure the body in a section that misses them, and compare both with the drawing (overall and body dimensions are often both given).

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

Then `check` with an absolute `--model`, verified as any model by SKILL.md, step **Check** (extent = F.Fab, contacts on pads, orientation in `_3d_top.png`, profile in `_3d_front.png` and `_3d_right.png`).

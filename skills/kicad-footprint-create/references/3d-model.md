# 3D model

Choosing, making and verifying the 3D model of a footprint: SKILL.md Workflow, steps **Model** and **Check**. Every FP needs one: `show`/`check` mark a missing model `MISSING`, official FPs too.

## Rules

1. **Look at the part first**, always, before choosing or making a model: the datasheet photo and drawings (`pdftoppm -r 400`), and the vendor's product photos. LCSC: the page `www.lcsc.com/product-detail/C<n>.html` names them (`assets.lcsc.com/images/lcsc/900x900/…_C<n>_front.jpg`, `_back.jpg`). Check every side: the rear, how the legs leave the body and bend, the lead cross-section (round or flat), keys, polarity marks, what is *not* there. The owner rejected models drawn from the drawing alone: a closed rear, sharp bends, flat legs and a divider the part does not have.
2. **The model looks like the part**, not only its size: the IC generators (`gullwing`, `no_lead`, `grid_array`) make a black plastic body with a pin-1 dot. For an LED or another optical part that is wrong (the owner rejected one): white or clear body, translucent lens: a CadQuery model (source **Nothing fits**).
3. **Never write STEP text by hand**: a script or a generator rebuilds it; hand-written STEP cannot be checked or repeated.
4. **New STEP files go to the owner's folder** with `install --model-file`.

## Source order

Take the first that fits:

1. **Similar package**: `models '<regex>'`; fits when body, height, pin count, pitch and lead shape match (`WQFN-16 3x3 P0.5 EP1.68` for `VQFN-…`). Reference official ones in place (`${KICAD10_3DMODEL_DIR}/…`).
2. **Model generator** (`gullwing`, `no_lead`, `grid_array`): `gen --3d` with the spec's 3D keys (generator specs, section "3D keys") → `<data>/kicad-lib/models/<name>.step`. For an official FP: copy its spec from `<data>/kicad-library-tools/data/package/<family>/`, add the 3D keys, compare the result with the official FP (`show`). Needs `setup --3d` (SKILL.md rule **Large downloads only with consent**).
3. **Manufacturer's STEP** for the exact package (connectors, modules: `box` has no model generator) into `<data>/models/`; behind a login: give the user the link. A STEP from another library or vendor keeps its own axes (connectors are often drawn lying, mating face along +y): expect a rotation.
4. **EasyEDA model** of the part's LCSC number: `lcsc.py model C<n> --for <file>.kicad_mod --write` downloads it to `<data>/models/C<n>.step` and sets offset and rotate for this FP (the FP's `--model` points at that absolute path before `check`). Drawn by LCSC or users: check it as any model; some carry an `LCEDA EasyEDA` logo on the body (tell the owner). `fp --compare` differences shift the model by as much.
5. **Nothing fits**: a CadQuery script by the CadQuery reference, after the owner agreed; or the owner makes it.

## Verify

`fp.py check` renders the model and prints `model extent` lines. Every model, a generated or vendor one too:

- **Pins**: in `_3d_xray.png` every lead/ball sits on a pad, counts equal; in `_3d_top.png` the model's pin-1 mark is at the silk pin-1 mark.
- **Size** (`model extent` lines): body = F.Fab (gull-wing: leads span E across the rows), inside silk and courtyard, centred. Every `CHECK` line is a fault until explained.
- **Size against the drawing**: measure the STEP part by part (CadQuery reference, section "Measuring") and give the owner a table: each dimension the drawing gives, page, model value, match. Values the drawing does not give (scaled off it or the photo, or assumed): listed apart, with their source. `model extent` counts every STEP point (circle centres, spline control points): it can exceed the part, so a `sticks out of the courtyard` CHECK on a curved model is false when the exact measure fits.
- **Below the board**: pins and pegs through holes are fine (`check` says so); the body is not.
- Shifted or turned: offset/rotation in the Footprint Editor; wrong size: another model. Report it.

> [!WARNING]
> **Rotation sign**: the 3D Models tab shows the rotation **negated** relative to `(rotate (xyz …))` in the file; offset and scale as in the file (KiCad 10.0.8, by render). Dialog values from the user → negate the rotation in the file; render before reporting.

# 3D model

Choosing, making and verifying the 3D model of a footprint: SKILL.md Workflow, steps **Model** and **Check**. Every FP needs one: `show`/`check` mark a missing model `MISSING`, official FPs too.

## Rules

1. **Look at the part first**, always, before choosing or making a model: the datasheet photo and drawings (`pdftoppm -r 400`), and the manufacturer's product photos. Additional source, when these do not show every side: LCSC, only the part in work; its photo can show another variant, the drawing wins. The page `www.lcsc.com/product-detail/C<n>.html` names them (`assets.lcsc.com/images/lcsc/900x900/…_C<n>_front.jpg`, `_back.jpg`). Check every side: the rear, how the legs leave the body and bend, the lead cross-section (round or flat), keys, polarity marks, what is *not* there. The owner rejected models drawn from the drawing alone: a closed rear, sharp bends, flat legs and a divider the part does not have.
2. **The model looks like the part**, not only its size: the IC generators (`gullwing`, `no_lead`, `grid_array`) make a black plastic body with a pin-1 dot. For an LED or another optical part that is wrong (the owner rejected one): white or clear body, translucent lens: a CadQuery model (tier **Made by us**).
3. **Never write STEP text by hand**: a script or a generator rebuilds it; hand-written STEP cannot be checked or repeated.
4. **New STEP files go to the owner's folder** with `install --model-file`.
5. **Checked against the drawing, whatever the source**: a manufacturer's STEP too, by section Verify (pictures, then the dimension table). Vendor models can be simplified, of another variant (pin count, height, peg) or placed in their own axes; a model that does not match the drawing goes to the next source, and the report says why.

## Source order

Team order, three tiers: the manufacturer's model first (it is the part), then a third party's, then one we make. Go to the next tier only when the current one has no model or its model fails rule **Checked against the drawing, whatever the source**. A STEP from anyone but the KiCad library keeps its own axes (connectors are often drawn lying, mating face along +y): expect an offset and a rotation.

1. **Manufacturer**: the STEP of the exact orderable part into `<data>/models/`: `digikey.py model <MPN>` when `part` lists a STEP link, else the manufacturer's product page. Behind a login, a JavaScript check or a stale link: do not wait: take the next tier and put the link in the report; a file the user gives later replaces the model.
2. **Third party**, the first that fits:
   - **KiCad library**, same package: `models '<regex>'`; fits when body, height, pin count, pitch and lead shape match (`WQFN-16 3x3 P0.5 EP1.68` for `VQFN-…`). Reference it in place (`${KICAD10_3DMODEL_DIR}/…`).
   - **EasyEDA** of the part's LCSC number: `easyeda.py model C<n> --for <file>.kicad_mod --write` downloads it to `<data>/models/C<n>.step` and sets offset and rotate for this FP (the FP's `--model` points at that absolute path before `check`). Drawn by LCSC or users; some carry an `LCEDA EasyEDA` logo on the body (tell the owner). `fp --compare` differences shift the model by as much.
   - **EDA vendors** (SnapEDA, Ultra Librarian, SamacSys; links from `digikey.py part`): a STEP the user downloaded and gave. Offer the links; do not wait for them.
3. **Made by us**, from the datasheet drawing (and the `docs` drawings, the photos); tell the owner which tiers had no model:
   - **Model generator** for IC packages (`gullwing`, `no_lead`, `grid_array`): `gen --3d` with the spec's 3D keys (SKILL.md, step **Spec**: the same file has them) → `<data>/kicad-lib/models/<name>.step`. For an official FP: copy its spec from `<data>/kicad-library-tools/data/package/<family>/`, add the 3D keys, compare the result with the official FP (`show`). Needs `setup --3d` (SKILL.md rule **Downloads**).
   - **CadQuery** for the rest (connectors, LEDs, optical parts, odd bodies; rule **The model looks like the part**): a script; how: SKILL.md, step **Model**.

## Verify

`fp.py check` renders the model and prints `model extent` lines. Every model, from any tier (rule **Checked against the drawing, whatever the source**):

- **Every axis**: open `_3d_top.png` (z), `_3d_front.png` (y) and `_3d_right.png` (x), at least these three, for any model. One view hides errors the others show: a turned or mirrored model looks right from the top, a wrong height or a body floating over or sunk into the board shows only from the side.
- **Pins**: in `_3d_xray.png` every lead/ball sits on a pad, counts equal; in `_3d_top.png` the model's pin-1 mark is at the silk pin-1 mark; in `_3d_front.png` and `_3d_right.png` leads touch the pads (SMD) or go through the board (THT), the bends and the lead shape as in the photos.
- **Height and seating**: in the side views the body sits on the board (standoff as in the drawing), its height and profile match the drawing's side views.
- **Size** (`model extent` lines): body = F.Fab (gull-wing: leads span E across the rows), inside silk and courtyard, centred. Every `CHECK` line is a fault until explained.
- **Size against the drawing**: measure the STEP part by part (measuring script: SKILL.md, step **Model**) and give the owner a table: each dimension the drawing gives, page, model value, match. Values the drawing does not give (scaled off it or the photo, or assumed): listed apart, with their source. `model extent` counts every STEP point (circle centres, spline control points): it can exceed the part, so a `sticks out of the courtyard` CHECK on a curved model is false when the exact measure fits.
- **Below the board**: pins and pegs through holes are fine (`check` says so); the body is not.
- Shifted or turned: offset/rotation in the Footprint Editor; wrong size: another model. Report it.

> [!WARNING]
> **Rotation sign**: the 3D Models tab shows the rotation **negated** relative to `(rotate (xyz …))` in the file; offset and scale as in the file (KiCad 10.0.8, by render). Dialog values from the user → negate the rotation in the file; render before reporting.

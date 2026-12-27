# Dimension table

How to fill and confirm the dimensions of a new or changed footprint: SKILL.md rule **Dimensions: two sources, else ask**; Workflow, step **Spec** (new), step **Source** (change).

## Table

One row per dimension: value, unit as printed, datasheet symbol, page, view of the drawing (top, bottom, land pattern from the component or the solder side).

- Inch drawings: take the printed mm value, else convert (× 25.4).
- View not stated: settle it by the pin-1 mark and a second drawing, else ask. A bottom view read as a top view mirrors the pads.

## Second source

Go on without asking when one of these agrees with the drawing (tolerances: proposal):

| Source | Agrees when |
|---|---|
| Official KiCad spec of the same package, manufacturer's STEP | Same pin count and pitch; body and lead span within 0.05 mm where it gives them |
| Pads only: EasyEDA FP, recommended land pattern | Same pin count and pitch; every lead foot (from E and L) lies on its pad |

Ask the user to confirm the table when the sources disagree, a value is hard to read, or there is no second source.

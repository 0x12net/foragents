"""What holds a board at its size: areas and the tightest rows of parts. No KiCad needed here."""

from . import geometry as geo

SAME = 1e-6
LARGEST = 6


def tightest(boxes, frame, axis):
    """Free length and parts of the fullest row from one edge to the other.

    Two parts are in a row when they share a line along the axis. No such row can get
    shorter than its parts, so the free length is all that this arrangement can give.
    """
    low, high = frame[axis], frame[axis + 2]
    rows = []
    for ref, box in boxes:
        a, b = max(box[axis], low), min(box[axis + 2], high)
        if b - a > SAME:
            rows.append((a, b, box[1 - axis], box[3 - axis], ref))
    rows.sort()
    best = []
    for index, (a, b, c, d, ref) in enumerate(rows):
        before = [
            best[i]
            for i, (_, end, u, v, _) in enumerate(rows[:index])
            if end <= a + SAME and min(d, v) - max(c, u) > SAME
        ]
        size, names = max(before, default=(0.0, ()), key=lambda row: row[0])
        best.append((size + b - a, names if names[-1:] == (ref,) else (*names, ref)))
    size, names = max(best, default=(0.0, ()), key=lambda row: row[0])
    return round(high - low - size, 2), list(dict.fromkeys(names))


def area(ring):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in geo.edges(ring))) / 2


def measured(layout):
    """Areas, rows and largest parts of a layout, also of parts without a place."""
    x, y, u, v = layout.frame
    board = (u - x) * (v - y)
    result = {"outline": [round(u - x, 3), round(v - y, 3)], "faces": {}, "largest": [], "unplaced": []}
    sizes = []
    for ref, part in layout.parts.items():
        pose = layout.poses.get(ref)
        face = pose[3] if pose else "front"
        local = layout.shapes.local(ref, 0, face)
        a, b, c, d = local["box"]
        sizes.append(((c - a) * (d - b), ref, round(c - a, 2), round(d - b, 2), any(p["hole"] for p in local["pads"])))
        if not pose:
            result["unplaced"].append(ref)
    result["largest"] = [row[1:] for row in sorted(sizes, reverse=True)[:LARGEST]]
    result["area_mm2"] = round(sum(row[0] for row in sizes), 1)
    for face in ("front", "back"):
        boxes = [(ref, b) for ref, pose in layout.poses.items() for b in layout.shapes.blocks(ref, pose)[face]]
        own = [r for ref, pose in layout.poses.items() for r in layout.shapes.placed(ref, pose)["courts"].get(face, ())]
        if boxes:
            result["faces"][face] = {
                "courtyards_mm2": round(sum(map(area, own)), 1),
                "share": round(sum(map(area, own)) / board, 2),
                "width": tightest(boxes, layout.frame, 0),
                "height": tightest(boxes, layout.frame, 1),
            }
    return result


def told(result):
    """The same as short text."""
    width, height = result["outline"]
    size = f"outline {width:g} x {height:g} mm, {width * height:.0f} mm2"
    rows = [f"{size}; courtyards of all parts {result['area_mm2']:g} mm2"]
    for face, row in result["faces"].items():
        rows.append(f"{face}: courtyards {row['courtyards_mm2']:g} mm2, {row['share']:.0%} of the board")
        for name in ("width", "height"):
            free, refs = row[name]
            rows.append(f"  {name} is held by {' '.join(refs)}: {free:g} mm free in this row")
    parts = [f"{ref} {w:g} x {h:g}{' (holes)' * hole}" for ref, w, h, hole in result["largest"]]
    rows.append(f"largest parts, before rotation: {', '.join(parts)}")
    if result["unplaced"]:
        rows.append(f"not placed: {' '.join(result['unplaced'])}")
    return "\n".join(rows)

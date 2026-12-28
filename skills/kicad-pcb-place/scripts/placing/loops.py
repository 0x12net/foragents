"""Projected area of an ordered current loop over several parts. No copper is generated."""

from collections import Counter
from itertools import combinations, pairwise

from .geometry import side


def roles(rule):
    return [tuple(key.split(".", 1)) for key in rule["pads"]]


def ring(items):
    return list(zip(items, items[1:] + items[:1], strict=True))


def problems(rule, parts, nets):
    """List every reason why one ordered loop cannot be measured."""
    rows = []
    pins = roles(rule)
    names = {tuple(pin): name for name, items in nets.items() for pin in items}
    if len(pins) < 4 or len(pins) % 2:
        rows.append("use an even number of pads, at least four")
    for key, count in sorted(Counter(rule["pads"]).items()):
        if count > 1:
            rows.append(f"pad {key} is listed {count} times")
    usable = set()
    for key, pin in dict.fromkeys(zip(rule["pads"], pins, strict=True)):
        if len(pin) != 2 or not all(pin):
            rows.append(f"{key!r} is not a reference.pad name")
        elif pin[0] not in parts:
            rows.append(f"missing part {pin[0]} for {key}")
        elif parts[pin[0]].get("dnp"):
            rows.append(f"part {pin[0]} is not populated")
        elif pin not in names:
            known = sorted(p for r, p in names if r == pin[0])
            rows.append(f"missing pin {key}, connected pins are {known}")
        else:
            usable.add(pin)
    if len(pins) % 2:
        return rows
    for index, (a, b) in enumerate(ring(pins)):
        if not {a, b} <= usable or a == b:
            continue
        label = f"{'.'.join(a)} to {'.'.join(b)}"
        if index % 2 == 0 and (a[0] == b[0] or names[a] != names[b]):
            rows.append(f"leg {label} must join two parts on one net, found {names[a]} and {names[b]}")
        if index % 2 and (a[0] != b[0] or names[a] == names[b]):
            rows.append(f"leg {label} must cross one part between two nets")
    return rows


def crossings(points):
    """Points where two edges of the closed polygon properly intersect."""
    hits = []
    for (a, b), (c, d) in combinations(ring(points), 2):
        p, q = side(c, d, a), side(c, d, b)
        if p * q < 0 and side(a, b, c) * side(a, b, d) < 0:
            t = p / (p - q)
            hits.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
    return hits


def enclosed(points, hits):
    """Integrate the absolute winding number, so opposite lobes do not cancel."""
    levels = sorted({p[1] for p in [*points, *hits]})
    total = 0
    for low, high in pairwise(levels):
        middle = (low + high) / 2
        cuts = []
        for (x, y), (u, v) in ring(points):
            if min(y, v) < middle < max(y, v):
                cuts.append((x + (middle - y) / (v - y) * (u - x), 1 if v > y else -1))
        cuts.sort()
        winding = 0
        for (x, step), (u, _) in pairwise(cuts):
            winding += step
            total += abs(winding) * (u - x) * (high - low)
    return total


def measure(rule, point):
    points = [point(pin) for pin in roles(rule)]
    hits = crossings(points)
    area = enclosed(points, hits)
    return {"area_mm2": round(area, 6), "self_crossings": len(hits)}

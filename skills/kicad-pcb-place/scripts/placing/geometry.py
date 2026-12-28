"""Plane geometry of placed parts. Millimeters, y down, KiCad rotation."""

import itertools
import math
from functools import lru_cache

SIDES = ("left", "right", "top", "bottom")


def turned(points, angle):
    quarter = round(angle / 90)
    if abs(angle - 90 * quarter) < 1e-9:
        c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[quarter % 4]
    else:
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return [(x * c + y * s, y * c - x * s) for x, y in points]


def moved(points, x, y):
    return [(a + x, b + y) for a, b in points]


def bounds(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def merged(boxes):
    boxes = list(boxes)
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def edges(ring):
    return zip(ring, [*ring[1:], ring[0]])


def inside(point, rings):
    """Even-odd test. Points on an edge may go either way."""
    x, y = point
    hit = False
    for ring in rings:
        for (a, b), (c, d) in edges(ring):
            if (b > y) != (d > y) and x < a + (y - b) * (c - a) / (d - b):
                hit = not hit
    return hit


def spot(p, a, b):
    """The point of segment ab next to p."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    size = dx * dx + dy * dy
    t = 0 if not size else ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / size
    t = min(1, max(0, t))
    return a[0] + t * dx, a[1] + t * dy


def crossing(a, b, c, d):
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    e = 1e-9
    s, t = side(a, b, c), side(a, b, d)
    u, v = side(c, d, a), side(c, d, b)
    return (s > e and t < -e or s < -e and t > e) and (u > e and v < -e or u < -e and v > e)


def meet(first, second):
    """True when two simple rings share area. Touching does not count."""
    a, b = bounds(first), bounds(second)
    e = 1e-6
    if a[2] <= b[0] + e or b[2] <= a[0] + e or a[3] <= b[1] + e or b[3] <= a[1] + e:
        return False
    if any(crossing(*s, *t) for s in edges(first) for t in edges(second)):
        return True
    for p, q in ((first, second), (second, first)):
        cx, cy = (sum(v[i] for v in p) / len(p) for i in (0, 1))
        for x, y in [
            (cx, cy),
            *p,
            *(((m[0] + n[0]) / 2, (m[1] + n[1]) / 2) for m, n in edges(p)),
        ]:
            # Pull the sample inwards, so that a shared edge is not an overlap.
            near = math.hypot(cx - x, cy - y)
            k = min(1, 2e-6 / near) if near else 0
            point = (x + (cx - x) * k, y + (cy - y) * k)
            if inside(point, [p]) and inside(point, [q]):
                return True
    return False


def nearest(first, second):
    """Distance between two rings with the closest points. Zero on overlap."""
    if meet(first, second):
        return 0.0, first[0], first[0]
    best = (math.inf, None, None)
    for p, q, swap in ((first, second, False), (second, first, True)):
        for v in p:
            for a, b in edges(q):
                w = spot(v, a, b)
                d = math.hypot(v[0] - w[0], v[1] - w[1])
                if d < best[0]:
                    best = (d, w, v) if swap else (d, v, w)
    return best


def box_gap(a, b):
    return math.hypot(max(0, a[0] - b[2], b[0] - a[2]), max(0, a[1] - b[3], b[1] - a[3]))


def crossings(ring, level):
    """Where a horizontal line meets the ring, from left to right."""
    return sorted(a + (level - b) * (c - a) / (d - b) for (a, b), (c, d) in edges(ring) if (b > level) != (d > level))


def cover(ring, step=0.25):
    """Boxes that together contain a ring. Exact for right-angled rings."""
    _, top, _, bottom = bounds(ring)
    square = all(abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6 for a, b in edges(ring))
    if square:
        cuts = sorted({round(p[1], 6) for p in ring})
    else:
        count = max(1, math.ceil((bottom - top) / step))
        cuts = [top + (bottom - top) * i / count for i in range(count + 1)]
    boxes = []
    for low, high in itertools.pairwise(cuts):
        if square:
            walls = crossings(ring, (low + high) / 2)
        else:
            xs = [x for x, y in ring if low - 1e-9 <= y <= high + 1e-9]
            xs += crossings(ring, low) + crossings(ring, high)
            walls = [min(xs), max(xs)]
        for left, right in zip(walls[::2], walls[1::2]):
            last = boxes[-1] if boxes else None
            if last and (last[0], last[2], last[3]) == (left, right, low):
                boxes[-1] = (left, last[1], right, high)
            else:
                boxes.append((left, low, right, high))
    return boxes


def hull(points):
    points = sorted(set(map(tuple, points)))
    if len(points) < 3:
        return points

    def half(points):
        out = []
        for p in points:
            while len(out) > 1 and (
                (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1]) - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0]) <= 0
            ):
                out.pop()
            out.append(p)
        return out[:-1]

    return half(points) + half(points[::-1])


def grown(ring, distance):
    """Boxes that contain everything within a distance of a ring."""
    around = [(distance * math.cos(i * math.pi / 8), distance * math.sin(i * math.pi / 8)) for i in range(16)]
    return cover(hull((x + u, y + v) for x, y in ring for u, v in around))


def loose_body(data):
    """Outline of a drawn body that reaches beyond its courtyard."""
    body = data.get("body")
    if not body:
        return None
    x, y, u, v = body
    ring = [(x, y), (u, y), (u, v), (x, v)]
    rings = [r for rows in data["courts"].values() for r in rows]
    a, b, c, d = merged(map(bounds, rings))
    e = 0.05
    if x > a - e and y > b - e and u < c + e and v < d + e:
        # Corners of a slanted or round courtyard may cut a square body.
        middle = [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for p, q in edges(ring)]
        if all(inside(p, rings) or near(p, rings, 0.1) for p in middle + ring):
            return None
    return ring


def near(point, rings, distance):
    return any(math.dist(point, spot(point, *edge)) <= distance for ring in rings for edge in edges(ring))


class Shapes:
    """Part shapes at the origin for each face and rotation."""

    def __init__(self, parts):
        self.parts = parts
        self.local = lru_cache(maxsize=None)(self._local)

    def _local(self, ref, angle, face):
        data = self.parts[ref]["shapes"][face]
        courts = {f: [turned(ring, angle) for ring in rings] for f, rings in data["courts"].items()}
        pads = [p | {"at": turned([p["at"]], angle)[0], "shape": turned(p["shape"], angle)} for p in data["pads"]]
        blocks = {}
        for f in ("front", "back"):
            rings = courts.get(f, [])
            if f != face:
                rings = rings + [p["shape"] for p in pads if p["hole"]]
            blocks[f] = [b for ring in rings for b in cover(ring)]
        solid = loose_body(data)
        if solid:
            solid = turned(solid, angle)
            blocks[face] = blocks[face] + cover(solid)
        own = courts.get(face) or next(iter(courts.values()))
        return {
            "courts": courts,
            "pads": pads,
            "blocks": blocks,
            "solid": solid,
            "box": merged(map(bounds, own)),
            "reach": merged([*map(bounds, own), *(bounds(p["shape"]) for p in pads)]),
        }

    def placed(self, ref, pose):
        x, y, angle, face = pose
        s = self.local(ref, angle % 360, face)
        return {
            "courts": {f: [moved(r, x, y) for r in rings] for f, rings in s["courts"].items()},
            "pads": [p | {"at": moved([p["at"]], x, y)[0], "shape": moved(p["shape"], x, y)} for p in s["pads"]],
            "solid": moved(s["solid"], x, y) if s["solid"] else None,
            "box": tuple(a + d for a, d in zip(s["box"], (x, y, x, y))),
        }

    def blocks(self, ref, pose):
        x, y, angle, face = pose
        local = self.local(ref, angle % 360, face)["blocks"]
        return {f: [(a + x, b + y, c + x, d + y) for a, b, c, d in boxes] for f, boxes in local.items()}

    def pads(self, ref, number, pose):
        x, y, angle, face = pose
        return [
            p | {"at": moved([p["at"]], x, y)[0], "shape": moved(p["shape"], x, y)}
            for p in self.local(ref, angle % 360, face)["pads"]
            if p["num"] == number
        ]


def pad_gap(first, second):
    """Closest edge distance between two lists of pads."""
    return min(nearest(a["shape"], b["shape"]) for a in first for b in second)


def tree(points):
    """Prim's algorithm on Manhattan distances."""
    if len(points) < 2:
        return
    a, *rest = points
    best = [(math.inf, None)] * len(rest)
    while rest:
        x, y = a[0], a[1]
        for i, b in enumerate(rest):
            cost = abs(x - b[0]) + abs(y - b[1])
            if cost < best[i][0]:
                best[i] = (cost, a)
        j = best.index(min(best))
        _, start = best.pop(j)
        a = rest.pop(j)
        yield start, a


def side(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def crossing_pairs(lines):
    """Yield indices of proper intersections in lexicographically sorted segments."""
    intervals = [(a[1], b[1]) if a[1] <= b[1] else (b[1], a[1]) for a, b, _ in lines]
    for i, (a, b, name) in enumerate(lines):
        low, high = intervals[i]
        for j in range(i + 1, len(lines)):
            c, d, other = lines[j]
            if c[0] > b[0]:
                break
            other_low, other_high = intervals[j]
            if high < other_low or other_high < low:
                continue
            if name != other and side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                yield i, j


def crossing_count(lines):
    return sum(1 for _ in crossing_pairs(lines))

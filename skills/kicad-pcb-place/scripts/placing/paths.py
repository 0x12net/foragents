"""Follow declared currents and signals from pad to pad. No KiCad needed here.

A leg joins pads of two parts on one net. Between them lies a band as wide as the
narrower pad. Foreign copper in it leaves a straight lane, or none.
"""

import itertools
import re

from . import geometry as geo
from . import loops
from .steps import LayoutError, split

SHORT_LEG = 0.1
TOUCH = 0.02
SHARE = 0.5
SMALL_NET = 8


def band(first, second):
    """Origin, direction, length and width of the straight way between two pads."""
    a, b = geo.bounds(first), geo.bounds(second)
    for along in (0, 1):
        over = 1 - along
        low, high = max(a[over], b[over]), min(a[over + 2], b[over + 2])
        start, end = min(a[along + 2], b[along + 2]), max(a[along], b[along])
        narrow = min(a[over + 2] - a[over], b[over + 2] - b[over])
        if end > start and high - low >= narrow / 2:
            origin = (start, low) if along == 0 else (high, start)
            return origin, ((1.0, 0.0), (0.0, 1.0))[along], end - start, high - low
    size, u, v = geo.nearest(first, second)
    if size < 1e-9:
        return u, (1.0, 0.0), 0.0, 0.0
    way = (v[0] - u[0]) / size, (v[1] - u[1]) / size
    width = min(min(c[2] - c[0], c[3] - c[1]) for c in (a, b))
    origin = u[0] + way[1] * width / 2, u[1] - way[0] * width / 2
    return origin, way, size, width


def corners(origin, way, length, width):
    (x, y), (u, v) = origin, way
    return [(x + u * s - v * t, y + v * s + u * t) for s, t in ((0, 0), (length, 0), (length, width), (0, width))]


def widened(way, width):
    """The same way with another width around its middle line."""
    (x, y), (u, v), length, old = way
    shift = (width - old) / 2
    return (x + v * shift, y - u * shift), (u, v), length, width


def shadow(ring, origin, way, length, width):
    """Part of the width of a band that a convex ring covers, or None."""
    (x, y), (u, v) = origin, way
    points = [((a - x) * u + (b - y) * v, (b - y) * u - (a - x) * v) for a, b in geo.hull(ring)]
    for limit, sign in ((0, 1), (length, -1)):
        kept = []
        for p, q in geo.edges(points):
            d, e = sign * (p[0] - limit), sign * (q[0] - limit)
            if d >= 0:
                kept.append(p)
            if d * e < 0:
                kept.append((limit, p[1] + (q[1] - p[1]) * d / (d - e)))
        points = kept
        if not points:
            return None
    if max(p[0] for p in points) - min(p[0] for p in points) < TOUCH:
        return None
    low = max(0, min(p[1] for p in points))
    high = min(width, max(p[1] for p in points))
    return (low, high) if high - low > TOUCH else None


def lane(shadows, width):
    """Widest strip of a band that no shadow covers."""
    best = reached = 0
    for low, high in sorted(shadows):
        best = max(best, low - reached)
        reached = max(reached, high)
    return max(best, width - reached)


def foreign(check, net, face, ends):
    """Copper and holes that a track of a net has to avoid, by part."""
    for ref, pads in check.pads.items():
        for ring in avoided(pads, net, face, ref in ends):
            yield ref, ring


def avoided(pads, net, face, end):
    """The same for one part, which is an end of the leg or not."""
    # On an inner layer only holes are in the way.
    rings = [
        p["shape"] for p in pads if (face in p["faces"] or p["hole"]) and (p["net"] != net or not p["net"])
    ]
    if len(rings) > 1 and not end:
        # A power track does not run between the pads of another part.
        return [geo.hull(point for ring in rings for point in ring)]
    return rings


def closest(layout, first, second, poses):
    """The two pads of a leg that lie closest, with their distance."""
    (a, p), (b, q) = split(first), split(second)
    return min(
        (
            (geo.nearest(m["shape"], n["shape"])[0], m, n)
            for m in layout.pads(a, p, poses[a])
            for n in layout.pads(b, q, poses[b])
        ),
        key=lambda row: row[0],
    )


def faces_of(one, two):
    """Faces on which a leg can run."""
    shared = set(one["faces"]) & set(two["faces"])
    return sorted(shared or {*one["faces"], *two["faces"]})


def leg(check, first, second, via=None, wide=None):
    """The way between two pins on one net with what stands in it."""
    ends = {split(first)[0], split(second)[0]}
    size, one, two = closest(check.layout, first, second, check.layout.poses)
    way = band(one["shape"], two["shape"])
    if wide and way[2] >= SHORT_LEG:
        way = widened(way, wide)
    length, width = way[2:]
    row = {
        "pads": [first, second],
        "net": one["net"],
        "gap": round(size, 3),
        "points": [one["at"], two["at"]],
        "ring": corners(*way),
        "lane": width,
        "width": width,
        "need": wide or SHARE * width,
        "via": via,
        "blockers": [],
        "changes_face": not set(one["faces"]) & set(two["faces"]),
    }
    if length < SHORT_LEG:
        return row
    found = []
    for face in [via] if via else faces_of(one, two):
        shadows = {}
        for ref, ring in foreign(check, one["net"], face, ends):
            if part := shadow(ring, *way):
                shadows.setdefault(ref, []).append(part)
        free = lane([s for rows in shadows.values() for s in rows], width)
        found.append((free, sorted(shadows)))
    row["lane"], row["blockers"] = max(found, key=lambda pair: pair[0])
    return row


def measured(check, step, pins):
    """Legs between consecutive pins, or None when something is missing."""
    refs = []
    for key in dict.fromkeys(pins):
        ref, pin = split(key)
        check.layout.pads(ref, pin)
        refs.append(ref)
    if absent := [r for r in dict.fromkeys(refs) if r not in check.placed]:
        check.unmeasured.append({"rule": step.text, "unplaced": absent})
        return None
    legs = []
    for first, second in itertools.pairwise(pins):
        (a, p), (b, q) = split(first), split(second)
        if a == b:
            continue
        nets = check.layout.net(a, p), check.layout.net(b, q)
        if nets[0] != nets[1] or not nets[0]:
            raise LayoutError(f"{first} is on {nets[0] or 'no net'}, {second} is on {nets[1] or 'no net'}")
        legs.append(leg(check, first, second, step.opts.get("via"), step.opts.get("width")))
    if not legs:
        raise LayoutError("Name pins of at least two parts")
    return legs


def report_blocked(check, step, row):
    if not row["blockers"] or row["lane"] >= row["need"] - TOUCH:
        return
    ends = {key.split(".")[0] for key in row["pads"]}
    names = [f"other pads of {r}" if r in ends else r for r in row["blockers"]]
    first, second = row["pads"]
    layer = f" on {row['via']}" if row["via"] else ""
    check.add(
        "path",
        row["blockers"],
        f"The way of {row['net']} from {first} to {second}{layer} is blocked by "
        f"{', '.join(names)}. A straight lane of {row['lane']:.2f} "
        f"of {row['width']:.2f} mm stays free",
        row["lane"],
        row["need"],
        pads=row["pads"],
        rule=step.text,
        why=check.layout.why(row["blockers"], ends),
        line=row["ring"],
        spot=[sum(p[i] for p in row["ring"]) / 4 for i in (0, 1)],
    )


def turned(pins):
    """Pins of a loop from a net leg on."""
    if split(pins[0])[0] == split(pins[1])[0]:
        return [*pins[1:], pins[0]]
    return pins


def closed(pins, check):
    """Pins of a loop from a net leg on, checked by the power loop model."""
    pins = turned(pins)
    plain = {"name": "loop", "pads": [key.rstrip("*") for key in pins]}
    if rows := loops.problems(plain, check.layout.parts, check.layout.nets):
        raise LayoutError(". ".join(rows))
    return pins, plain


class Ways:
    """Declared legs that parts placed later should leave free."""

    def __init__(self):
        self.pairs = {}
        self.known = {}

    def add(self, step):
        pins, via, wide = step.args[0], step.opts.get("via"), step.opts.get("width")
        for pair in itertools.pairwise(turned(pins) if step.verb == "loop" else pins):
            if split(pair[0])[0] != split(pair[1])[0]:
                self.pairs.setdefault((frozenset(pair), via, wide), (pair, via, wide))

    def leg(self, layout, pair, poses, via=None, wide=None):
        """Band, net, faces and needed lane of a leg between two standing parts, or None."""
        key = pair, via, wide, *(poses[split(pin)[0]] for pin in pair)
        if key not in self.known:
            self.known[key] = None
            try:
                _, one, two = closest(layout, *pair, poses)
            except LayoutError:
                # The check tells what is wrong with the line.
                return None
            way = band(one["shape"], two["shape"])
            if one["net"] and one["net"] == two["net"] and way[2] >= SHORT_LEG:
                way = widened(way, wide) if wide else way
                box, need = geo.bounds(corners(*way)), wide - TOUCH if wide else SHARE * way[3]
                self.known[key] = way, box, one["net"], [via] if via else faces_of(one, two), need
        return self.known[key]

    def watch(self, layout, ref):
        """A function that names the legs a pose of a part would block."""
        if not self.pairs:
            return None
        poses = dict(layout.standing({ref}))
        legs = []
        for pair, via, wide in self.pairs.values():
            ends = {split(pin)[0] for pin in pair}
            if ends <= poses.keys() and (found := self.leg(layout, pair, poses, via, wide)):
                legs.append(((pair, via, wide), ends, *found))
        if not legs:
            return None
        shaded = {}

        def reaches(other, pose, box):
            x, y, angle, face = pose
            a, b, c, d = layout.shapes.local(other, angle % 360, face)["reach"]
            return a + x < box[2] and box[0] < c + x and b + y < box[3] and box[1] < d + y

        def shadows(other, pose, way, net, face, end):
            pads = layout.shapes.placed(other, pose)["pads"]
            rings = avoided(pads, net, face, end)
            return [part for ring in rings if (part := shadow(ring, *way))]

        def standing(pair, ends, way, box, net, faces, need):
            """Shadows on the faces that still have a lane without the part."""
            if pair not in shaded:
                near = [row for row in poses.items() if reaches(*row, box)]
                rows = {
                    face: [part for other, pose in near for part in shadows(other, pose, way, net, face, other in ends)]
                    for face in faces
                }
                shaded[pair] = {face: parts for face, parts in rows.items() if lane(parts, way[3]) >= need}
            return shaded[pair]

        def blocked(pose):
            names = []
            for pair, ends, way, box, net, faces, need in legs:
                if not reaches(ref, pose, box):
                    continue
                free = standing(pair, ends, way, box, net, faces, need)
                if free and all(
                    lane([*parts, *shadows(ref, pose, way, net, face, False)], way[3]) < need
                    for face, parts in free.items()
                ):
                    names.append(" ".join(pair[0]))
            return names

        return blocked


def follow(check):
    """Findings and numbers of all path and loop lines."""
    rows, told = {"paths": [], "loops": []}, set()
    x0, y0 = check.layout.origin

    def local(points):
        return [[round(x - x0, 3), round(y - y0, 3)] for x, y in points]

    for step in check.steps:
        if step.verb not in ("path", "loop"):
            continue
        pins, looped = step.args[0], step.verb == "loop"
        try:
            for ref, pin in map(split, pins):
                check.layout.pads(ref, pin)
            if looped:
                pins, plain = closed(pins, check)
            legs = measured(check, step, pins)
        except LayoutError as exc:
            check.requirement(step, str(exc))
            continue
        if legs is None:
            continue
        for row in legs:
            key = frozenset(row["pads"]), row["via"], row["need"] if step.opts.get("width") else None
            if key not in told:
                told.add(key)
                report_blocked(check, step, row)
        record = {
            "pins": pins,
            "gaps_mm": round(sum(row["gap"] for row in legs), 3),
            "lane_mm": round(min((row["lane"] for row in legs if row["gap"] >= SHORT_LEG), default=0), 2),
            "longest_gap_mm": max(row["gap"] for row in legs),
            "bands": [[row["net"], local(row["ring"])] for row in legs],
        }
        if faces := [row["pads"] for row in legs if row["changes_face"]]:
            record["changes_face"] = faces
        if looped:
            points = [p for row in legs for p in row["points"]]
            spots = dict(zip(map(tuple, map(split, plain["pads"])), points))
            size = loops.measure(plain, spots.get)["area_mm2"]
            record |= {"area_mm2": round(size, 1), "ring": local(points)}
            limit = step.opts.get("max")
            if limit is not None and size > limit + 0.05:
                source = step.opts.get("source")
                check.add(
                    "loop",
                    list(dict.fromkeys(split(k)[0] for k in pins)),
                    f"The loop encloses {size:.1f} mm2, at most {limit:.1f}" + (f" ({source})" if source else ""),
                    pads=pins,
                    rule=step.text,
                    line=[p for side in geo.edges(points) for p in side],
                    spot=[sum(p[i] for p in points) / len(points) for i in (0, 1)],
                )
        rows["loops" if looped else "paths"].append(record)
    return rows


ENDINGS = (
    (r"(_)P", "N"),
    (r"([A-Z0-9]*D)P", "[MN]"),
    (r"([RT]X)P", "[MN]"),
    (r"(CAN_?)H", "L"),
    (r"(.)\+", "-"),
)


def unnamed_pairs(nets, steps):
    """Nets that look like a differential pair without a pair line."""
    named = {net for step in steps if step.verb == "pair" for net in step.args}
    small = [n for n, pads in nets.items() if 2 <= len(pads) <= SMALL_NET]
    found = []
    for net in sorted(small):
        for ending, partner in ENDINGS:
            match = re.fullmatch(rf"(.*?){ending}(\)?)", net)
            if not match:
                continue
            head, tail = match[1] + match[2], match[3]
            other = re.compile(re.escape(head) + partner + re.escape(tail))
            others = [n for n in small if other.fullmatch(n)]
            if others and not {net, others[0]} & named:
                found.append([net, others[0]])
            break
    return found

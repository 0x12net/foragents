"""Measure a layout and explain what is wrong with it. No KiCad needed here."""

import difflib
import itertools
import math
from collections import Counter, defaultdict
from statistics import median

from . import geometry as geo
from . import needs, paths
from .geometry import crossing_count, tree
from .steps import LayoutError, split

# KiCad approximates arcs, so tiny excesses are not findings.
TOLERANCE = 0.005
CHANGE = 0.02
# Pads of longer nets are supply or ground. They hide the signal crossings.
SIGNAL_PADS = 8
CORRIDOR = 0.05
# KiCad reports courtyards that touch as an overlap.
TOUCH = 0.0005
# How far a mating plug reaches out of its connector.
PLUG = 15
BODIES = ("overlap", "holes", "outside", "keepout", "clearance")
HARD = (*BODIES, "isolation")
SHORT = ("isolation", "clearance", "away", "path", "edge", "plug")
RULES = ("want", "domain", "apart", "away", "pair", "margin", "path", "loop", "plug")


def mm(value):
    return f"{value:.2f}"


def listed(names):
    names = list(names)
    return " and ".join([", ".join(names[:-1]), names[-1]] if names[1:] else names)


def area(ring):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in geo.edges(ring))) / 2


def separation(first, second):
    """Length of the smallest move that separates two overlapping rings."""
    one, two = geo.hull(first), geo.hull(second)
    best = math.inf
    for (a, b), (c, d) in [*geo.edges(one), *geo.edges(two)]:
        size = math.hypot(c - a, d - b)
        if size < 1e-9:
            continue
        x, y = (d - b) / size, (a - c) / size
        p = [x * u + y * v for u, v in one]
        q = [x * u + y * v for u, v in two]
        best = min(best, max(p) - min(q), max(q) - min(p))
    if all(area(h) < area(r) * 1.001 for h, r in ((one, first), (two, second))):
        return max(0, best)
    # A hull fills notches. A move along one axis can be shorter.
    boxes = geo.cover(first), geo.cover(second)
    for axis, sign in itertools.product((0, 1), (1, -1)):
        shift = 0
        while shift < best:
            needed = [
                (b[axis + 2] - a[axis] if sign > 0 else a[axis + 2] - b[axis])
                for a in boxes[0]
                for b in boxes[1]
                if a[1 - axis] < b[3 - axis] - 1e-9
                and b[1 - axis] < a[3 - axis] - 1e-9
                and a[axis] + sign * shift < b[axis + 2] - 1e-9
                and b[axis] < a[axis + 2] + sign * shift - 1e-9
            ]
            if not needed:
                break
            shift = max(needed)
        best = min(best, shift)
    return max(0, best)


def reach(rings, walls):
    """Closest distance between rings and walls with the two points."""
    best = (math.inf, None, None)
    for ring in rings:
        for a, b in geo.edges(ring):
            for c, d in walls:
                for p, q in ((a, geo.spot(a, c, d)), (geo.spot(c, a, b), c)):
                    size = math.dist(p, q)
                    if size < best[0]:
                        best = size, p, q
    return best


def widened(box, by):
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def dense(ring, step=0.25):
    for a, b in geo.edges(ring):
        count = max(1, math.ceil(math.dist(a, b) / step))
        for i in range(count):
            yield (
                a[0] + (b[0] - a[0]) * i / count,
                a[1] + (b[1] - a[1]) * i / count,
            )


class Check:
    def __init__(self, layout, steps):
        self.layout = layout
        self.steps = steps
        self.findings = []
        self.unmeasured = []
        self.placed = {ref: layout.shapes.placed(ref, pose) for ref, pose in layout.poses.items()}
        self.covers, self.pads, self.of = {}, {}, defaultdict(list)
        for ref, part in self.placed.items():
            holes = [p["shape"] for p in part["pads"] if p["hole"]]
            self.covers[ref] = {f: part["courts"].get(f) or holes for f in ("front", "back")}
            self.pads[ref] = [p | {"ref": ref, "box": geo.bounds(p["shape"])} for p in part["pads"]]
            for pad in self.pads[ref]:
                if pad["net"] and pad["copper"]:
                    self.of[pad["net"]].append(pad)
        self.reaches = {
            ref: geo.merged(
                [
                    *(geo.bounds(r) for f in self.covers[ref].values() for r in f),
                    *(p["box"] for p in self.pads[ref]),
                    *([geo.bounds(s)] if (s := self.placed[ref]["solid"]) else []),
                ]
            )
            for ref in self.placed
        }

    def add(self, kind, refs, text, value=None, limit=None, **more):
        at = dict.fromkeys(self.layout.placed_by.get(r, "board") for r in refs)
        row = {
            "kind": kind,
            "refs": list(refs),
            "value_mm": None if value is None else round(value, 3),
            "limit_mm": None if limit is None else round(limit, 3),
            "at": more.pop("at", None) or ", ".join(at),
            "text": text,
        }
        x0, y0 = self.layout.origin
        for key in ("spot", "line"):
            if key in more:
                points = more[key] if key == "line" else [more[key]]
                points = [[round(x - x0, 3), round(y - y0, 3)] for x, y in points]
                more[key] = points if key == "line" else points[0]
        resized = self.layout.resized and kind in ("outside", "edge")
        if kind in (*BODIES, "edge", "pair_order") and set(at) == {"board"} and not resized:
            row["inherited"] = True
            row["text"] += ", as on the source board"
        self.findings.append(row | more)

    def requirement(self, step, text):
        self.add("requirement", [], text, at=step.where, rule=step.text)

    def known(self, step, net):
        if net in self.layout.nets:
            return True
        near = difflib.get_close_matches(net, self.layout.nets, 3, 0.5)
        near = [n for n in self.layout.nets if n.lstrip("/") == net] or near
        hint = f". Did you mean {' or '.join(near)}?" if near else ""
        self.requirement(step, f"Unknown net {net}{hint}")
        return False

    # Bodies.

    def overlaps(self):
        for a, b in itertools.combinations(self.placed, 2):
            if geo.box_gap(self.reaches[a], self.reaches[b]) > TOUCH:
                continue
            found, holes, touching = [], True, None
            for face in ("front", "back"):
                for p, q in itertools.product(self.covers[a][face], self.covers[b][face]):
                    drawn = [face in self.placed[r]["courts"] for r in (a, b)]
                    if not geo.meet(p, q):
                        if all(drawn) and geo.box_gap(geo.bounds(p), geo.bounds(q)) < TOUCH:
                            near, spot, _ = geo.nearest(p, q)
                            touching = spot if near < TOUCH else touching
                        continue
                    holes = holes and drawn[0] != drawn[1]
                    touching = geo.bounds(p)[:2] if all(drawn) else touching
                    cause = (
                        f"The courtyards of {a} and {b} overlap"
                        if all(drawn)
                        else f"Holes of {a} and {b} overlap"
                        if not any(drawn)
                        else f"Holes of {b if drawn[0] else a} are under {a if drawn[0] else b}"
                    )
                    u, v = geo.bounds(p), geo.bounds(q)
                    middle = [(max(u[i], v[i]) + min(u[i + 2], v[i + 2])) / 2 for i in (0, 1)]
                    found.append((separation(p, q), cause, middle))
            solids = [
                (part["solid"], part["courts"].get(self.layout.poses[r][3], []))
                for r, part in ((r, self.placed[r]) for r in (a, b))
            ]
            if not found and self.layout.poses[a][3] == self.layout.poses[b][3]:
                (solid, courts), (other, more) = solids
                pairs = [(solid, r) for r in more] if solid else []
                pairs += [(other, r) for r in courts] if other else []
                for p, q in pairs:
                    if geo.meet(p, q):
                        name = a if p is solid else b
                        cause = f"The body of {name} reaches beyond its courtyard, {a} and {b} overlap"
                        middle = [sum(c[i] for c in q) / len(q) for i in (0, 1)]
                        found.append((separation(p, q), cause, middle))
                        holes = False
            touch = [
                (separation(p["shape"], q["shape"]), p, q)
                for p, q in itertools.product(self.pads[a], self.pads[b])
                if geo.box_gap(p["box"], q["box"]) == 0
                and set(p["faces"]) & set(q["faces"])
                and geo.meet(p["shape"], q["shape"])
            ]
            touch = max(touch, key=lambda row: row[0], default=None)
            names = ""
            if touch and touch[0] > 0:
                names = f"{a}.{touch[1]['num']} and {b}.{touch[2]['num']}"
                found.append((touch[0], f"Pads {names} touch", touch[1]["at"]))
                holes = False
            depth, cause, middle = max(found, key=lambda row: row[0], default=(0, "", None))
            if depth <= TOLERANCE:
                if touching:
                    text = f"The courtyards of {a} and {b} touch, an overlap for KiCad. Leave 0.01 mm"
                    self.add("overlap", [a, b], text, depth, 0, spot=touching)
                continue
            text = f"{cause} by {mm(depth)} mm"
            if names and names not in cause:
                text += f", pads {names} touch"
            self.add("holes" if holes else "overlap", [a, b], text, depth, 0, spot=middle)

    def past(self, point):
        """How far a point of a part that may hang over lies beyond the edge.

        At a rounded corner the way to the next edge is longer than the overhang.
        """
        x, y, u, v = self.layout.frame
        inner = min(max(point[0], x), u), min(max(point[1], y), v)
        rest = 0 if geo.inside(inner, self.layout.outline) else reach([[inner]], self.layout.walls)[0]
        return max(abs(point[0] - inner[0]), abs(point[1] - inner[1]), rest)

    def beyond(self, rings, overhang=False):
        """How far rings leave the outline, with the farthest point."""
        layout = self.layout
        best = 0, None
        box = geo.merged(map(geo.bounds, rings))
        walls = [w for w in layout.walls if geo.box_gap(geo.bounds(w), box) == 0]
        for ring in rings:
            for p in dense(ring) if walls else ring:
                if not geo.inside(p, layout.outline):
                    size = self.past(p) if overhang else reach([[p]], layout.walls)[0]
                    best = max(best, (size, p), key=lambda row: row[0])
            for hole in layout.outline:
                cutout = any(o is not hole and geo.inside(hole[0], [o]) for o in layout.outline)
                if cutout and geo.meet(ring, hole):
                    size = separation(ring, hole)
                    best = max(best, (size, hole[0]), key=lambda row: row[0])
        return best

    def edges(self):
        layout = self.layout
        for ref, part in self.placed.items():
            rings = [r for rs in part["courts"].values() for r in rs]
            allowed = layout.overhang.get(ref, 0.0)
            size, spot = self.beyond(rings, allowed > 0)
            if size > TOLERANCE:
                if size > allowed + TOLERANCE:
                    text = f"{ref} is {mm(size)} mm outside the outline"
                    if allowed:
                        text += f", {mm(allowed)} mm declared"
                    self.add("outside", [ref], text, size, allowed, spot=spot)
            elif layout.margin and not allowed:
                size, spot, wall = reach(rings, layout.walls)
                if size < layout.margin - TOLERANCE:
                    self.add(
                        "outside",
                        [ref],
                        f"{ref} is {mm(size)} mm from the outline, margin asks for {mm(layout.margin)} mm",
                        layout.margin - size,
                        0,
                        spot=spot,
                        line=[spot, wall],
                    )
            self.copper_edge(ref)
            for zone in layout.board["areas"]:
                depth = max(
                    (
                        separation(r, zone["ring"])
                        for f in zone["faces"]
                        for r in self.covers[ref][f]
                        if geo.meet(r, zone["ring"])
                    ),
                    default=0,
                )
                if depth > TOLERANCE:
                    name = zone["name"] or "without a name"
                    text = f"{ref} stands {mm(depth)} mm in keepout area {name}"
                    x, y, u, v = part["box"]
                    self.add(
                        "keepout",
                        [ref],
                        text,
                        depth,
                        0,
                        spot=((x + u) / 2, (y + v) / 2),
                        pads=[name],
                    )

    def copper_edge(self, ref):
        """Pads closer to the edge than the rules of the project allow."""
        limit = self.layout.edge
        rows = [
            (*reach([pad["shape"]], self.layout.walls), pad)
            for pad in self.pads[ref]
            if limit and pad["copper"] and self.layout.outside(widened(pad["box"], limit))
        ]
        if not rows:
            return
        size, spot, wall, pad = min(rows, key=lambda row: row[0])
        if size < limit - TOLERANCE:
            self.add(
                "edge",
                [ref],
                f"Pad {ref}.{pad['num']} is {mm(size)} mm from the outline, the project rules ask for {mm(limit)} mm",
                size,
                limit,
                spot=spot,
                line=[spot, wall],
            )

    def accept(self):
        """Mark findings that a line of the file accepts with a reason."""
        unused = []
        for step in self.steps:
            if step.verb != "accept":
                continue
            kind, names = step.args[0], sorted(step.args[1])
            rows = [
                row
                for row in self.findings
                if row["kind"] == kind and names in (sorted(row.get("pads", ())), sorted(row["refs"]))
            ]
            for row in rows:
                row["accepted"] = step.opts["source"]
            if not rows:
                unused.append(step.text)
        return unused

    def clearances(self):
        """Pads with a clearance of their own, as around screw holes."""
        careful = [pad for pads in self.pads.values() for pad in pads if pad.get("clearance")]
        worst = {}
        for pad in careful:
            limit = pad["clearance"]
            for ref, pads in self.pads.items():
                if ref == pad["ref"]:
                    continue
                for other in pads:
                    if (
                        geo.box_gap(pad["box"], other["box"]) >= limit
                        or not set(pad["faces"]) & set(other["faces"])
                        or pad["net"]
                        and pad["net"] == other["net"]
                        or not other["copper"]
                    ):
                        continue
                    gap, u, v = geo.nearest(pad["shape"], other["shape"])
                    key = tuple(sorted((pad["ref"], ref)))
                    if gap < limit - TOLERANCE and gap - limit < worst.get(key, (0,))[0]:
                        worst[key] = gap - limit, gap, limit, pad, other, [u, v]
        for _, gap, limit, pad, other, line in worst.values():
            self.add(
                "clearance",
                [pad["ref"], other["ref"]],
                f"{other['ref']}.{other['num']} is {mm(gap)} mm from "
                f"{pad['ref']}.{pad['num']}, whose own clearance is {mm(limit)}",
                gap,
                limit,
                line=line,
                spot=[(line[0][i] + line[1][i]) / 2 for i in (0, 1)],
            )

    def distances(self):
        """Parts that have to stay away from other parts."""
        for step in self.steps:
            if step.verb != "away":
                continue
            limit, first = step.args
            refs = [*first, *step.opts["from"]]
            unknown = [r for r in refs if r not in self.layout.parts]
            if unknown:
                self.requirement(step, f"Unknown part {listed(unknown)}")
                continue
            if absent := [r for r in refs if r not in self.placed]:
                self.unmeasured.append({"rule": step.text, "unplaced": absent})
            for a, b in itertools.product(first, step.opts["from"]):
                if a == b or a not in self.placed or b not in self.placed:
                    continue
                rings = [[r for rs in self.placed[p]["courts"].values() for r in rs] for p in (a, b)]
                gap, u, v = min(
                    (geo.nearest(p, q) for p, q in itertools.product(*rings)),
                    key=lambda row: row[0],
                )
                if gap < limit - TOLERANCE:
                    self.add(
                        "away",
                        [a, b],
                        f"{a} is {mm(gap)} mm from {b}, at least {mm(limit)}",
                        gap,
                        limit,
                        rule=step.text,
                        line=[u, v],
                        spot=[(u[i] + v[i]) / 2 for i in (0, 1)],
                    )

    def plugs(self):
        """Room for the plugs of connectors, beside each other and before the opening."""
        rows = []
        for step in self.steps:
            if step.verb != "plug":
                continue
            width, refs = step.args
            if unknown := [r for r in refs if r not in self.layout.parts]:
                self.requirement(step, f"Unknown part {listed(unknown)}")
            if absent := [r for r in refs if r in self.layout.parts and r not in self.placed]:
                self.unmeasured.append({"rule": step.text, "unplaced": absent})
            rows += [self.plug(r, width, step) for r in dict.fromkeys(refs) if r in self.placed]
        for one, two in itertools.combinations(rows, 2):
            (a, side, ring, middle, width, step), (b, other, ring_b, middle_b, width_b, _) = one, two
            if a == b or not geo.meet(ring, ring_b):
                continue
            spot = [(middle[i] + middle_b[i]) / 2 for i in (0, 1)]
            if side == other:
                axis = 1 if side in ("left", "right") else 0
                gap, limit = abs(middle[axis] - middle_b[axis]), (width + width_b) / 2
                if gap > limit - TOLERANCE:
                    continue
                text = f"The plugs of {a} and {b} meet: {mm(gap)} mm from middle to middle, they need {mm(limit)}"
            else:
                gap, limit = -separation(ring, ring_b), 0
                text = f"The plugs of {a} and {b} meet by {mm(-gap)} mm"
            self.add("plug", [a, b], text, gap, limit, rule=step.text, spot=spot, line=[middle, middle_b])
        for ref, _, ring, middle, _, step in rows:
            face = self.layout.poses[ref][3]
            for other in self.placed:
                if other == ref or geo.box_gap(self.reaches[other], geo.bounds(ring)) > 0:
                    continue
                courts = self.placed[other]["courts"].get(face, ())
                depth = max((separation(r, ring) for r in courts if geo.meet(r, ring)), default=0)
                if depth > TOLERANCE:
                    text = f"{other} stands {mm(depth)} mm in the way of the plug of {ref}"
                    self.add("plug", [other, ref], text, -depth, 0, rule=step.text, spot=middle)

    def plug(self, ref, width, step):
        """Side, room and middle of the plug in front of one connector."""
        side = self.layout.opening(ref)
        x, y, u, v = self.placed[ref]["box"]
        axis = 1 if side in ("left", "right") else 0
        middle = (y + v) / 2 if axis else (x + u) / 2
        low, high = middle - width / 2, middle + width / 2
        box = {
            "left": (x - PLUG, low, x, high),
            "right": (u, low, u + PLUG, high),
            "top": (low, y - PLUG, high, y),
            "bottom": (low, v, high, v + PLUG),
        }[side]
        a, b, c, d = box
        front = {"left": (x, middle), "right": (u, middle), "top": (middle, y), "bottom": (middle, v)}[side]
        return ref, side, [[a, b], [c, b], [c, d], [a, d]], front, width, step

    # Declared requirements.

    def wants(self):
        layout, rows = self.layout, {}
        for step in self.steps:
            if step.verb != "want":
                continue
            first, second, limit = step.args
            try:
                (a, p), (b, q) = split(first), split(second)
                layout.pads(a, p)
                layout.pads(b, q)
            except LayoutError as exc:
                self.requirement(step, str(exc))
                continue
            missing = [r for r in dict.fromkeys((a, b)) if r not in layout.poses]
            if missing:
                self.unmeasured.append({"rule": f"want {first} {second}", "unplaced": missing})
                continue
            gap, u, v = geo.pad_gap(layout.pads(a, p, layout.poses[a]), layout.pads(b, q, layout.poses[b]))
            row = {"pads": [first, second], "gap": round(gap, 3), "max": limit}
            nets = layout.net(a, p), layout.net(b, q)
            if nets[0] != nets[1]:
                row["nets"] = nets
            key = frozenset((first, second))
            if key not in rows or limit < rows[key]["max"]:
                rows[key] = row
            if gap > limit + TOLERANCE:
                text = f"{first} is {mm(gap)} mm from {second}, at most {mm(limit)}"
                if step.opts.get("source"):
                    text += f" ({step.opts['source']})"
                if nets[0] != nets[1]:
                    text += ". These pins are on different nets"
                self.add(
                    "gap",
                    [a, b],
                    text,
                    gap,
                    limit,
                    pads=[first, second],
                    rule=step.text,
                    why=layout.why_far(a, b),
                    line=[u, v],
                    spot=((u[0] + v[0]) / 2, (u[1] + v[1]) / 2),
                )
        return rows

    def measured(self, wanted):
        """Gaps of placed pin pairs that have no limit."""
        return [row for row in self.layout.gaps() if frozenset(row[:2]) not in wanted]

    def domains(self):
        found = {}
        for step in self.steps:
            if step.verb == "domain":
                nets = [n for n in step.args[1] if self.known(step, n)]
                found.setdefault(step.args[0], set()).update(nets)
        return found

    def isolation(self, domains):
        rows = []
        for step in self.steps:
            if step.verb != "apart":
                continue
            one, two = step.args[:2]
            skip = set(step.opts.get("except", []))
            unknown = [n for n in (one, two) if n not in domains]
            if unknown:
                self.requirement(step, f"Unknown domain {listed(unknown)}")
                continue
            if both := sorted(domains[one] & domains[two]):
                self.requirement(step, f"{listed(both)} is in {one} and in {two}")
                continue
            for ref in sorted(skip - self.layout.parts.keys()):
                self.requirement(step, f"Unknown part {ref}")
            rows.append(self.distance(step, domains, skip))
        return rows

    def distance(self, step, domains, skip):
        one, two, limit = step.args
        sides = [defaultdict(list), defaultdict(list)]
        for side, name in zip(sides, (one, two)):
            for net in sorted(domains[name]):
                for pad in self.of[net]:
                    side[pad["ref"]].append(pad)
        joined = sides[0].keys() & sides[1].keys()
        least = {"free": (math.inf,), "excepted": (math.inf,)}
        for a, b in itertools.product(*sides):
            group = "excepted" if {a, b} & skip else "free"
            if a == b and a in skip or {a, b} <= skip:
                continue
            if a != b and (joined - skip) & {a, b}:
                # The part itself is the fault, not each of its neighbors.
                continue
            best = (max(limit, least[group][0]),)
            for p, q in itertools.product(sides[0][a], sides[1][b]):
                if set(p["faces"]) & set(q["faces"]) and geo.box_gap(p["box"], q["box"]) < best[0]:
                    gap, u, v = geo.nearest(p["shape"], q["shape"])
                    if gap < best[0]:
                        best = gap, [f"{a}.{p['num']}", f"{b}.{q['num']}"], [u, v]
            least[group] = min(least[group], best, key=lambda row: row[0])
            if a == b:
                size = min(geo.nearest(p["shape"], q["shape"])[0] for p in sides[0][a] for q in sides[1][a])
                x, y, u, v = self.placed[a]["box"]
                self.add(
                    "isolation",
                    [a],
                    f"{a} has pads of {one} and {two}, {mm(size)} mm apart. "
                    "Name it after except if it belongs on the barrier",
                    size,
                    limit,
                    pads=[one, two],
                    rule=step.text,
                    spot=((x + u) / 2, (y + v) / 2),
                )
            elif group == "free" and best[0] < limit - TOLERANCE:
                gap, names, line = best
                self.add(
                    "isolation",
                    [a, b],
                    f"{names[0]} ({one}) is {mm(gap)} mm from {names[1]} ({two}), at least {mm(limit)}",
                    gap,
                    limit,
                    pads=[one, two],
                    rule=step.text,
                    line=line,
                    spot=[(line[0][i] + line[1][i]) / 2 for i in (0, 1)],
                )
        row = {"between": [one, two], "min": limit}
        for group, name in (("free", "least"), ("excepted", "least_to_excepted")):
            if len(least[group]) > 1:
                row[name] = [round(least[group][0], 3), *least[group][1]]
        return row

    # Differential pairs.

    def pairs(self):
        for step in self.steps:
            if step.verb == "pair":
                known = [self.known(step, n) for n in step.args]
                if all(known):
                    self.pair(step)

    def nodes(self, step):
        """Places along a pair. Two parts in series, one per net, are one place."""
        nets, through = step.args, step.opts.get("through")
        name = " ".join(nets)
        carried = [{r for r, _ in self.layout.nets[n]} for n in nets]
        for ref in through or []:
            if ref not in self.layout.parts:
                self.requirement(step, f"Unknown part {ref}")
            elif not ref_in(ref, carried):
                self.requirement(step, f"{ref} has no pad on {listed(nets)}")
        refs = [r for r in through or sorted(carried[0] | carried[1]) if ref_in(r, carried)]
        absent = [r for r in refs if r not in self.placed]
        if absent:
            self.unmeasured.append({"rule": f"pair {name}", "unplaced": absent})
        refs = [r for r in refs if r in self.placed]
        pads = {r: [[p for p in self.of[n] if p["ref"] == r] for n in nets] for r in refs}
        nodes, single = [], []
        for ref in refs:
            if all(pads[ref]):
                nodes.append(([ref], pads[ref]))
                continue
            mine = 0 if pads[ref][0] else 1
            others = [r for r in single if pads[r][1 - mine]]
            if not through:
                kind = self.layout.parts[ref].get("footprint")
                others = sorted(
                    (r for r in others if self.layout.parts[r].get("footprint") == kind),
                    key=lambda r: math.dist(pads[r][1 - mine][0]["at"], pads[ref][mine][0]["at"]),
                )
            if others:
                other = others[0]
                single.remove(other)
                both = [pads[ref][mine], pads[other][1 - mine]]
                nodes.append(([other, ref], both if mine == 0 else both[::-1]))
            else:
                single.append(ref)
        if through:
            for ref in single if not absent else ():
                net = nets[0 if pads[ref][0] else 1]
                self.requirement(step, f"{ref} carries only {net}, name its partner")
        else:
            nodes = chained(nodes)
        if len(nodes) < 2 and not absent:
            self.unmeasured.append({"rule": f"pair {name}", "reason": "Fewer than two places carry it"})
        return nodes

    def pair(self, step):
        nodes = self.nodes(step)
        own = set(step.opts.get("through", []))
        for net in step.args:
            own |= {pad["ref"] for pad in self.of[net]}
        name = listed(step.args)
        blocked = {}
        turns = [linked(a, b)[0] for (_, a), (_, b) in itertools.pairwise(nodes)]
        for index, ((some, a), (more, b)) in enumerate(itertools.pairwise(nodes)):
            crossed, (p, q, m, n) = linked(a, b)
            ends = f"{'/'.join(some)} and {'/'.join(more)}"
            if crossed:
                self.add(
                    "pair_order",
                    [*some, *more],
                    f"{name} change sides between {ends}" + self.exchange(nodes, index, turns),
                    pads=step.args,
                    rule=step.text,
                    line=[p["at"], q["at"], n["at"], m["at"]],
                    spot=[sum(e["at"][i] for e in (p, q, m, n)) / 4 for i in (0, 1)],
                )
            path = geo.hull(c for e in (p, q, m, n) for c in e["shape"])
            faces = [set(e["faces"]) for e in (p, q, m, n)]
            faces = set.intersection(*faces) or set.union(*faces)
            box = geo.bounds(path)
            for ref in self.placed.keys() - own:
                if geo.box_gap(self.reaches[ref], box) > 0:
                    continue
                # A pair between holes can use the free face.
                depth = min(
                    max(
                        (separation(r, path) for r in self.covers[ref][f] if geo.meet(r, path)),
                        default=0,
                    )
                    for f in faces
                )
                if depth > max(CORRIDOR, blocked.get(ref, (0,))[0]):
                    blocked[ref] = depth, ends, path
        for ref, (depth, ends, path) in sorted(blocked.items()):
            x, y, u, v = self.placed[ref]["box"]
            self.add(
                "pair_path",
                [ref],
                f"{ref} stands {mm(depth)} mm in the path of {name} between {ends}",
                depth,
                0,
                pads=step.args,
                rule=step.text,
                line=path,
                spot=((x + u) / 2, (y + v) / 2),
            )

    def exchange(self, nodes, index, turns):
        """Suggest a swap of declared equal pins when that untwists the pair."""
        for at in (index, index + 1):
            refs, pads = nodes[at]
            if len(refs) > 1:
                continue
            pins = [{p["num"] for p in both} for both in pads]
            for step in self.steps:
                if step.verb != "equal" or step.args[0] != refs[0]:
                    continue
                one, two = step.args[1:]
                if not (one in pins[0] and two in pins[1]) and not (two in pins[0] and one in pins[1]):
                    continue
                before = after = 0
                for near in (at - 1, at):
                    if not 0 <= near < len(turns):
                        continue
                    before += turns[near]
                    pair = [nodes[near][1], nodes[near + 1][1]]
                    side = at - near
                    pair[side] = pair[side][::-1]
                    after += linked(*pair)[0]
                if after < before:
                    source = step.opts.get("source")
                    return f". Swapping {refs[0]}.{one} and {refs[0]}.{two} in the schematic would solve it" + (
                        f" ({source})" if source else ""
                    )
        return ""

    def equals(self):
        """Declared equal pins have to exist."""
        for step in self.steps:
            if step.verb == "equal":
                try:
                    for pin in step.args[1:]:
                        self.layout.pads(step.args[0], pin)
                except LayoutError as exc:
                    self.requirement(step, str(exc))

    # Numbers.

    def summary(self, wanted):
        layout = self.layout
        lines, length, long = [], 0, set()
        for net, pads in self.of.items():
            points = {(p["ref"], p["num"]): tuple(p["at"]) for p in pads}
            if len(layout.nets[net]) > SIGNAL_PADS:
                long.add(net)
            for a, b in tree(sorted(points.values())):
                a, b = sorted((a, b))
                length += abs(a[0] - b[0]) + abs(a[1] - b[1])
                lines.append((a, b, net))
        lines.sort()
        self.crossed = tangled([row for row in lines if row[2] not in long])
        rings = layout.outline
        board = sum(area(r) * (-1 if any(o is not r and geo.inside(r[0], [o]) for o in rings) else 1) for r in rings)
        used = Counter()
        for part in self.placed.values():
            for face, courts in part["courts"].items():
                used[face] += sum(map(area, courts))
        gaps = [row["gap"] for row in wanted.values()]
        return {
            "placed": len(layout.poses),
            "unplaced": len(layout.parts) - len(layout.poses),
            "crossings": crossing_count(lines),
            f"crossings_of_nets_up_to_{SIGNAL_PADS}_pads": crossing_count([row for row in lines if row[2] not in long]),
            "length_mm": round(length, 1),
            "wanted": len(gaps),
            "wanted_gap_median_mm": round(median(gaps), 3) if gaps else None,
            "wanted_gap_max_mm": max(gaps, default=None),
            "courtyard_share": {f: round(v / board, 3) for f, v in used.items()},
        }

    def report(self):
        self.overlaps()
        self.edges()
        self.clearances()
        self.distances()
        self.plugs()
        wanted = self.wants()
        domains = self.domains()
        isolation = self.isolation(domains)
        self.equals()
        self.pairs()
        followed = paths.follow(self)
        unused = self.accept()
        self.findings.sort(key=urgency)
        for index, row in enumerate(self.findings, 1):
            row["n"] = index
        result = {
            "findings": self.findings,
            "summary": self.summary(wanted),
            "crossed": self.crossed,
            "unmeasured": self.unmeasured,
            "gaps": self.measured(wanted),
            "wanted": sorted(wanted.values(), key=lambda r: r["max"] - r["gap"]),
            "isolation": isolation,
            "undeclared_pairs": paths.unnamed_pairs(self.layout.nets, self.steps),
            "accept_unused": unused,
            "undeclared": needs.undeclared(self.layout.parts, self.layout.nets, self.steps),
            "unplaced": sorted(self.layout.parts.keys() - self.layout.poses.keys()),
            "rules": [s.text for s in self.steps if s.verb in RULES],
        } | followed
        for row in followed["loops"]:
            name = "-".join(dict.fromkeys(k.split(".")[0] for k in row["pins"]))
            result["summary"][f"loop_{name}_mm2"] = row["area_mm2"]
        if domains:
            inside = set().union(*domains.values())
            result["nets_without_domain"] = sorted(self.of.keys() - inside)
        return result


def tangled(lines, limit=6):
    """Net pairs whose straight connections cross most often."""
    count = Counter()
    for (a, b, one), (c, d, two) in itertools.combinations(lines, 2):
        if one != two and geo.crossing(a, b, c, d):
            count[tuple(sorted((one, two)))] += 1
    ranked = sorted(count.items(), key=lambda row: (-row[1], row[0]))
    return [[*nets, times] for nets, times in ranked[:limit]]


def ref_in(ref, groups):
    return any(ref in group for group in groups)


def linked(first, second):
    """The pads that join two places of a pair, uncrossed when possible."""

    def cost(row):
        p, q, m, n = (pad["at"] for pad in row)
        return geo.crossing(p, q, m, n), math.dist(p, q) + math.dist(m, n)

    rows = itertools.product(first[0][:4], second[0][:4], first[1][:4], second[1][:4])
    best = min(rows, key=cost)
    return cost(best)[0], best


def chained(nodes):
    """Order places along the shortest open chain."""
    spots = [
        [sum(p["at"][i] for pads in both for p in pads) / sum(map(len, both)) for i in (0, 1)] for _, both in nodes
    ]

    def length(order):
        return sum(math.dist(spots[a], spots[b]) for a, b in itertools.pairwise(order))

    if len(nodes) <= 7:
        orders = itertools.permutations(range(len(nodes)))
    else:
        orders = []
        for start in range(len(nodes)):
            order, left = [start], set(range(len(nodes))) - {start}
            while left:
                last = spots[order[-1]]
                order.append(min(left, key=lambda i: math.dist(last, spots[i])))
                left.remove(order[-1])
            orders.append(order)
    return [nodes[i] for i in min(orders, key=length)]


def excess(row):
    """Size of a fault in mm. More is worse for every kind."""
    if row["value_mm"] is None:
        return 0.0
    size = row["value_mm"] - (row["limit_mm"] or 0)
    return -size if row["kind"] in SHORT else size


def urgency(row):
    if row.get("inherited") or row.get("accepted"):
        return 3, 0, row["refs"], row["text"]
    rank = 0 if row["kind"] in HARD else 1 if row["kind"] == "requirement" else 2
    share = 1.0 if row["value_mm"] is None else excess(row) / (row["limit_mm"] or 1)
    return rank, -share, row["refs"], row["text"]


def check(layout, steps):
    """Findings of a layout after its steps, worst first, with plain numbers."""
    return Check(layout, steps).report()


def shown(findings, limit=30, each=8):
    """The worst findings, without letting one kind hide the others."""
    if len(findings) <= limit:
        return findings
    count, first, rest = Counter(), [], []
    for row in findings:
        (first if count[row["kind"]] < each else rest).append(row)
        count[row["kind"]] += 1
    kept = (first + rest)[:limit]
    return sorted(kept, key=lambda row: row["n"])


def identity(row):
    names = row.get("pads") or ([row["rule"]] if row["kind"] == "requirement" else [])
    refs = row["refs"] if row["kind"] == "pair_order" else sorted(row["refs"])
    if row["kind"] == "path":
        # Another part in the same way is the same fault.
        refs = []
    return row["kind"], tuple(refs), tuple(names)


def compare(previous, current):
    """What changed since an earlier check of the same file."""
    old, new = ({identity(row): row for row in reversed(r["findings"])} for r in (previous, current))
    out = {k: [] for k in ("new", "worse", "better", "solved", "not_checked")}
    for key, row in new.items():
        if key not in old:
            out["new"].append(row["text"])
            continue
        change = excess(row) - excess(old[key])
        if abs(change) >= CHANGE:
            text = f"{row['text']}, was {mm(old[key]['value_mm'])}"
            out["worse" if change > 0 else "better"].append(text)
    absent, rules = set(current["unplaced"]), set(current["rules"])
    for key, row in old.items():
        if key in new:
            continue
        if gone := absent & set(row["refs"]):
            reason = f"{listed(sorted(gone))} not placed"
            out["not_checked"].append(f"{row['text']} [{reason}]")
        elif row["kind"] != "requirement" and row.get("rule", "") not in rules | {""}:
            out["not_checked"].append(f"{row['text']} [requirement changed]")
        else:
            out["solved"].append(row["text"])
    before = previous["summary"]
    out["summary"] = {k: [before[k], v] for k, v in current["summary"].items() if k in before and before[k] != v}
    gaps = {tuple(row[:2]): row[2] for row in previous["gaps"]}
    moved = [
        [a, b, gaps[a, b], gap] for a, b, gap in current["gaps"] if (a, b) in gaps and abs(gap - gaps[a, b]) >= 0.1
    ]
    out["gaps"] = sorted(moved, key=lambda row: row[2] - row[3])
    return {k: v for k, v in out.items() if v}

"""Turn placement steps into part poses. No KiCad needed here."""

import copy
import heapq
import itertools
import math

from . import cells
from . import geometry as geo
from .paths import Ways
from .steps import DECLARED, LayoutError, link, split, uncommented

CONTACT = 0.01
SLACK = 0.0015
DATA = ("part", "net", "pins")
WIDE = 8
# A missed limit outweighs a shorter way to another pin.
MISSED = 10
# How much farther a part may go to leave a declared way free.
ASIDE = 5
# Parts tried as the cause of a missed limit: how near and how many.
NEAR = 0.5
TRIED = 6
# Distances around the pins within which obstacles offer places.
REACHES = (3, 8, 20, 1000)
ROUND = 0.4
OPPOSITE_FACE = {"front": "back", "back": "front"}
OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


def fmt(value):
    return f"{value:.2f}".rstrip("0").rstrip(".") if abs(value) >= 0.005 else "0"


class Field:
    """Obstacle boxes in square bins."""

    SIZE = 4.0

    def __init__(self, obstacles, guards=()):
        self.guards = guards
        self.bins = {}
        for face, rows in obstacles.items():
            for box, _ in rows:
                for key in self.keys(face, box, 0):
                    self.bins.setdefault(key, []).append(box)

    def keys(self, face, box, reach):
        size = self.SIZE
        for i in range(math.floor((box[0] - reach) / size), math.floor((box[2] + reach) / size) + 1):
            for j in range(
                math.floor((box[1] - reach) / size),
                math.floor((box[3] + reach) / size) + 1,
            ):
                yield face, i, j

    def hit(self, face, box, reach):
        x, y, u, v = box
        x, y, u, v = x - reach, y - reach, u + reach, v + reach
        for key in self.keys(face, box, max(reach, 0)):
            for a, b, c, d in self.bins.get(key, ()):
                if a < u and x < c and b < v and y < d:
                    return True
        return False


def simple(boxes, limit=8):
    """The whole box first, then a few that show the shape in more detail."""
    if len(boxes) == 1:
        return boxes
    return [geo.merged(boxes), *boxes[:: math.ceil(len(boxes) / limit)]]


def outlines(rows):
    """Contact boxes of obstacles, the whole one and a few for each owner."""
    owners = {}
    for box, owner in rows:
        owners.setdefault(owner, []).append(box)
    return [(box, not index) for boxes in owners.values() for index, box in enumerate(simple(boxes, 24))]


def spread(value, axis, wants, pads, targets):
    """Distances along one axis of all pad pairs of a part moved by a value."""
    far = axis + 2
    return (
        [
            [max(0, b[axis] + value - t[far], t[axis] - (b[far] + value)) for b in mine for t in theirs]
            for mine, theirs, _ in wants
        ],
        [
            [
                (
                    max(0, b[axis] + value - t[far], t[axis] - (b[far] + value)),
                    c[axis] + value - o[axis],
                )
                for b, c in mine
                for t, o in theirs
            ]
            for mine, theirs in zip(pads, targets)
        ],
    )


def nearby(values, ideal, limit=80):
    """The coordinates closest to an ideal one, in a fixed order."""
    return sorted(values, key=lambda v: (min(abs(v - i) for i in ideal), v))[:limit]


def fmt3(value):
    return f"{value:.3f}".rstrip("0").rstrip(".")


def gathered(texts):
    """Say the same thing about several parts once."""
    groups = {}
    for text in dict.fromkeys(filter(None, texts)):
        ref, _, rest = text.partition(" ")
        groups.setdefault(rest, []).append(ref)
    many = {"has": "have", "stands": "stand", "is": "are", "was": "were"}
    rows = []
    for rest, refs in groups.items():
        verb, _, tail = rest.partition(" ")
        if refs[1:] and verb in many:
            rows.append(f"{', '.join(refs)} {many[verb]} {tail}")
        else:
            rows += [f"{ref} {rest}" for ref in refs]
    return ". ".join(rows)


class Several(LayoutError):
    """Problems of inner steps, each with its own line."""

    def __init__(self, problems):
        super().__init__("Steps inside the cell failed")
        self.problems = problems


def declared_pins(step):
    """Pins that a want, path or loop line names."""
    return step.args[:2] if step.verb == "want" else step.args[0]


def saved_parts(step):
    """Part table of a cell that was saved from another board."""
    out = {s.args[0]: {"footprint": s.args[1], "value": s.args[2], "pins": {}} for s in step.body if s.verb == "part"}
    for index, net in enumerate(s for s in step.body if s.verb == "net"):
        for key in net.args[0]:
            ref, _, pin = key.partition(".")
            if ref not in out:
                raise LayoutError(f"The saved cell has no part {ref}")
            out[ref]["pins"][pin] = f"saved {index}"
    return out


class Layout:
    """Poses of the placed parts and the rules for adding one more."""

    def __init__(self, board):
        self.board = board
        self.parts = board["parts"]
        self.shapes = geo.Shapes(self.parts)
        self.outline = board["outline"]
        self.frame = geo.merged(map(geo.bounds, self.outline))
        self.origin = self.frame[:2]
        self.walls = [edge for ring in self.outline for edge in geo.edges(ring)]
        self.areas = [(a["faces"], a["name"] or "keepout", geo.cover(a["ring"])) for a in board["areas"]]
        self.core = self.cores()
        self.poses = {}
        self.placed_by = {}
        self.overhang = {}
        self.failed = {}
        self.cells = {}
        self.links = {}
        self.reserved = set()
        self.ahead = {}
        self.limits = {}
        self.apart = []
        self.aways = {}
        self.distant = False
        # A new outline: parts of the source board may lie outside for the first time.
        self.resized = False
        self.rooms = {}
        self.derived = []
        self.kept = {}
        self.shifts = {}
        self.order = {}
        self.how = {}
        self.crowded = {}
        self.ways = Ways()
        self.reaches = REACHES
        self.gap = CONTACT
        self.margin = 0.0
        # Smallest distance of copper to the board edge in the project rules.
        self.edge = 0.0
        for ref, part in self.parts.items():
            if self.on_board(ref, part["pose"]):
                self.poses[ref] = tuple(part["pose"])
                self.placed_by[ref] = "board"
        self.nets = {}
        for ref, part in self.parts.items():
            for pad in part["shapes"]["front"]["pads"]:
                if pad["net"]:
                    self.nets.setdefault(pad["net"], set()).add((ref, pad["num"]))

    def on_board(self, ref, pose):
        a, b = self.shapes.placed(ref, pose)["box"], self.frame
        return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

    def bench(self):
        """An empty table without outline, to arrange a cell on."""
        other = copy.copy(self)
        other.outline = None
        other.origin = (0.0, 0.0)
        other.margin = 0.0
        other.areas = []
        other.ahead = {}
        other.poses, other.placed_by, other.overhang, other.failed = {}, {}, {}, {}
        other.derived = []
        other.kept = {}
        return other

    def clear(self):
        """Forget the poses of the source board, except those of locked parts."""
        keep = {r for r in self.poses if self.parts[r]["locked"]}
        self.poses = {r: p for r, p in self.poses.items() if r in keep}
        self.placed_by = {r: w for r, w in self.placed_by.items() if r in keep}

    # Lookups that explain what is wrong.

    def part(self, ref):
        if ref not in self.parts:
            raise LayoutError(f"Unknown part {ref}")
        return self.parts[ref]

    def pose(self, ref):
        self.part(ref)
        if ref not in self.poses:
            cause = f", its step failed at {self.failed[ref]}" if ref in self.failed else ""
            raise LayoutError(f"{ref} is not placed yet{cause}")
        return self.poses[ref]

    def pads(self, ref, number, pose=None):
        self.part(ref)
        pose = pose or (0, 0, 0, "front")
        found = self.shapes.pads(ref, number, pose)
        if not found and number.endswith("*"):
            # Any pad of the part on the net of this pad.
            net = self.pads(ref, number[:-1])[0]["net"]
            found = [p for p in self.shapes.placed(ref, pose)["pads"] if p["net"] == net]
            return found if net else []
        if not found:
            known = dict.fromkeys(p["num"] for p in self.parts[ref]["shapes"]["front"]["pads"] if p["num"])
            raise LayoutError(f"{ref} has no pad {number}. Pads: {', '.join(known)}")
        return found

    def net(self, ref, number):
        return self.pads(ref, number)[0]["net"]

    def check_nets(self, ref, links):
        for own, other, pin in links:
            mine, theirs = self.net(ref, own), self.net(other, pin)
            if mine == theirs and mine:
                continue
            fits = [p["num"] for p in self.parts[ref]["shapes"]["front"]["pads"] if p["net"] == theirs and theirs]
            hint = f". Pad {ref}.{fits[0]} is on that net" if fits else ""
            raise LayoutError(f"{ref}.{own} is on {mine or 'no net'}, {other}.{pin} is on {theirs or 'no net'}{hint}")

    # Legality.

    def cores(self):
        """Large boxes inside the outline, which settle most questions quickly."""
        ends = [p for a, b in self.walls if math.dist(a, b) > 1 for p in (a, b)]
        xs, ys = (sorted({round(p[i], 6) for p in ends})[:12] for i in (0, 1))
        rows = [
            (x, y, u, v)
            for x, u in itertools.combinations(xs, 2)
            for y, v in itertools.combinations(ys, 2)
            if not self.leaves((x + 1e-6, y + 1e-6, u - 1e-6, v - 1e-6))
        ]
        rows.sort(key=lambda b: (b[0] - b[2]) * (b[3] - b[1]))
        return rows[:6]

    def outside(self, box):
        """True when a box leaves the outline."""
        x, y, u, v = box
        for a, b, c, d in self.core:
            if a <= x and b <= y and u <= c and v <= d:
                return False
        return self.leaves(box)

    def leaves(self, box):
        x, y, u, v = box
        corners = [(x, y), (u, y), (u, v), (x, v)]
        if not all(geo.inside(p, self.outline) for p in corners):
            return True
        for a, b in self.walls:
            if max(a[0], b[0]) <= x or min(a[0], b[0]) >= u:
                continue
            if max(a[1], b[1]) <= y or min(a[1], b[1]) >= v:
                continue
            ring = [a, b, b]
            if geo.inside(a, [corners]) or any(geo.crossing(*ring[:2], *e) for e in geo.edges(corners)):
                return True
        return False

    def obstacles(self, skip):
        """Blocking boxes per face as (box, owner)."""
        out = {"front": [], "back": []}
        for ref, pose in self.standing(skip):
            for face, boxes in self.shapes.blocks(ref, pose).items():
                out[face] += [(b, ref) for b in boxes]
        for faces, name, boxes in self.areas:
            for face in faces:
                out[face] += [(b, name) for b in boxes]
        return out

    def blockers(self, ref, pose, obstacles, gap, overhang=0.0):
        """Everything that keeps a part from this pose."""
        found = set()
        reach = gap - SLACK
        for face, boxes in self.shapes.blocks(ref, pose).items():
            for x, y, u, v in boxes:
                for (a, b, c, d), owner in obstacles[face]:
                    if a < u + reach and x < c + reach and b < v + reach and y < d + reach:
                        found.add(owner)
        found |= self.guarded(ref, pose, self.guards({ref}))
        if self.outline is None:
            return found
        slack = self.inset(overhang) - SLACK
        for box in self.shapes.blocks(ref, pose)[pose[3]]:
            x, y, u, v = box
            grown = (x - slack, y - slack, u + slack, v + slack)
            if grown[0] < grown[2] and grown[1] < grown[3] and self.outside(grown):
                found.add("outline")
                break
        return found

    def guards(self, skip):
        """Pads that ask for more room to foreign copper than the rules.

        Rows of pad, its box, owner, boxes to avoid, distance and the nets that
        have to avoid it. Without nets every other net has to.
        """
        rows = []
        for ref, pose in self.standing(skip):
            if self.careful(ref):
                for pad in self.shapes.placed(ref, pose)["pads"]:
                    if pad.get("clearance"):
                        rows.append(self.guard(ref, pad, pad["clearance"], None))
        for ref in skip:
            rows += self.foreign(ref)
        return rows

    def guard(self, ref, pad, distance, nets):
        key = tuple(map(tuple, pad["shape"])), distance
        if key not in self.rooms:
            self.rooms[key] = geo.grown(pad["shape"], distance - SLACK)
        return pad, geo.bounds(pad["shape"]), ref, self.rooms[key], distance, nets

    def foreign(self, ref):
        """Pads of other domains that a part has to stay away from."""
        rows = []
        mine = {p["net"] for p in self.parts[ref]["shapes"]["front"]["pads"]}
        for one, two, distance, free in self.apart:
            for own, far in ((one, two), (two, one)):
                if ref in free or not mine & own or mine & far:
                    continue
                for other, pose in self.standing({ref, *free}):
                    for pad in self.shapes.placed(other, pose)["pads"]:
                        if pad["net"] in far:
                            rows.append(self.guard(other, pad, distance, own))
        return rows

    def careful(self, ref):
        pads = self.parts[ref]["shapes"]["front"]["pads"]
        return any(pad.get("clearance") for pad in pads)

    def guarded(self, ref, pose, guards):
        """Owners of such pads that a pose comes too close to."""
        found = set()
        x, y, angle, face = pose
        a, b, c, d = self.shapes.local(ref, angle % 360, face)["reach"]
        body = a + x, b + y, c + x, d + y
        guards = [g for g in guards if geo.box_gap(body, g[1]) < g[4]]
        if not guards:
            return found
        for pad in self.shapes.placed(ref, pose)["pads"]:
            x, y, u, v = geo.bounds(pad["shape"])
            for other, _, owner, room, _, nets in guards:
                if (
                    owner not in found
                    and set(pad["faces"]) & set(other["faces"])
                    and (pad["net"] in nets if nets else pad["net"] != other["net"] or not pad["net"])
                    and any(a < u and x < c and b < v and y < d for a, b, c, d in room)
                ):
                    found.add(owner)
        return found

    def standing(self, skip):
        """Placed parts, and those that a later step puts at fixed coordinates."""
        later = {r: p for r, p in self.ahead.items() if r not in self.placed_by}
        return [(ref, pose) for ref, pose in (self.poses | later).items() if ref not in skip]

    def free(self, ref, pose, field, gap, overhang=0.0):
        """The same test as blockers, but it stops at the first obstacle."""
        reach = gap - SLACK
        shapes = self.shapes.blocks(ref, pose)
        for face, boxes in shapes.items():
            for box in boxes:
                if field.hit(face, box, reach):
                    return False
        if field.guards and self.guarded(ref, pose, field.guards):
            return False
        if self.distant and self.crowding(ref, pose) > 0.001:
            return False
        if self.outline is None:
            return True
        slack = self.inset(overhang) - SLACK
        for x, y, u, v in shapes[pose[3]]:
            grown = (x - slack, y - slack, u + slack, v + slack)
            if grown[0] < grown[2] and grown[1] < grown[3] and self.outside(grown):
                return False
        return True

    def inset(self, overhang):
        """Distance to keep from the outline. Negative when a part reaches over."""
        return -overhang if overhang else self.margin

    def sites(
        self,
        ref,
        links,
        side=None,
        gap=None,
        rot=None,
        face="front",
        overhang=0.0,
        keep=1,
        obstacles=None,
    ):
        """Legal poses next to the linked pins, closest first.

        Returns rows of cost, pose and the parts that block a closer pose.
        """
        gap = max(self.gap if gap is None else gap, CONTACT)
        self.check_nets(ref, links)
        guards = self.guards({ref}) if obstacles is None else []
        if obstacles is None:
            obstacles = self.obstacles({ref})
        targets = [
            [(geo.bounds(p["shape"]), p["at"]) for p in self.pads(other, pin, self.pose(other)) if ref != other]
            for _, other, pin in links
        ]
        if not all(targets):
            raise LayoutError("A part cannot be placed by its own pads")
        device = self.shapes.placed(links[0][1], self.poses[links[0][1]])["box"]
        near = [box for boxes in targets for box, _ in boxes]
        blocks = self.ways.watch(self, ref)
        field = Field(obstacles, guards)
        rows = []
        for angle in [rot] if rot is not None else [0, 90, 180, 270]:
            local = self.shapes.local(ref, angle % 360, face)
            pads = [
                [(geo.bounds(p["shape"]), p["at"]) for p in local["pads"] if p["num"] == own] for own, _, _ in links
            ]

            bounds = self.bounded(ref, angle, face)

            def cost(x, y, pads=pads, bounds=bounds):
                total = 0
                for mine, theirs, limit in bounds:
                    gap, own, other = min(
                        (geo.box_gap((b[0] + x, b[1] + y, b[2] + x, b[3] + y), t), i, j)
                        for i, (b, _) in enumerate(mine)
                        for j, (t, _) in enumerate(theirs)
                    )
                    if limit - ROUND < gap <= limit:
                        # Rounded pad corners are farther apart than their boxes.
                        shape = geo.moved(mine[own][1], x, y)
                        gap = geo.nearest(shape, theirs[other][1])[0]
                    total += MISSED * max(0, gap - limit)
                for index, (mine, theirs) in enumerate(zip(pads, targets)):
                    best = min(
                        geo.box_gap((b[0] + x, b[1] + y, b[2] + x, b[3] + y), t)
                        + 0.05 * math.hypot(c[0] + x - o[0], c[1] + y - o[1])
                        for b, c in mine
                        for t, o in theirs
                    )
                    total += best * (1 if index else 1.2)
                return total

            def grid(xs, ys, pads=pads, bounds=bounds):
                """cost without exact shapes for every x and y, term by term."""
                wants = [([b for b, _ in mine], [t for t, _ in theirs], limit) for mine, theirs, limit in bounds]
                columns = [spread(x, 0, wants, pads, targets) for x in xs]
                lines = [spread(y, 1, wants, pads, targets) for y in ys]
                hypot = math.hypot
                for x, (wide, across) in zip(xs, columns):
                    for y, (high, down) in zip(ys, lines):
                        total = 0
                        for one, two, (_, _, limit) in zip(wide, high, wants):
                            over = min(map(hypot, one, two)) - limit
                            if over > 0:
                                total += MISSED * over
                        weight = 1.2
                        for one, two in zip(across, down):
                            total += weight * min(hypot(a, b) + 0.05 * hypot(c, d) for (a, c), (b, d) in zip(one, two))
                            weight = 1
                        yield total, x, y

            box = local["box"]
            limits = {
                "left": lambda x, y, b=box: b[2] + x <= device[0] - gap + SLACK,
                "right": lambda x, y, b=box: b[0] + x >= device[2] + gap - SLACK,
                "top": lambda x, y, b=box: b[3] + y <= device[1] - gap + SLACK,
                "bottom": lambda x, y, b=box: b[1] + y >= device[3] + gap - SLACK,
                None: lambda x, y: True,
            }
            rows += self.scan(
                ref,
                angle,
                face,
                local,
                pads,
                targets,
                cost,
                grid,
                limits[side],
                obstacles,
                field,
                near,
                device,
                gap,
                overhang,
                blocks,
            )
        rows.sort(key=lambda row: (round(row[0], 4), row[1]))
        if rows and not self.distant and self.crowding(ref, rows[0][1]) > 0.01:
            # Look again with the distances as obstacles. Limits of pads win.
            strict = copy.copy(self)
            strict.distant = True
            far = strict.sites(ref, links, side, gap, rot, face, overhang, keep, obstacles)
            if far and self.excess(ref, far[0][1]) <= self.excess(ref, rows[0][1]) + 0.001:
                return far
        if blocks and rows and blocks(rows[0][1]):
            rows = self.aside(ref, rows, blocks)
        chosen = []
        for value, pose in rows:
            if all(math.hypot(pose[0] - q[0], pose[1] - q[1]) > 0.5 or pose[2] != q[2] for _, q in chosen):
                chosen.append((value, pose))
            if len(chosen) == keep:
                break
        return chosen

    def crowding(self, ref, pose):
        """Sum of what a pose misses of the declared away distances to placed parts."""
        if ref not in self.aways:
            return 0.0
        box = self.shapes.placed(ref, pose)["box"]
        return sum(
            max(0.0, limit - geo.box_gap(box, self.shapes.placed(other, self.poses[other])["box"]))
            for other, limit in self.aways[ref].items()
            if other in self.poses
        )

    def excess(self, ref, pose):
        """Sum of what a pose misses of the declared limits to placed parts."""
        return sum(
            max(
                0,
                geo.pad_gap(self.pads(ref, own, pose), self.pads(other, pin, self.poses[other]))[0] - limit,
            )
            for own, other, pin, limit in self.limits.get(ref, ())
            if other in self.poses and other != ref
        )

    def reason(self, ref, pose, *search):
        """Why a pads step misses a limit, seen when the part is placed."""
        alone, taken = self.closer(ref, *search)
        least = self.excess(ref, alone) if alone else 0
        if least > 0.02 and (not taken or least > self.excess(ref, pose) - 0.1):
            return (
                f"Even without other parts {ref} cannot come closer this way. "
                "Try other pads, side or gap, or check the limit"
            )
        if not taken:
            return ""
        # Room of parts with coordinates is kept from the start, so order is no help.
        still = [r for r in taken if r in self.ahead or r not in self.parts or self.anchored(r)]
        free = [r for r in taken if r not in still]
        text = f"The closer place of {ref} is taken by {', '.join(taken)}"
        if free:
            text += f". Place {ref} before {' and '.join(free)}"
        if still:
            text += f". Order does not move {' and '.join(still)}"
        if least > 0.02:
            text += f". Even there {ref} misses the limit by {least:.2f} mm"
        if gains := self.decisive(ref, pose, alone, *search):
            told = " or ".join(f"{r} ({gain:.2f} mm)" for gain, r in gains)
            text += f". It would come closer without {told}"
        return text

    def decisive(self, ref, pose, alone, links, *search):
        """Single parts whose absence brings a part closer, with the gain."""
        now = self.excess(ref, pose)
        device = {other for _, other, _ in links}
        spots = [self.shapes.placed(ref, p)["box"] for p in (pose, alone)]
        around = geo.merged(spots)
        every = self.obstacles({ref})
        near = sorted(
            (geo.box_gap(self.shapes.placed(other, at)["box"], spots[1]), other)
            for other, at in self.standing({ref, *device})
            if geo.box_gap(self.shapes.placed(other, at)["box"], around) < NEAR
        )
        side, gap, rot, face = search
        # Only places close by matter, so the long search is left out.
        quick = copy.copy(self)
        quick.reaches = REACHES[:1]
        gains = []
        for _, other in near[:TRIED]:
            rest = {f: [r for r in rows if r[1] != other] for f, rows in every.items()}
            found = quick.sites(ref, links, side, gap, rot, face, obstacles=rest)
            gain = now - self.excess(ref, found[0][1]) if found else 0
            if gain > 0.1:
                gains.append((round(gain, 2), other))
        return sorted(gains, key=lambda row: (-row[0], row[1]))[:2]

    def anchored(self, ref):
        """Why a part does not look for a place itself, or an empty text."""
        where = self.placed_by.get(ref, "board")
        if where == "board":
            return f"{ref} stands on the source board"
        if ref in self.kept:
            return f"{ref} is held by {self.kept[ref][1].file}"
        if self.how.get(ref) == "row":
            return f"{ref} stands in a row"
        return "" if self.how.get(ref) == "pads" else f"{ref} has fixed coordinates"

    def why_far(self, one, two):
        """Cause of a missed limit between two parts."""
        fixed = [self.anchored(ref) for ref in (one, two)]
        if all(fixed):
            return gathered(fixed)
        # The one placed last had the choice.
        late = max((r for r, f in zip((one, two), fixed) if not f), key=self.order.get)
        return self.crowded.get(late, "")

    def why(self, refs, ends):
        """Causes of all parts in a declared way."""
        return gathered(self.why_blocked(ref, ends) for ref in refs)

    def why_blocked(self, ref, ends):
        """Cause of a part in a declared way between two others."""
        if ref in ends:
            return ""
        if fixed := self.anchored(ref):
            return fixed
        later = [e for e in ends if self.order.get(e, -1) > self.order[ref] and e not in self.ahead]
        if later:
            return f"{ref} was placed before {' and '.join(later)}. Place {ref} after"
        return f"{ref} found no other place within {ASIDE} mm that keeps its limits"

    def aside(self, ref, rows, blocks):
        """Put places first that leave declared ways free and miss no more limits."""
        value, pose = rows[0]
        most, taken = self.excess(ref, pose) + 0.001, len(blocks(pose))
        better = [
            (len(names), row)
            for row in rows
            if row[0] <= value + ASIDE and len(names := blocks(row[1])) < taken and self.excess(ref, row[1]) <= most
        ]
        better = [row for _, row in sorted(better, key=lambda pair: pair[0])]
        return better + [row for row in rows if row not in better]

    def bounded(self, ref, angle, face):
        """Declared largest gaps between this part and placed ones."""
        rows = []
        for own, other, pin, limit in self.limits.get(ref, ()):
            if other in self.poses and other != ref:
                mine = [(geo.bounds(p["shape"]), p["shape"]) for p in self.pads(ref, own, (0, 0, angle, face))]
                pads = self.pads(other, pin, self.poses[other])
                theirs = [(geo.bounds(p["shape"]), p["shape"]) for p in pads]
                if mine and theirs:
                    rows.append((mine, theirs, limit - 0.02))
        return rows

    def scan(
        self,
        ref,
        angle,
        face,
        local,
        pads,
        targets,
        cost,
        grid,
        allowed,
        obstacles,
        field,
        near,
        device,
        gap,
        overhang,
        blocks=None,
    ):
        """Contact positions around the obstacles, then a short descent."""
        ideal = [
            (o[0] - c[0], o[1] - c[1]) for mine, theirs in zip(pads, targets) for _, c in mine for _, o in theirs[:4]
        ]
        middle = tuple(sum(p[i] for p in ideal) / len(ideal) for i in (0, 1))
        own = local["blocks"]
        inner = self.inset(overhang)
        solid = [(device, face, True)] + [
            (box, f, whole) for f, boxes in obstacles.items() for box, whole in outlines(boxes)
        ]
        for reach in self.reaches:
            # Whole boxes always count, the finer lines of slanted shapes only
            # when they are close.
            main = [{middle[i], *(p[i] for p in ideal)} for i in (0, 1)]
            fine = [set(), set()]
            for box, f, whole in solid:
                if all(geo.box_gap(box, n) > reach for n in near):
                    continue
                for index, (x, y, u, v) in enumerate(simple(own[f] or own[face])):
                    xs, ys = main if whole and not index else fine
                    xs |= {box[0] - u - gap, box[2] - x + gap}
                    ys |= {box[1] - v - gap, box[3] - y + gap}
            for x, y, u, v in simple(own[face]) if self.outline else ():
                main[0] |= {self.frame[0] - x + inner, self.frame[2] - u - inner}
                main[1] |= {self.frame[1] - y + inner, self.frame[3] - v - inner}
            xs, ys = (sorted(main[i] | set(nearby(fine[i], [p[i] for p in ideal]))) for i in (0, 1))
            # Only the best few are needed, so a heap beats sorting them all.
            spots = [row for row in grid(xs, ys) if allowed(row[1], row[2])]
            heapq.heapify(spots)
            found, enough = [], 40
            while spots:
                value, x, y = heapq.heappop(spots)
                if found and value > found[0][0] + 6:
                    break
                pose = (round(x, 4), round(y, 4), float(angle % 360), face)
                if self.free(ref, pose, field, gap, overhang):
                    found.append((value, pose))
                    # A place in a declared way is only a last resort.
                    enough -= not (blocks and blocks(pose))
                    if not enough:
                        break
            found = sorted((cost(*pose[:2]), pose) for _, pose in found)
            # With every place in a declared way look a little farther.
            narrow = blocks and reach < 8 and enough == 40
            if found and not narrow and (found[0][0] < reach or reach == self.reaches[-1]):
                best = self.descend(ref, found[0], cost, allowed, field, gap, overhang)
                return [best, *found[1:]]
        return []

    def descend(self, ref, start, cost, allowed, field, gap, overhang):
        value, pose = start
        for step in (0.4, 0.1, 0.05, 0.02):
            better = True
            while better:
                better = False
                for dx, dy in ((step, 0), (-step, 0), (0, step), (0, -step)):
                    x, y = round(pose[0] + dx, 4), round(pose[1] + dy, 4)
                    trial = (x, y, *pose[2:])
                    new = cost(x, y)
                    if new < value - 1e-6 and allowed(x, y) and self.free(ref, trial, field, gap, overhang):
                        value, pose, better = new, trial, True
        return value, pose

    def closer(self, ref, links, side=None, gap=None, rot=None, face="front"):
        """The best pose if only the device were there, and what is in its way."""
        gap = max(self.gap if gap is None else gap, CONTACT)
        every = self.obstacles({ref})
        device = links[0][1]
        only = {f: [row for row in rows if row[1] == device] for f, rows in every.items()}
        open_air = copy.copy(self)
        open_air.outline = None
        open_air.ways = Ways()
        open_air.aways = {}
        best = open_air.sites(ref, links, side, gap, rot, face, obstacles=only)
        if not best:
            return None, []
        return best[0][1], sorted(self.blockers(ref, best[0][1], every, gap))

    def query(
        self,
        ref,
        links,
        side=None,
        gap=None,
        rot=None,
        face=None,
        count=5,
        without=(),
    ):
        """Legal places for a part near the given pins, closest first."""
        self.part(ref)
        for other in without:
            self.pose(other)
            if other in {o for _, o, _ in links}:
                raise LayoutError(f"{other} has the pins, it cannot be left out")
        for other in without:
            self.poses.pop(other)
            self.ahead.pop(other, None)
        for _, other, _ in links:
            self.pose(other)
        if not face:
            faces = self.pads(*links[0][1:], self.pose(links[0][1]))[0]["faces"]
            face = faces[0] if len(faces) == 1 else "front"
        self.poses.pop(ref, None)
        ideal, blocked = self.closer(ref, links, side, gap, rot, face)
        if ideal and (blocks := self.ways.watch(self, ref)):
            blocked += [f"way {name}" for name in blocks(ideal)]

        def row(pose):
            x, y, angle, face = self.relative(pose)
            gaps = {}
            for own, other, pin in links:
                mine = self.pads(ref, own, pose)
                theirs = self.pads(other, pin, self.poses[other])
                gaps[f"{ref}.{own} {other}.{pin}"] = round(geo.pad_gap(mine, theirs)[0], 3)
            back = " back" if face == "back" else ""
            return {
                "step": f"place {ref} at {fmt3(x)} {fmt3(y)} rot {fmt3(angle)}{back}",
                "gaps": gaps,
            }

        found = self.sites(ref, links, side, gap, rot, face, keep=count)
        return {
            "sites": [row(pose) for _, pose in found],
            "without_other_parts": row(ideal) | {"blocked_by": blocked} if ideal else None,
        }

    # Steps.

    def run(self, steps):
        """Apply all steps. Return one record per step that was not possible."""
        for step in steps:
            if step.verb == "margin":
                self.margin = step.args[0]
            saved = any(inner.verb == "part" for inner in step.body)
            for inner in [step, *(() if saved else step.body)]:
                self.reserved.update(self.named(inner))
                self.heed(inner)
        domains = {}
        for step in steps:
            if step.verb == "domain":
                domains.setdefault(step.args[0], set()).update(step.args[1])
        for step in steps:
            if step.verb == "apart" and domains.keys() >= set(step.args[:2]):
                one, two = (domains[name] for name in step.args[:2])
                free = set(step.opts.get("except", []))
                self.apart.append((one, two, step.args[2], free))
        problems = self.hold(steps)
        self.look_ahead(steps)
        problems += self.apply(steps)
        for ref, (_, step) in self.kept.items():
            if self.placed_by.get(ref, "board") == "board" and ref not in self.failed:
                error = f"No step places {ref}. Write place instead of keep"
                problems.append({"at": step.where, "step": step.text, "error": error})
        for name, cell in self.cells.items():
            if not cell["used"]:
                problems.append(
                    {
                        "at": cell["step"].where,
                        "step": cell["step"].text,
                        "error": f"The cell needs: put {name} at X Y",
                    }
                )
        return problems

    def hold(self, steps):
        """Note the poses of kept parts. The last line for a part counts."""
        problems = []
        for step in steps:
            if step.verb != "keep":
                continue
            ref = step.args[0]
            try:
                if self.part(ref)["locked"]:
                    raise LayoutError(f"{ref} is locked on the source board")
                pose = self.fixed_pose(step)
            except LayoutError as exc:
                problems.append({"at": step.where, "step": step.text, "error": str(exc)})
                continue
            self.ahead[ref] = pose
            self.kept[ref] = pose, step
        return problems

    def held(self, ref, pose):
        """Refuse a new place in the file for a part that is kept."""
        if ref not in self.kept or self.kept[ref][1].opts.get("after"):
            return
        old, step = self.kept[ref]
        turn = (old[2] - pose[2]) % 360
        if math.dist(old[:2], pose[:2]) > 0.01 or min(turn, 360 - turn) > 0.01 or old[3] != pose[3]:
            x, y = self.relative(old)[:2]
            raise LayoutError(f"{ref} is kept at {fmt3(x)} {fmt3(y)} by {step.where}. Delete that line to move it")

    def heed(self, step):
        """Let the search know a declared limit or way."""
        if step.verb == "want":
            self.limit(step)
        elif step.verb in ("path", "loop"):
            self.ways.add(step)
        elif step.verb == "away":
            for one, two in itertools.product(step.args[1], step.opts["from"]):
                for ref, other in ((one, two), (two, one)):
                    if one != two:
                        known = self.aways.setdefault(ref, {})
                        known[other] = max(known.get(other, 0), step.args[0])

    def limit(self, step):
        """Let the search know a wanted gap from both ends."""
        first, second = (key.split(".", 1) for key in step.args[:2])
        if first[0] in self.parts and second[0] in self.parts:
            for (ref, own), (other, pin) in ((first, second), (second, first)):
                numbers = {p["num"] for p in self.parts[other]["shapes"]["front"]["pads"]}
                if pin.rstrip("*") in numbers:
                    row = own, other, pin, step.args[2]
                    self.limits.setdefault(ref, []).append(row)

    def look_ahead(self, steps):
        """Keep room for parts that later steps put at fixed coordinates."""
        for step in steps:
            if step.verb == "grid":
                try:
                    for ref, pose in self.grid_poses(step).items():
                        self.ahead.setdefault(ref, pose)
                except LayoutError:
                    pass
                continue
            fixed = step.verb == "place" and all(isinstance(v, float) for v in step.opts.get("at", [None]))
            if fixed and step.args[0] in self.parts:
                try:
                    self.ahead.setdefault(step.args[0], self.fixed_pose(step))
                except LayoutError:
                    continue

    def apply(self, steps):
        problems = []
        for step in steps:
            handler = getattr(self, "do_" + step.verb, None)
            if not handler:
                continue
            try:
                handler(step)
            except Several as exc:
                problems += exc.problems
            except LayoutError as exc:
                problems.append({"at": step.where, "step": step.text, "error": str(exc)})
                for ref in self.named(step):
                    self.failed.setdefault(ref, step.where)
        return problems

    @staticmethod
    def named(step):
        if step.verb == "place":
            return step.args[:1]
        return step.args[0] if step.verb in ("row", "grid") else []

    def do_start(self, step):
        if any(where != "board" for where in self.placed_by.values()):
            raise LayoutError("start belongs before the first placed part")
        if step.args[0] == "empty":
            self.clear()

    def do_gap(self, step):
        self.gap = max(CONTACT, step.args[0])

    def set(self, ref, pose, step):
        if ref in self.kept:
            pose = self.kept[ref][0]
        x, y, angle, face = pose
        self.poses[ref] = (round(x, 4), round(y, 4), float(angle % 360), face)
        self.placed_by[ref] = step.where
        if step.verb not in ("put", "repeat") or ref not in self.how:
            # Parts of a cell keep the cause of their own step.
            self.order[ref] = len(self.order)
            self.how[ref] = "pads" if "pads" in step.opts else step.verb
        self.overhang[ref] = step.opts.get("overhang", 0.0)

    def once(self, refs):
        for ref in refs:
            self.part(ref)
            if self.placed_by.get(ref, "board") != "board":
                raise LayoutError(f"{ref} is already placed at {self.placed_by[ref]}")
            if self.parts[ref]["locked"]:
                raise LayoutError(f"{ref} is locked on the source board")

    def do_place(self, step):
        ref, opts = step.args[0], step.opts
        self.once([ref])
        if "pads" in opts:
            self.check_nets(ref, opts["links"])
            if ref in self.kept:
                self.set(ref, self.kept[ref][0], step)
                self.links[ref] = opts["links"]
                return
            face = self.face(step, opts["links"][0][1:])
            rot = self.turn(ref, opts.get("rot"), face)
            side = opts.get("side")
            if side == "pins":
                # A repeated step goes where the pins are on this device.
                _, other, pin = opts["links"][0]
                self.pose(other)
                side = cells.pin_side(self, other, pin)
            found = self.sites(
                ref,
                opts["links"],
                side,
                opts.get("gap"),
                rot,
                face,
                opts.get("overhang", 0.0),
            )
            if not found:
                size = self.shapes.local(ref, 0, face)["box"]
                _, taken = self.closer(ref, opts["links"], side, opts.get("gap"), rot, face)
                hint = f". The closest one is taken by {', '.join(taken)}" * bool(taken)
                raise LayoutError(
                    f"No free place for {ref}, {fmt(size[2] - size[0])} x "
                    f"{fmt(size[3] - size[1])} mm, near {step.opts['pads'][0]}{hint}"
                )
            pose = found[0][1]
            if self.excess(ref, pose) > 0.02:
                self.crowded[ref] = self.reason(ref, pose, opts["links"], side, opts.get("gap"), rot, face)
            self.set(ref, pose, step)
            self.links[ref] = opts["links"]
            return
        pose = self.fixed_pose(step)
        self.set(ref, pose, step)
        if all(isinstance(value, float) for value in opts["at"]):
            self.held(ref, pose)

    def face(self, step, pin=None):
        """The named face, or the one on which the neighbor can be reached."""
        for name in ("back", "front"):
            if step.opts.get(name):
                return name
        if pin:
            faces = self.pads(*pin, self.pose(pin[0]))[0]["faces"]
            return faces[0] if len(faces) == 1 else "front"
        return "front"

    def turn(self, ref, rot, face):
        """Rotation in degrees. PIN:SIDE asks for a side of the board."""
        if not isinstance(rot, tuple):
            return rot
        pin, side = rot
        self.pads(ref, pin)
        for angle in (0.0, 90.0, 180.0, 270.0):
            if cells.side_at(self, ref, pin, (0, 0, angle, face)) == side:
                return angle
        raise LayoutError(f"{ref}.{pin} is not at the rim of the part")

    def fixed_pose(self, step):
        """Pose of a step with coordinates or a board edge."""
        ref, opts = step.args[0], step.opts
        face = self.face(step)
        rot = self.turn(ref, opts.get("rot"), face)
        if rot is None and "edge" in opts:
            rot = self.facing(ref, opts["edge"], face)
        angle = rot or 0.0
        x0, y0 = self.origin
        if "edge" not in opts:
            x, y = (
                value if isinstance(value, float) else self.aligned(ref, value, i, angle, face)
                for i, value in enumerate(opts["at"])
            )
            if opts.get("center"):
                a, b, c, d = self.shapes.local(ref, angle % 360, face)["box"]
                x, y = x - (a + c) / 2, y - (b + d) / 2
            return x0 + x, y0 + y, angle, face
        side, along = opts["edge"], opts["at"][0]
        box = self.shapes.local(ref, angle % 360, face)["box"]
        inset = self.inset(opts.get("overhang", 0.0)) + opts.get("gap", 0.0)
        if "gap" in opts and "overhang" not in opts:
            inset = opts["gap"]
        if isinstance(along, float):
            x = x0 + along - (box[0] + box[2]) / 2
            y = y0 + along - (box[1] + box[3]) / 2
        else:
            axis = 1 if side in ("left", "right") else 0
            x = y = self.aligned(ref, along, axis, angle, face) + self.origin[axis]
        x = {
            "left": self.frame[0] + inset - box[0],
            "right": self.frame[2] - inset - box[2],
        }.get(side, x)
        y = {
            "top": self.frame[1] + inset - box[1],
            "bottom": self.frame[3] - inset - box[3],
        }.get(side, y)
        return x, y, angle, face

    def aligned(self, ref, text, axis, angle, face):
        """Origin coordinate that puts an own pad level with a placed pin."""
        own, other, pin = link(ref, text)
        target = self.pads(other, pin, self.pose(other))[0]["at"][axis]
        mine = self.pads(ref, own, (0.0, 0.0, angle, face))[0]["at"][axis]
        return target - mine - self.origin[axis]

    def front(self, ref, face="front"):
        """Side of a drilled part that reaches farthest beyond its pads."""
        local = self.shapes.local(ref, 0, face)
        pads = [p for p in local["pads"] if p["num"]]
        if not pads:
            return None
        inner, box = geo.merged(geo.bounds(p["shape"]) for p in pads), local["box"]
        free = {
            "left": inner[0] - box[0],
            "right": box[2] - inner[2],
            "top": inner[1] - box[1],
            "bottom": box[3] - inner[3],
        }
        side = max(free, key=free.get)
        return side if free[side] - free[OPPOSITE[side]] > 0.8 else None

    def front_now(self, ref, pose):
        """The open side after the rotation of the part."""
        turns = ("bottom", "right", "top", "left")
        index = turns.index(self.front(ref, pose[3]))
        return turns[(index + round(pose[2] / 90)) % 4]

    def opening(self, ref):
        """Side to which a placed connector opens, else that of the nearest board edge."""
        pose = self.poses[ref]
        if self.front(ref, pose[3]):
            return self.front_now(ref, pose)
        box, (x, y, u, v) = self.shapes.placed(ref, pose)["box"], self.frame
        far = {"left": box[0] - x, "right": u - box[2], "top": box[1] - y, "bottom": v - box[3]}
        return min(far, key=far.get)

    def facing(self, ref, side, face):
        """Rotation that turns the open side of a connector to a board edge."""
        front = self.front(ref, face)
        if not front:
            return 0.0
        turns = ("bottom", "right", "top", "left")
        return float((turns.index(side) - turns.index(front)) % 4 * 90)

    def shared_pin(self, ref, other):
        """Pin on a net of another part. The net with the fewest pads tells most."""
        theirs = {p["net"] for p in self.parts[other]["shapes"]["front"]["pads"]}
        pins = {}
        for pad in self.parts[ref]["shapes"]["front"]["pads"]:
            if pad["num"] and pad["net"] and pad["net"] in theirs:
                pins.setdefault(pad["net"], pad["num"])
        if not pins:
            raise LayoutError(f"{ref} shares no net with {other}")
        nets = sorted(pins, key=lambda n: len(self.nets[n]))
        if len(nets) > 1 and len(self.nets[nets[0]]) == len(self.nets[nets[1]]):
            raise LayoutError(
                f"{ref} meets {other} on {nets[0]} and {nets[1]}. Place it in a row "
                f"of its own with rot PIN:SIDE, for example rot {pins[nets[0]]}:SIDE"
            )
        return pins[nets[0]]

    def do_row(self, step):
        refs, opts = step.args[0], step.opts
        self.once(refs)
        if len(set(refs)) < len(refs):
            raise LayoutError("A part is named twice")
        other, side = opts["beside"]
        if other in refs:
            raise LayoutError(f"{other} cannot stand beside itself")
        base = self.shapes.placed(other, self.pose(other))["box"]
        face = self.pose(other)[3]
        face = self.face(step) if opts.keys() & {"back", "front"} else face
        angle = opts.get("rot", 0.0)
        gap = opts.get("gap", self.gap)
        if face == self.pose(other)[3]:
            gap = max(gap, CONTACT)
        spacing = max(opts.get("spacing", self.gap), CONTACT)
        axis = 1 if side in ("left", "right") else 0
        extra = opts.get("turned", ())
        if opts.get("inward"):
            angles = [self.turn(r, (self.shared_pin(r, other), OPPOSITE[side]), face) for r in refs]
        else:
            angles = [self.turn(r, angle, face) + 180 * (r in extra) for r in refs]
        boxes = [self.shapes.local(r, a % 360, face)["box"] for r, a in zip(refs, angles)]
        length = sum(b[axis + 2] - b[axis] for b in boxes) + spacing * (len(refs) - 1)
        at = {
            "start": base[axis],
            "center": (base[axis] + base[axis + 2] - length) / 2,
            "end": base[axis + 2] - length,
        }.get(opts.get("align", "center"))
        rows = list(zip(refs, boxes, angles))
        starts = None
        if opts.get("align") == "pins":
            starts, rows = self.at_pins(rows, other, side, axis, face, spacing)
        for index, (ref, box, angle) in enumerate(rows):
            at = starts[index] if starts else at
            spot = [0.0, 0.0]
            spot[axis] = at - box[axis]
            spot[1 - axis] = {
                "left": base[0] - gap - box[2],
                "right": base[2] + gap - box[0],
                "top": base[1] - gap - box[3],
                "bottom": base[3] + gap - box[1],
            }[side]
            self.set(ref, (*spot, angle, face), step)
            at += box[axis + 2] - box[axis] + spacing

    def at_pins(self, rows, other, side, axis, face, spacing):
        """Order parts by the pins they share with a device and set each level with its pin.

        Parts that need more room than their pins leave are pushed apart evenly.
        """
        pose, used, wishes = self.pose(other), {}, []
        for ref, box, angle in rows:
            own = self.shared_pin(ref, other)
            net = self.net(ref, own)
            pads = [p for p in self.shapes.placed(other, pose)["pads"] if p["net"] == net]
            near = [p for p in pads if cells.side_at(self, other, p["num"], pose) == side] or pads
            spots = sorted({round(p["at"][axis], 4) for p in near})
            # Several parts on one net take its pins one after the other.
            index = used[net] = used.get(net, -1) + 1
            mine = self.pads(ref, own, (0.0, 0.0, angle, face))[0]["at"][axis]
            wishes.append((spots[index % len(spots)] - mine + box[axis], (ref, box, angle)))
        wishes.sort(key=lambda row: row[0])
        groups, before = [], 0.0
        for start, (_, box, _) in wishes:
            groups.append([start - before, 1])
            before += box[axis + 2] - box[axis] + spacing
            while len(groups) > 1 and groups[-2][0] > groups[-1][0]:
                (a, m), (b, n) = groups[-2:]
                groups[-2:] = [[(a * m + b * n) / (m + n), m + n]]
        shifts = [value for value, count in groups for _ in range(count)]
        starts, before = [], 0.0
        for shift, (_, (_, box, _)) in zip(shifts, wishes):
            starts.append(shift + before)
            before += box[axis + 2] - box[axis] + spacing
        return starts, [row for _, row in wishes]

    # Cells.

    def grid_poses(self, step):
        refs, opts = step.args[0], step.opts
        for index, ref in enumerate(refs):
            self.part(ref)
            if ref in refs[:index]:
                raise LayoutError(f"{ref} is named twice")
        face, angle = self.face(step), opts.get("rot", 0.0)
        columns = int(opts["columns"])
        boxes = [self.shapes.local(r, angle % 360, face)["box"] for r in refs]
        # Room to each side of the origin that the largest part needs.
        gap = max(self.gap, CONTACT)
        whole = geo.merged(boxes)
        pitch = opts.get("pitch") or [
            whole[2] - whole[0] + gap,
            whole[3] - whole[1] + gap,
        ]
        dx, dy = pitch[0], pitch[-1]
        x, y = (o + v for o, v in zip(self.origin, opts["at"]))
        return {ref: (x + dx * (i % columns), y + dy * (i // columns), angle, face) for i, ref in enumerate(refs)}

    def do_grid(self, step):
        self.once(step.args[0])
        poses = self.grid_poses(step)
        for ref, pose in poses.items():
            self.set(ref, pose, step)
        for ref, pose in poses.items():
            self.held(ref, pose)

    def middle(self, ref, axis):
        box = self.shapes.placed(ref, self.poses[ref])["box"]
        return (box[axis] + box[axis + 2]) / 2

    def do_align(self, step):
        """Bring parts to one line, each only where nothing gets worse."""
        opts = step.opts
        axis, target = 0 if "x" in opts else 1, opts.get("to")
        refs = [r for r in step.args[0] if r != target]
        for index, ref in enumerate(refs):
            if ref in refs[:index]:
                raise LayoutError(f"{ref} is named twice")
            self.pose(ref)
            if self.parts[ref]["locked"]:
                raise LayoutError(f"{ref} is locked on the source board")
        if target:
            self.pose(target)
        if len(refs) + bool(target) < 2:
            raise LayoutError("align needs at least two parts")
        # A place that was kept after this step lies on the line already.
        done = self.contained(refs, step)
        still = [target] if target else [r for r in refs if r in done]
        loose = [r for r in refs if r not in done]
        if not loose:
            return
        before = {r: self.poses[r] for r in loose}
        lines = dict.fromkeys(round(self.middle(r, axis), 4) for r in still or loose)
        tries = []
        for line in lines:
            poses, causes = self.lined_up(before, axis, line)
            far = sum(math.dist(poses[r][:2], before[r][:2]) for r in loose)
            tries.append((len(causes), round(far, 4), line, poses, causes))
        *_, line, poses, causes = min(tries, key=lambda row: row[:3])
        self.poses |= poses
        for ref in loose:
            if poses[ref] != before[ref]:
                where = self.placed_by[ref]
                self.placed_by[ref] = step.where if where == "board" else f"{where}, aligned at {step.where}"
        if causes:
            at = fmt3(line - self.origin[axis])
            told = "; ".join(f"{ref} {cause}" for ref, cause in causes.items())
            raise LayoutError(f"Not all parts reach {'xy'[axis]} {at}: {told}")

    def lined_up(self, before, axis, line):
        """Poses on a line. Parts for which something gets worse go back."""
        poses, causes = {}, {}
        for ref, pose in before.items():
            moved = list(pose)
            moved[axis] = round(pose[axis] + line - self.middle(ref, axis), 4)
            poses[ref] = tuple(moved)
        old = {ref: self.standing_of(ref) for ref in before}
        present = self.poses
        try:
            self.poses = present | poses
            again = True
            while again:
                again = False
                for ref in before:
                    if ref in causes or poses[ref] == before[ref]:
                        continue
                    cause = self.worse(ref, poses[ref], *old[ref])
                    if cause:
                        causes[ref], again = cause, True
                        poses[ref] = self.poses[ref] = before[ref]
        finally:
            self.poses = present
        return poses, causes

    def standing_of(self, ref):
        """What a placed part spoils already, to compare a new pose with."""
        pose, watch = self.poses[ref], self.ways.watch(self, ref)
        return (
            self.blockers(ref, pose, self.obstacles({ref}), CONTACT),
            self.excess(ref, pose),
            self.crowding(ref, pose),
            set(watch(pose) if watch else ()),
        )

    def worse(self, ref, pose, blockers, excess, crowding, ways):
        """What a new pose of a placed part would spoil, as words, or None."""
        over = self.overhang.get(ref, 0.0)
        found = self.blockers(ref, pose, self.obstacles({ref}), CONTACT, over)
        if new := sorted(found - blockers):
            return f"would meet {', '.join(new)}"
        more = self.excess(ref, pose)
        if more > excess + 0.001:
            return f"would miss its limits by {fmt(more)} mm"
        if self.crowding(ref, pose) > crowding + 0.001:
            return "would come too close to a part that an away line names"
        watch = self.ways.watch(self, ref)
        if watch and (new := sorted(set(watch(pose)) - ways)):
            return f"would block the way {new[0]}"
        return None

    def contained(self, refs, step):
        """Parts whose kept place was taken after this move or align step."""
        text = " ".join(uncommented(step.text).split())
        done = set()
        for ref in refs:
            earlier = self.shifts.setdefault(ref, [])
            if ref in self.kept:
                known = self.kept[ref][1].opts.get("after", [])
                if known.count(text) > earlier.count(text):
                    done.add(ref)
            earlier.append(text)
        return done

    def do_move(self, step):
        """Shift placed parts as one body. Either all of them move or none."""
        refs = step.args[0]
        for index, ref in enumerate(refs):
            if ref in refs[:index]:
                raise LayoutError(f"{ref} is named twice")
            self.pose(ref)
            if self.parts[ref]["locked"]:
                raise LayoutError(f"{ref} is locked on the source board")
        (dx, dy), turn = step.opts["by"], step.opts.get("rot", 0.0)
        done = self.contained(refs, step)
        if turn and refs[0] in done and len(done) < len(refs):
            raise LayoutError(
                f"The kept place of {refs[0]} includes this turn already, that of "
                f"{next(r for r in refs if r not in done)} does not. "
                "Keep all parts of a turned move or none"
            )
        if step.opts.get("fit"):
            share = self.reach_of([r for r in refs if r not in done], dx, dy)
            dx, dy = dx * share, dy * share
        x0, y0 = self.poses[refs[0]][:2]
        for ref in refs:
            if ref in done:
                continue
            x, y, angle, face = self.poses[ref]
            u, v = geo.turned([(x - x0, y - y0)], turn)[0]
            self.poses[ref] = (
                round(x0 + u + dx, 4),
                round(y0 + v + dy, 4),
                float((angle + turn) % 360),
                face,
            )
            before = self.placed_by[ref]
            self.placed_by[ref] = step.where if before == "board" else f"{before}, moved at {step.where}"

    def reach_of(self, refs, dx, dy, pace=0.05):
        """Share of a shift that a group can make before something gets worse."""
        if not refs:
            return 0.0
        before = {r: self.poses[r] for r in refs}
        old = {r: self.standing_of(r) for r in refs}
        count = max(1, math.ceil(math.hypot(dx, dy) / pace))
        share, cause = 0.0, None
        for i in range(1, count + 1):
            part = i / count
            self.poses |= {
                r: (round(p[0] + dx * part, 4), round(p[1] + dy * part, 4), *p[2:]) for r, p in before.items()
            }
            cause = next((f"{r} {why}" for r in refs if (why := self.worse(r, self.poses[r], *old[r]))), None)
            if cause:
                break
            share = part
        self.poses |= before
        if not share:
            raise LayoutError(f"No room to move: {cause}")
        return share

    def do_cell(self, step):
        name = step.args[0]
        if name in self.cells:
            raise LayoutError(f"Cell {name} exists at {self.cells[name]['step'].where}")
        body = [s for s in step.body if s.verb not in DATA]
        first = next((s for s in body if s.verb in ("place", "row")), None)
        if not first:
            raise LayoutError("The cell places no part")
        cell = {"step": step, "body": body, "gap": self.gap}
        cell["free"] = "at" in first.opts
        cell["sides"] = {(s.args[0], pin): s.args[1] for s in step.body if s.verb == "pins" for pin in s.args[2]}
        saved = len(body) < len(step.body)
        problems = []
        if not saved:
            body, problems = self.usable(body, cell["free"])
            cell["body"] = body
        refs = cell["refs"] = cells.placed_refs(body)
        outer = cells.used_refs(body)
        if not refs or cell["free"] and refs[0] != first.args[0]:
            raise Several(problems)
        if cell["free"] and outer:
            raise LayoutError(f"The cell starts at its own origin and cannot use {outer[0]}")
        if not cell["free"] and not outer:
            raise LayoutError("Start the cell with place REF at 0 0, or use pins of a placed part")
        cell["anchor"] = refs[0] if cell["free"] else None
        cell["outer"] = outer
        if saved:
            # It names parts of another board.
            cell["parts"] = saved_parts(step)
            if absent := [r for r in [*outer, *refs] if r not in cell["parts"]]:
                raise LayoutError(f"The saved cell has no part line for {absent[0]}")
            cell["used"] = True
            self.cells[name] = cell
            return
        place, before = self.bench() if cell["free"] else self, self.gap
        cell["parts"] = cells.table(self, [*outer, *refs])
        problems += place.apply(body)
        self.gap = before
        cell["poses"] = {r: place.poses[r] for r in refs if r in place.placed_by}
        for ref in [*outer, *refs]:
            if ref in place.poses:
                for pin in cell["parts"][ref]["pins"]:
                    side = cells.pin_side(place, ref, pin)
                    cell["sides"][ref, pin] = side
        cell["used"] = not cell["free"]
        self.cells[name] = cell
        self.derived += [s for s in body if s.verb in DECLARED]
        self.finish(problems, place)

    def usable(self, body, free):
        """Steps of a cell whose parts exist and are not placed elsewhere."""
        out, problems = [], []
        for step in body:
            try:
                if step.verb in ("place", "row"):
                    self.once(self.named(step))
                    if not free and "at" in step.opts:
                        raise LayoutError("A cell next to a placed device cannot use coordinates")
                for other in cells.used_refs([step]):
                    self.part(other)
                out.append(step)
            except LayoutError as exc:
                problems.append({"at": step.where, "step": step.text, "error": str(exc)})
        return out, problems

    def finish(self, problems, place):
        """Raise the problems of inner steps with their own lines."""
        if place is not self:
            self.failed |= {r: w for r, w in place.failed.items() if r not in self.poses}
        if problems:
            raise Several(problems)

    def cell(self, name):
        if name not in self.cells:
            known = ", ".join(self.cells) or "none"
            raise LayoutError(f"Unknown cell {name}. Defined: {known}")
        return self.cells[name]

    def do_put(self, step):
        cell = self.cell(step.args[0])
        if not cell["free"] or "poses" not in cell:
            raise LayoutError("This cell stands next to a placed device or is a saved one")
        if cell["used"]:
            raise LayoutError("The cell is already on the board. Use repeat")
        self.once(cell["poses"])
        cell["used"] = True
        self.drop(cell["poses"], step, {})

    def drop(self, poses, step, lines):
        """Turn local poses as a whole and move them to the board."""
        turn = step.opts.get("rot", 0.0)
        x0, y0 = self.origin
        x, y = step.opts["at"]
        first = None
        face = "back" if step.opts.get("back") else "front" if step.opts.get("front") else None
        if face and poses and next(iter(poses.values()))[3] != face:
            poses = {ref: self.flipped(ref, pose) for ref, pose in poses.items()}
        for ref, (a, b, angle, face) in poses.items():
            u, v = geo.turned([(a, b)], turn)[0]
            pose = (x0 + x + u, y0 + y + v, angle + turn, face)
            self.set(ref, pose, step)
            if ref in lines:
                self.placed_by[ref] = lines[ref]
            if first is None:
                first = ref, pose
        if first:
            self.held(*first)

    def flipped(self, ref, pose):
        """A local pose turned over to the other face, left and right exchanged."""
        x, y, angle, face = pose
        front, back = (self.parts[ref]["shapes"][f]["pads"] for f in ("front", "back"))

        def miss(turn):
            pairs = zip(front, back)
            return sum(math.dist((-p["at"][0], p["at"][1]), geo.turned([q["at"]], turn)[0]) for p, q in pairs)

        # KiCad turns a part by half when it flips it. Its two shapes tell.
        return -x, y, (min((0.0, 180.0), key=miss) - angle) % 360, OPPOSITE_FACE[face]

    def do_repeat(self, step):
        cell, opts, pins = self.cell(step.args[0]), step.opts, None
        axis = opts.get("mirror")
        device = opts.get("for") or opts["about"]
        parts = cells.table(self, self.parts)
        if cell["free"]:
            if "at" not in opts:
                raise LayoutError("Give the place of the repeated cell: at X Y")
            anchor = cell["anchor"]
            self.once([device])
        else:
            if opts.keys() & {"back", "front"}:
                raise LayoutError(f"The cell follows the face of {device}. back and front belong to at X Y")
            if "at" in opts:
                raise LayoutError(f"The cell follows its device. Place {device} first")
            outer = cell["outer"]
            anchor = opts.get("about") if opts.get("about") in outer else outer[0]
            self.pose(device)
        self.part(device)
        theirs, ours = parts[device], cell["parts"][anchor]
        if theirs["footprint"] != ours["footprint"]:
            raise LayoutError(f"{device} has another footprint than {anchor}: {theirs['footprint']}")
        if "about" in opts:
            pins = cells.opposite_pins(self, device, axis)
        own = set(cell["refs"]) if "poses" in cell else set()
        taken = {r for r, where in self.placed_by.items() if where != "board"}
        taken |= {r for r, part in self.parts.items() if part["locked"]}
        taken |= self.reserved | own
        match = cells.Match(cell["parts"], parts, taken)
        match.wide = {n for n, pads in self.nets.items() if len(pads) > WIDE}
        match.outer = set(cell["outer"])
        match.standing = set(self.poses)
        match.bind(anchor, device, pins)
        for old, new in opts["swap"]:
            self.part(new)
            if old not in cell["parts"]:
                raise LayoutError(f"{old} is not in the cell")
            if old in match.outer:
                self.pose(new)
            else:
                self.once([new])
            fit = match.fits(old, new, named=True)
            match.bind(old, new, fit[1] if fit else None)
        rest = match.solve()
        place = self.bench() if cell["free"] else self
        before = place.gap
        place.gap = cell["gap"]
        problems = [
            {
                "at": step.where,
                "step": step.text,
                "error": f"No counterpart for {old} of the cell"
                + (f". Name one with swap {old}:NEW, for example {', '.join(new)}" if new else ""),
            }
            for old, new in rest.items()
        ]
        # The search has to know all limits before it places the first part.
        for inner in sorted(cell["body"], key=lambda s: s.verb not in DECLARED):
            names = place.named(inner)
            if inner.verb in DECLARED:
                names = [split(key)[0] for key in declared_pins(inner)]
            lost = [r for r in names if r in rest]
            if lost and (inner.verb != "row" or len(lost) == len(names)):
                continue
            try:
                new = cells.translated(inner, match, axis, step.where, cell["sides"])
            except LayoutError as exc:
                problems.append({"at": step.where, "step": inner.text, "error": str(exc)})
                continue
            if new.verb in DECLARED:
                self.derived.append(new)
                self.heed(new)
            else:
                problems += place.apply([new])
        place.gap = before
        if cell["free"]:
            self.drop(place.poses, step, place.placed_by)
        self.finish(problems, place)

    # Reports.

    def relative(self, pose):
        x, y, angle, face = pose
        return [round(x - self.origin[0], 3), round(y - self.origin[1], 3), angle, face]

    def gaps(self):
        """Measured pad gaps of every part placed by its pads, widest first."""
        rows = []
        for ref, links in self.links.items():
            for own, other, pin in links:
                if ref in self.poses and other in self.poses:
                    gap = geo.pad_gap(
                        self.pads(ref, own, self.poses[ref]),
                        self.pads(other, pin, self.poses[other]),
                    )[0]
                    rows.append([f"{ref}.{own}", f"{other}.{pin}", round(gap, 3)])
        return sorted(rows, key=lambda row: -row[2])

    def device(self, ref, rot=None, face=None):
        """Pins, sizes and connected parts of one part."""
        part = self.part(ref)
        pose = self.poses.get(ref)
        if rot is not None or face:
            # A question about another rotation is not about the present place.
            pose = None
        shown = pose or (0.0, 0.0, float(rot or 0), face or "front")
        data = self.shapes.placed(ref, shown)
        base = self.origin if pose else (0, 0)
        box = data["box"]
        pins = {}
        for pad in data["pads"]:
            if not pad["num"]:
                continue
            row = pins.setdefault(
                pad["num"],
                {
                    "pin": pad["num"],
                    "name": pad["name"],
                    "net": pad["net"],
                    "at": [],
                    "side": "",
                },
            )
            x, y = pad["at"]
            row["at"].append([round(x - base[0], 3), round(y - base[1], 3)])
            row["side"] = cells.side_at(self, ref, pad["num"], shown)
        nets = {}
        for name in dict.fromkeys(p["net"] for p in pins.values() if p["net"]):
            pads = sorted(self.nets[name])
            others = [f"{r}.{n}" for r, n in pads if r != ref]
            nets[name] = others[:12] + ([f"and {len(others) - 12} more"] if len(others) > 12 else [])
        return {
            "ref": ref,
            "value": part["value"],
            "footprint": part["footprint"],
            "placed": self.relative(pose) if pose else None,
            "step": self.placed_by.get(ref),
            "courtyard": [round(c - base[i % 2], 3) for i, c in enumerate(box)],
            "courtyard_drawn": part["shapes"]["front"]["drawn"],
            "open_side": self.front(ref) and self.front_now(ref, shown),
            "size": [round(box[2] - box[0], 3), round(box[3] - box[1], 3)],
            "pins": list(pins.values()),
            "nets": nets,
        }

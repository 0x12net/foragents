"""Draw a layout with its findings as one SVG. No KiCad needed here."""

import math
import re
from collections import Counter
from html import escape

from . import geometry as geo
from .check import shown
from .geometry import tree
from .needs import RETURN, SUPPLY

GROUND = "#59636e"
GROUNDS = (GROUND, "#8a6a52", "#4d7d74", "#7b6690")
SUPPLIES = (
    "#e08a00",
    "#8a4fb0",
    "#2e9150",
    "#9a5b2c",
    "#c2a000",
    "#b0578f",
    "#1f8a8a",
    "#e07a6a",
    "#7a8b2a",
    "#5b5fc7",
)
PAIR = ("#0067b1", "#42a5e8")
NEUTRAL = "#aab4be"
RED = "#d3202a"
BACK = "#6a5acd"
MOVED = "#c2410c"
TINTS = ("#fff1cc", "#dcebfb", "#e0f3dc", "#f3e0f1", "#e8e4da")
WIDE = 0.61  # Mean width of a character in font sizes.
AROUND = 6
FONT = 'font-family="DejaVu Sans, Arial, sans-serif"'


def cut(a, b):
    """Area that two boxes share."""
    left, right = max(a[0], b[0]), min(a[2], b[2])
    if right <= left:
        return 0
    top, bottom = max(a[1], b[1]), min(a[3], b[3])
    return (right - left) * (bottom - top) if bottom > top else 0


def step_of(size, count):
    """A round distance that divides a length into about count parts."""
    for value in (0.5, 1, 2, 5, 10, 20, 50, 100):
        if size / value <= count:
            return value
    return 200


class Picture:
    def __init__(self, layout, steps, report, crop, pixels, face=None, former=None):
        self.former = former or {}
        self.face = face
        self.layout = layout
        self.report = report
        self.crop = crop
        x0, y0, x1, y1 = layout.frame
        self.origin = x0, y0
        self.parts = {
            ref: seen
            for ref, pose in layout.poses.items()
            if (seen := one_face(layout.shapes.placed(ref, pose), pose[3], face))
        }
        if crop:
            a, b, c, d = layout.shapes.placed(crop, layout.pose(crop))["box"]
            view = a - AROUND, b - AROUND, c + AROUND, d + AROUND
        else:
            limit = max(x1 - x0, y1 - y0) / 4
            around = (x0 - limit, y0 - limit, x1 + limit, y1 + limit)
            boxes = [p["box"] for p in self.parts.values()]
            view = geo.merged([layout.frame, *(b for b in boxes if geo.box_gap(b, around) == 0)])
            view = view[0] - 1, view[1] - 1, view[2] + 1, view[3] + 1
        self.view = view
        self.left, self.top, self.foot = 38, 26, 84
        self.pixels = pixels
        size = view[2] - view[0], view[3] - view[1]
        self.scale = min(
            (pixels - self.left - 8) / size[0],
            (pixels - self.top - self.foot) / size[1],
        )
        self.width = max(760, self.left + 8 + size[0] * self.scale)
        self.height = self.top + self.foot + size[1] * self.scale
        self.window = (
            self.left,
            self.top,
            self.left + size[0] * self.scale,
            self.top + size[1] * self.scale,
        )
        self.taken = []
        self.under, self.over, self.names, self.rulers = [], [], [], []
        self.nets(steps)

    # Coordinates.

    def at(self, x, y):
        return (
            self.left + (x - self.view[0]) * self.scale,
            self.top + (y - self.view[1]) * self.scale,
        )

    def spot(self, point):
        """Pixels of a point that a finding gives from the board corner."""
        return self.at(point[0] + self.origin[0], point[1] + self.origin[1])

    def box(self, box):
        return (*self.at(*box[:2]), *self.at(*box[2:]))

    def ring(self, points):
        return "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in points) + "Z"

    def path(self, rings):
        return "".join(self.ring([self.at(*p) for p in r]) for r in rings)

    def seen(self, box):
        return cut(box, self.window) > 0

    # Nets.

    def nets(self, steps):
        count = Counter(pad["net"] for p in self.parts.values() for pad in p["pads"] if pad["net"])
        self.colors, self.kinds = {}, {}
        for step in steps:
            if step.verb == "pair":
                for net, color in zip(step.args, PAIR):
                    if net not in count:
                        continue
                    self.colors[net] = color
                    self.kinds[net] = "pair"
        supplies = grounds = 0
        # By name, so that a net keeps its color from run to run.
        for net in sorted(self.layout.nets):
            if net in self.colors:
                continue
            last = net.rsplit("/", 1)[-1]
            if RETURN.search(last):
                self.colors[net] = GROUNDS[grounds % len(GROUNDS)]
                self.kinds[net] = "ground"
                grounds += 1
            elif SUPPLY.search(last) and len(self.layout.nets[net]) > 1:
                self.colors[net] = SUPPLIES[supplies % len(SUPPLIES)]
                self.kinds[net] = "supply"
                supplies += 1
        self.domains = {}
        for step in steps:
            if step.verb == "domain":
                self.domains.setdefault(step.args[0], set()).update(step.args[1])

    # Text.

    def text(self, x, y, words, size, color="#1c2329", turn=0, halo=True, bold=False):
        """Text around a center."""
        style = f'font-size="{size:.1f}" text-anchor="middle"'
        if bold:
            style += ' font-weight="bold"'
        if turn:
            style += f' transform="rotate({turn} {x:.1f} {y:.1f})"'
        where = f'x="{x:.1f}" y="{y + size * 0.36:.1f}"'
        words = escape(words)
        if halo:
            self.names.append(
                f'<text {where} {style} stroke="#fff" stroke-width="{size / 4:.1f}" '
                f'stroke-linejoin="round" stroke-opacity=".85" fill="#fff">{words}</text>'
            )
        self.names.append(f'<text {where} {style} fill="{color}">{words}</text>')

    @staticmethod
    def extent(x, y, words, size, turn=0):
        w, h = len(words) * size * WIDE / 2, size * 0.55
        w, h = (h, w) if turn else (w, h)
        return x - w, y - h, x + w, y + h

    # Layers.

    def draw(self):
        self.board()
        self.tints()
        self.grid()
        for face in ("back", "front"):
            for ref, part in self.parts.items():
                if self.layout.poses[ref][3] == face:
                    self.part(ref, part, face)
        self.ways()
        self.shifts()
        self.lines()
        self.marks()
        if self.crop:
            self.net_names()
        self.references()
        return self.page()

    def board(self):
        self.outline = self.path(self.layout.outline)
        self.under.append(f'<path d="{self.outline}" fill="#fff" fill-rule="evenodd"/>')
        for zone in self.layout.board["areas"]:
            self.under.append(
                f'<path d="{self.path([zone["ring"]])}" fill="#f6d5d5" stroke="#c98" stroke-dasharray="3 3"/>'
            )

    def tints(self):
        """Color the board by the closest pad of a domain."""
        if len(self.domains) < 2:
            return
        names = list(self.domains)
        of = {net: i for i, name in enumerate(names) for net in self.domains[name]}
        seeds = {
            (*self.at(*pad["at"]), of[pad["net"]])
            for part in self.parts.values()
            for pad in part["pads"]
            if pad["net"] in of
        }
        if not seeds:
            return
        left, top, right, bottom = self.window
        step = max(right - left, bottom - top) / 110
        columns = math.ceil((right - left) / step)
        rows = math.ceil((bottom - top) / step)
        cells = []
        for row in range(rows):
            y = top + (row + 0.5) * step
            # Distances only differ in x along a row.
            near = [[(px, (py - y) ** 2) for px, py, i in seeds if i == k] for k in range(len(names))]
            cells.append(
                [
                    [min(((px - x) ** 2 + dy for px, dy in some), default=1e12) ** 0.5 for some in near]
                    for x in (left + (c + 0.5) * step for c in range(columns))
                ]
            )
        owner = [[row.index(min(row)) for row in line] for line in cells]

        def turn(r, c, s, d):
            """Where the border runs between two neighbor cells."""
            i, j = owner[r][c], owner[s][d]
            u = cells[r][c][j] - cells[r][c][i]
            v = cells[s][d][i] - cells[s][d][j]
            t = 0.5 + (u / (u + v) if u + v else 0.5)
            return left + (c + 0.5 * (s > r) + t * (d > c)) * step, top + (r + 0.5 * (d > c) + t * (s > r)) * step

        shapes, border = {}, []
        for r, row in enumerate(owner):
            y, start, x = top + r * step, 0, left
            for c in range(1, columns + 1):
                if c < columns and row[c] == row[start]:
                    continue
                end = turn(r, c - 1, r, c)[0] if c < columns else right
                shapes.setdefault(row[start], []).append(f"M{x:.1f} {y:.1f}H{end:.1f}V{y + step + 0.3:.1f}H{x:.1f}z")
                start, x = c, end
        for r in range(rows - 1):
            for c in range(columns - 1):
                around = [(r, c), (r, c + 1), (r + 1, c + 1), (r + 1, c)]
                spots = [
                    turn(*min(p, q), *max(p, q)) for p, q in geo.edges(around) if owner[p[0]][p[1]] != owner[q[0]][q[1]]
                ]
                border += [
                    f"M{a[0]:.1f} {a[1]:.1f}L{b[0]:.1f} {b[1]:.1f}"
                    for a, b in zip(spots, spots[1:] if len(spots) != 4 else spots[1::2])
                ]
        self.under.append('<g clip-path="url(#board)">')
        for i, parts in shapes.items():
            color = TINTS[i % len(TINTS)]
            self.under.append(f'<path d="{"".join(parts)}" fill="{color}"/>')
        self.under.append(
            f'<path d="{"".join(border)}" stroke="#5b6b2f" stroke-width="2.5" fill="none" stroke-linecap="round"/></g>'
        )

    def grid(self):
        left, top, right, bottom = self.window
        size = max(self.view[2] - self.view[0], self.view[3] - self.view[1])
        step = step_of(size, 24)
        label = step_of(size, 14)
        faint = []
        for axis in (0, 1):
            low, high = (self.view[i] - self.origin[axis] for i in (axis, axis + 2))
            for i in range(math.ceil(low / step), math.floor(high / step) + 1):
                value = i * step
                x, y = self.spot((value, value))
                faint.append(f"M{x:.1f} {top}V{bottom:.1f}" if axis == 0 else f"M{left} {y:.1f}H{right:.1f}")
                if value % label:
                    continue
                where = (x, top - 9) if axis == 0 else (left - 14, y)
                self.rulers.append(
                    f'<text x="{where[0]:.1f}" y="{where[1] + 4:.1f}" font-size="12" '
                    f'text-anchor="middle" fill="#48525c">{value:g}</text>'
                )
        self.under.append(
            f'<path d="{"".join(faint)}" stroke="#8b98a5" stroke-opacity=".28" stroke-width=".7" fill="none"/>'
        )
        self.under.append(f'<path d="{self.outline}" fill="none" stroke="#1c2329" stroke-width="2"/>')

    def part(self, ref, part, face):
        box = self.box(part["box"])
        if not self.seen(box):
            return
        if not part["courts"]:
            for pad in part["pads"]:
                self.pad(pad, "front", False)
            return
        rings = part["courts"].get(face) or next(iter(part["courts"].values()))
        color = BACK if face == "back" else "#75828e"
        dash = ' stroke-dasharray="5 3"' if face == "back" else ""
        self.under.append(
            f'<path d="{self.path(rings)}" fill="{color}" fill-opacity=".07" stroke="{color}" stroke-width="1"{dash}/>'
        )
        local = self.layout.parts[ref]["shapes"][face].get("body")
        x, y, angle, _ = self.layout.poses[ref]
        if local:
            a, b, c, d = local
            body = geo.turned([(a, b), (c, b), (c, d), (a, d)], angle)
            self.under.append(
                f'<path d="{self.path([geo.moved(body, x, y)])}" fill="#fff" '
                f'fill-opacity=".75" stroke="{color}" stroke-width=".6"{dash}/>'
            )
        pads = part["pads"]
        first = next((p for p in pads if p["num"] in ("1", "A1")), None)
        for pad in pads:
            self.pad(pad, face, pad is first)
        if first and len({p["num"] for p in pads}) > 2:
            fx, fy = self.at(*first["at"])
            corner = min(
                (self.at(*c) for ring in rings for c in ring),
                key=lambda c: math.dist(c, (fx, fy)),
            )
            away = math.dist(corner, (fx, fy)) or 1
            r = min(4, max(2.5, self.scale * 0.2))
            cx, cy = (c + (f - c) * min(1, 1.8 * r / away) for c, f in zip(corner, (fx, fy)))
            self.under.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="#1c2329"/>')

    def pad(self, pad, face, first):
        color = self.colors.get(pad["net"], NEUTRAL)
        box = self.box(geo.bounds(pad["shape"]))
        if not self.seen(box):
            return
        edge = ' stroke="#1c2329" stroke-width="1.2"' if first else ""
        faded = ' fill-opacity=".45"' if face == "back" else ""
        empty = not pad["copper"] or not pad["net"]
        look = 'fill="#fff" stroke="#8b98a5" stroke-width="1"' if empty else f'fill="{color}"{edge}{faded}'
        self.under.append(f'<path d="{self.path([pad["shape"]])}" {look}/>')
        size = min(box[2] - box[0], box[3] - box[1])
        x, y = self.at(*pad["at"])
        if pad["hole"]:
            self.under.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{size * 0.27:.1f}" fill="#fff"/>')
        font = min(size * 0.62, 15, (box[2] - box[0]) / (len(pad["num"]) or 1) / WIDE)
        if font >= 7 and pad["num"] and (self.crop or self.scale > 30):
            y = y - self.shift(pad, box) if self.crop else y
            ink = "#1c2329" if empty or pad["hole"] or color == NEUTRAL else "#fff"
            self.text(x, y, pad["num"], font, ink, halo=False)

    def shift(self, pad, box):
        """Room for the net name below the pin number."""
        fits = self.inner_name(pad, box)
        return (box[3] - box[1]) * 0.2 if fits else 0

    def inner_name(self, pad, box):
        """Font size of a net name inside its own pad, or nothing."""
        if not pad["net"] or pad["hole"]:
            return None
        size = min((box[2] - box[0]) / len(short(pad["net"])) / WIDE, 13)
        return size if size >= 8 and box[3] - box[1] > 30 else None

    def ways(self):
        """Declared current paths in the color of their net, loops as a dashed ring."""
        for row in [*self.report["paths"], *self.report["loops"]]:
            for net, ring in row["bands"]:
                self.under.append(
                    f'<path d="{self.ring([self.spot(p) for p in ring])}" '
                    f'fill="{self.colors.get(net, NEUTRAL)}" fill-opacity=".45"/>'
                )
            if "ring" in row:
                self.under.append(
                    f'<path d="{self.ring([self.spot(p) for p in row["ring"]])}" '
                    'fill="none" stroke="#a03070" stroke-width="1.6" '
                    'stroke-dasharray="7 4"/>'
                )

    def shifts(self):
        """Former places of parts as dashed outlines with a line to the new ones."""
        for ref, pose in self.former.items():
            part = self.layout.shapes.placed(ref, pose)
            rings = part["courts"].get(pose[3]) or []
            now = self.layout.poses.get(ref)
            if self.face and self.face not in {pose[3], (now or pose)[3]}:
                continue
            self.over.append(
                f'<path d="{self.path(rings)}" fill="{MOVED}" fill-opacity=".12" '
                f'stroke="{MOVED}" stroke-width="1.4" stroke-dasharray="5 3"/>'
            )
            if now:
                a, b, c, d = part["box"]
                e, f, g, h = self.layout.shapes.placed(ref, now)["box"]
                x, y = self.at((a + c) / 2, (b + d) / 2)
                u, v = self.at((e + g) / 2, (f + h) / 2)
                self.over.append(
                    f'<path d="M{x:.1f} {y:.1f}L{u:.1f} {v:.1f}" '
                    f'stroke="{MOVED}" stroke-width="2"/>'
                    f'<circle cx="{u:.1f}" cy="{v:.1f}" r="3.5" fill="{MOVED}"/>'
                )

    def lines(self):
        """Faint connections of small signal nets."""
        ends = {}
        for part in self.parts.values():
            for pad in part["pads"]:
                if pad["net"] and self.kinds.get(pad["net"], "pair") == "pair":
                    ends.setdefault(pad["net"], []).append(tuple(pad["at"]))
        for net, points in ends.items():
            pair = self.kinds.get(net)
            if len(points) > (8 if pair else 3):
                continue
            for a, b in tree(list(dict.fromkeys(points))):
                (x, y), (u, v) = self.at(*a), self.at(*b)
                look = (
                    f'stroke="{self.colors[net]}" stroke-width="1.6"'
                    if pair
                    else 'stroke="#5d7285" stroke-opacity=".5" stroke-width=".9"'
                )
                self.under.append(f'<path d="M{x:.1f} {y:.1f}L{u:.1f} {v:.1f}" {look}/>')

    def marks(self):
        rows = [
            f
            for f in shown(self.report["findings"])
            if "spot" in f and (not f["refs"] or self.parts.keys() & set(f["refs"]))
        ]
        anchors, framed = [], set()
        for row in rows:
            points = [self.spot(p) for p in row.get("line", [])]
            if row["kind"] in ("pair_path", "path"):
                self.over.append(
                    f'<path d="{self.ring(points)}" fill="{RED}" fill-opacity=".06" '
                    f'stroke="{RED}" stroke-width=".8" stroke-dasharray="4 3"/>'
                )
            elif points:
                ways = [points[i : i + 2] for i in range(0, len(points), 2)]
                d = "".join(f"M{a[0]:.1f} {a[1]:.1f}L{b[0]:.1f} {b[1]:.1f}" for a, b in ways)
                self.over.append(f'<path d="{d}" stroke="{RED}" stroke-width="2.2" fill="none"/>')
            if row["kind"] not in ("gap", "pair_order", "loop"):
                for ref in sorted(set(row["refs"]) - framed):
                    framed.add(ref)
                    face = self.layout.poses[ref][3]
                    courts = self.parts.get(ref, {}).get("courts")
                    if not courts:
                        continue
                    rings = courts.get(face) or next(iter(courts.values()))
                    self.over.append(
                        f'<path d="{self.path(rings)}" fill="{RED}" fill-opacity=".05" '
                        f'stroke="{RED}" stroke-width="1.8"/>'
                    )
            spot = self.spot(row["spot"])
            if self.seen((spot[0] - 1, spot[1] - 1, spot[0] + 1, spot[1] + 1)):
                anchors.append((row["n"], spot))
        for number, (x, y) in anchors:
            self.marker(number, x, y)

    def marker(self, number, x, y):
        """A numbered badge next to its fault."""
        r = 9 if number < 100 else 11
        best = None
        for away in (0, 20, 32, 46):
            for turn in range(8 if away else 1):
                u = x + away * math.cos(turn * math.pi / 4 + 0.4)
                v = y + away * math.sin(turn * math.pi / 4 + 0.4)
                box = u - r, v - r, u + r, v + r
                if cut(box, self.window) < (2 * r) ** 2 - 1:
                    continue
                clash = sum(cut(box, t) for t in self.taken)
                if best is None or clash < best[0]:
                    best = clash, u, v, box
            if best and not best[0]:
                break
        if not best:
            return
        _, u, v, box = best
        self.taken.append(box)
        self.over.append(
            f'<path d="M{x:.1f} {y:.1f}L{u:.1f} {v:.1f}" stroke="{RED}"/>'
            f'<circle cx="{u:.1f}" cy="{v:.1f}" r="{r}" fill="{RED}" stroke="#fff"/>'
        )
        self.text(u, v, str(number), 11, "#fff", halo=False, bold=True)

    def net_names(self):
        """Nets of all visible pads, inside the pad or next to it."""
        for ref, part in sorted(self.parts.items(), key=lambda r: r[0] != self.crop):
            face = self.layout.poses[ref][3]
            seen = set()
            for pad in part["pads"]:
                box = self.box(geo.bounds(pad["shape"]))
                if not pad["net"] or not self.seen(box) or pad["num"] in seen:
                    continue
                seen.add(pad["num"])
                x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                name = short(pad["net"])
                if size := self.inner_name(pad, box):
                    y += (box[3] - box[1]) * 0.22
                    dark = self.colors.get(pad["net"], NEUTRAL) == NEUTRAL
                    dark = dark or face == "back"
                    ink = "#1c2329" if dark else "#fff"
                    self.text(x, y, name, size, ink, halo=False)
                    continue
                self.beside(part, box, name)

    def beside(self, part, box, name):
        """Write a net name along the line from the part center through a pad."""
        size = 11
        middle = self.box(part["box"])
        mx, my = (middle[0] + middle[2]) / 2, (middle[1] + middle[3]) / 2
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        half = len(name) * size * WIDE / 2 + 3
        w, h = (box[2] - box[0]) / 2, (box[3] - box[1]) / 2
        flat = [
            (x + w + half, y, 0),
            (x - w - half, y, 0),
        ]
        tall = [(x, y + h + half, -90), (x, y - h - half, -90)]
        rows = flat if w > h else tall if h > w * 1.2 else flat + tall
        # Towards the body first, since the outside belongs to the neighbors.
        rows = sorted(rows, key=lambda p: math.dist(p[:2], (mx, my)))
        rows += [(x, y, 0 if w >= h else -90)]
        best = None
        for order, (u, v, turn) in enumerate(rows):
            extent = self.extent(u, v, name, size, turn)
            clash = sum(cut(extent, t) for t in self.taken) + order
            if best is None or clash < best[0]:
                best = clash, u, v, turn, extent
        clash, u, v, turn, extent = best
        if clash > 60:
            return
        self.taken.append(extent)
        self.text(u, v, name, size, "#33424f", turn)

    def references(self):
        """Names inside their part, or beside it with the least collision."""
        boxes = {r: self.box(p["box"]) for r, p in self.parts.items()}
        boxes = {r: b for r, b in boxes.items() if self.seen(b)}
        pads = {r: [self.box(geo.bounds(p["shape"])) for p in self.parts[r]["pads"]] for r in boxes}
        small = 11 if self.scale > 14 else 9.5
        for ref in sorted(boxes, key=lambda r: -cut(boxes[r], boxes[r])):
            a, b, c, d = boxes[ref]
            x, y, w, h = (a + c) / 2, (b + d) / 2, c - a, d - b
            size = min(18, max(small, min(w, h) * 0.3))
            choices = []
            for turn, length, depth in ((0, w, h), (-90, h, w)):
                fit = min(size, length / len(ref) / WIDE)
                if fit < small or depth < small * 0.9:
                    continue
                away = [i / 20 for i in range(-8, 9) if i]
                for dx, dy in [
                    (0, 0),
                    *((0, i) for i in away),
                    *((i, 0) for i in away),
                ]:
                    extent = self.extent(x + dx * w, y + dy * h, ref, fit, turn)
                    if cut(extent, (a - 1, b - 1, c + 1, d + 1)) < 0.98 * cut(extent, extent):
                        continue
                    cost = sum(cut(extent, p) for p in pads[ref]) * 0.15
                    cost += 14 * bool(turn) + 8 * max(abs(dx), abs(dy))
                    choices.append((cost, x + dx * w, y + dy * h, fit, turn, extent))
            half, tall = len(ref) * small * WIDE / 2 + 2, small * 0.55 + 1
            for away in (0, 5, 12):
                for u, v, turn in (
                    (x, b - tall - away, 0),
                    (x, d + tall + away, 0),
                    (c + half + away, y, 0),
                    (a - half - away, y, 0),
                    (a + half, b - tall - away, 0),
                    (c - half, d + tall + away, 0),
                    (a - tall - away, y, -90),
                    (c + tall + away, y, -90),
                ):
                    extent = self.extent(u, v, ref, small, turn)
                    cost = 40 + 4 * away + 5 * bool(turn)
                    cost += 0.5 * sum(cut(extent, o) for r, o in boxes.items() if r != ref)
                    choices.append((cost, u, v, small, turn, extent))
            choices = [
                (row[0] + 3 * sum(cut(row[-1], t) for t in self.taken), *row[1:])
                for row in choices
                if cut(row[-1], self.window) > 0.9 * cut(row[-1], row[-1])
            ]
            if not choices:
                continue
            _, u, v, fit, turn, extent = min(choices)
            self.taken.append(extent)
            back = self.layout.poses[ref][3] == "back"
            strong = ref == self.crop
            self.text(u, v, ref, fit, "#4335a8" if back else "#10161b", turn, bold=strong)

    # Page.

    def page(self):
        numbers = self.report["summary"]
        total = len(self.report["findings"])
        drawn = len(shown(self.report["findings"]))
        parts = [
            f"{numbers['placed']} placed",
            f"{numbers['unplaced']} not placed",
            f"{total} findings" + (f", worst {drawn} numbered" if drawn < total else ""),
            "mm from the top left corner of the outline",
        ]
        if self.face:
            parts.insert(0, f"{self.face} side, seen from the front")
        if self.crop:
            parts.insert(0, f"Around {self.crop}")
        y = self.window[3] + 20
        caption = escape("  |  ".join(parts))
        extra = [f'<text x="{self.left}" y="{y:.0f}" font-size="14" fill="#1c2329">{caption}</text>']
        items = [
            (color, f"{net}" + (" (pair)" if self.kinds[net] == "pair" else "")) for net, color in self.colors.items()
        ]
        items += [(NEUTRAL, "other nets"), (RED, "finding")]
        if self.former:
            items.append((MOVED, "former place"))
        for i, name in enumerate(self.domains):
            items.append((TINTS[i % len(TINTS)], f"domain {name}"))
        if any(p[3] == "back" for p in self.layout.poses.values()):
            items.append((BACK, "back side, dashed"))
        x, y = self.left, y + 12
        for color, name in items:
            wide = 26 + len(name) * 12 * 0.66
            if x + wide > self.width and x > self.left:
                x, y = self.left, y + 18
            if y > self.height - 12:
                break
            extra.append(
                f'<rect x="{x:.0f}" y="{y:.0f}" width="12" height="12" fill="{color}" '
                f'stroke="#75828e" stroke-width=".5"/><text x="{x + 16:.0f}" '
                f'y="{y + 10.5:.0f}" font-size="12" fill="#33424f">{escape(name)}</text>'
            )
            x += wide
        a, b, c, d = self.window
        head = f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width:.0f}" height="{self.height:.0f}" {FONT}>'
        clips = (
            f'<defs><clipPath id="board"><path d="{self.outline}" clip-rule="evenodd"/>'
            f'</clipPath><clipPath id="window"><rect x="{a}" y="{b}" '
            f'width="{c - a:.1f}" height="{d - b:.1f}"/></clipPath></defs>'
        )
        return "\n".join(
            [
                head,
                clips,
                '<rect width="100%" height="100%" fill="#f7f8f9"/>',
                '<g clip-path="url(#window)">',
                *self.under,
                *self.over,
                *self.names,
                "</g>",
                *self.rulers,
                *extra,
                "</svg>",
            ]
        )


def short(net):
    """The last part of a net name, cut to a readable length."""
    name = net.rsplit("/", 1)[-1]
    if found := re.fullmatch(r"Net-\((.+)\)", name):
        name = found[1]
    return name if len(name) <= 12 else name[:11] + "…"


def one_face(part, own, face):
    """A part as seen on one face. Of the other face only drilled pads show."""
    if not face or own == face:
        return part
    pads = [p for p in part["pads"] if p["hole"]]
    if not pads:
        return None
    box = geo.merged(geo.bounds(p["shape"]) for p in pads)
    return part | {"courts": {}, "pads": pads, "box": box}


def picture(layout, steps, report, crop=None, pixels=1600, face=None, former=None):
    """The whole board, or the surroundings of one part with pins and nets."""
    return Picture(layout, steps, report, crop, pixels, face, former).draw()

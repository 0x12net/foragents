"""Repeat the steps around one device for another device or its other side."""

import shlex
from copy import deepcopy

from kicad_files import natural

from . import geometry as geo
from .steps import LayoutError, Step, link

FLIP = {
    "x": {"left": "right", "right": "left"},
    "y": {"top": "bottom", "bottom": "top"},
}


def table(layout, refs):
    """Footprint, value and pad nets of some parts."""
    out = {}
    for ref in refs:
        part = layout.parts[ref]
        pads = part["shapes"]["front"]["pads"]
        out[ref] = {
            "footprint": part["footprint"],
            "value": part["value"],
            "pins": {p["num"]: p["net"] for p in pads if p["num"] and p["net"]},
        }
    return out


def placed_refs(steps):
    """Parts that the steps of a cell place, in order."""
    out = []
    for step in steps:
        if step.verb == "place":
            out.append(step.args[0])
        elif step.verb == "row":
            out += step.args[0]
    return list(dict.fromkeys(out))


def used_refs(steps):
    """Parts that the steps lean on without placing them."""
    out = []
    for step in steps:
        out += [other for _, other, _ in step.opts.get("links", [])]
        if step.verb == "row":
            out.append(step.opts["beside"][0])
    return [r for r in dict.fromkeys(out) if r not in placed_refs(steps)]


def opposite_pins(layout, ref, axis):
    """Pair every pin with the one at the mirrored place of the same part."""
    pads = [p for p in layout.shapes.placed(ref, layout.pose(ref))["pads"] if p["num"]]
    if not pads:
        raise LayoutError(f"{ref} has no numbered pads to mirror")
    box = geo.merged(geo.bounds(p["shape"]) for p in pads)
    i = 0 if axis == "x" else 1
    middle = box[i] + box[i + 2]
    out = {}
    for pad in pads:
        want = list(pad["at"])
        want[i] = middle - want[i]
        near = min(pads, key=lambda p: abs(p["at"][0] - want[0]) + abs(p["at"][1] - want[1]))
        if abs(near["at"][0] - want[0]) + abs(near["at"][1] - want[1]) < 0.3:
            out.setdefault(pad["num"], near["num"])
    return out


class Match:
    """Find the counterpart of each part through pins and nets."""

    def __init__(self, cell, parts, taken):
        self.cell = cell
        self.parts = parts
        self.taken = set(taken)
        self.refs = {}
        self.pins = {}
        self.nets = {}
        self.wide, self.outer, self.standing = set(), set(), set()

    def bind(self, old, new, pins=None):
        mine, theirs = self.cell[old]["pins"], self.parts[new]["pins"]
        self.refs[old] = new
        self.taken.add(new)
        self.pins[old] = pins or {p: p for p in mine}
        for own, other in self.pins[old].items():
            if mine.get(own) and theirs.get(other):
                self.nets.setdefault(mine[own], theirs[other])

    def fits(self, old, new, named=False):
        """Pin map when a part agrees with all known nets, with their count."""
        a, b = self.cell[old], self.parts[new]
        same = (a["footprint"], a["value"]) == (b["footprint"], b["value"])
        if not (same or named):
            return None
        maps = [{p: p for p in a["pins"]}]
        if len(a["pins"]) == 2 and a["pins"].keys() == b["pins"].keys():
            first, second = a["pins"]
            maps.append({first: second, second: first})
        best = None
        for pins in maps:
            known = [(self.nets[n], pins[p]) for p, n in a["pins"].items() if n in self.nets]
            agrees = known and all(b["pins"].get(p) == n for n, p in known)
            if agrees and (best is None or len(known) > best[0]):
                best = len(known), pins
        return best

    def options(self, old):
        # A second device of the cell stands already, and may be the same one.
        pool = self.standing - set(self.refs.values()) if old in self.outer else self.parts.keys() - self.taken
        rows = [(new, found) for new in pool if (found := self.fits(old, new))]
        return sorted(rows, key=lambda row: (-row[1][0], natural(row[0])))

    def solve(self):
        """Bind parts from the most certain to the least. Return the rest."""
        left = [r for r in self.cell if r not in self.refs]
        while left:
            ranked = []
            for old in left:
                found = self.options(old)
                if not found:
                    continue
                nets = {n for n in self.cell[old]["pins"].values()}
                known = len(nets & self.nets.keys()) == len(nets)
                top = [f for f in found if f[1][0] == found[0][1][0]]
                # Equal parts on the same nets are interchangeable.
                same = len({tuple(sorted(self.parts[f[0]]["pins"].items())) for f in top}) == 1
                # A shared supply alone does not tell which part belongs here.
                telling = any(self.nets[n] not in self.wide for n in nets & self.nets.keys())
                if known or same and telling:
                    ranked.append((not known, len(top), left.index(old), old, found[0]))
            if not ranked:
                break
            *_, old, (new, (_, pins)) = min(ranked, key=lambda r: r[:3])
            self.bind(old, new, pins)
            left.remove(old)
        return {old: [n for n, _ in self.options(old)][:6] for old in left}


def pin_side(layout, ref, pin):
    """Side of a placed part next to which a pin lies."""
    return side_at(layout, ref, pin, layout.pose(ref))


def side_at(layout, ref, pin, pose):
    pad = layout.pads(ref, pin, pose)[0]
    box = layout.shapes.placed(ref, pose)["box"]
    edge = geo.bounds(pad["shape"])
    reach = {
        "left": edge[0] - box[0],
        "right": box[2] - edge[2],
        "top": edge[1] - box[1],
        "bottom": box[3] - edge[3],
    }
    if len({p["num"] for p in layout.shapes.placed(ref, pose)["pads"]}) > 2:
        return min(reach, key=reach.get)
    # A small part has its two pads equally close to several rims. There the
    # direction from the middle decides.
    x, y = pad["at"]
    wide, high = (box[2] - box[0]) / 2, (box[3] - box[1]) / 2
    u, v = (x - (box[0] + box[2]) / 2) / wide, (y - (box[1] + box[3]) / 2) / high
    toward = {"left": -u, "right": u, "top": -v, "bottom": v}
    return max(toward, key=toward.get)


def translated(step, match, axis, where, sides):
    """A step for the counterpart parts. sides tells where source pins lie."""
    new = Step(
        step.verb,
        step.line,
        step.file,
        step.text,
        deepcopy(step.args),
        deepcopy(step.opts),
    )
    new.within = where
    flip = FLIP.get(axis, {})

    def name(ref):
        if ref not in match.refs:
            raise LayoutError(f"{ref} has no counterpart")
        return match.refs[ref]

    def turned(ref):
        """True when the two pads of the counterpart carry the nets reversed."""
        pins = match.pins[ref]
        return len(pins) == 2 and any(own != other for own, other in pins.items())

    def pin(ref, number):
        target = name(ref)
        plain = number.rstrip("*")
        if plain not in match.pins[ref]:
            raise LayoutError(f"{ref}.{number} has no counterpart")
        return target, match.pins[ref][plain] + number[len(plain) :]

    opts = new.opts
    turns = "rot" in opts or "at" in opts or step.verb == "row"
    if axis and turns and "inward" not in opts:
        rot = opts.get("rot", 0.0)
        if isinstance(rot, tuple):
            raise LayoutError("rot PIN:SIDE cannot be mirrored. Give degrees")
        opts["rot"] = (180 - rot if axis == "x" else -rot) % 360
    if step.verb == "place":
        ref = step.args[0]
        new.args[0] = name(ref)
        if isinstance(opts.get("rot"), tuple):
            own, where = opts["rot"]
            opts["rot"] = match.pins[ref].get(own, own), where
        elif "rot" in opts and turned(ref):
            opts["rot"] = (opts["rot"] + 180) % 360
        if "at" in opts and axis:
            index = 0 if axis == "x" else 1
            if not isinstance(opts["at"][index], float):
                raise LayoutError("An aligned coordinate cannot be mirrored")
            opts["at"][index] *= -1
        if "at" in opts:
            opts["at"] = [
                value
                if isinstance(value, float)
                else "{}:{}.{}".format(match.pins[ref].get(own, own), *pin(other, number))
                for value in opts["at"]
                for own, other, number in [("", "", "") if isinstance(value, float) else link(ref, value)]
            ]
        if opts.get("links"):
            opts["links"] = [
                (match.pins[ref].get(own, own), *pin(other, number)) for own, other, number in step.opts["links"]
            ]
            opts["pads"] = [f"{own}:{r}.{p}" for own, r, p in opts["links"]]
            if "side" in opts:
                # Follow the pins when they were on the named side.
                _, other, number = step.opts["links"][0]
                follows = sides.get((other, number)) == opts["side"]
                mirrored = flip.get(opts["side"], opts["side"])
                opts["side"] = "pins" if follows else mirrored
    elif step.verb == "row":
        found = [r for r in step.args[0] if r in match.refs]
        new.args[0] = [name(r) for r in found]
        opts["turned"] = [name(r) for r in found if turned(r)]
        other, side = step.opts["beside"]
        opts["beside"] = [name(other), flip.get(side, side)]
        along = side in ("top", "bottom")
        if axis == ("x" if along else "y"):
            new.args[0].reverse()
            turn = {"start": "end", "end": "start", "pins": "pins"}
            opts["align"] = turn.get(opts.get("align", "center"), "center")
    elif step.verb == "want":
        new.args[:2] = [".".join(pin(*key.split(".", 1))) for key in step.args[:2]]
    elif step.verb in ("path", "loop"):
        new.args[0] = [".".join(pin(*key.split(".", 1))) for key in step.args[0]]
        # Findings quote the line, so it has to name the parts of this copy.
        old, words = set(step.args[0]), iter(new.args[0])
        new.text = " ".join(next(words, w) if w in old else w for w in step.text.split())
    return new


def saved(layout, name, source):
    """Text of a cell with the part data that another board needs."""
    if name not in layout.cells:
        raise LayoutError(f"Unknown cell {name}")
    cell = layout.cells[name]
    rows = [f"# Cell {name} from {source}", f"cell {name}"]
    nets = {}
    for ref, part in cell["parts"].items():
        words = (ref, part["footprint"], part["value"])
        rows.append("part " + " ".join(map(shlex.quote, words)))
        for pin, net in part["pins"].items():
            nets.setdefault(net, []).append(f"{ref}.{pin}")
    rows += ["net " + " ".join(pins) for pins in nets.values()]
    sides = {}
    for (ref, pin), side in cell["sides"].items():
        sides.setdefault((ref, side), []).append(pin)
    rows += [f"pins {ref} {side} {' '.join(p)}" for (ref, side), p in sides.items()]
    if cell["gap"] > 0.01:
        rows.append(f"gap {cell['gap']}")
    rows += [s.text for s in cell["body"]]
    return "\n".join([*rows, "end", ""])

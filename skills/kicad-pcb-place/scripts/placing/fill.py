"""Find places for named small parts and leave every other part alone."""

import random

from . import geometry as geo
from .steps import LayoutError

WIDE = 8
SUPPLY = 0.3


class Fill:
    def __init__(self, layout, refs, side=None):
        self.layout = layout
        self.refs = list(dict.fromkeys(refs))
        self.face = side or "front"
        for ref in self.refs:
            layout.part(ref)
            if layout.parts[ref]["locked"]:
                raise LayoutError(f"{ref} is locked on the source board")
            layout.poses.pop(ref, None)
        if not layout.poses:
            raise LayoutError("Place the devices first")

    def targets(self, ref):
        """Placed pins on each net of a part, with the weight of the net."""
        layout, out = self.layout, []
        seen = set()
        for pad in layout.parts[ref]["shapes"]["front"]["pads"]:
            net = pad["net"]
            if not net or net in seen:
                continue
            seen.add(net)
            pins = [(r, n) for r, n in sorted(layout.nets[net]) if r in layout.poses and r != ref]
            if pins:
                weight = SUPPLY if len(layout.nets[net]) > WIDE else 1.0
                out.append((pad["num"], pins, weight))
        if all(w == SUPPLY for *_, w in out):
            out = [(own, pins, 1.0) for own, pins, _ in out]
        return sorted(out, key=lambda row: -row[2])

    def length(self, ref, pose=None):
        """Weighted pad gaps from a part to the nearest pin of each net."""
        layout = self.layout
        pose = pose or layout.poses[ref]
        total = 0
        for own, pins, weight in self.targets(ref):
            mine = [geo.bounds(p["shape"]) for p in layout.pads(ref, own, pose)]
            total += weight * min(
                geo.box_gap(a, geo.bounds(p["shape"]))
                for r, n in pins
                for p in layout.pads(r, n, layout.poses[r])
                for a in mine
            )
        return total

    def links(self, ref):
        """Pin choices to try: every pin of the leading net, others nearest to it."""
        layout, rows = self.layout, self.targets(ref)
        if not rows:
            return []

        def spot(pin):
            return layout.pads(*pin, layout.poses[pin[0]])[0]["at"]

        def distance(a, b):
            (x, y), (u, v) = spot(a), spot(b)
            return abs(x - u) + abs(y - v)

        out = []
        leading = [row for row in rows if row[2] == rows[0][2]]
        for own, pins, _ in leading:
            for pin in pins[:12]:
                links = [(own, *pin)]
                # Supply nets only choose between places, so that the step stays short.
                for other, choices, weight in rows:
                    if other != own and weight == rows[0][2]:
                        links.append((other, *min(choices, key=lambda c: distance(c, pin))))
                out.append(links)
        # Start from the pins whose nets lie closest together.
        return sorted(
            out,
            key=lambda links: sum(distance(links[0][1:], link[1:]) for link in links[1:]),
        )[:6]

    def best(self, ref):
        """Pose that a pads step finds, for the best choice of pins."""
        found = []
        for index, links in enumerate(self.links(ref)):
            for _, pose in self.layout.sites(ref, links, face=self.face):
                found.append((round(self.length(ref, pose), 4), index, pose, links))
        return min(found, default=None, key=lambda row: row[:2])

    def ready(self, left):
        """Next the part with most signal nets on placed parts."""
        return max(
            left,
            key=lambda r: (
                sum(w for *_, w in self.targets(r)),
                -min((len(p) for _, p, _ in self.targets(r)), default=99),
                -left.index(r),
            ),
        )

    def attempt(self, refs):
        layout, left, total = self.layout, list(refs), 0
        for ref in refs:
            layout.poses.pop(ref, None)
        steps, failed = [], {}
        while left:
            ref = self.ready(left)
            left.remove(ref)
            found = self.best(ref)
            if found:
                total += found[0]
                layout.poses[ref] = found[2]
                steps.append((ref, found[3]))
            else:
                failed[ref] = (
                    "no free place near its pins" if self.targets(ref) else "none of its nets has a placed pin"
                )
        return (len(failed), total), steps, failed, dict(layout.poses)

    def run(self):
        """Try several orders of equally ready parts and keep the shortest."""
        rng, refs = random.Random(1), list(self.refs)
        best = None
        # By count and not by time, so that every machine finds the same places.
        for _ in range(1 if len(refs) == 1 else max(1, min(6, 40 // len(refs)))):
            result = self.attempt(refs)
            if best is None or result[0] < best[0]:
                best = result
            rng.shuffle(refs)
        self.layout.poses = best[3]
        return best[1], best[2]


def fill(layout, refs, side=None):
    """Place the named parts. Return them as steps for the layout file."""
    work = Fill(layout, refs, side)
    done, failed = work.run()
    steps, gaps = [], []
    for ref, links in done:
        pads = " ".join(f"{own}:{other}.{pin}" for own, other, pin in links)
        near = layout.pads(*links[0][1:], layout.poses[links[0][1]])[0]["faces"]
        natural = near[0] if len(near) == 1 else "front"
        face = "" if natural == work.face else f" {work.face}"
        steps.append(f"place {ref} pads {pads}{face}")
        layout.links[ref] = links
        for own, other, pin in links:
            gap = geo.pad_gap(
                layout.pads(ref, own, layout.poses[ref]),
                layout.pads(other, pin, layout.poses[other]),
            )[0]
            gaps.append([f"{ref}.{own}", f"{other}.{pin}", round(gap, 3)])
    return {"face": work.face, "steps": steps, "gaps": gaps, "failed": failed}

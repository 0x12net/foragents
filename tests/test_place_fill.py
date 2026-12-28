"""Free places, filling in small parts and the final copy of a project."""

import unittest
from pathlib import Path

from util import load

load("kicad-pcb-place", "place")  # puts the package placing on the path

from placing import geometry as geo
from placing.fill import fill
from placing.steps import link
from test_place import applied, board, chip, demo, device

SPACE = Path("examples/isolated")
STEPS = Path("tests/data/isolated_layout.txt")


def meets(layout, ref):
    ring = layout.shapes.placed(ref, layout.poses[ref])["courts"]["front"][0]
    return [
        r
        for r in layout.poses
        if r != ref and geo.meet(ring, layout.shapes.placed(r, layout.poses[r])["courts"]["front"][0])
    ]


class Sites(unittest.TestCase):
    def test_sites_are_steps_and_name_what_is_in_the_way(self):
        text = "place U1 at 20 15\nplace C1 pads 1:U1.1 2:U1.2 side left"
        layout, _, _ = applied(demo(), text)
        links = [link("C2", "1:U1.1"), link("C2", "2:U1.2")]
        found = layout.query("C2", links, "left")
        self.assertEqual(found["without_other_parts"]["blocked_by"], ["C1"])
        gaps = [sum(row["gaps"].values()) for row in found["sites"]]
        self.assertGreater(len(gaps), 2)
        self.assertLess(sum(found["without_other_parts"]["gaps"].values()), gaps[0])
        # Every returned step works as it is.
        for row in found["sites"]:
            again, _, problems = applied(demo(), text + "\n" + row["step"])
            self.assertEqual(problems, [])
            self.assertEqual(meets(again, "C2"), [])

    def test_free_site_has_no_blocker(self):
        layout, _, _ = applied(demo(), "place U1 at 20 15")
        found = layout.query("C1", [link("C1", "1:U1.1")])
        self.assertEqual(found["without_other_parts"]["blocked_by"], [])


class Fill(unittest.TestCase):
    def parts(self):
        pins = ["VCC", "GND", "SET", "LED", "GND", "A", "B", "VCC"]
        return board(
            {
                "U1": device(pins),
                "R1": chip("SET", "GND"),
                "R2": chip("LED", "MID"),
                "D1": chip("GND", "MID"),
                "R9": chip("X", "Y"),
            }
        )

    def test_only_named_parts_move(self):
        text = "place U1 at 20 15\nplace R1 at 5 5"
        layout, _, _ = applied(self.parts(), text)
        before = dict(layout.poses)
        found = fill(layout, ["D1", "R2", "R9"])
        self.assertEqual(list(found["failed"]), ["R9"])
        self.assertIn("placed pin", found["failed"]["R9"])
        self.assertEqual({r: layout.poses[r] for r in before}, before)
        again, _, problems = applied(self.parts(), "\n".join([text, *found["steps"]]))
        self.assertEqual(problems, [])
        for ref in ("D1", "R2"):
            self.assertEqual(meets(again, ref), [])
        near = geo.pad_gap(
            again.pads("R2", "1", again.poses["R2"]),
            again.pads("U1", "4", again.poses["U1"]),
        )[0]
        self.assertLess(near, 1)
        chain = geo.pad_gap(
            again.pads("R2", "2", again.poses["R2"]),
            again.pads("D1", "2", again.poses["D1"]),
        )[0]
        self.assertLess(chain, 1)


def without_footprints(path):
    """Top level items of a board file except footprints, by indentation."""
    out, keep = [], True
    for line in path.read_text().splitlines():
        if line.startswith(("\t(", "(")):
            keep = not line.startswith("\t(footprint ")
        if keep:
            out.append(line)
    return out

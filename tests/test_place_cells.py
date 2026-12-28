"""Repeated and mirrored cells, without KiCad."""

import tempfile
import unittest
from pathlib import Path

from util import load

load("kicad-pcb-place", "place")  # puts the package placing on the path

from placing import cells
from placing.engine import Layout
from test_place import applied, board, chip, device


def converters():
    """Two equal devices on one input rail, one transceiver with two sides."""
    parts = {}
    for i, (u, first) in enumerate((("U1", 1), ("U2", 11))):
        out, fb, sw = (f"{n}{i}" for n in ("OUT", "FB", "SW"))
        parts[u] = device(["VIN", "GND", fb, "EN", "GND", out, sw, "VIN"])
        parts[f"C{first}"] = chip("VIN", "GND", value="100n")
        parts[f"C{first + 1}"] = chip("VIN", "GND", value="100n")
        parts[f"C{first + 2}"] = chip(out, "GND", value="10u")
        parts[f"R{first}"] = chip(fb, out, value="10k")
        parts[f"R{first + 1}"] = chip(fb, "GND", value="3k")
    parts["U3"] = device(["VA", "GA", "TX", "GA", "GB", "BUS", "GB", "VB"])
    parts["C21"] = chip("VA", "GA", value="100n")
    parts["C22"] = chip("VA", "GA", value="1u")
    parts["C31"] = chip("GB", "VB", value="100n")
    parts["C32"] = chip("VB", "GB", value="1u")
    return board(parts, 80, 50)


CELL = """
cell buck
  place U1 at 0 0
  place C1 pads 1:U1.1 2:U1.2 side left
  place C2 pads 1:U1.8 2:U1.5 side right
  place C3 pads 1:U1.6 2:U1.5
  place R1 pads 1:U1.3
  place R2 pads 1:U1.3 2:U1.2
  want C1.1 U1.1 1.0 "DS p. 3"
end
put buck at 20 15
"""
SIDE = """
place U3 at 60 25
cell supply
  place C21 pads 1:U3.1 2:U3.2 side left
  place C22 pads 1:U3.1 2:U3.2 side left
end
"""


def shape_of(layout, refs, anchor):
    x, y = layout.poses[anchor][:2]
    return [
        (
            round(layout.poses[r][0] - x, 3),
            round(layout.poses[r][1] - y, 3),
            layout.poses[r][2],
        )
        for r in refs
    ]


class Cells(unittest.TestCase):
    def test_repeat_is_one_line(self):
        layout, _, problems = applied(converters(), CELL + "repeat buck for U2 at 20 35")
        self.assertEqual(problems, [])
        first = shape_of(layout, ["C1", "C2", "C3", "R1", "R2"], "U1")
        self.assertEqual(shape_of(layout, ["C11", "C12", "C13", "R11", "R12"], "U2"), first)
        self.assertEqual([s.args[:2] for s in layout.derived], [["C1.1", "U1.1"], ["C11.1", "U2.1"]])

    def test_turned_as_a_whole(self):
        layout, _, problems = applied(converters(), CELL.replace("20 15", "20 15 rot 90"))
        self.assertEqual(problems, [])
        plain, _, _ = applied(converters(), CELL)
        for ref in ("C1", "C3", "R2"):
            (x, y, a), (u, v, b) = (shape_of(p, [ref], "U1")[0] for p in (plain, layout))
            self.assertAlmostEqual(u, y, 3)
            self.assertAlmostEqual(v, -x, 3)
            self.assertEqual((a + 90) % 360, b)

    def test_missing_counterpart_is_listed(self):
        data = converters()
        data["parts"]["C13"]["value"] = "22u"
        text = CELL + "repeat buck for U2 at 20 35"
        layout, _, problems = applied(data, text)
        self.assertEqual(len(problems), 1)
        self.assertIn("No counterpart for C3", problems[0]["error"])
        self.assertIn("C12", layout.poses)
        layout, _, problems = applied(data, text + " swap C3:C13")
        self.assertEqual(problems, [])
        self.assertIn("C13", layout.poses)

    def test_mirrored_second_side(self):
        layout, _, problems = applied(converters(), SIDE + "repeat supply mirror x about U3")
        self.assertEqual(problems, [])
        left = shape_of(layout, ["C21", "C22"], "U3")
        right = shape_of(layout, ["C31", "C32"], "U3")
        for (x, y, _), (u, v, _) in zip(left, right):
            self.assertAlmostEqual(-x, u, 2)
            self.assertAlmostEqual(y, v, 2)
        # Pad 2 of C31 carries VB, so it is turned to put that pad on top.
        self.assertEqual([p[2] for p in left], [270, 180])
        self.assertEqual([p[2] for p in right], [90, 0])

    def test_mirrored_device(self):
        layout, _, problems = applied(converters(), CELL + "repeat buck for U2 at 50 15 mirror x")
        self.assertEqual(problems, [])
        self.assertEqual(layout.poses["U2"][2], 180)
        self.assertGreater(layout.poses["C11"][0], layout.poses["U2"][0] + 3)

    def test_saved_cell_on_another_board(self):
        layout, _, _ = applied(converters(), CELL)
        text = cells.saved(layout, "buck", "main.kicad_sch")
        data = converters()
        names = {"U1": "U7", "U2": "U8", "C1": "C71", "R1": "R70"}
        data["parts"] = {names.get(r, r): p for r, p in data["parts"].items()}
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "buck.txt").write_text(text)
            again, _, problems = applied(data, f"include {folder}/buck.txt\nrepeat buck for U7 at 20 15")
        self.assertEqual(problems, [])
        self.assertEqual(shape_of(again, ["R70"], "U7"), shape_of(layout, ["R1"], "U1"))
        self.assertEqual(len(again.poses), 6)

    def test_mistakes(self):
        cases = {
            CELL.replace("put buck at 20 15", ""): "The cell needs: put buck",
            CELL + "put buck at 1 1": "already on the board",
            CELL + "repeat buck for U3 at 1 1": "No counterpart",
            CELL + "repeat buck for U2": "at X Y",
            CELL + "repeat boost for U2 at 1 1": "Defined: buck",
            SIDE + "repeat supply mirror x about U1": "not placed yet",
            "cell a\nplace U1 at 0 0": "The cell has no end",
            "cell a\nplace U1 at 0 0\nplace C1 edge left at 3\nend\nput a at 9 9": "inside a cell",
            "cell a\nplace U1 at 0 0\nplace C1 pads 2:U1.1\nend\nput a at 9 9": "C1.2 is on GND",
        }
        for text, error in cases.items():
            _, _, problems = applied(converters(), text)
            self.assertTrue(problems and error in problems[0]["error"], (error, problems))

    def test_row_turns_to_its_device(self):
        nets = {"R1": ("A", "X"), "R2": ("Y", "B"), "R3": ("A2", "X2")}
        nets |= {"R4": ("Y2", "B2"), "R5": ("A", "B"), "R6": ("X", "Y")}

        def data():
            parts = {r: chip(*n, value=r[1:]) for r, n in nets.items()}
            parts["R3"]["value"], parts["R4"]["value"] = "1", "2"
            for ref, end in (("U1", ""), ("U2", "2")):
                pins = [n + end for n in ("P", "Q", "A", "B", "S", "T", "V", "W")]
                parts[ref] = device(pins)
            return board(parts, 80, 50)

        def turns(text, *refs):
            layout, _, problems = applied(data(), text)
            self.assertEqual(problems, [])
            return [layout.poses[r][2] for r in refs]

        start = "place U1 at 20 25\n"
        for side, angles in (
            ("right", [0, 180]),
            ("left", [180, 0]),
            ("top", [90, 270]),
            ("bottom", [270, 90]),
        ):
            text = f"{start}row R1 R2 beside U1 {side} inward"
            self.assertEqual(turns(text, "R1", "R2"), angles)
        layout, _, problems = applied(data(), f"{start}row R1 beside U1 right inward back")
        self.assertEqual(problems, [])
        pads = {p["num"]: p["at"][0] for p in layout.shapes.placed("R1", layout.poses["R1"])["pads"]}
        self.assertLess(pads["1"], pads["2"])
        cell = "cell a\nplace U1 at 0 0\nrow R1 R2 beside U1 right inward\nend\nput a at 20 25\n"
        for mirror, angles in (("", [0, 180]), (" mirror x", [180, 0])):
            text = f"{cell}repeat a for U2 at 50 25{mirror}"
            self.assertEqual(turns(text, "R3", "R4"), angles)
        for line, error in (
            ("row R5 beside U1 left inward", "R5 meets U1 on A and B"),
            ("row R6 beside U1 left inward", "R6 shares no net with U1"),
            ("row R1 beside U1 left inward rot 90", "Choose rot or inward"),
        ):
            _, _, problems = applied(data(), start + line)
            self.assertIn(error, problems[0]["error"])

    def test_layout_is_reused_for_each_run(self):
        self.assertEqual(Layout(converters()).cells, {})

"""Odd input, reversed parts and shared pad numbers. Each case was a bug once."""

import math
import tempfile
import unittest
from pathlib import Path

from util import load

load("kicad-pcb-place", "place")  # puts the package placing on the path

from placing import geometry as geo
from placing.check import check
from test_place import applied, board, chip, demo, device, part
from test_place_cells import CELL, SIDE, converters


def overlapping(layout, ref):
    mine = layout.shapes.placed(ref, layout.poses[ref])["courts"]
    return [
        other
        for other, pose in layout.poses.items()
        if other != ref
        for face, rings in layout.shapes.placed(other, pose)["courts"].items()
        if any(geo.meet(a, b) for a in mine.get(face, []) for b in rings)
    ]


def errors(problems):
    return " | ".join(p["error"] for p in problems)


class Steps(unittest.TestCase):
    def test_pads_with_one_number_far_apart(self):
        pads = {
            "S#1": (-2, -18, 1.5, 1.5, "GND"),
            "S#2": (-2, 18, 1.5, 1.5, "GND"),
            "5": (-2, 16, 0.5, 0.5, "D"),
        }
        parts = {
            "J1": part((6, 40), pads, hole=True),
            "K1": part((5, 6), {"1": (0, 0, 1, 1, "X")}),
            "C1": chip("D", "GND"),
        }
        layout, _, problems = applied(
            board(parts, 60, 60),
            "place J1 at 40 30\nplace K1 at 34.4 47\nplace C1 pads 2:J1.S 1:J1.5",
        )
        self.assertEqual(problems, [])
        self.assertEqual(overlapping(layout, "C1"), [])

    def test_search_knows_the_wanted_gaps(self):
        """The pads step alone favors its first pair and misses the second limit."""
        pads = {"1": (-3, 0, 1, 1, "A"), "2": (3, 0, 1, 1, "B")}
        data = board({"U1": part((8, 2), pads), "C1": chip("A", "B")})
        text = "place U1 at 20 15\nplace C1 pads 1:U1.1 side top"
        free, _, _ = applied(data, text)
        self.assertLess(free.gaps()[0][2], 1)
        both = "\nwant C1.1 U1.1 3\nwant C1.2 U1.2 2.9"
        layout, steps, _ = applied(data, text + both)
        self.assertEqual(check(layout, steps)["findings"], [])

    def test_narrow_slot_far_away(self):
        """A part that fits one slot only, with a few hundredths to spare."""
        ring = [[4 * math.cos(i / 10), 4 * math.sin(i / 10)] for i in range(62)]
        parts = {
            "H1": part(ring, {"1": (0, 0, 6, 6, "E")}, hole=True),
            "J1": part((16, 10), {"1": (0, 0, 1, 1, "X")}),
            "C1": part((7, 6), {"1": (-2, 0, 1, 1, "E"), "2": (2, 0, 1, 1, "F")}),
        }
        for i in range(8):
            parts[f"K{i}"] = part(ring, {"1": (0, 0, 1, 1, "Y")})
        text = "gap 0.15\nplace H1 at 8 4\nplace J1 at 8 19.35\n"
        text += "".join(f"place K{i} at {20 + i % 2 * 9} {5 + i * 8.5}\n" for i in range(8))
        layout, _, problems = applied(board(parts, 33, 75), text + "place C1 pads 1:H1.1 side bottom")
        self.assertEqual(problems, [])
        self.assertAlmostEqual(layout.relative(layout.poses["C1"])[1], 11.17, delta=0.04)

    def test_turn_a_two_pad_part(self):
        for side in ("left", "right", "top", "bottom"):
            layout, _, problems = applied(demo(), f"place C1 at 9 9 rot 2:{side}")
            self.assertEqual(problems, [])
            pins = {p["pin"]: p["side"] for p in layout.device("C1")["pins"]}
            self.assertEqual(pins["2"], side)

    def test_body_beyond_the_courtyard(self):
        data = demo()
        for face, shape in data["parts"]["J1"]["shapes"].items():
            shape["body"] = [-5, -4, 5, 4]
            self.assertIn(face, shape["courts"])
        text = "place J1 at 20 15\nplace C1 at 24.5 15 rot 90"
        layout, steps, _ = applied(data, text)
        found = check(layout, steps)["findings"]
        self.assertEqual([f["kind"] for f in found], ["overlap"])
        self.assertIn("The body of J1", found[0]["text"])
        text = "place J1 at 20 15\nplace C1 pads 1:J1.1 side right"
        layout, steps, _ = applied(data, text)
        self.assertEqual(check(layout, steps)["findings"], [])

    def test_any_pad_of_a_net(self):
        data = demo()
        text = "place U1 at 20 15\nplace C1 pads 1:U1.1* side right\nwant C1.1 U1.1* 1\nwant C1.1 U1.1 1"
        layout, steps, problems = applied(data, text)
        self.assertEqual(problems, [])
        found = check(layout, steps)["findings"]
        # Pin 8 on the right carries the same net as pin 1 on the left.
        self.assertEqual([f["pads"] for f in found], [["C1.1", "U1.1"]])

    def test_search_keeps_domains_apart(self):
        parts = {
            "H1": part((4, 4), {"1": (0, 0, 3, 3, "PE")}),
            "U1": device(["A", "GND", "B", "C", "GND", "D", "E", "F"]),
            "C1": chip("A", "GND"),
        }
        text = "place H1 at 14 12\nplace U1 at 22 15\nplace C1 pads 1:U1.1 2:U1.2"
        rules = "\ndomain pe PE\ndomain main A GND B C D E F\napart pe main 3"
        layout, steps, _ = applied(board(parts), text + rules)
        self.assertEqual(check(layout, steps)["findings"], [])
        layout, steps, _ = applied(board(parts), text)
        near = layout.poses["C1"]
        layout, steps, _ = applied(
            board(parts),
            f"place H1 at 14 12\nplace U1 at 22 15\nplace C1 at {near[0] - 100} {near[1] - 60} rot {near[2]}{rules}",
        )
        self.assertEqual(check(layout, steps)["findings"][0]["kind"], "isolation")

    def test_failed_step_keeps_the_source_pose(self):
        data = demo()
        data["parts"]["C1"]["pose"] = [110, 70, 0, "front"]
        layout, _, problems = applied(data, "place U1 at 20 15\nplace C1 pads 2:U1.1")
        self.assertEqual(len(problems), 1)
        self.assertEqual(layout.poses["C1"], (110, 70, 0, "front"))

    def test_numbers_are_finite(self):
        for text in ("at nan 5", "at inf 5", "at 5 5 rot inf", "at 5 5 rot nan"):
            layout, _, problems = applied(demo(), f"place U1 {text}")
            self.assertIn("Expected a number", errors(problems))
            self.assertEqual(layout.poses, {})

    def test_slanted_parts_stay_quick(self):
        parts = {
            "A1": part((16, 16), {"1": (7, 7, 1, 1, "N")}),
            "C1": chip("N", "GND"),
        }
        layout, _, problems = applied(
            board(parts, 60, 60),
            "place A1 at 30 30 rot 45\nplace C1 pads 1:A1.1 rot 45",
        )
        self.assertEqual(problems, [])
        self.assertEqual(overlapping(layout, "C1"), [])
        self.assertLess(layout.gaps()[0][2], 2)

    def test_overhang_replaces_the_margin(self):
        layout, steps, _ = applied(demo(), "place J1 edge left at 15 overhang 1\nplace U1 at 20 15\nmargin 0.5")
        box = layout.shapes.placed("J1", layout.poses["J1"])["box"]
        self.assertAlmostEqual(box[0], 99)
        self.assertEqual(check(layout, steps)["findings"], [])
        # A margin counts for the whole file, wherever it stands.
        self.assertEqual(layout.margin, 0.5)

    def test_start_comes_first(self):
        layout, _, problems = applied(demo(), "place U1 at 20 15\nstart empty")
        self.assertIn("before the first", errors(problems))
        self.assertIn("U1", layout.poses)

    def test_hash_inside_a_name(self):
        with tempfile.TemporaryDirectory() as folder:
            from placing.steps import parse

            path = Path(folder) / "steps.txt"
            path.write_text("domain a /CS# GND  # don't cut the name\n#place\n")
            steps, problems = parse(path)
            self.assertEqual(problems, [])
            self.assertEqual(steps[0].args, ["a", ["/CS#", "GND"]])
            Path(folder, "raw.txt").write_bytes(b"\xff\xfe\x00")
            path.write_text("include raw.txt\nplace U1 at 1 1")
            steps, problems = parse(path)
            self.assertEqual(len(steps), 1)
            self.assertIn("not a text file", errors(problems))


class Cells(unittest.TestCase):
    def test_mistakes_are_reported(self):
        saved = "cell a\npart U1 F V\nplace U1 at 0 0\nplace C1 pads 1:U1.1\nend\n"
        cases = {
            "place U1 at 20 15\ncell b\nplace C1 pads 1:U1.1\nplace U2 at 3 3\nend": "coordinates",
            "cell b\nrow C1 C2 beside U1 top\nend": "not placed yet",
            SIDE + "place H1 at 9 9\nrepeat supply mirror x about H1": "footprint",
            saved + "repeat a for U1 at 5 5": "no part line for C1",
        }
        for text, error in cases.items():
            data = converters()
            data["parts"]["H1"] = part((4, 4), {}) | {"footprint": "Hole"}
            _, _, problems = applied(data, text)
            self.assertIn(error, errors(problems), text)

    def test_one_bad_step_keeps_the_cell(self):
        text = CELL.replace("place C3 pads 1:U1.6 2:U1.5", "place C99 pads 1:U1.6")
        layout, _, problems = applied(converters(), text)
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["at"], "steps.txt:6")
        self.assertEqual(len(layout.poses), 5)

    def test_row_with_one_missing_counterpart(self):
        text = """cell b
            place U1 at 0 0
            row C3 R1 R2 beside U1 top rot 90
            end
            put b at 20 15
            repeat b for U2 at 20 35"""
        data = converters()
        data["parts"]["R12"]["value"] = "1k"
        layout, _, problems = applied(data, text)
        self.assertEqual(len(problems), 1)
        self.assertIn("No counterpart for R2", errors(problems))
        self.assertIn("C13", layout.poses)
        self.assertIn("R11", layout.poses)

    def test_fixed_rotation_of_a_reversed_part(self):
        free, _, _ = applied(converters(), SIDE + "repeat supply mirror x about U3")
        fixed, _, problems = applied(
            converters(),
            SIDE.replace("2:U3.2 side left\n  place C22", "2:U3.2 side left rot 270\n  place C22")
            + "repeat supply mirror x about U3",
        )
        self.assertEqual(problems, [])
        self.assertEqual(fixed.poses["C31"], free.poses["C31"])

    def test_swap_with_a_reversed_part(self):
        data = converters()
        for ref in ("C31", "C32"):
            data["parts"][ref]["value"] = "other"
        text = SIDE + "repeat supply mirror x about U3 swap C21:C31 C22:C32"
        layout, _, problems = applied(data, text)
        self.assertEqual(problems, [])
        self.assertEqual(layout.poses["C31"][2], 90)

    def test_cell_between_two_devices(self):
        data = converters()
        pins = ["VB", "GB", "TX", "GB", "GA", "BUS", "GA", "VA"]
        data["parts"]["U4"] = device(pins)
        for i, (v, g) in enumerate((("VA", "GA"), ("VB", "GB"))):
            data["parts"][f"M{i}"] = part((4, 4), {"1": (0, 0, 1, 1, v), "2": (0, 1.5, 1, 1, g)})
        text = """place U3 at 20 15
            place M0 at 10 15
            place U4 at 60 15
            place M1 at 50 15
            cell b
            place C21 pads 1:U3.1 2:M0.2
            end
            repeat b for U4"""
        layout, _, problems = applied(data, text)
        self.assertEqual(problems, [])
        self.assertIn("C31", layout.poses)

    def test_locked_and_reserved_parts_are_left_alone(self):
        data = converters()
        data["parts"]["C11"]["locked"] = True
        data["parts"]["C15"] = chip("VIN", "GND", value="100n")
        layout, _, problems = applied(data, CELL + "repeat buck for U2 at 20 35")
        self.assertEqual(problems, [])
        self.assertIn("C15", layout.poses)
        layout, _, problems = applied(converters(), CELL + "repeat buck for U2 at 20 35\nplace C12 at 70 40")
        self.assertIn("No counterpart", errors(problems))
        self.assertAlmostEqual(layout.relative(layout.poses["C12"])[0], 70)

    def test_supply_alone_is_no_counterpart(self):
        data = converters()
        # Another output, reached from the second device through ground only.
        data["parts"]["C13"] = chip("OTHER", "GND", value="10u")
        for i in range(5):
            data["parts"][f"K{i}"] = chip("GND", "GND")
        data["parts"]["U1"] = device(["VIN", "GND", "FB0", "EN", "GND", "", "SW0", "VIN"])
        data["parts"]["U2"] = device(["VIN", "GND", "FB1", "EN", "GND", "", "SW1", "VIN"])
        for ref, net in (("R1", "FB0"), ("R11", "FB1")):
            data["parts"][ref] = chip(net, "Z" + ref, value="10k")
        text = CELL.replace("1:U1.6 2:U1.5", "2:U1.5")
        layout, _, problems = applied(data, text + "repeat buck for U2 at 20 35")
        self.assertIn("No counterpart for C3", errors(problems))
        self.assertNotIn("C13", layout.poses)

    def test_gap_ends_with_the_cell(self):
        text = SIDE.replace("cell supply\n", "cell supply\n  gap 2\n")
        layout, _, _ = applied(converters(), text)
        self.assertLess(layout.gap, 0.1)


class Findings(unittest.TestCase):
    def test_unplaced_partner_of_a_pair(self):
        parts = {
            "U1": part((4, 4), {"1": (0, -1, 1, 1, "P"), "2": (0, 1, 1, 1, "N")}),
            "J1": part((4, 4), {"1": (0, -1, 1, 1, "P"), "2": (0, 1, 1, 1, "N")}),
            "R1": chip("P", "PX"),
            "R2": chip("N", "NX"),
        }
        text = "place U1 at 5 10\nplace J1 at 30 10\nplace R1 at 15 9\npair P N through U1 R1 R2 J1"
        layout, steps, _ = applied(board(parts), text)
        report = check(layout, steps)
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["unmeasured"][0]["unplaced"], ["R2"])

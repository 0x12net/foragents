"""Plant one fault of each kind in a small layout and look for its finding."""

import json
import shutil
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import ClassVar

from util import load

load("kicad-pcb-place", "place")  # puts the package placing on the path

from placing.check import check, compare, separation, shown
from placing.engine import Layout
from placing.picture import picture
from placing.runs import brief, shifted, told
from placing.steps import parse


def box(x, y, u, v):
    return [[x, y], [u, y], [u, v], [x, v]]


def part(w, h, pads, hole=False, locked=False):
    """A part with a centered courtyard. Pads are number, x, y, net."""
    shapes = {}
    for face, sign in (("front", 1), ("back", -1)):
        shapes[face] = {
            "courts": {face: [box(-w / 2, -h / 2, w / 2, h / 2)]},
            "drawn": True,
            "pads": [
                {
                    "num": num,
                    "at": [sign * x, y],
                    "faces": ["front", "back"] if hole else [face],
                    "hole": hole,
                    "copper": True,
                    "shape": box(sign * x - 0.25, y - 0.25, sign * x + 0.25, y + 0.25),
                    "net": net,
                    "name": num,
                }
                for num, x, y, net in pads
            ],
        }
    return {
        "footprint": f"{w}x{h}",
        "value": "",
        "locked": locked,
        "pose": [500, 500, 0.0, "front"],
        "shapes": shapes,
    }


def two(first, second):
    return part(2, 1, [("1", -0.6, 0, first), ("2", 0.6, 0, second)])


def board(size=(40, 30), areas=(), **parts):
    return {
        "outline": [box(100, 60, 100 + size[0], 60 + size[1])],
        "areas": list(areas),
        "tracks": 0,
        "parts": parts,
    }


def chip(net, other="GND"):
    return part(4, 4, [("1", -1.5, -1, net), ("2", 1.5, 1, other)])


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def check(self, data, text):
        file = self.folder / "steps.txt"
        file.write_text(text)
        steps, problems = parse(file)
        self.assertEqual(problems, [])
        self.layout, self.steps = Layout(data), steps
        self.problems = self.layout.run(steps)
        steps += self.layout.derived
        return check(self.layout, steps)

    def only(self, report, kind):
        self.assertEqual([f["kind"] for f in report["findings"]], [kind], report)
        return report["findings"][0]


class Causes(Case):
    """A finding tells which line to edit."""

    @staticmethod
    def data():
        return board(
            U1=chip("X", "Y"),
            C1=two("X", "A"),
            C2=two("X", "B"),
            R1=two("X", "C"),
        )

    def why(self, text, kind="gap"):
        return self.only(self.check(self.data(), text), kind)["why"]

    def test_taken_place(self):
        first = "place U1 at 10 10\nplace C1 pads 1:U1.1 side left\n"
        text = first + "place C2 pads 1:U1.1 side left\nwant C2.1 U1.1 0.6"
        why = self.why(text)
        self.assertIn("The closer place of C2 is taken by C1", why)

    def test_limit_out_of_reach(self):
        text = "place U1 at 10 10\nplace C1 pads 1:U1.1 side right\nwant C1.1 U1.1 1"
        self.assertIn("Even without other parts C1", self.why(text))

    def test_fixed_places(self):
        text = "place U1 at 10 10\nplace C1 at 20 10\nwant C1.1 U1.1 1"
        why = self.why(text)
        self.assertEqual(why, "C1, U1 have fixed coordinates")
        text = "place U1 at 10 10\nplace C1 pads 1:U1.1\nkeep C1 at 20 10\nwant C1.1 U1.1 1"
        self.assertIn("C1 is held by steps.txt", self.why(text))

    def test_order_is_no_help_against_coordinates(self):
        first = "place U1 at 10 10\nplace C1 at 6.98 9\n"
        text = first + "place C2 pads 1:U1.1 side left\nwant C2.1 U1.1 0.6"
        why = self.why(text)
        self.assertIn("taken by C1. Order does not move C1", why)
        self.assertNotIn("Place C2 before", why)

    def test_taken_place_with_a_limit_out_of_reach(self):
        # Alone C2 would come closer, but not as close as asked.
        first = "place U1 at 10 10\nplace C1 pads 1:U1.1 side left\n"
        text = first + "place C2 pads 1:U1.1 side left\nwant C2.1 U1.1 0.3"
        why = self.why(text)
        self.assertIn("taken by C1", why)
        self.assertIn("Even there C2 misses the limit", why)

    def test_one_part_decides(self):
        data = self.data()
        first = "place U1 at 10 10\nplace C1 pads 1:U1.1 side left\n"
        last = "place C2 pads 1:U1.1 side left\nwant C2.1 U1.1 0.3"
        why = self.only(self.check(data, first + last), "gap")["why"]
        self.assertRegex(why, r"closer without C1 \([\d.]+ mm\)$")
        # Two parts at the same pin: taking away either one helps.
        both = first + "place R1 pads 1:U1.1 side left\n" + last
        why = self.only(self.check(data, both), "gap")["why"]
        self.assertRegex(why, r"closer without C1 \([\d.]+ mm\)")

    def test_printed(self):
        text = "place U1 at 10 10\nplace C1 at 20 10\nwant C1.1 U1.1 1"
        rows = brief(self.check(self.data(), text))["findings"]
        self.assertIn("fixed coordinates", rows[0]["why"])


class Accepted(Case):
    data = staticmethod(lambda: board(J1=two("G", "IN"), Q1=two("IN", "O"), R1=two("X", "Y")))
    start = "place J1 at 5 10\nplace Q1 at 15 10\nplace R1 at 10 10\npath J1.2 Q1.1\n"

    def test_reason_is_kept(self):
        text = self.start + 'accept path Q1.1 J1.2 "goes around R1"'
        report = self.check(self.data(), text)
        row = self.only(report, "path")
        self.assertEqual(row["accepted"], "goes around R1")
        result = {
            "status": "ok",
            "placed": 3,
            "unplaced": [],
            "problems": [],
            "check": brief(report),
        }
        self.assertIn("accepted path: ", told(result))
        self.assertNotIn("1. path", told(result))

    def test_unused_line_is_told(self):
        text = self.start.replace("R1 at 10 10", "R1 at 10 20")
        line = 'accept path J1.2 Q1.1 "goes around R1"'
        report = self.check(self.data(), text + line)
        self.assertEqual(report["accept_unused"], [line])

    def test_bad_lines(self):
        for line, cause in (
            ('accept gap J1.2 Q1.1 "too far to go"', "Other kinds have a limit"),
            ("accept path J1.2 Q1.1", "needs a reason"),
        ):
            file = self.folder / "bad.txt"
            file.write_text(line)
            self.assertIn(cause, parse(file)[1][0]["error"])


class Edges(Case):
    def test_copper_near_the_edge(self):
        # The pad ends 0.15 mm inside its courtyard.
        text = "place R1 at 1.1 10"
        self.assertEqual(self.check(self.data(), text)["findings"], [])
        self.layout.edge = 0.4
        row = self.only(check(self.layout, self.steps), "edge")
        self.assertEqual((row["value_mm"], row["limit_mm"]), (0.25, 0.4))
        self.layout.edge = 0.2
        self.assertEqual(check(self.layout, self.steps)["findings"], [])

    data = staticmethod(lambda: board(R1=two("X", "Y")))


class Runs(Case):
    def test_shifted(self):
        first = {
            "A": [1, 1, 0, "front"],
            "B": [2, 2, 350, "front"],
            "C": [3, 3, 0, "front"],
            "D": [4, 4, 0, "front"],
        }
        second = {
            "A": [1, 1.001, 0, "front"],
            "B": [2, 2, 10, "front"],
            "C": [6, 7, 0, "back"],
            "E": [4, 4, 0, "front"],
        }
        far, turned = shifted(first, second)
        self.assertEqual((far["ref"], far["mm"], far["face"]), ("C", 5, "back"))
        self.assertEqual((turned["ref"], turned["turned"]), ("B", 20))

    def test_former_places_are_drawn(self):
        data = board(U1=chip("X"), C1=two("X", "A"))
        report = self.check(data, "place U1 at 10 10\nplace C1 at 20 10")
        plain = picture(self.layout, self.steps, report)
        former = {"C1": (105, 80, 0.0, "front")}
        svg = picture(self.layout, self.steps, report, former=former)
        self.assertNotIn("former place", plain)
        self.assertIn("former place", svg)
        ET.fromstring(svg)


class Findings(Case):
    def test_clean_board(self):
        data = board(U1=chip("VDD"), C1=two("VDD", "GND"), C2=two("VDD", "GND"))
        report = self.check(
            data,
            "margin 1\nplace U1 at 10 10\nplace C1 at 6.9 9\nplace C2 at 4.8 9\nwant C1.1 U1.1 3",
        )
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["summary"]["placed"], 3)
        self.assertEqual(report["unplaced"], [])

    def test_overlap_depth_and_step(self):
        data = board(A1=chip("X"), A2=chip("Y"), A3=chip("Z"))
        report = self.check(data, "place A1 at 10 10\nplace A2 at 13.5 11\nplace A3 at 20 20 back")
        row = self.only(report, "overlap")
        self.assertEqual(row["refs"], ["A1", "A2"])
        self.assertEqual(row["value_mm"], 0.5)
        self.assertEqual(row["at"], "steps.txt:1, steps.txt:2")

    def test_faults_of_the_source_board_come_last(self):
        data = board(A1=chip("X"), A2=chip("Y"), A3=chip("Z"))
        data["parts"]["A1"]["pose"] = [110, 70, 0, "front"]
        data["parts"]["A2"]["pose"] = [111, 70, 0, "front"]
        report = self.check(data, "place A3 at 14.5 10")
        first, last = report["findings"]
        self.assertEqual(first["refs"], ["A2", "A3"])
        self.assertNotIn("inherited", first)
        self.assertTrue(last["inherited"])
        self.assertIn("as on the source board", last["text"])

    def test_faces_and_holes(self):
        data = board(A1=chip("X"), A2=chip("Y"))
        self.assertFalse(self.check(data, "place A1 at 10 10\nplace A2 at 10 10 back")["findings"])
        data = board(A1=chip("X"), J1=part(4, 4, [("1", 1.5, 0, "Y")], hole=True))
        report = self.check(data, "place A1 at 10 10\nplace J1 at 10.5 10 back")
        self.assertIn("Holes of J1", self.only(report, "holes")["text"])
        steps = 'place A1 at 10 10\nplace J1 at 10.5 10 back\naccept holes J1 A1 "its pins end inside the board"'
        self.assertIn("accepted", self.only(self.check(data, steps), "holes"))

    def test_notch_is_free(self):
        notched = chip("X")
        for shape in notched["shapes"].values():
            face = next(iter(shape["courts"]))
            shape["courts"][face] = [[[-2, -2], [2, -2], [2, 0], [0, 0], [0, 2], [-2, 2]]]
            shape["pads"].pop()
        data = board(A1=notched, C1=two("Y", "Z"))
        report = self.check(data, "place A1 at 10 10\nplace C1 at 11.02 10.52")
        self.assertEqual(report["findings"], [])
        report = self.check(data, "place A1 at 10 10\nplace C1 at 11 10.3")
        self.assertEqual(self.only(report, "overlap")["value_mm"], 0.2)

    def test_separation(self):
        diamond = [(0, -1), (1, 0), (0, 1), (-1, 0)]
        self.assertAlmostEqual(separation(diamond, box(0.5, 0.5, 3, 3)), 0, 6)
        self.assertAlmostEqual(separation(box(0, 0, 4, 1), box(3, 0.6, 5, 2)), 0.4)

    def test_outside(self):
        data = board(J1=chip("X"))
        report = self.check(data, "place J1 edge left at 10 overhang 1")
        self.assertEqual(report["findings"], [])
        report = self.check(data, "place J1 at 1.5 10")
        self.assertEqual(self.only(report, "outside")["value_mm"], 0.5)
        report = self.check(data, "margin 1\nplace J1 at 2.4 10")
        row = self.only(report, "outside")
        self.assertEqual(row["value_mm"], 0.6)
        self.assertIn("margin asks for 1.00", row["text"])

    def test_cutout(self):
        data = board(J1=chip("X"))
        data["outline"].append(box(109, 69, 110, 70))
        report = self.check(data, "place J1 at 10 10")
        self.assertEqual(self.only(report, "outside")["refs"], ["J1"])

    def test_keepout(self):
        area = {"name": "antenna", "faces": ["front"], "ring": box(110, 60, 140, 90)}
        data = board(areas=[area], J1=chip("X"))
        report = self.check(data, "place J1 at 9 10")
        row = self.only(report, "keepout")
        self.assertEqual(row["value_mm"], 1)
        self.assertIn("antenna", row["text"])
        self.assertFalse(self.check(data, "place J1 at 9 10 back")["findings"])

    def test_crossing_nets_are_named(self):
        data = board(A1=two("N", "M"), A2=two("M", "N"))
        report = self.check(data, "place A1 at 5 5\nplace A2 at 6 15")
        self.assertEqual(report["crossed"], [["M", "N", 1]])

    def test_own_clearance_of_a_pad(self):
        data = board(H1=chip("NC"), C1=two("A", "B"), C2=two("A", "B"))
        for shape in data["parts"]["H1"]["shapes"].values():
            shape["pads"] = [shape["pads"][0] | {"clearance": 1.2, "at": [0, 0]}]
            shape["pads"][0]["shape"] = box(-1.5, -1.5, 1.5, 1.5)
        report = self.check(data, "place H1 at 10 10\nplace C1 at 13.01 10")
        row = self.only(report, "clearance")
        self.assertEqual((row["value_mm"], row["limit_mm"]), (0.66, 1.2))
        self.assertIn("C1.1 is 0.66 mm from H1.1", row["text"])
        # The search keeps the distance by itself.
        data["parts"]["U1"] = chip("A")
        text = "place H1 at 10 10\nplace U1 at 10 15\nplace C2 pads 1:U1.1 side top"
        report = self.check(data, text)
        self.assertEqual(self.problems, [])
        self.assertEqual(report["findings"], [])

    def test_parts_that_stay_away(self):
        data = board(L1=chip("A"), U1=chip("B"), U2=chip("C"))
        text = "place L1 at 5 5\nplace U1 at 12 5 back\nplace U2 at 30 5\naway 8 U1 U2 from L1"
        row = self.only(self.check(data, text), "away")
        self.assertEqual((row["refs"], row["value_mm"]), (["U1", "L1"], 3))
        report = self.check(data, "place L1 at 5 5\naway 8 U1 from L1 Q9")
        self.assertIn("Unknown part Q9", self.only(report, "requirement")["text"])

    def test_swap_of_equal_channels(self):
        """A flow-through array whose channels are drawn the other way round."""

        def through(first, second):
            pads = [("1", -1, -1, first), ("2", -1, 1, second)]
            pads += [("4", 1, -1, first), ("3", 1, 1, second)]
            return part(4, 4, pads)

        ends = [("1", 0, -1, "P"), ("2", 0, 1, "N")]
        data = board(U1=part(4, 4, ends), D1=through("N", "P"), J1=part(4, 4, ends))
        text = "place U1 at 5 10\nplace D1 at 15 10\nplace J1 at 25 10\npair P N through U1 D1 J1"
        report = self.check(data, text)
        self.assertEqual([r["kind"] for r in report["findings"]], ["pair_order"] * 2)
        self.assertFalse([r for r in report["findings"] if "Swapping" in r["text"]])
        report = self.check(data, text + '\nequal D1 1 2 "DS p. 4"')
        for row in report["findings"]:
            self.assertIn("Swapping D1.1 and D1.2 in the schematic", row["text"])
            self.assertIn("DS p. 4", row["text"])
        # At the end of a chain the swap only moves the crossing elsewhere.
        moved = text.replace("U1 D1 J1", "U1 D1 J1").replace("place J1 at 25 10", "place J1 at 25 10 rot 180")
        report = self.check(data, moved + "\nequal D1 1 2")
        self.assertFalse([r for r in report["findings"] if "Swapping" in r["text"]])

    def test_wanted_gap(self):
        data = board(U1=chip("VDD"), C1=two("VDD", "GND"), C2=two("VDD", "GND"))
        steps = "place U1 at 10 10\nplace C1 at 3 9\nplace C2 pads 1:U1.1\nwant C1.1 U1.1 2 DS p. 7\nwant C2.1 U1.1 9"
        report = self.check(data, steps)
        row = self.only(report, "gap")
        self.assertEqual(row["pads"], ["C1.1", "U1.1"])
        self.assertEqual((row["value_mm"], row["limit_mm"]), (5.6, 2))
        self.assertIn("p. 7", row["text"])
        self.assertEqual(report["gaps"], [])
        report = self.check(data, steps.rsplit("\n", 1)[0])
        self.assertEqual(report["gaps"][0][:2], ["C2.1", "U1.1"])

    def test_unplaced_is_unmeasured(self):
        data = board(U1=chip("VDD"), C1=two("VDD", "GND"))
        report = self.check(data, "place U1 at 10 10\nwant C1.1 U1.1 2")
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["unplaced"], ["C1"])
        self.assertEqual(report["unmeasured"][0]["unplaced"], ["C1"])

    def test_wrong_requirements(self):
        data = board(U1=chip("/VDD"), C1=two("/VDD", "GND"))
        report = self.check(
            data,
            "place U1 at 10 10\nplace C1 at 20 10\nwant C1.9 U1.1 2\nwant C9.1 U1.1 2\n"
            "domain A VDD\ndomain B GND\napart A C 2\npair GND NONE\n"
            "pair /VDD GND through C9",
        )
        rows = [f for f in report["findings"] if f["kind"] == "requirement"]
        self.assertEqual({f["at"] for f in rows}, {f"steps.txt:{n}" for n in (3, 4, 5, 7, 8, 9)})
        self.assertTrue(any("Did you mean /VDD?" in f["text"] for f in rows))


class Isolation(Case):
    parts: ClassVar = {
        "U1": part(8, 4, [("1", -3.5, 0, "A"), ("2", 3.5, 0, "B")]),
        "C1": two("A", "A2"),
        "C2": two("B", "B2"),
    }
    rules = "domain LEFT A A2\ndomain RIGHT B B2\n"

    def test_distance_and_exception(self):
        text = "place U1 at 20 10\nplace C1 at 10 10\nplace C2 at 30 10\n" + self.rules
        report = self.check(board(**self.parts), text + "apart LEFT RIGHT 5 except U1")
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["isolation"][0]["least"][0], 18.3)
        report = self.check(board(**self.parts), text + "apart LEFT RIGHT 5")
        self.assertEqual(self.only(report, "isolation")["refs"], ["U1"])

    def test_closest_pads(self):
        report = self.check(
            board(**self.parts),
            "place U1 at 20 10\nplace C1 at 10 20\nplace C2 at 13 20\n" + self.rules + "apart LEFT RIGHT 5 except U1",
        )
        row = self.only(report, "isolation")
        self.assertEqual(row["value_mm"], 1.3)
        self.assertIn("C1.2 (LEFT)", row["text"])
        self.assertIn("C2.1 (RIGHT)", row["text"])


class Pairs(Case):
    parts: ClassVar = {
        "U1": part(3, 3, [("1", 1, -0.5, "P"), ("2", 1, 0.5, "N")]),
        "J1": part(3, 3, [("1", -1, -0.5, "P"), ("2", -1, 0.5, "N")]),
        "C1": two("X", "Y"),
        "R1": two("P", "N"),
    }

    def test_clear_path(self):
        report = self.check(
            board(**self.parts),
            "place U1 at 5 10\nplace J1 at 25 10\nplace R1 at 15 10 rot -90\nplace C1 at 15 13\npair P N",
        )
        self.assertEqual(report["findings"], [])

    def test_part_in_path(self):
        text = "place U1 at 5 10\nplace J1 at 25 10\nplace C1 at 15 10"
        report = self.check(board(**self.parts), text + "\npair P N through U1 J1")
        self.assertEqual(self.only(report, "pair_path")["refs"], ["C1"])
        report = self.check(board(**self.parts), text + "\npair P N through U1 J1 C1")
        self.assertNotIn("pair_path", [f["kind"] for f in report["findings"]])
        report = self.check(board(**self.parts), text + " back\npair P N")
        self.assertEqual(report["findings"], [])

    def test_order(self):
        report = self.check(
            board(**self.parts),
            "place U1 at 5 10 rot 180\nplace J1 at 25 10\npair P N",
        )
        self.assertEqual(self.only(report, "pair_order")["refs"], ["J1", "U1"])

    def test_series_parts_are_one_place(self):
        parts = self.parts | {
            "R2": two("P", "P2"),
            "R3": two("N", "N2"),
            "J2": part(3, 3, [("1", -1, -0.5, "P2"), ("2", -1, 0.5, "N2")]),
        }
        text = (
            "place U1 at 5 10\nplace R2 at 12 9.4\nplace R3 at 12 10.6\n"
            "place J2 at 20 10\nplace C1 at {} 10\npair P N\npair P2 N2 through R2 R3 J2"
        )
        report = self.check(board(**parts), text.format(16))
        row = self.only(report, "pair_path")
        self.assertIn("R2/R3 and J2", row["text"])
        report = self.check(board(**parts), text.format(9))
        self.assertIn("P and N", self.only(report, "pair_path")["text"])


class Comparison(Case):
    data = board(U1=chip("VDD"), C1=two("VDD", "GND"), C2=two("VDD", "GND"), A1=chip("X"))
    text = (
        "place U1 at 10 10\nplace C1 at {} 9\nplace C2 at {} 20\nplace A1 at {} 10\n"
        "want C1.1 U1.1 2\nwant C2.1 U1.1 2\n"
    )

    def runs(self, first, second):
        reports = [self.check(self.data, text) for text in (first, second)]
        reports = json.loads(json.dumps(reports))
        return compare(*reports)

    def test_changes(self):
        found = self.runs(self.text.format(4, 4, 30), self.text.format(5, 3, 13))
        self.assertIn("C1.1", found["better"][0])
        self.assertIn("was", found["better"][0])
        self.assertIn("C2.1", found["worse"][0])
        self.assertIn("A1", found["new"][0])
        self.assertNotIn("solved", found)
        found = self.runs(self.text.format(4, 4, 13), self.text.format(7, 4, 30))
        self.assertEqual(len(found["solved"]), 2)

    def test_hidden_faults_are_not_solved(self):
        first = self.text.format(4, 7, 30)
        found = self.runs(first, first.replace("place C1", "# place C1"))
        self.assertNotIn("C1", " ".join(found.get("solved", [])))
        self.assertIn("C1 not placed", found["not_checked"][0])
        found = self.runs(first, first.replace("want C1.1 U1.1 2", "want C1.1 U1.1 9"))
        self.assertIn("requirement changed", found["not_checked"][0])


class Drawing(Case):
    def draw(self, report, crop=None):
        text = picture(self.layout, self.steps, report, crop)
        return text, ET.fromstring(text)

    def test_picture_shows_findings(self):
        data = board(
            **{"U<1": chip("V&D"), "C1": two("V&D", "GND"), "C2": two("GND", "Y")},
            areas=[{"name": "", "faces": ["front"], "ring": box(130, 80, 135, 85)}],
        )
        report = self.check(
            data,
            "place U<1 at 10 10\nplace C1 at 20 9 back\nwant C1.1 U<1.1 2\ndomain A V&D\ndomain B GND\napart A B 1",
        )
        svg, root = self.draw(report)
        words = [e.text for e in root.iter("{http://www.w3.org/2000/svg}text")]
        for name in ("U<1", "C1", "1", "10", "20", "domain A"):
            self.assertIn(name, words)
        self.assertNotIn("C2", words)
        self.assertTrue(any("2 placed" in w and "1 not placed" in w for w in words))
        self.assertIn("stroke-dasharray", svg)
        words = [e.text for e in self.draw(report, "U<1")[1].iter("{http://www.w3.org/2000/svg}text")]
        self.assertIn("V&D", words)
        with self.assertRaisesRegex(ValueError, "not placed"):
            self.draw(report, "C2")

    def test_empty_board(self):
        report = self.check(board(C1=two("A", "B")), "domain X A\ndomain Y B")
        self.draw(report)

    def test_large_board_is_fast(self):
        parts, lines = {}, ["domain LEFT N0 N1", "domain RIGHT N2 N3", "pair N4 N5"]
        for i in range(100):
            pads = [
                (
                    str(n),
                    -1.5 + 0.6 * (n % 6),
                    -1.4 + 2.8 * (n // 6),
                    f"N{(i + n) % 60}",
                )
                for n in range(12 if i % 5 == 0 else 2)
            ]
            parts[f"U{i}"] = part(4.4, 4, pads)
            x, y = 4 + i % 10 * 5, 4 + i // 10 * 3.8
            lines.append(f"place U{i} at {x} {y} rot {i % 3 * 45}")
            lines.append(f"want U{i}.1 U{(i + 60) % 100}.1 2")
        lines.append("apart LEFT RIGHT 3")
        start = time.monotonic()
        report = self.check(board((52, 45), **parts), "\n".join(lines))
        self.draw(report)
        self.draw(report, "U55")
        self.assertLess(time.monotonic() - start, 5)
        self.assertGreater(len(report["findings"]), 100)
        rows = shown(report["findings"])
        self.assertEqual(len(rows), 30)
        kinds = {row["kind"] for row in report["findings"]}
        self.assertEqual({row["kind"] for row in rows}, kinds)

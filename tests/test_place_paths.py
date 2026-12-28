"""Currents and signals that are followed from pad to pad."""

import tempfile
import unittest
from pathlib import Path

from util import load

load("kicad-pcb-place", "place")  # puts the package placing on the path

from placing.cells import saved
from placing.check import compare
from placing.paths import band, lane, shadow, unnamed_pairs
from placing.picture import picture
from placing.runs import brief, told
from placing.steps import parse
from test_place import applied
from test_place_check import Case, board, box, two


def text_problems(text):
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "steps.txt"
        file.write_text(text)
        return parse(file)


class Bands(unittest.TestCase):
    def test_facing_pads(self):
        origin, way, length, width = band(box(0, 0, 1, 2), box(4, 0.5, 5, 4))
        self.assertEqual((origin, way, length, width), ((1, 0.5), (1, 0), 3, 1.5))
        _, way, length, width = band(box(0, 6, 2, 7), box(0, 0, 2, 1))
        self.assertEqual((way, length, width), ((0, 1), 5, 2))

    def test_diagonal_pads(self):
        _, way, length, width = band(box(0, 0, 1, 1), box(4, 5, 5, 6))
        self.assertAlmostEqual(length, 5)
        self.assertAlmostEqual(way[0], 0.6)
        self.assertEqual(width, 1)

    def test_shadow_only_counts_inside(self):
        for way in (
            band(box(0, 0, 1, 2), box(6, 0, 7, 2)),
            band(box(6, 0, 7, 2), box(0, 0, 1, 2)),
        ):
            self.assertEqual(shadow(box(3, -1, 4, 0.5), *way), (0, 0.5))
            self.assertIsNone(shadow(box(-3, 0, 1, 2), *way))
            self.assertIsNone(shadow(box(3, 2, 4, 3), *way))
        way = band(box(0, 0, 2, 1), box(0, 6, 2, 7))
        self.assertEqual(shadow(box(1.5, 3, 5, 4), *way), (0, 0.5))

    def test_lane(self):
        self.assertEqual(lane([], 2), 2)
        self.assertEqual(lane([(0, 0.5), (0.4, 0.8), (1.5, 2)], 2), 0.7)
        self.assertEqual(lane([(0, 2)], 2), 0)


class Paths(Case):
    data = staticmethod(
        lambda: board(
            J1=two("GND", "IN"),
            Q1=two("IN", "OUT"),
            C1=two("IN", "GND"),
            R1=two("X", "Y"),
        )
    )
    start = "place J1 at 5 10\nplace Q1 at 15 10\npath J1.2 Q1.1 Q1.2\n"

    def test_free_way(self):
        report = self.check(self.data(), self.start + "place R1 at 10 12")
        self.assertEqual(report["findings"], [])
        (row,) = report["paths"]
        self.assertAlmostEqual(row["gaps_mm"], 8.3)
        self.assertEqual(row["bands"][0][0], "IN")

    def test_foreign_part_blocks(self):
        report = self.check(self.data(), self.start + "place R1 at 10 10")
        row = self.only(report, "path")
        self.assertEqual(row["refs"], ["R1"])
        self.assertIn("from J1.2 to Q1.1 is blocked by R1", row["text"])
        self.assertIn("0.00 of 0.50 mm", row["text"])

    def test_pads_on_the_net_do_not_block(self):
        # Pad 1 of C1 lies in the way, its ground pad does not.
        report = self.check(self.data(), self.start + "place C1 at 10 10.6 rot 270")
        self.assertEqual(report["findings"], [])

    def test_other_face_is_free(self):
        report = self.check(self.data(), self.start + "place R1 at 10 10 back")
        self.assertEqual(report["findings"], [])

    def test_own_part_turned_the_wrong_way(self):
        report = self.check(self.data(), "place J1 at 5 10\nplace Q1 at 15 10 rot 180\npath J1.2 Q1.1")
        self.assertIn("other pads of Q1", self.only(report, "path")["text"])

    def test_change_of_face_is_told(self):
        report = self.check(self.data(), "place J1 at 5 10\nplace Q1 at 15 10 back\npath J1.2 Q1.1")
        self.assertEqual(report["paths"][0]["changes_face"], [["J1.2", "Q1.1"]])

    def test_wrong_pins(self):
        for line, cause in (
            ("path J1.2 Q1.2", "J1.2 is on IN, Q1.2 is on OUT"),
            ("path J1.2 X9.1", "Unknown part X9"),
            ("path J1.2 Q1.7", "Q1 has no pad 7"),
            ("path J1.1 J1.2", "at least two parts"),
        ):
            report = self.check(self.data(), "place J1 at 5 10\nplace Q1 at 15 10\n" + line)
            self.assertIn(cause, self.only(report, "requirement")["text"])

    def test_unplaced_is_unmeasured(self):
        report = self.check(self.data(), "place J1 at 5 10\npath J1.2 Q1.1")
        self.assertEqual(report["unmeasured"][0]["unplaced"], ["Q1"])
        self.assertEqual(report["paths"], [])

    def test_another_blocker_is_the_same_fault(self):
        first = self.check(self.data(), self.start + "place R1 at 10 10")
        second = self.check(self.data(), self.start + "place C1 at 10 10 rot 180")
        self.assertNotIn("new", compare(first, second))
        third = self.check(self.data(), self.start + "place R1 at 10 14")
        self.assertEqual(len(compare(first, third)["solved"]), 1)


class Avoided(Case):
    """Parts placed next to pins go aside for a declared way."""

    @staticmethod
    def data():
        return board(
            J1=two("GND", "IN"),
            Q1=two("IN", "OUT"),
            U1=two("X", "Y"),
            R1=two("X", "Z"),
        )

    start = "place J1 at 5 10\nplace Q1 at 15 10\nplace U1 at 10 11.8\n"
    way = "path J1.2 Q1.1\n"
    step = "place R1 pads 1:U1.1 side top"

    def test_goes_aside(self):
        # Without the line the closest place is in the way.
        self.check(self.data(), self.start + self.step)
        before = self.layout.poses["R1"]
        self.assertEqual(self.layout.ways.pairs, {})
        text = self.start + self.step + "\n" + self.way
        report = self.check(self.data(), text)
        self.assertEqual(report["findings"], [])
        self.assertNotEqual(self.layout.poses["R1"], before)
        fixed = self.start + self.way + f"place R1 at {before[0] - 100} {before[1] - 60} rot {before[2]}"
        self.only(self.check(self.data(), fixed), "path")

    def test_limit_wins(self):
        text = self.start + self.way + self.step + "\nwant R1.1 U1.1 0.5"
        report = self.check(self.data(), text)
        self.assertEqual([f["kind"] for f in report["findings"]], ["path"])

    def test_causes(self):
        late = "place J1 at 5 10\nplace U1 at 10 11.8\n" + self.step + "\n"
        data = self.data()
        data["parts"]["K1"] = two("K", "IN")
        text = late + "place K1 at 17 13\nplace Q1 pads 1:J1.2 rot 0\n" + self.way
        text = text.replace("pads 1:J1.2 rot 0", "at 15 10")
        # Fixed coordinates are known from the start, so R1 goes aside.
        self.assertEqual(self.check(data, text)["findings"], [])
        text = text.replace("place Q1 at 15 10", "place Q1 at 15 1:J1.2")
        why = self.only(self.check(data, text), "path")["why"]
        self.assertEqual(why, "R1 was placed before Q1. Place R1 after")
        text = self.start + self.way + "place R1 at 10 10"
        why = self.only(self.check(self.data(), text), "path")["why"]
        self.assertEqual(why, "R1 has fixed coordinates")

    def test_stays_when_nothing_else_is_free(self):
        data = self.data()
        data["areas"] = [
            {"name": "", "faces": ["front"], "ring": ring}
            for ring in (
                box(100, 60, 140, 69.3),
                box(100, 70.6, 140, 90),
                box(100, 69, 106.2, 71),
                box(113.8, 69, 140, 71),
            )
        ]
        text = self.start + self.way + self.step
        report = self.check(data, text)
        self.assertIn("R1", self.layout.poses)
        (row,) = (f for f in report["findings"] if f["kind"] == "path")
        self.assertIn("R1 found no other place", row["why"])

    def test_blocked_way_is_no_reason_to_go(self):
        data = self.data()
        data["parts"]["R9"] = two("S", "T")
        plain = self.start + "place R9 at 7.6 10 rot 90\n"
        self.check(data, plain + self.step)
        before = self.layout.poses["R1"]
        self.check(data, plain + self.way + self.step)
        self.assertEqual(self.layout.poses["R1"], before)

    def test_align_leaves_the_way_free(self):
        text = self.start + self.way + "place R1 at 10 7\nalign R1 y to J1"
        self.check(self.data(), text)
        self.assertIn("would block the way J1.2 Q1.1", self.problems[0]["error"])

    def test_sites_name_the_way(self):
        self.check(self.data(), self.start + self.way)
        answer = self.layout.query("R1", [("1", "U1", "1")], side="top")
        self.assertIn("way J1.2 Q1.1", answer["without_other_parts"]["blocked_by"])

    def test_wrong_lines_do_not_stop_the_search(self):
        text = self.start + "path J1.2 Q1.2\npath J1.9 Q1.1\npath X1.1 Q1.1\n"
        self.check(self.data(), text + self.step)
        self.assertEqual(self.problems, [])


class Loops(Case):
    data = staticmethod(
        lambda: board(
            C1=two("IN", "GND"),
            Q1=two("IN", "SW"),
            Q2=two("SW", "GND"),
        )
    )
    start = "place C1 at 10 10 rot 270\nplace Q1 at 14 8\nplace Q2 at 14 12 rot 180\n"
    pins = "C1.1 Q1.1 Q1.2 Q2.1 Q2.2 C1.2"

    def test_area(self):
        report = self.check(self.data(), f"{self.start}loop {self.pins} max 20 'p. 4'")
        self.assertEqual(report["findings"], [])
        (row,) = report["loops"]
        # A trapezoid over the capacitor and a rectangle over the transistors.
        self.assertAlmostEqual(row["area_mm2"], 3.4 * (1.2 + 4) / 2 + 1.2 * 4, places=1)
        self.assertEqual(report["summary"]["loop_C1-Q1-Q2_mm2"], row["area_mm2"])
        self.assertEqual(self.steps[-1].opts["source"], "p. 4")

    def test_any_start(self):
        turned = "C1.2 C1.1 Q1.1 Q1.2 Q2.1 Q2.2"
        areas = {
            self.check(self.data(), f"{self.start}loop {pins}")["loops"][0]["area_mm2"] for pins in (self.pins, turned)
        }
        self.assertEqual(len(areas), 1)

    def test_limit(self):
        report = self.check(self.data(), f"{self.start}loop {self.pins} max 5 'p. 4'")
        row = self.only(report, "loop")
        self.assertIn("at most 5.0 (p. 4)", row["text"])

    def test_open_loop(self):
        report = self.check(self.data(), f"{self.start}loop C1.1 Q1.1 Q1.2 C1.2")
        self.assertIn("must join", self.only(report, "requirement")["text"])

    def test_picture_and_text(self):
        report = self.check(self.data(), f"{self.start}loop {self.pins} max 5")
        self.assertIn("stroke-dasharray", picture(self.layout, self.steps, report))
        result = {
            "status": "problems",
            "placed": 3,
            "unplaced": [],
            "problems": [],
            "check": brief(report),
        }
        self.assertIn('loops: ["C1.1"', told(result))


class Cells(Case):
    """Two converters with other names, the second one mirrored."""

    cell = """cell half
  place Q1 at 0 0
  place Q2 at 0 4 rot 180
  place C1 at -4 2 rot 270
  loop C1.1 Q1.1 Q1.2 Q2.1 Q2.2 C1.2 max 5 "p. 4"
  path Q1.2 Q2.1*
end
put half at 10 10
"""

    @staticmethod
    def data():
        parts = {}
        for low, end in ((1, ""), (11, "2")):
            supply, middle = "IN" + end, "SW" + end
            parts[f"C{low}"] = two(supply, "GND")
            parts[f"Q{low}"] = two(supply, middle)
            parts[f"Q{low + 1}"] = two(middle, "GND")
        return board(**parts)

    def test_every_copy_is_measured(self):
        for mirror in ("", " mirror x"):
            text = f"{self.cell}repeat half for Q11 at 28 10{mirror}"
            report = self.check(self.data(), text)
            first, second = report["loops"]
            self.assertEqual(second["pins"][:2], ["C11.1", "Q11.1"])
            self.assertAlmostEqual(first["area_mm2"], second["area_mm2"], places=1)
            self.assertEqual(
                [row["pins"] for row in report["paths"]],
                [["Q1.2", "Q2.1*"], ["Q11.2", "Q12.1*"]],
            )
            rows = [f for f in report["findings"] if f["kind"] == "loop"]
            self.assertEqual(len(rows), 2)
            self.assertEqual({r["limit_mm"] for r in rows}, {None})
            self.assertTrue(any(r["rule"].startswith("loop C11.1 Q11.1 Q11.2") for r in rows))
            self.assertTrue(any("steps.txt:9" in r["at"] for r in rows))

    def test_saved_cell(self):
        self.check(self.data(), self.cell)
        text = saved(self.layout, "half", "main.kicad_sch")
        data = self.data()
        names = {"C1": "C8", "Q1": "Q8", "Q2": "Q9"}
        for old, new in names.items():
            data["parts"][new] = data["parts"].pop(old)
        report = self.check(data, f"{text}repeat half for Q8 at 10 10")
        self.assertEqual(report["loops"][0]["pins"][:2], ["C8.1", "Q8.1"])
        self.assertEqual(len(report["paths"]), 1)

    def test_part_without_counterpart(self):
        data = self.data()
        del data["parts"]["C11"]
        layout, _, problems = applied(data, f"{self.cell}repeat half for Q11 at 28 10")
        self.assertEqual(len(problems), 1)
        self.assertIn("No counterpart for C1", problems[0]["error"])
        self.assertEqual([s.verb for s in layout.derived], ["loop", "path", "path"])


class Pairs(unittest.TestCase):
    def test_names(self):
        nets = {
            n: {("U1", n), ("J1", n)}
            for n in [
                "/USB_P",
                "/USB_N",
                "D+",
                "D-",
                "USB.DP",
                "USB.DM",
                "CANH",
                "CANL",
                "TXP",
                "TXN",
                "GATE_H",
                "GATE_L",
                "STOP",
                "STON",
                "LONE_P",
            ]
        }
        nets["V+"] = nets["V-"] = {("U1", str(i)) for i in range(20)}
        steps, _ = text_problems("pair TXP TXN")
        self.assertEqual(
            unnamed_pairs(nets, steps),
            [
                ["/USB_P", "/USB_N"],
                ["CANH", "CANL"],
                ["D+", "D-"],
                ["USB.DP", "USB.DM"],
            ],
        )


class Grammar(unittest.TestCase):
    def test_bad_lines(self):
        for line, cause in (
            ("path J1.1", "at least two pins"),
            ("path J1 Q1.1", "Unknown option|Expected REF.PIN|Missing"),
            ("loop C1.1 Q1.1 max x", "Expected a number"),
        ):
            _, problems = text_problems(line)
            self.assertRegex(problems[0]["error"], cause)

    def test_source_is_optional_word(self):
        for line in (
            'path J1.1 Q1.1 "DS p. 4"',
            'path J1.1 Q1.1 source "DS p. 4"',
            'loop J1.1 Q1.1 max 4 "DS p. 4"',
        ):
            (step,), problems = text_problems(line)
            self.assertEqual(problems, [])
            self.assertEqual(step.args[0], ["J1.1", "Q1.1"])
            self.assertEqual(step.opts["source"], "DS p. 4")

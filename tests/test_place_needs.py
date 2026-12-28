"""Gaps in the declared needs."""

from util import load

load("kicad-pcb-place", "place")  # puts the package placing on the path

from placing.runs import brief, told
from test_place_check import Case, board, part, two


def device():
    pins = [("1", -1, -1, "VIN"), ("2", -1, 1, "GND"), ("3", 1, -1, "SW")]
    return part(4, 4, [*pins, ("4", 1, 1, "FB")])


class Undeclared(Case):
    data = staticmethod(
        lambda: board(
            size=(60, 40),
            J1=two("VIN", "GND"),
            U1=device(),
            C1=two("VIN", "GND"),
            L1=two("SW", "+5V"),
            R1=two("+5V", "FB"),
            R2=two("FB", "GND"),
            R3=two("N1", "N2"),
        )
    )

    def found(self, text):
        return self.check(self.data(), text)["undeclared"]

    def test_nothing_without_needs(self):
        self.assertEqual(self.found("place U1 at 10 10"), {})

    def test_gaps(self):
        found = self.found("want R2.1 U1.4 1")
        self.assertEqual(found["supply_pins"], [["U1.1", "VIN", ["C1"]]])
        self.assertEqual([row[0] for row in found["currents"]], ["+5V", "SW", "VIN"])
        self.assertEqual(
            found["parts_at_pins"],
            [
                ["U1.1", "VIN", ["C1"]],
                ["U1.3", "SW", ["L1"]],
                ["U1.4", "FB", ["R1"]],
            ],
        )
        self.assertEqual(found["other_parts"], ["R3"])
        self.assertNotIn("second_pads", found)

    def test_second_pad(self):
        found = self.found("want C1.1 U1.1 1")
        self.assertEqual(found["second_pads"], [["C1.2", "GND", "U1"]])
        self.assertNotIn("supply_pins", found)

    def test_complete_list(self):
        text = """want C1.1 U1.1 1
            want C1.2 U1.2 1
            want R1.2 U1.4 1
            want R2.1 U1.4 1
            path J1.1 U1.1
            path U1.3 L1.1 L1.2 R1.1
            want R3.1 R3.2 9"""
        self.assertEqual(self.found(text), {})

    def test_printed(self):
        report = self.check(self.data(), "want R2.1 U1.4 1")
        self.assertEqual(report["findings"], [])
        result = {"status": "ok", "placed": 0, "unplaced": [], "problems": []}
        text = told(result | {"check": brief(report)})
        self.assertIn("not mentioned, supply pins: U1.1 VIN (C1)", text)

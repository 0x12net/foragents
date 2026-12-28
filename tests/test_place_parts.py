"""Sheets, frames, netlist and loops of the placement scripts."""

import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

from util import load

load("kicad-pcb-place", "place")  # puts the package placing on the path

from placing.frames import infer_name, sections
from placing.loops import crossings, enclosed, problems
from placing.netlist import native_net, parse
from placing.sheets import project_sheets


class Frames(unittest.TestCase):
    def test_dividers(self):
        sch = """(kicad_sch (text "RS-422" (at 1 1 0)) (text "DC/DC" (at 11 1 0))
        (text "Sensor" (at 11 12 0))
        (polyline (pts (xy 10 0) (xy 10 20)))
        (polyline (pts (xy 10 10) (xy 20 10)))
        (wire (pts (xy 0 5) (xy 10 5)))
        (symbol (at 2 15 0) (property "Reference" "U1"))
        (symbol (at 11 6 0) (property "Reference" "U2"))
        (symbol (at 11 15 0) (property "Reference" "U3")))"""
        self.assertEqual(
            sections(sch, {"U1", "U2", "U3"}),
            {"RS-422": ["U1"], "DC/DC": ["U2"], "Sensor": ["U3"]},
        )

    def test_untitled_sections(self):
        diagram = """(kicad_sch
            (rectangle (start 0 0)(end 10 10))
            (symbol (at 2 3 0)(property "Reference" "U1"))
            (symbol (at 3 4 0)(property "Reference" "D1"))
            (symbol (at 13 4 0)(property "Reference" "U2"))
            (symbol (at 14 5 0)(property "Reference" "L2")))"""
        parts = {r: {"value": r} for r in ("U1", "D1", "U2", "L2")}
        nets = {"/422TX_N": [("U1", "1")], "/SW_5V": [("U2", "2")]}
        self.assertEqual(
            sections(diagram, parts, nets),
            {"RS-422 · U1 · U1": ["D1", "U1"], "Power 5V · U2 · U2": ["L2", "U2"]},
        )

    def test_can_logic_is_not_the_bus(self):
        self.assertEqual(
            infer_name(["U1"], {"U1": {"value": "MCU"}}, {"/CAN1_TX": [("U1", "1")]}),
            "U1 · MCU",
        )


class ProjectSheets(unittest.TestCase):
    def test_local_tree(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "main.kicad_sch"
            child = base / "sub" / "audio.kicad_sch"
            child.parent.mkdir()

            def sheet(link):
                return f'(sheet (property "Sheet file" "{link}"))'

            root.write_text("(kicad_sch " + sheet("sub/audio.kicad_sch") * 2 + ")")
            with self.assertRaisesRegex(ValueError, "Missing"):
                project_sheets(root)
            child.write_text("(kicad_sch)")
            self.assertEqual(project_sheets(root), {root: root.name, child: "sub/audio.kicad_sch"})
            for link in [
                "../main.kicad_sch",
                "../../outside.kicad_sch",
                str(root),
                "${ENV}/main.kicad_sch",
            ]:
                child.write_text("(kicad_sch " + sheet(link) + ")")
                with self.subTest(link=link), self.assertRaises(ValueError):
                    project_sheets(root)
            child.unlink()
            child.symlink_to(root)
            with self.assertRaisesRegex(ValueError, "symlinks"):
                project_sheets(root)


SQUARE = [(0, 0), (4, 0), (4, 4), (0, 4)]


def area(points):
    return enclosed(points, crossings(points))


def bridge(caps=1):
    """Two transistors and input capacitors in schematic form."""

    def part(*pins):
        return {
            "dnp": False,
            "pins": [{"number": n, "function": f, "net": net} for n, f, net in pins],
        }

    parts = {
        "Q1": part(("1", "S_1", "SW"), ("2", "S_2", "SW"), ("4", "G", "HG"), ("5", "D_5", "V")),
        "Q2": part(("1", "S", "GND"), ("4", "G", "LG"), ("5", "D", "SW")),
    }
    for i in range(caps):
        parts[f"C{i + 1}"] = part(("1", None, "V"), ("2", None, "GND"))
    nets = {}
    for ref, item in parts.items():
        for pin in item["pins"]:
            nets.setdefault(pin["net"], []).append((ref, pin["number"]))
    return parts, nets


class PowerLoop(unittest.TestCase):
    def setUp(self):
        self.parts, self.nets = bridge()

    def test_area(self):
        self.assertAlmostEqual(area(SQUARE), 16)
        self.assertAlmostEqual(area(SQUARE[::-1]), 16)
        # Concave outlines count exactly.
        self.assertAlmostEqual(area([(0, 0), (4, 0), (4, 4), (2, 1)]), 6)
        # A crossed order has two opposite lobes of 4 each, not zero.
        crossed = [(0, 0), (4, 4), (4, 0), (0, 4)]
        self.assertEqual(len(crossings(crossed)), 1)
        self.assertAlmostEqual(area(crossed), 8)
        # Lobes that only touch at one vertex do not cancel either.
        touching = [(0, 0), (2, 0), (2, 2), (4, 2), (4, 4), (2, 4), (2, 2), (0, 2)]
        self.assertAlmostEqual(area(touching), 8)
        # Doubly enclosed copper counts twice.
        self.assertAlmostEqual(area(SQUARE * 2), 32)
        self.assertEqual(area([(0, 0), (1, 1), (2, 2), (3, 3)]), 0)

    def test_problems(self):
        def found(pads):
            return " ".join(problems({"pads": pads}, self.parts, self.nets))

        pads = ["C1.1", "Q1.5", "Q1.1", "Q2.5", "Q2.1", "C1.2"]
        self.assertEqual(found(pads), "")
        self.assertIn("listed 2 times", found([*pads[:-1], pads[0]]))
        text = found(["C1.1", "Q1.9", "Q8.1", "Q2.5", "Q2.1", "C1.2"])
        self.assertIn("missing pin Q1.9", text)
        self.assertIn("['1', '2', '4', '5']", text)
        self.assertIn("missing part Q8", text)
        self.assertIn("one net", found(["C1.2", *pads[1:-1], "C1.1"]))
        self.assertIn("between two nets", found(["C1.1", "Q1.5", *pads[3:]] + ["X"]))
        self.assertIn("even number", found(pads[:-1]))
        self.assertIn("not a reference.pad", found(["C1", *pads[1:]]))
        self.parts["C1"]["dnp"] = True
        self.assertIn("C1 is not populated", found(pads))


class Import(unittest.TestCase):
    def test_hierarchy(self):
        data = ET.fromstring("""<export><components>
        <comp ref="U1"><sheetpath names="/unit/" tstamps="/123/"/><tstamps>456 789</tstamps></comp>
        <comp ref="X1"><property name="exclude_from_board"/></comp>
        </components><nets><net name="n"><node ref="U1" pin="1"/><node ref="X1" pin="2"/></net></nets></export>""")
        parts, nets = parse(data)
        self.assertEqual(parts["U1"]["path"], "/123/456")
        self.assertEqual(nets, {"n": [("U1", "1")]})

    def test_literal_slash(self):
        self.assertEqual(native_net("Net-(U1-A/B)"), "Net-(U1-A{slash}B)")
        self.assertEqual(native_net("/channel/PWM"), "/channel/PWM")

import json
import unittest

from util import FIXTURES, load

lcsc = load("kicad-footprint-create", "lcsc")
REC = json.loads((FIXTURES / "lcsc_C7950.json").read_text(encoding="utf-8"))  # LM358DR2G, SOIC-8


def kicad_soic8():
    """SOIC-8 as KiCad draws it: pins in columns, pin 1 top left (the EasyEDA one has them in rows)."""
    pads = []
    for i in range(4):
        y = -1.905 + 1.27 * i
        pads.append({"num": str(i + 1), "x": -2.705, "y": y, "w": 1.95, "h": 0.56, "rot": 0.0})
        pads.append({"num": str(8 - i), "x": 2.705, "y": y, "w": 1.95, "h": 0.56, "rot": 0.0})
    for p in pads:
        p.update(shape="roundrect", drill=0.0, slot=0.0, layer="F.Cu")
    return pads


class Footprint(unittest.TestCase):
    def test_parse(self):
        fp = lcsc.parse_fp(REC)
        pads = {p["num"]: p for p in fp["pads"]}
        self.assertEqual(sorted(pads), [str(i) for i in range(1, 9)])
        self.assertAlmostEqual(pads["1"]["x"], -1.905)  # bottom left, y down
        self.assertAlmostEqual(pads["1"]["y"], 2.705, places=3)
        self.assertEqual(lcsc.eff_size(pads["1"]["w"], pads["1"]["h"], pads["1"]["rot"])[1] > 1.5, True)
        self.assertEqual(fp["model"]["uuid"], "7abc64c95a1a4a04a4ef38f9097c870b")

    def test_turned_match(self):
        deg, t, res, n, diffs = lcsc.compare_fp(kicad_soic8(), lcsc.parse_fp(REC)["pads"])
        self.assertEqual((deg, n, diffs), (270, 8, []))  # KiCad = EasyEDA turned 270° CCW
        self.assertAlmostEqual(abs(t[0]) + abs(t[1]), 0, places=3)

    def test_moved_pad_and_numbering(self):
        k = kicad_soic8()
        k[0]["x"] -= 0.3  # pad 1 moved out
        k[1]["num"] = "9"  # pad 8 renumbered
        _, _, _, _, diffs = lcsc.compare_fp(k, lcsc.parse_fp(REC)["pads"])
        self.assertTrue(any(d.startswith("pad 1: EasyEDA centre off by (0.3") for d in diffs), diffs)
        self.assertIn("pad 9: numbered 8 in EasyEDA", diffs)

    def test_model_placement(self):
        m = {"origin": (0.0, 0.0), "z": 0.0, "rotation": [0.0, 0.0, 0.0]}
        box = (-2.45, -3.0, 0.0, 2.45, 3.0, 1.7)  # the EasyEDA SOIC-8 STEP: leads along y
        self.assertEqual(lcsc.kicad_placement(m, box), ((0, 0, 0), (0, 0, 0)))
        off, rot = lcsc.kicad_placement(m, box, 270)  # verified by render: pin-1 dot at pin 1
        self.assertEqual(rot, (0, 0, 90))
        # 1x40 header: STEP pins at x -99.06..0, EasyEDA origin mid-row; KiCad pin 1 at 0,0, row down
        m = {"origin": (0.0, 0.0), "z": -3.0, "rotation": [0.0, 0.0, 0.0]}
        off, rot = lcsc.kicad_placement(m, (-100.33, -1.27, -3.0, 1.27, 1.27, 8.5), 270, (0.0, 49.53))
        self.assertEqual(rot[2], 90)
        self.assertAlmostEqual(off[0], 0, places=3)
        self.assertAlmostEqual(off[1], -99.06, places=3)
        self.assertAlmostEqual(off[2], 0, places=3)

    def test_step_box_uses_vertices(self):
        text = ("#1 = CARTESIAN_POINT('', (0., 0., 0.));\n#2 = CARTESIAN_POINT('', (1., 2., 3.));\n"
                "#3 = CARTESIAN_POINT('', (50., 50., 50.));\n#4 = VERTEX_POINT('', #1);\n#5 = VERTEX_POINT('', #2);\n")
        self.assertEqual(lcsc.step_box(text), (0, 0, 0, 1, 2, 3))


class Symbol(unittest.TestCase):
    def test_parse(self):
        pins = {n: nm for _, n, nm, _ in lcsc.parse_sym(REC)}
        self.assertEqual(pins["1"], "1OUT")
        self.assertEqual(pins["8"], "VCC")

    def test_compare(self):
        theirs = {n: nm for _, n, nm, _ in lcsc.parse_sym(REC)}
        ours = dict(theirs, **{"4": "GND", "8": "V+"})
        ours["3"] = "1in+"  # case and punctuation do not count
        del ours["7"]
        self.assertEqual(lcsc.compare_sym(ours, theirs),
                         ["pin 7: EasyEDA has 2OUT, ours has no such pin", "pin 8: V+ vs EasyEDA VCC"])

    def test_csv(self):
        self.assertEqual(lcsc.csv_pins(FIXTURES / "mic.csv"), {"1": "VDD", "4": "OUT", "2": "GND", "3": "GND"})


if __name__ == "__main__":
    unittest.main()

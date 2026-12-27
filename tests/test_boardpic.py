import unittest

from util import load

bp = load("kicad-cli", "boardpic")

BOARD = """(kicad_pcb
\t(footprint "localLib:Carrier_X"
\t\t(layer "F.Cu")
\t\t(model "${KIPRJMOD}/x.step"
\t\t\t(offset
\t\t\t\t(xyz 0 0 0)
\t\t\t)
\t\t)
\t)
\t(footprint "Resistor_SMD:R_0402"
\t\t(layer "F.Cu")
\t\t(model "r.step"
\t\t\t(offset
\t\t\t\t(xyz 0 0 0)
\t\t\t)
\t\t)
\t)
\t(segment
\t\t(layer "F.Cu")
\t)
)
"""


class BoardPic(unittest.TestCase):
    def test_hide_one_footprint(self):
        text, hidden = bp.hide_footprints(BOARD, ["Carrier"])
        self.assertEqual(hidden, ["localLib:Carrier_X"])
        self.assertNotIn("x.step", text)
        self.assertIn("r.step", text)
        self.assertIn("(segment", text)
        self.assertEqual(text.count("("), text.count(")"))

    def test_hide_nothing(self):
        self.assertEqual(bp.hide_footprints(BOARD, []), (BOARD, []))

    def test_frame_has_the_shape_of_the_board(self):
        self.assertEqual(bp.aspect('<svg width="24mm" viewBox="0.0000 0.0000 48.0 24.0">'), 2)
        self.assertEqual([bp.frame_size(r) for r in (1, 2, .5, 10)], [(2200, 2200), (2200, 1100), (1100, 2200), (2200, 500)])

    def test_strip_models(self):
        text = bp.strip_models(BOARD)
        self.assertNotIn(".step", text)
        self.assertEqual(text.count("(footprint"), 2)
        self.assertEqual(text.count("("), text.count(")"))

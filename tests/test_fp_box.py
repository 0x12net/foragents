import re
import unittest

from util import FIXTURES, load

fp = load("kicad-footprint-create", "fp")

POLY = """\t(fp_poly
\t\t(pts
\t\t\t(xy -0.7375 -1.88)
\t\t\t(xy 1.475 -1.88)
\t\t\t(xy 1.475 1.88)
\t\t\t(xy -1.475 1.88)
\t\t\t(xy -1.475 -1.1425)
\t\t)
\t\t(stroke
\t\t\t(width 0.1)
\t\t\t(type solid)
\t\t)
\t\t(fill no)
\t\t(layer "F.Fab")
\t)
"""


def pad(num, x, y):
    return (f'\t(pad "{num}" smd roundrect\n\t\t(at {x} {y})\n\t\t(size 0.8 0.8)\n'
            f'\t\t(layers "F.Cu" "F.Mask" "F.Paste")\n\t\t(roundrect_rratio 0.25)\n\t)\n')


def fab_points(t):
    block = re.search(r"\(pts\n((?:\t+\(xy [^)]*\)\n)+)", t).group(1)
    return {tuple(map(float, xy.split())) for xy in re.findall(r"\(xy ([^)]*)\)", block)}


class FabChamfer(unittest.TestCase):
    CASES = {  # pin 1 position -> the two points of the cut (cut 0.7375 along x, 0.7375 along y)
        (-0.85, -1.23): {(-0.7375, -1.88), (-1.475, -1.1425)},  # top-left: unchanged
        (0.85, -1.23): {(0.7375, -1.88), (1.475, -1.1425)},     # top-right
        (0.85, 1.23): {(0.7375, 1.88), (1.475, 1.1425)},        # bottom-right
        (-0.85, 1.23): {(-0.7375, 1.88), (-1.475, 1.1425)},     # bottom-left
    }

    def test_cut_follows_pin1(self):
        for (x, y), cut in self.CASES.items():
            with self.subTest(pin1=(x, y)):
                pts = fab_points(fp.fab_chamfer_to_pin1(POLY + pad("1", x, y)))
                self.assertEqual(len(pts), 5)
                self.assertTrue(cut <= pts, pts)
                corners = {(sx * 1.475, sy * 1.88) for sx in (-1, 1) for sy in (-1, 1)}
                self.assertEqual(len(corners & pts), 3, pts)  # the cut corner is gone


class BoxExtras(unittest.TestCase):
    def test_split(self):
        spec, extras = fp.split_box_extras((FIXTURES / "mic_box.yaml").read_text())
        self.assertNotIn("pad_shape", spec)
        self.assertNotIn("model_rotate", spec)
        self.assertEqual(extras, {"Test_LGA-4_3.76x2.95mm": {"pad_shape": "circle",
                                                             "model_rotate": "[0, 0, 90]"}})

    def test_circle_pads(self):
        t = fp.circle_pads(pad("1", 0, 0) + pad("2", 1, 0).replace("0.8 0.8", "0.8 0.5"))
        self.assertIn('(pad "1" smd circle', t)
        self.assertIn('(pad "2" smd roundrect', t)  # not square: kept
        self.assertEqual(t.count("roundrect_rratio"), 1)

    def test_roundrect_pads(self):
        rect = ('\t(pad "1" smd rect\n\t\t(at -0.425 -0.725)\n\t\t(size 0.65 0.85)\n'
                '\t\t(layers "F.Cu" "F.Mask" "F.Paste")\n\t\t(uuid "x")\n\t)\n')
        tht = '\t(pad "2" thru_hole rect\n\t\t(at 0 0)\n\t\t(size 1 1)\n\t\t(layers "*.Cu" "*.Mask")\n\t)\n'
        t = fp.roundrect_pads(rect + tht + pad("3", 1, 1))
        self.assertIn('(pad "1" smd roundrect\n', t)
        self.assertIn('(layers "F.Cu" "F.Mask" "F.Paste")\n\t\t(roundrect_rratio 0.25)\n\t\t(uuid "x")', t)
        self.assertIn('(pad "2" thru_hole rect', t)  # THT untouched
        self.assertEqual(t.count("roundrect_rratio"), 2)  # pad 3 was roundrect already

    def test_model_rotate(self):
        t = fp.set_model_rotate(fp.MODEL_BLOCK.format("m.step"), "[0, 0, 90]")
        self.assertIn("(rotate\n\t\t\t(xyz 0 0 90)", t)
        self.assertIn("(offset\n\t\t\t(xyz 0 0 0)", t)


class PlacePoint(unittest.TestCase):
    """Model point -> FP coordinates (y down); checked against KiCad 10 renders."""

    def near(self, a, b):
        for x, y in zip(a, b):
            self.assertAlmostEqual(x, y, places=6)

    def test_identity_flips_y(self):
        self.near(fp.place_point((1, 2, 3), [1, 1, 1], [0, 0, 0], [0, 0, 0]), (1, -2, 3))

    def test_z_turns_clockwise_from_top(self):
        self.near(fp.place_point((1, 0, 0), [1, 1, 1], [0, 0, 90], [0, 0, 0]), (0, 1, 0))

    def test_x_minus_90_stands_model_y_up(self):
        # connector models drawn lying (mating face along +y): file rotate -90 0 0, dialog shows 90
        self.near(fp.place_point((0, 1, 0), [1, 1, 1], [-90, 0, 0], [0, 0, 0]), (0, 0, 1))

    def test_offset_after_rotation(self):
        self.near(fp.place_point((0, 1, 0), [2, 2, 2], [-90, 0, 0], [0, -7.3, 3.5]), (0, 7.3, 5.5))


if __name__ == "__main__":
    unittest.main()

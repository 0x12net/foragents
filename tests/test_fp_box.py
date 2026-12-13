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

    def test_model_rotate(self):
        t = fp.set_model_rotate(fp.MODEL_BLOCK.format("m.step"), "[0, 0, 90]")
        self.assertIn("(rotate\n\t\t\t(xyz 0 0 90)", t)
        self.assertIn("(offset\n\t\t\t(xyz 0 0 0)", t)


if __name__ == "__main__":
    unittest.main()

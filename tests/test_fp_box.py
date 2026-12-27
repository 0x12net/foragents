import re
import tempfile
import unittest
from pathlib import Path

from util import FIXTURES, load

fp = load("kicad-footprint", "fp")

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
        ep = fp.roundrect_pads(rect.replace("0.65 0.85", "2.6 2.6"))
        self.assertIn("(roundrect_rratio 0.0961538)", ep)  # radius 0.25 mm, KLC F6.3
        paste = rect.replace('"F.Cu" "F.Mask" ', "")
        self.assertEqual(fp.roundrect_pads(paste), paste)
        self.assertIn('(pad "2" thru_hole rect', t)  # THT untouched
        self.assertEqual(t.count("roundrect_rratio"), 2)  # pad 3 was roundrect already

    def test_model_rotate(self):
        t = fp.set_model_rotate(fp.MODEL_BLOCK.format("m.step"), "[0, 0, 90]")
        self.assertIn("(rotate\n\t\t\t(xyz 0 0 90)", t)
        self.assertIn("(offset\n\t\t\t(xyz 0 0 0)", t)


class Origin(unittest.TestCase):
    def flag(self, body):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.kicad_mod"
            f.write_text('(footprint "x"\n' + body + ")\n")
            return fp.origin_flag(f)

    def test_centred_body(self):
        self.assertIsNone(self.flag(POLY))

    def test_origin_on_pin1(self):
        self.assertIn("(+1.90, +3.40)", self.flag(
            '(fp_rect (start -2.5 -1.2) (end 6.3 8) (layer "F.Fab"))'))

    def test_circle_uses_its_radius(self):
        self.assertIsNone(self.flag('(fp_circle (center 0 0) (end 5 0) (layer "F.Fab"))'))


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


def line(a, b, layer):
    return (f'\n\t(fp_line\n\t\t(start {a[0]} {a[1]})\n\t\t(end {b[0]} {b[1]})\n\t\t(stroke\n\t\t\t(width 0.05)\n'
            f'\t\t\t(type solid)\n\t\t)\n\t\t(layer "{layer}")\n\t)')


def contour(pts, layer):
    return "".join(line(a, b, layer) for a, b in zip(pts, pts[1:] + pts[:1]))


def triangle(*pts):
    return ("\n\t(fp_poly\n\t\t(pts\n" + "".join(f"\t\t\t(xy {x} {y})\n" for x, y in pts)
            + '\t\t)\n\t\t(stroke\n\t\t\t(width 0.12)\n\t\t\t(type solid)\n\t\t)\n\t\t(fill yes)\n\t\t(layer "F.SilkS")\n\t)')


class Courtyard(unittest.TestCase):
    # body 4 x 4 with two tabs on top (pads), a slot between them
    SLOT = [(-2, -2), (-1.5, -2), (-1.5, -3), (-0.5, -3), (-0.5, -2), (0.5, -2), (0.5, -3), (1.5, -3), (1.5, -2),
            (2, -2), (2, 2), (-2, 2)]

    def test_slot_filled_steps_kept(self):
        t = "(footprint" + contour(self.SLOT, "F.CrtYd") + "\n)"
        ring = fp.courtyard_ring(fp.simple_courtyard(t))
        self.assertEqual(set(ring), {(-2, -2), (-1.5, -2), (-1.5, -3), (1.5, -3), (1.5, -2), (2, -2), (2, 2), (-2, 2)})

    def test_clean_contour_untouched(self):
        t = "(footprint" + contour([(-2, -2), (2, -2), (2, 2), (-2, 2)], "F.CrtYd") + "\n)"
        self.assertEqual(fp.simple_courtyard(t), t)


class Pin1Arrow(unittest.TestCase):
    BODY = contour([(-2, -5), (2, -5), (2, 5), (-2, 5)], "F.Fab")

    def tip(self, pads, mark):
        t = fp.pin1_arrow("(footprint" + self.BODY + triangle(*mark) + "\n" + pads + ")")
        return next(fp.graphic_points(g)[0] for g in fp.sexpr(t) if isinstance(g, list) and fp.is_triangle(g))

    def test_centred_on_the_pad(self):
        x, y = self.tip(pad("1", -2.8, 0), [(-2.3, -0.7), (-2.6, -1.2), (-2.0, -1.2)])
        self.assertAlmostEqual(x, -2.8)  # still above the pad, moved to its centre
        self.assertAlmostEqual(y, -0.66)

    def test_not_under_the_body(self):
        long_pad = pad("1", -1.8, 0).replace("0.8 0.8", "3 0.8")
        x, y = self.tip(long_pad, [(-1.8, -0.7), (-2.1, -1.2), (-1.5, -1.2)])
        self.assertAlmostEqual(x, -3.56)  # from the outer end of the pad
        self.assertAlmostEqual(y, 0)


if __name__ == "__main__":
    unittest.main()

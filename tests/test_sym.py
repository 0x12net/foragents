import shutil
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from util import FIXTURES, load, require_klt

sym = load("kicad-symbol", "sym")


class Verify(unittest.TestCase):
    def test_good_table(self):
        errs, warns, meta, by_num = sym.verify(FIXTURES / "mic.csv", 4)
        self.assertEqual(errs, [])
        self.assertEqual(sorted(by_num), ["1", "2", "3", "4"])

    def test_comment_in_the_metadata(self):
        lines = (FIXTURES / "mic.csv").read_text().splitlines(keepends=True)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.csv"
            f.write_text("".join([lines[0], "# a comment\n", *lines[1:]]))
            self.assertEqual(sym.verify(f, 4)[0], [])
            rows = sym.parse_csv(f)[2]
        self.assertEqual([n for n, _ in rows], [n + 1 for n, _ in sym.parse_csv(FIXTURES / "mic.csv")[2]])

    def test_pad_count_mismatch(self):
        errs, *_ = sym.verify(FIXTURES / "mic.csv", 5)
        self.assertTrue(any("package has 5 pads" in e for e in errs), errs)

    def test_stack_needs_one_type(self):
        errs, *_ = sym.verify(FIXTURES / "stack_types_differ.csv")
        self.assertTrue(any("need one type" in e for e in errs), errs)


class PinsAgainstPads(unittest.TestCase):
    FP = ('(pad "1" smd rect (at 0 0)) (pad "2" smd rect (at 1 0)) (pad "SH" thru_hole oval (at 2 0)) '
          '(pad "MP" smd rect (at 3 0)) (pad "" np_thru_hole circle (at 4 0))')

    def test_match_ignores_mp_and_npth(self):
        self.assertEqual(sym.pin_pad_diff(["1", "2", "SH"], self.FP), [])
        self.assertEqual(sym.pin_pad_diff(["1", "2", "SH", "MP"], self.FP), [])

    def test_unquoted_numbers_of_old_files(self):
        self.assertEqual(sym.pin_pad_diff(["1", "2"], "(pad 1 smd rect (at 0 0)) (pad 2 smd rect (at 1 0))"), [])

    def test_same_count_other_numbers(self):
        self.assertEqual(sym.pin_pad_diff(["1", "2", "3"], self.FP),
                         ["pins without a pad: 3", "pads without a pin: SH"])


@require_klt(bool(sym.klt.klt_commit()))
class Stacks(unittest.TestCase):
    """Hidden-pin stacks: lowest number visible, hidden pins of a power stack passive."""

    def test_normalize(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "stack.kicad_sym"
            shutil.copy(FIXTURES / "stack.kicad_sym", f)
            self.assertEqual(sym.normalize_stacks(f), ["GND [2,3]"])
            from kicad_sym import KicadLibrary
            pins = {p.number: p for p in KicadLibrary.from_file(f).symbols[0].pins}
        self.assertEqual((pins["2"].etype, pins["2"].is_hidden), ("power_in", False))
        self.assertEqual((pins["3"].etype, pins["3"].is_hidden), ("passive", True))
        self.assertFalse(any(p.number.startswith("[") for p in pins.values()), "native stack made")


class Layout(unittest.TestCase):
    """fit_body, spread_pairs and place_nc on plain pins."""

    @dataclass
    class Pin:
        name: str
        rotation: int
        posx: float
        posy: float
        length: float = 2.54
        is_hidden: bool = False
        etype: str = "input"

    def column(self, rotation, *ys, name="A0"):
        return [self.Pin(name, rotation, 0, y) for y in ys]

    def test_body_follows_names(self):
        half, top, bottom, _ = sym.fit_body(self.column(0, 2.54, 0, -2.54) + self.column(180, 2.54, 0, -2.54), 99)
        self.assertEqual((half, top, bottom), (5.08, 5.08, -5.08))
        wide = sym.fit_body(self.column(0, 0, name="LONG_PIN_NAME") + self.column(180, 0, name="LONG_PIN_NAME"), 99)
        self.assertGreater(wide[0], 15)

    def test_large_body_stays_centred(self):
        ys = [2.54 * i for i in range(10)]  # even count: the gaps cannot be equal on the grid
        _, top, bottom, dy = sym.fit_body(self.column(0, *ys), 99)
        self.assertAlmostEqual(top, -bottom)
        self.assertAlmostEqual((ys[-1] + dy) / 2.54, round((ys[-1] + dy) / 2.54), places=6)

    def test_top_name_fits_the_height(self):
        pins = self.column(0, 0) + [self.Pin("LONG_SUPPLY", 270, 0, 9)]
        _, top, bottom, _ = sym.fit_body(pins, 99)
        self.assertGreater(top - bottom, sym.text_width("LONG_SUPPLY"))

    def test_overbar_is_not_text(self):
        self.assertEqual(sym.text_width("~{RESET}"), sym.text_width("RESET"))

    def test_two_pins_spread(self):
        pins = self.column(0, 0, -2.54) + self.column(180, 0, -2.54)
        sym.spread_pairs(pins)
        self.assertEqual([p.posy for p in pins], [2.54, -2.54, 2.54, -2.54])

    def test_nc_on_the_outline(self):
        ncs = [self.Pin("NC", 180, 9, 9, is_hidden=True, etype="no_connect") for _ in range(4)]
        gnd = self.Pin("GND", 90, 0, -7.62)
        sym.place_nc(ncs, [gnd], 7.62, 5.08, -5.08)
        self.assertEqual([(p.posx, p.posy) for p in ncs], [(2.54, -5.08), (-2.54, -5.08), (5.08, -5.08), (-5.08, -5.08)])


if __name__ == "__main__":
    unittest.main()

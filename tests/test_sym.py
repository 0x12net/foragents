import shutil
import tempfile
import unittest
from pathlib import Path

from util import FIXTURES, load, require_klt

sym = load("kicad-symbol-create", "sym")


class Verify(unittest.TestCase):
    def test_good_table(self):
        errs, warns, meta, by_num = sym.verify(FIXTURES / "mic.csv", 4)
        self.assertEqual(errs, [])
        self.assertEqual(sorted(by_num), ["1", "2", "3", "4"])

    def test_pad_count_mismatch(self):
        errs, *_ = sym.verify(FIXTURES / "mic.csv", 5)
        self.assertTrue(any("package has 5 pads" in e for e in errs), errs)

    def test_stack_needs_one_type(self):
        errs, *_ = sym.verify(FIXTURES / "stack_types_differ.csv")
        self.assertTrue(any("need one type" in e for e in errs), errs)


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


if __name__ == "__main__":
    unittest.main()

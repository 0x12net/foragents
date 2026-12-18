import tempfile
import unittest
from pathlib import Path

from util import load

fab = load("kicad-cli", "fab")


class Flags(unittest.TestCase):
    """kicad-cli arguments of the steps whose flags are easy to lose."""

    def calls(self, opt):
        seen = []
        real = fab.kicad
        fab.kicad = lambda *args: seen.append(args) or 0
        try:
            with tempfile.TemporaryDirectory() as d:
                d = Path(d)
                fab.build(opt, d, "main", "name", d / "out")
        finally:
            fab.kicad = real
        return {" ".join(args[:3]): args for args in seen}

    def test_cpl_excludes_dnp(self):
        self.assertIn("--exclude-dnp", self.calls("c")["pcb export pos"])

    def test_gerbers_check_zones(self):
        calls = self.calls("g")
        self.assertIn("--check-zones", calls["pcb export gerbers"])
        self.assertNotIn("--check-zones", calls["pcb export drill"])


if __name__ == "__main__":
    unittest.main()

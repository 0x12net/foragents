import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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


class Corrections(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.addCleanup(fab.failures.clear)

    def test_tables_without_final_newline(self):
        a, b = self.dir / "a.csv", self.dir / "b.csv"
        a.write_text("Designator,Package\n,SOT-23,,,180")
        b.write_text("Designator,Package\nU1,,,,90")
        self.assertEqual(fab.merge_corrections([a, b]).splitlines()[1:], [",SOT-23,,,180", "U1,,,,90"])

    def test_unusable_table_is_a_failure(self):
        bad = self.dir / "bad.csv"
        bad.write_text("<html>")
        for source in (str(bad), str(self.dir / "gone.csv")):
            self.assertFalse(fab.fetch_corrections(source, self.dir / "out.csv"))
        self.assertEqual(len(fab.failures), 2)

    def test_only_the_header_is_renamed(self):
        f = self.dir / "x.csv"
        f.write_text("Ref,Side\nR1,SideView_Ref\n")
        fab.rename_columns(f, [("Ref", "Designator"), ("Side", "Layer")])
        self.assertEqual(f.read_text(), "Designator,Layer\nR1,SideView_Ref\n")

    def test_nothing_built_is_a_failure(self):
        git = lambda *a: subprocess.run(["git", "-C", str(self.dir), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                        check=True, capture_output=True)  # noqa: E731
        git("init", "-q")
        (self.dir / "main.kicad_pro").write_text("{}")
        git("add", ".")
        git("commit", "-qm", "x")
        with mock.patch.object(fab, "DATA", self.dir / "data"), mock.patch("sys.argv", ["fab.py", str(self.dir), "-b"]), \
                contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as e:
            fab.main()
        self.assertEqual(e.exception.code, 1)
        self.assertIn("nothing built", out.getvalue())
        self.assertEqual(list((self.dir / "data" / "fab").iterdir()), [])


if __name__ == "__main__":
    unittest.main()

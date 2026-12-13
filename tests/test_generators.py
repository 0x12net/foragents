"""End-to-end: the official generators through sym.py/fp.py. Needs `klt.py setup --yes`."""
import os
import re
import shutil
import subprocess
import sys
import unittest

from util import FIXTURES, ROOT, load, require_klt

klt = load("kicad-symbol-create", "klt")
READY = bool(klt.klt_commit()) and klt.venv_state()[0]
SYM = ROOT / "skills/kicad-symbol-create/scripts/sym.py"
FP = ROOT / "skills/kicad-footprint-create/scripts/fp.py"


def run(*args):
    r = subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, env=os.environ)
    if r.returncode:
        raise AssertionError(f"{args} exit {r.returncode}\n{r.stdout}\n{r.stderr}")
    return r.stdout


@require_klt(READY)
class Generators(unittest.TestCase):
    def test_symbol_hidden_stack(self):
        out = klt.OUT / "sym" / "LMA3729Txxx.kicad_sym"
        try:
            self.assertIn("stack: GND [2,3]", run(SYM, "gen", FIXTURES / "mic.csv"))
            t = out.read_text()
            self.assertNotIn('(number "[', t)  # no native stack
            pins = re.findall(r"\(pin (\w+) line\n\t+\(at [^)]*\)\n\t+\(length [^)]*\)\n(\t+\(hide yes\)\n)?"
                              r"(?:.|\n)*?\(number \"([^\"]+)\"", t)
            got = {num: (typ, bool(hidden)) for typ, hidden, num in pins}
            self.assertEqual(got["2"], ("power_in", False))
            self.assertEqual(got["3"], ("passive", True))
        finally:
            out.unlink(missing_ok=True)

    def test_box_footprint(self):
        lib = klt.OUT / "Test_Lib_foragents.pretty"
        try:
            run(FP, "gen", "box", FIXTURES / "mic_box.yaml", "--lib", "Test_Lib_foragents",
                "--model", "${KICAD10_3DMODEL_DIR}/Test.3dshapes/{name}.step")
            t = (lib / "Test_LGA-4_3.76x2.95mm.kicad_mod").read_text()
            self.assertEqual(t.count(" smd circle"), 4)
            self.assertNotIn("roundrect", t)
            self.assertIn("(xyz 0 0 90)", t)
            self.assertIn("(xy 0.7375 -1.88)", t)  # F.Fab cut at pin 1, top-right
            self.assertNotIn("(xy -0.7375 -1.88)", t)
        finally:
            shutil.rmtree(lib, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

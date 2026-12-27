import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from util import ROOT

HOOK = ROOT / "hooks" / "kicad_session.py"


def run(cwd):
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"cwd": str(cwd)}),
                       capture_output=True, text=True, timeout=10)
    assert r.returncode == 0, r.stderr
    return r.stdout


class KicadSessionHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_silent_outside_kicad(self):
        (self.root / "src").mkdir()
        self.assertEqual(run(self.root), "")

    def test_repo_root(self):
        (self.root / "hardware").mkdir()
        (self.root / "hardware" / "main.kicad_pro").write_text("{}")
        out = json.loads(run(self.root))["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "SessionStart")
        self.assertIn("hardware/main.kicad_pro", out["additionalContext"])
        self.assertIn("foragents:kicad-project", out["additionalContext"])

    def test_inside_project_dir(self):
        hw = self.root / "hardware"
        (hw / "sub").mkdir(parents=True)
        (hw / "main.kicad_pro").write_text("{}")
        self.assertIn("main.kicad_pro", run(hw / "sub"))

    def test_library_repository(self):
        lib = self.root / "lib" / "My.pretty"
        lib.mkdir(parents=True)
        for cwd in (self.root, lib):
            out = run(cwd)
            self.assertIn("My.pretty", out)
            self.assertIn("foragents:kicad-footprint", out)
        (self.root / "main.kicad_pro").write_text("{}")
        self.assertNotIn("KiCad library (found", run(self.root))  # a project with a local library is a project

    def test_library_files_deep_in_a_repository(self):
        deep = self.root / "tests" / "fixtures"
        deep.mkdir(parents=True)
        (deep / "x.kicad_sym").write_text("")
        self.assertEqual(run(self.root), "")

    def test_skips_build_and_hidden(self):
        for d in ("build", ".local"):
            (self.root / d).mkdir()
            (self.root / d / "x.kicad_pro").write_text("{}")
        self.assertEqual(run(self.root), "")


if __name__ == "__main__":
    unittest.main()

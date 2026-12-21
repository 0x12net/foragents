"""--data=<dir>: SKILL.md passes ${CLAUDE_PLUGIN_DATA}, which Bash commands never get as a variable."""
import os
import subprocess
import sys
import unittest

from util import ROOT

FP = ROOT / "skills" / "kicad-footprint-create" / "scripts"
PROBE = ("import sys; sys.argv = ['fp.py'] + sys.argv[1:]; sys.path.insert(0, {d!r}); import klt; "
         "print(klt.DATA); print(sys.argv[1:])")


def run(*args):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PLUGIN_DATA"}
    r = subprocess.run([sys.executable, "-I", "-c", PROBE.format(d=str(FP)), *args],
                       capture_output=True, text=True, env=env, check=True)
    data, argv = r.stdout.splitlines()
    return data, argv


class DataArg(unittest.TestCase):
    def test_taken_out_of_argv(self):
        data, argv = run("find", "--data=/x/plugin-data", "SOIC")
        self.assertEqual(data, "/x/plugin-data")
        self.assertEqual(argv, "['find', 'SOIC']")  # argparse never sees it

    def test_empty_falls_back_to_standard_dir(self):
        data, argv = run("--data=", "status")  # skill outside a plugin: ${CLAUDE_PLUGIN_DATA} expands to ""
        config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
        self.assertEqual(data, os.path.join(config, "plugins", "data", "foragents-0x12net"))
        self.assertEqual(argv, "['status']")

    def test_script_without_data_use(self):
        r = subprocess.run([sys.executable, "-I", str(ROOT / "skills/jlcpcb-parts-search/scripts/jlcsearch.py"),
                            "--data=/x", "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_digikey_setup_uses_it(self):
        r = subprocess.run([sys.executable, "-I", str(FP / "digikey.py"), "--data=/x/plugin-data", "setup"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("/x/plugin-data/net-venv", r.stderr)


if __name__ == "__main__":
    unittest.main()

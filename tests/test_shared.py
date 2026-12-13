import subprocess
import sys
import unittest

from util import ROOT


class SharedCopies(unittest.TestCase):
    def test_copies_match_source(self):
        r = subprocess.run([sys.executable, str(ROOT / "tools/sync_shared.py"), "--check"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()

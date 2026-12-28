"""place.py from the schematic to the written board, with KiCad."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from util import FIXTURES, ROOT, load

place = load("kicad-pcb-place", "place")

from kicad_cli import find_python  # noqa: E402

SCRIPT = ROOT / "skills" / "kicad-pcb-place" / "scripts" / "place.py"
BOARD = """import pcbnew as k, sys
b = k.LoadBoard(sys.argv[1])
t = k.PCB_TRACK(b); t.SetStart(k.VECTOR2I_MM(5, 5)); t.SetEnd(k.VECTOR2I_MM(9, 5)); t.SetLayer(k.F_Cu); b.Add(t)
b.Save(sys.argv[1])"""
FURNISH = """import pcbnew as k, sys
b = k.LoadBoard(sys.argv[1])
z = k.ZONE(b); z.SetLayer(k.F_Cu); o = z.Outline(); o.NewOutline()
[o.Append(k.VECTOR2I_MM(x, y)) for x, y in ((99, 59), (141, 59), (141, 86), (99, 86))]; b.Add(z)
for x, text in ((105, 'near note'), (136, 'far note')):
    t = k.PCB_TEXT(b); t.SetText(text); t.SetLayer(k.F_SilkS); t.SetPosition(k.VECTOR2I_MM(x, 65)); t.SetTextSize(k.VECTOR2I_MM(0.5, 0.5)); b.Add(t)
b.Save(sys.argv[1])"""
UNNET = """import pcbnew as k, sys
b = k.LoadBoard(sys.argv[1])
b.FindFootprintByReference('R1').FindPadByNumber('1').SetNetCode(0)
b.Save(sys.argv[1])"""


def ready():
    try:
        return bool(find_python())
    except SystemExit:
        return False


@unittest.skipUnless(ready(), "KiCad with pcbnew not found")
class Run(unittest.TestCase):
    def setUp(self):
        # under $HOME: a flatpak KiCad does not see /tmp
        base = Path(tempfile.mkdtemp(prefix=".foragents-test-", dir=Path.home()))
        self.addCleanup(shutil.rmtree, base)
        self.data, self.project = base / "data", base / "repo" / "hardware"
        self.project.mkdir(parents=True)
        shutil.copy(FIXTURES / "place" / "link.kicad_sch", self.project / "main.kicad_sch")

    def call(self, command, *args, code=0):
        line = [sys.executable, SCRIPT, f"--data={self.data}", command, self.project / "main.kicad_sch", *args]
        done = subprocess.run(list(map(str, line)), capture_output=True, text=True, cwd=self.data.parent)
        if code is None:
            self.assertIn(done.returncode, (0, 1), done.stderr)
            return done.stdout
        self.assertEqual(done.returncode, code, done.stdout[-3000:] + done.stderr)
        return done.stderr if code == 2 or code == 4 else done.stdout

    def test_from_schematic_to_board(self):
        found = self.call("inspect")
        work = Path(found.splitlines()[0].partition(": ")[2])
        self.assertIn("1 ", self.call("device", "U1"))
        self.assertTrue(work.is_relative_to(self.data))
        self.assertIn("U1: ", found)
        for name in ("link-needs.txt", "link-layout.txt"):
            shutil.copy(FIXTURES / "place" / name, work / name)
        self.assertIn("nor in the work folder", self.call("run", "layout.txt", code=2))

        # The worked example has no findings. Files are found by name in the work folder.
        text = self.call("run", "link-layout.txt", "--drc")
        self.assertTrue(text.startswith("ok: "), text)
        self.assertIn("drc: 0 errors", text)
        kept = self.call("keep", "link-layout.txt")
        self.assertIn("keep U1 at ", kept)
        (work / "kept.txt").write_text(kept)
        steps = work / "link-layout.txt"
        steps.write_text(steps.read_text() + "include kept.txt\nmove C1 by 0.05 0\n")
        self.assertIn("moved since 001, mm: C1 0.05", self.call("run", "link-layout.txt"))
        self.assertTrue(self.call("compare", "link-layout.txt", "1").startswith("1 parts moved"))

        # A new board, then the same board with a track that a move would leave behind.
        board = self.project / "main.kicad_pcb"
        self.assertEqual(json.loads(self.call("apply", "link-layout.txt"))["parity"]["differences"], 0)
        # KiCad leaves a .kicad_prl beside a file it opens: not in the project.
        self.assertEqual([p.name for p in self.project.iterdir()], ["main.kicad_sch"])
        self.call("apply", "link-layout.txt", "--write")
        python, _ = find_python()
        subprocess.run([*python, "-c", BOARD, str(board)], check=True, capture_output=True)
        before = board.read_bytes()
        self.assertIn("Changed since the run: main.kicad_pcb", self.call("apply", "link-layout.txt", "--write", code=2))
        (work / "again.txt").write_text("move R1 by 0 0.02\n")
        self.call("run", "again.txt")
        self.assertIn("has 1 tracks", self.call("apply", "again.txt", "--write", code=2))
        lock = self.project / "~main.kicad_pcb.lck"
        lock.write_text("{}")
        self.assertIn("open in KiCad", self.call("apply", "again.txt", "--write", "--drop-tracks", code=4))
        self.assertEqual(board.read_bytes(), before)
        lock.unlink()
        done = json.loads(self.call("apply", "again.txt", "--write", "--drop-tracks"))
        self.assertNotIn(b"(segment", board.read_bytes())
        self.assertEqual(Path(done["before"]).read_bytes(), before)

    def test_other_footprint_on_the_board(self):
        """A board written with another footprint than the schematic can be placed again."""
        steps = self.data.parent / "layout.txt"
        text = "outline 40 25\nfootprint R1 Resistor_SMD:R_0603_1608Metric\nplace R1 at 10 10\n"
        steps.write_text(text)
        self.assertIn("footprint of R1: Resistor_SMD:R_0603_1608Metric on the board", self.call("run", steps))
        self.call("apply", steps, "--write")
        steps.write_text(text.partition("\n")[2].replace("place R1 at 10 10", "move R1 by 1 0"))
        told = self.call("run", steps)
        self.assertIn("schematic, which needs the same change", told)
        self.assertIn("0 step problems", told)

    def test_libraries_of_the_project(self):
        """A library is known from fp-lib-table, without a step in the layout file."""
        sheet = self.project / "main.kicad_sch"
        sheet.write_text(sheet.read_text().replace("Resistor_SMD:R_0402_1005Metric", "Own:R"))
        own = self.project / "own.pretty"
        own.mkdir()
        (own / "R.kicad_mod").write_text(
            '(footprint "R" (version 20241229) (generator "x") (layer "F.Cu")'
            + "".join(
                f'(pad "{n}" smd rect (at {x} 0) (size 0.5 0.6) (layers "F.Cu" "F.Mask" "F.Paste"))'
                for n, x in ((1, -0.5), (2, 0.5))
            )
            + ")"
        )
        steps = self.data.parent / "layout.txt"
        steps.write_text("outline 40 25\nplace R1 at 10 10\n")
        self.assertIn("Library Own is unknown", self.call("run", steps, code=2))
        table = '(fp_lib_table (version 7) (lib (name "Own")(type "KiCad")(uri "${KIPRJMOD}/own.pretty")(options "")(descr "")))'
        (self.project / "fp-lib-table").write_text(table)
        self.assertIn("1 placed", self.call("run", steps))

    def test_smaller_outline_and_changed_schematic(self):
        """The steps outline and update change the board of the project, on a copy until --write."""
        steps = self.data.parent / "layout.txt"
        steps.write_text("outline 40 25\nplace U1 at 20 12\nplace R1 at 10 10\nplace C1 at 30 20\n")
        self.call("run", steps)
        self.call("apply", steps, "--write")
        board, sheet = self.project / "main.kicad_pcb", self.project / "main.kicad_sch"
        python, _ = find_python()
        subprocess.run([*python, "-c", FURNISH, str(board)], check=True, capture_output=True)
        before = board.read_bytes()

        # C1 is gone from the schematic and R1 has another value.
        blocks = re.split(r"\n(?=\(symbol \(lib_id )", sheet.read_text())
        blocks = [
            re.sub(r'(\(property "Value" )"[^"]*"', r'\1"47k"', b) if '"Reference" "R1"' in b else b
            for b in blocks
            if '"Reference" "C1"' not in b
        ]
        text = "\n".join(blocks)
        sheet.write_text(text)
        steps.write_text("outline 30 20 radius 1\nupdate\nmove R1 by 1 0\n")
        told = self.call("run", steps, "--drc", code=None)
        self.assertIn("outline: 40 x 25 -> 30 x 20 mm, 1 zones follow", told)
        self.assertIn("to be moved in KiCad: far note", told)
        self.assertRegex(told, r"update from the schematic: removed: C1;.*values and fields: R1")
        self.assertEqual(board.read_bytes(), before)
        done = json.loads(self.call("apply", steps, "--write"))
        self.assertEqual(done["parity"]["differences"], 0, done)
        self.assertEqual(done["update"]["removed"], ["C1"])
        told = json.loads(self.call("size", "--json"))
        self.assertEqual(told["outline"], [30, 20])
        self.assertIn(b"47k", board.read_bytes())
        zone = board.read_text().partition("(zone")[2]
        spots = [tuple(map(float, p)) for p in re.findall(r"\(xy (\S+) (\S+)\)", zone)]
        self.assertEqual((max(x for x, _ in spots), max(y for _, y in spots)), (131, 81))

    def test_net_change_needs_the_step_update(self):
        steps = self.data.parent / "layout.txt"
        steps.write_text("outline 40 25\nplace R1 at 10 10\n")
        self.call("run", steps)
        self.call("apply", steps, "--write")
        python, _ = find_python()
        subprocess.run([*python, "-c", UNNET, str(self.project / "main.kicad_pcb")], check=True, capture_output=True)
        steps.write_text("move R1 by 1 0\n")
        self.assertIn("The step update takes", self.call("run", steps, code=2))
        steps.write_text("update\nmove R1 by 1 0\n")
        self.assertIn("nets: R1", self.call("run", steps, code=None))


if __name__ == "__main__":
    unittest.main()

"""Checks used when an existing symbol or footprint is changed."""
import contextlib
import io
import tempfile
import types
import unittest
import unittest.mock
from pathlib import Path

from util import load

fp = load("kicad-footprint", "fp")
sym = load("kicad-symbol", "sym")


class CourtyardFlag(unittest.TestCase):
    def flag(self, pad, body=2.0):
        rect = '(fp_rect (start -{0} -{0}) (end {0} {0}) (layer "{1}"))'
        text = f'(footprint "X" (layer "F.Cu") {rect.format(2, "F.CrtYd")} {rect.format(body / 2, "F.Fab")} {pad})'
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "X.kicad_mod"
            f.write_text(text)
            return fp.courtyard_flag(f)

    def test_pad_lengthened_without_courtyard(self):
        self.assertIsNone(self.flag('(pad "1" smd rect (at 1.25 0) (size 1 0.5) (layers "F.Cu"))'))
        self.assertIn("0.15 mm", self.flag('(pad "1" smd rect (at 1.3 0) (size 1.1 0.5) (layers "F.Cu"))'))

    def test_small_part_and_rotation(self):
        self.assertIsNone(self.flag('(pad "1" smd rect (at 1.3 0) (size 1.1 0.5) (layers "F.Cu"))', body=1.0))
        self.assertIsNone(self.flag('(pad "1" smd rect (at 1.5 0 90) (size 1.1 0.5) (layers "F.Cu"))'))


class ShowFile(unittest.TestCase):
    def test_symbol_from_a_library_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "My.kicad_sym"
            f.write_text('(kicad_symbol_lib\n\t(symbol "A"\n\t\t(property "Value" "A")\n\t)\n'
                         '\t(symbol "AB"\n\t\t(property "Value" "AB")\n\t)\n)\n')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                sym.cmd_show(types.SimpleNamespace(ref=f"{f}:AB", project=None))
            self.assertIn("Value: AB", out.getvalue())
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                sym.cmd_show(types.SimpleNamespace(ref=f"{f}:C", project=None))


def symbol(name, extra=""):
    return f'\t(symbol "{name}"\n\t\t(property "Value" "{name}{extra}")\n\t)\n'


HEAD = '(kicad_symbol_lib\n\t(version 20251024)\n'


class InstallSymbol(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.src = self.dir / "B.kicad_sym"
        self.src.write_text(HEAD + symbol("B", "new") + ")\n")

    def install(self, dest, replace=False):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            sym.cmd_install(types.SimpleNamespace(file=self.src, to=dest, component=None, replace=replace))

    def test_in_order_and_replace(self):
        lib = self.dir / "L.kicad_sym"
        lib.write_text(HEAD + symbol("A") + symbol("C") + ")\n")
        self.install(lib)
        self.assertEqual(lib.read_text(), HEAD + symbol("A") + symbol("B", "new") + symbol("C") + ")\n")
        lib.write_text(HEAD + symbol("A") + symbol("B") + ")\n")
        self.assertRaises(SystemExit, self.install, lib)
        self.install(lib, replace=True)
        self.assertEqual(lib.read_text(), HEAD + symbol("A") + symbol("B", "new") + ")\n")

    def test_one_line_library(self):
        lib = self.dir / "L.kicad_sym"
        lib.write_text("(kicad_symbol_lib (version 20251024))\n")
        self.install(lib)
        self.assertEqual(lib.read_text(), "(kicad_symbol_lib (version 20251024)\n" + symbol("B", "new") + ")\n")
        lib.write_text('(kicad_symbol_lib (version 20251024) (symbol "B"))\n')
        self.assertRaises(SystemExit, self.install, lib)

    def test_folder_library(self):
        lib = self.dir / "L.kicad_symdir"
        lib.mkdir()
        self.install(lib)
        self.assertEqual((lib / "B.kicad_sym").read_text(), self.src.read_text())
        self.assertRaises(SystemExit, self.install, lib)
        with unittest.mock.patch.object(sym.klt, "libraries", lambda *a: [("L", lib)]):
            self.assertEqual([(n, s) for n, s, _ in sym.iter_symbols()], [("L", "B")])
            self.assertIn("Bnew", sym.find_block("L:B"))


class InstallFootprint(unittest.TestCase):
    def install(self, model):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "L.pretty").mkdir()
            (tmp / "X.kicad_mod").write_text('(footprint "X"\n)\n')
            (tmp / "m.step").write_text("ISO-10303-21")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                fp.cmd_install(types.SimpleNamespace(file=tmp / "X.kicad_mod", to=tmp / "L.pretty", force=False,
                                                     model=model.format(tmp=tmp), model_file=tmp / "m.step"))
            return (tmp / "L.pretty/X.kicad_mod").read_text(), (tmp / "3d/X.step").read_text()

    def test_model_is_copied_to_its_path(self):
        text, step = self.install("{tmp}/3d/{{name}}.step")
        self.assertIn('/3d/X.step"', text)
        self.assertEqual(step, "ISO-10303-21")

    def test_relative_model_path_is_refused(self):
        self.assertRaises(SystemExit, self.install, "3d/{{name}}.step")


if __name__ == "__main__":
    unittest.main()

"""Edit plan and wiring check of kicad-schematic (sch.py)."""
import tempfile
import unittest
from pathlib import Path

from util import load

sch = load("kicad-schematic", "sch")


def pin(number, x, y, rot, name="~"):
    return (f'\n\t\t\t\t(pin passive line\n\t\t\t\t\t(at {x} {y} {rot})\n\t\t\t\t\t(length 1.27)\n'
            f'\t\t\t\t\t(name "{name}")\n\t\t\t\t\t(number "{number}")\n\t\t\t\t)')


def placed(ref, x, y, rot=0, mirror="", lib="L:R"):
    fields = "".join(f'\n\t\t(property "{k}" "{v}"\n\t\t\t(at {x + 1} {y} 0)\n\t\t\t(effects\n\t\t\t\t(font\n'
                     f'\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t)\n\t\t)' for k, v in (("Reference", ref), ("Value", "1k")))
    return (f'\n\t(symbol\n\t\t(lib_id "{lib}")\n\t\t(at {x} {y} {rot})' + (f"\n\t\t(mirror {mirror})" if mirror else "")
            + f'\n\t\t(unit 1)\n\t\t(dnp no)\n\t\t(uuid "u-{ref}"){fields}\n\t\t(instances\n\t\t\t(project "p"\n'
            f'\t\t\t\t(path "/root"\n\t\t\t\t\t(reference "{ref}")\n\t\t\t\t\t(unit 1)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)')


def sheet(*items):
    """L:R: pin 1 up at +2.54, pin 2 down; L:P: pin 1 on the left end of the x axis."""
    libs = (f'\n\t\t(symbol "L:R"\n\t\t\t(symbol "R_1_1"{pin(1, 0, 2.54, 270)}{pin(2, 0, -2.54, 90)}\n\t\t\t)\n\t\t)'
            f'\n\t\t(symbol "L:P"\n\t\t\t(symbol "P_1_1"{pin(1, -5.08, 1.27, 0)}\n\t\t\t)\n\t\t)')
    return ('(kicad_sch\n\t(version 20260306)\n\t(uuid "root")\n\t(lib_symbols' + libs + "\n\t)" + "".join(items)
            + '\n\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n)\n')


def edit(text, *plan):
    return sch.apply(text, "\n".join(plan), Path("x.kicad_sch"))


class Pins(unittest.TestCase):
    def ends(self, *a, **k):
        s = sch.Sheet(sheet(placed("U1", 100, 50, *a, lib="L:P", **k)))
        (_, _, p, way), = s.pins(s.symbols()[0])
        return p, way

    def test_turned_and_mirrored(self):
        self.assertEqual(self.ends(), ((94.92, 48.73), (-1, 0)))
        self.assertEqual(self.ends(90), ((98.73, 55.08), (0, 1)))
        self.assertEqual(self.ends(180), ((105.08, 51.27), (1, 0)))
        self.assertEqual(self.ends(0, "x"), ((94.92, 51.27), (-1, 0)))
        self.assertEqual(self.ends(90, "y"), ((101.27, 55.08), (0, 1)))


class Wiring(unittest.TestCase):
    base = sheet(placed("R1", 100, 50), placed("R2", 110, 60))

    def test_bend_on_the_pin_and_stub(self):
        _, found = edit(self.base, "wire R1.2 - R2.1")  # leaves R1 sideways
        self.assertEqual(len(found), 1, found)
        _, found = edit(self.base, "wire R1.2 R1.2>1 - R2.1>1 R2.1")
        self.assertEqual(found, [])

    def test_junction_where_a_wire_ends_on_another(self):
        text, found = edit(self.base, "wire R1.2 R1.2>4", "wire R1.2>2 110,55.08", "wire 90,56.35 105,56.35")
        s = sch.Sheet(text)
        self.assertEqual(s.junctions(), {(100, 55.08)})  # the crossing gets none
        self.assertEqual(found, [])
        text, _ = edit(text, "unwire 100,55.08,110,55.08")
        self.assertEqual(sch.Sheet(text).junctions(), set())

    def test_junction_goes_with_the_parts_that_met_there(self):
        text, _ = edit(sheet(placed("R1", 100, 50), placed("R2", 100, 55.08)), "wire R1.2 110,52.54")
        self.assertEqual(sch.Sheet(text).junctions(), {(100, 52.54)})  # two pins and a wire
        text, _ = edit(text, "unwire 100,52.54,110,52.54", "move R2 100 70")
        self.assertEqual(sch.Sheet(text).junctions(), set())

    def test_wire_under_the_whole_label(self):
        for plan, clean in ((("wire R1.2 R1.2>1", "label LONG R1.2>1 90"), False),
                            (("wire R1.2 R1.2>6", "label LONG R1.2>6 90"), True),
                            (("wire R1.2 R1.2>6", "label LONG R1.2>6"), False),
                            (("wire 90,80 92,80 98,80", "label LONG 98,80 180"), True)):  # two pieces in line
            with self.subTest(plan):
                self.assertEqual(not edit(self.base, *plan)[1], clean)

    def test_old_findings_are_not_reported_again(self):
        text, _ = edit(self.base, "wire R1.2 105,52.54")
        self.assertEqual(edit(text, "set R2 value=2k")[1], [])

    def test_points_out_of_line_need_a_corner(self):
        with self.assertRaises(SystemExit):
            edit(self.base, "wire R1.2 R2.1")


class Parts(unittest.TestCase):
    base = sheet(placed("R1", 100, 50), placed("#PWR01", 90, 50))

    def test_clone_moves_fields_and_gets_its_own_identity(self):
        text, _ = edit(self.base, 'clone R1 R2 120 70 value="4k7 1%" lcsc=C1')
        s = {x.ref: x for x in sch.Sheet(text).symbols()}
        self.assertEqual((s["R2"].x, s["R2"].y, s["R2"].value), (120, 70, "4k7 1%"))
        self.assertIn("(at 121 70 0)", s["R2"].text)
        self.assertIn('(reference "R2")', s["R2"].text)
        self.assertNotIn("u-R1", s["R2"].text)
        self.assertEqual(sch.prop(s["R2"].text, "lcsc"), "C1")
        self.assertEqual(s["R1"].text, placed("R1", 100, 50))

    def test_reference_with_a_hash_is_no_comment(self):
        text, _ = edit(self.base, "# a comment", "delete #PWR01")
        self.assertEqual([s.ref for s in sch.Sheet(text).symbols()], ["R1"])

    def test_marks_and_frame(self):
        text, _ = edit(self.base, "nc R1.1", "line 10,10 20,10 20,30")
        self.assertIn("(no_connect\n\t\t(at 100 47.46)", text)
        self.assertIn("(xy 10 10) (xy 20 10) (xy 20 30)", text)
        self.assertNotIn("polyline", edit(text, "unline 5,5,25,35")[0])

    def test_fields_line_by_line(self):
        volt = 'set R1 Voltage=50V'
        text, _ = edit(self.base, volt)
        text = text.replace('(property "Voltage" "50V"\n\t\t\t(at 100 50 0)\n\t\t\t(hide yes)',
                            '(property "Voltage" "50V"\n\t\t\t(at 100 50 0)')
        self.assertTrue(sch.uneven(sch.Sheet(text).find("R1")[0][2]))
        done, found = edit(text, "fields R1 102.54 47.46 left")
        self.assertEqual(found, [])
        self.assertEqual([(n, x, y) for n, x, y, _ in sch.shown(sch.Sheet(done).find("R1")[0][2])],
                         [("Reference", 102.54, 47.46), ("Value", 102.54, 50), ("Voltage", 102.54, 52.54)])

    def test_wrong_line_stops(self):
        for line in ("clone R1 R1 1 1", "move R9 1 1", "wire R1.7 R1.1", "paint R1", "set R1 dnp=maybe"):
            with self.subTest(line), self.assertRaises(SystemExit):
                edit(self.base, line)


class Texts(unittest.TestCase):
    def clashes(self, *items):
        return sch.Sheet(sheet(*items)).clashes()

    def test_text_over_text(self):
        self.assertTrue(self.clashes(placed("R1", 100, 50), placed("R2", 100.5, 50)))
        self.assertEqual(self.clashes(placed("R1", 100, 50).replace("(at 101 50 0)", "(at 101 47.46 0)", 1),
                                      placed("R2", 120, 50).replace("(at 121 50 0)", "(at 121 47.46 0)", 1)), [])

    def test_small_text_needs_less_room(self):
        def two(size):
            a = placed("R1", 100, 50).replace("(at 101 50 0)", "(at 101 49 0)", 1)
            return self.clashes(a.replace("(size 1.27 1.27)", f"(size {size} {size})"))
        self.assertTrue(two(1.27))
        self.assertEqual(two(0.8), [])


class Turned(unittest.TestCase):
    def test_left_is_left_as_seen(self):
        for rot, mirror in ((0, ""), (90, ""), (180, ""), (270, ""), (0, "y"), (90, "x")):
            with self.subTest(rot=rot, mirror=mirror):
                text, _ = edit(sheet(placed("R1", 100, 50, rot, mirror)), "text R1 Value 110 50 left")
                box = dict(sch.Sheet(text).texts())["R1 Value"]
                self.assertTrue(box[0] > 110 and abs(box[1] + box[3] - 100) < 0.01, box)  # level, to the right

    def test_hidden_field_takes_no_room(self):
        text, _ = edit(sheet(placed("R1", 100, 50)), "hide R1 Value")
        self.assertEqual([n for n, *_ in sch.shown(sch.Sheet(text).find("R1")[0][2])], ["Reference"])

    def test_text_over_a_wire(self):
        s = sheet(placed("R1", 100, 50))
        self.assertIn("the wire at 101,40", [b for _, b in sch.Sheet(edit(s, "wire 101,40 101,60")[0]).clashes()])


class Locked(unittest.TestCase):
    def test_nothing_written_while_open_in_kicad(self):
        with tempfile.TemporaryDirectory() as tmp:
            f, plan = Path(tmp) / "a.kicad_sch", Path(tmp) / "plan.txt"
            f.write_text(Parts.base)
            plan.write_text("set R1 value=2k\n")
            lock = Path(tmp) / "~sub.kicad_sch.lck"  # another sheet of the project
            lock.touch()
            args = sch.argparse.Namespace(file=str(f), plan=str(plan), write=True, force=False)
            self.assertEqual(sch.cmd_edit(args), 4)
            self.assertEqual(f.read_text(), Parts.base)
            lock.unlink()
            self.assertEqual(sch.cmd_edit(args), 0)
            self.assertIn('"2k"', f.read_text())


if __name__ == "__main__":
    unittest.main()

"""kicad-bom: reading the BOM, comparing it with supplier records, editing schematic fields."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from util import load

bom = load("kicad-bom", "bom")


def comp(ref, value="10k", props="", **fields):
    f = "".join(f'<field name="{k.replace("_", " ")}">{v}</field>' for k, v in fields.items())
    return f'<comp ref="{ref}"><value>{value}</value><footprint>R:0402</footprint><fields>{f}</fields>{props}</comp>'


def netlist(*comps):
    return f"<export><components>{''.join(comps)}</components></export>"


SYMBOL = """
	(symbol
		(lib_id "Device:R")
		(at 10 20 0)
		(property "Reference" "{ref}"
			(at 1 2 0)
		)
		(property "mpn" "{mpn}"
			(at 1 2 0)
		)
		(instances
			(project "main"
				(path "/x"
					(reference "{ref}")
				)
			)
		)
	)"""
SHEET = "(kicad_sch\n\t(lib_symbols\n\t\t(symbol \"Device:R\")\n\t)" + SYMBOL.format(ref="R1", mpn="") \
    + SYMBOL.format(ref="R2", mpn="KEEP") + "\n)\n"


class Read(unittest.TestCase):
    def test_lines_and_left_out_parts(self):
        parts, names = bom.read_parts(netlist(
            comp("R10", mpn="A", lcsc="C1"), comp("R2", mpn="A", lcsc="C1"), comp("R3", mpn="~"),
            comp("R4", props='<property name="dnp"/>'), comp("H1", props='<property name="exclude_from_bom"/>')))
        self.assertEqual([(x["refs"], x["mpn"]) for x in bom.group(parts)], [(["R2", "R10"], "A"), (["R3"], "")])
        self.assertEqual(names["mpn"], "mpn")

    def test_field_names_of_other_projects(self):
        xml = netlist(comp("R1", MPN="", Mfr_Part_Number="A", **{"LCSC_Part_#": "C7"}))
        parts, names = bom.read_parts(xml)
        self.assertEqual((parts[0]["mpn"], parts[0]["lcsc"]), ("A", "C7"))
        self.assertEqual((names["mpn"], names["lcsc"], names["digikey"]), ("Mfr Part Number", "LCSC Part #", "digikey"))
        self.assertEqual(bom.read_parts(xml, {"mpn": "MPN"})[0][0]["mpn"], "")


class Compare(unittest.TestCase):
    LINE = dict(mpn="LM358-D", lcsc="C1", digikey="", value="", footprint="", refs=["U1"])
    REC = dict(sku="C1", mpn="LM358D", stock=10, breaks=[], kind="basic", status="")

    def test_findings(self):
        def f(line={}, need=5, **rec):
            return bom.findings(self.LINE | line, {"jlcpcb": self.REC | rec}, need)
        self.assertEqual(f(), [])  # punctuation of the MPN does not matter
        self.assertEqual(f(need=11), ["jlcpcb: stock 10 of 11"])
        self.assertEqual(f(mpn="OTHER"), ["jlcpcb: C1 is OTHER, mpn says LM358-D"])
        self.assertEqual(f({"mpn": ""}), ["no mpn"])
        self.assertEqual(f(status="Obsolete"), ["jlcpcb: Obsolete"])
        self.assertEqual(bom.findings(self.LINE, {"jlcpcb": None}, 1), ["jlcpcb: not found"])

    def test_footprint_for_another_case(self):
        def case(footprint, package):
            return bool(bom.wrong_case(footprint, package))
        for fp, package in (("Package_TO_SOT_SMD:SOT-23-6", "SOT-666-6"), ("Capacitor_SMD:C_0402_1005Metric", "0603"),
                            ("Package_TO_SOT_SMD:SOT-23", "SOT-23-5"), ("Diode_SMD:D_SOD-523", "SOD-323")):
            self.assertTrue(case(fp, package), (fp, package))
        for fp, package in (("Package_TO_SOT_SMD:SOT-666", "SOT-666-6"), ("Package_TO_SOT_SMD:SOT-23-6", "SOT-23-6L"),
                            ("Package_TO_SOT_SMD:SOT-23", "SOT-23-3L"), ("Package_TO_SOT_SMD:SOT-323_SC-70", "SOT-323"),
                            ("Package_TO_SOT_SMD:TSOT-23-6", "SOT-23-6"), ("Diode_SMD:D_SOD-123F", "SOD-123FL"),
                            ("Fuse:Fuse_1812_4532Metric", "1812"), ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "SOP-8"),
                            ("Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm", "QFN-24-EP(4x4)"), ("", "0402")):
            self.assertFalse(case(fp, package), (fp, package))
        r = bom.findings(self.LINE | {"footprint": "L:SOT-23-6"}, {"jlcpcb": self.REC | {"package": "SOT-666-6"}}, 1)
        self.assertEqual(r, ["jlcpcb: footprint is SOT-23-6, the part comes in SOT-666-6 (SOT-666-6)"])

    def test_price(self):
        breaks = [(100, .05), (10, .1), (1000, .01)]
        self.assertEqual([bom.price_at(breaks, q) for q in (1, 10, 999, 5000)], [.1, .1, .05, .01])
        self.assertIsNone(bom.price_at([], 1))

    def test_digikey_packing(self):
        def pack(sku, first):
            return dict(DigiKeyProductNumber=sku, MinimumOrderQuantity=first,
                        StandardPricing=[dict(BreakQuantity=first, UnitPrice=1.0)])
        p = dict(ManufacturerProductNumber="X", QuantityAvailable=5, ProductStatus=dict(Status="Active"),
                 ProductVariations=[pack("X-TR", 2500), pack("X-CT", 1)])
        self.assertEqual(bom.pick_digikey(p)["sku"], "X-CT")
        self.assertEqual(bom.pick_digikey(p, "X-TR")["breaks"], [(2500, 1.0)])
        self.assertEqual(bom.pick_digikey({})["stock"], 0)

    def test_one_part_on_two_lines_shares_the_stock(self):
        r = dict(sku="C1", mpn="A", stock=50, breaks=[], kind="basic", status="")
        self.assertEqual(bom.demand([30, 30, 5], [r, r, None]), {"C1": 60})
        self.assertEqual(bom.findings(self.LINE | {"mpn": "A", "lcsc": "C1"}, {"jlcpcb": r}, 30, {"jlcpcb": 60}),
                         ["jlcpcb: stock 50 of 60 (30 on this line)"])

    def test_bare_copper(self):
        part = lambda fp, mpn="": dict(mpn=mpn, lcsc="", digikey="", footprint=fp)  # noqa: E731
        for fp in ("TestPoint:TestPoint_Pad_D1.0mm", "MountingHole:MountingHole_3.2mm_M3", "Fiducial:Fiducial_1mm_Mask2mm"):
            self.assertTrue(bom.bare_copper(part(fp)), fp)
        self.assertFalse(bom.bare_copper(part("TestPoint:TestPoint_Keystone_5000-5004_Miniature")))
        self.assertFalse(bom.bare_copper(part("TestPoint:TestPoint_Pad_D1.0mm", "5000")))

    def test_saved_answers(self):
        asked = []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(bom, DATA=Path(tmp), PAUSE_S=0), \
                mock.patch.dict(bom.ANSWERS, fresh=False, oldest=0.0):
            for fresh in (False, False, True):
                bom.ANSWERS["fresh"] = fresh
                self.assertEqual(bom.saved("C1", lambda: asked.append(1) or {"n": 1}), {"n": 1})
            self.assertGreater(bom.ANSWERS["oldest"], 0)
        self.assertEqual(len(asked), 2)

    def test_lookup_by_mpn(self):
        def part(code, mpn, stock, kind="expand"):
            return dict(componentCode=code, componentModelEn=mpn, stockCount=stock, componentLibraryType=kind)
        page = {"componentPageInfo": {"list": [part("C1", "AB-1X", 900), part("C2", "AB1", 5), part("C3", "AB-1", 50),
                                               part("C9900148846", "AB1", 999)]}}
        with mock.patch.object(bom.jlcpcb, "call", return_value=page):
            self.assertEqual(bom.jlcpcb.by_mpn("AB-1")["lcsc"], "C3")  # exact, for sale, larger stock
            self.assertIsNone(bom.jlcpcb.by_mpn("AB"))

    def test_lookup_by_code(self):
        found = dict(componentCode="C7", componentModelEn="X", componentLibraryType="expand", preferredComponentFlag=True)
        other = dict(found, componentCode="C77")
        with mock.patch.object(bom.jlcpcb, "call", side_effect=[{"componentPageInfo": {"list": [other, found]}}]):
            self.assertEqual(bom.jlcpcb.by_code("c7")["type"], "preferred")
        with mock.patch.object(bom.jlcpcb, "call", side_effect=[{"componentPageInfo": {"list": [other]}}, None]):
            self.assertIsNone(bom.jlcpcb.by_code("C7"))

    def test_failed_source_is_not_a_missing_part(self):
        with mock.patch.dict(bom.SOURCES, jlcpcb=(mock.Mock(side_effect=SystemExit("network")), "lcsc")):
            self.assertRaises(SystemExit, bom.ask, [self.LINE], ["jlcpcb"])


class Edit(unittest.TestCase):
    def test_change_and_add(self):
        new, found = bom.edit_sheet(SHEET, {"R1": {"mpn": 'A"B', "lcsc": "C1"}})
        self.assertEqual(found, {"R1"})
        self.assertIn('(property "mpn" "A\\"B"', new)
        added = new.index('(property "lcsc" "C1"')
        self.assertLess(new.index('(property "mpn"'), added)
        self.assertLess(added, new.index("(instances"))
        self.assertEqual(new[new.index(SYMBOL.format(ref="R2", mpn="KEEP")):], SHEET[SHEET.index(SYMBOL.format(ref="R2", mpn="KEEP")):])
        self.assertEqual(new.count("("), new.count(")"))

    def test_set_names_a_contradiction(self):
        with mock.patch.object(bom, "lcsc_part", lambda code: {"C1": {"mpn": "AB-1"}}.get(code)):
            self.assertEqual(bom.contradictions({("AB1", "C1"), ("", "C1")}), [])
            self.assertEqual(bom.contradictions({("X", "C1")}), ["C1 is AB-1, mpn says X: two different parts"])
            self.assertIn("no such part", bom.contradictions({("X", "C2")})[0])
        with mock.patch.object(bom, "lcsc_part", side_effect=SystemExit(2)):
            self.assertIn("NOT checked", bom.contradictions({("X", "C1")})[0])

    def test_other_projects_references(self):
        inst = lambda name, path, ref: f'(project "{name}" (path "{path}" (reference "{ref}") (unit 1)))'  # noqa: E731
        sym = f'(symbol (instances {inst("main", "/me/s1", "R7")} {inst("old", "/other", "R1")} {inst("main", "/other", "R2")}))'
        self.assertEqual(bom.references(sym, ("main", "me")), {"R7"})  # every team project is called main
        self.assertEqual(bom.references(sym), {"R7", "R1", "R2"})

    def test_repeated_sheet_is_named(self):
        text = SHEET.replace('(reference "R1")\n\t\t\t\t)', '(reference "R1")\n\t\t\t\t)\n\t\t\t\t(path "/x/2" (reference "R101"))', 1)
        shared = []
        bom.edit_sheet(text, {"R1": {"mpn": "A"}}, ("main", "x"), shared)
        self.assertEqual(shared, [({"R1"}, {"R101"})])

    def test_field_name_in_another_spelling(self):
        names = {"mpn": "MPN", "lcsc": "LCSC Part #", "digikey": "digikey"}
        got = [bom.field_name(k, names, {"MPN", "LCSC Part #", "Comments"}) for k in ("mpn", "Lcsc", "comments", "New")]
        self.assertEqual(got, ["MPN", "LCSC Part #", "Comments", "New"])

    def test_write_fields(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            f = Path(tmp) / "main.kicad_sch"
            f.write_text(SHEET)
            want = {"R1": {"mpn": "A"}}
            bom.write_fields(f, want, False)
            self.assertEqual(f.read_text(), SHEET)
            lock = Path(tmp) / "~main.kicad_sch.lck"
            lock.touch()
            with self.assertRaises(SystemExit) as e:
                bom.write_fields(f, want, True)
            self.assertEqual((e.exception.code, f.read_text()), (4, SHEET))
            lock.unlink()
            bom.write_fields(f, want, True)
            self.assertEqual(f.read_text(), SHEET.replace('"mpn" ""', '"mpn" "A"'))
            self.assertRaises(SystemExit, bom.write_fields, f, {"R9": {"mpn": "A"}}, True)


if __name__ == "__main__":
    unittest.main()

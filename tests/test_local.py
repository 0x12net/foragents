"""kicad-bom local.py: parameters of both databases, limits, merging of stock."""
import argparse
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from util import load

local = load("kicad-bom", "local")
bom = load("kicad-bom", "bom")


class Values(unittest.TestCase):
    def test_attribute(self):
        def a(fmt, **values):
            return local.attribute({"format": fmt, "values": values})
        self.assertEqual(a("${p}", p=[.0625, "power"]), ("62.5mW", [[.0625, "W"]]))
        self.assertEqual(a("${a} ~ ${b}", a=[-5.0, "percentage"], b=[5.0, "percentage"])[0], "±5%")
        self.assertEqual(a("${z} @ ${f}", z=[500.0, "resistance"], f=[1e8, "frequency"])[0], "500Ω @ 100MHz")
        self.assertEqual(a("${t}", t=["X7R", "identifier"]), ("X7R", []))

    def test_number(self):
        self.assertEqual([local.number(*x) for x in ((1e-5, "F"), (4.7e-3, "F"), (1e4, "Ω"), (0, "Ω"), (999.9999999, "Ω"))],
                         ["10uF", "4700uF", "10kΩ", "0Ω", "1kΩ"])

    def test_fits(self):
        volt, tol = ("25V", [[25.0, "V"]]), ("±1%", [[-1.0, "%"], [1.0, "%"]])
        self.assertTrue(local.fits(">", "16V", *volt) and local.fits(">", "25V", *volt))
        self.assertFalse(local.fits(">", "35V", *volt) or local.fits(">", "1A", *volt))
        self.assertTrue(local.fits("<", "1%", *tol) and local.fits("=", "±1%", *tol) and local.fits("=", "1%", *tol))
        self.assertFalse(local.fits("<", "0.5%", *tol))
        self.assertRaises(SystemExit, local.fits, ">", "high", *volt)

    def test_from_description(self):
        def d(category, text):
            return {n: t for n, t, _ in local.from_description(category, text)}
        self.assertEqual(d("Capacitors / Multilayer Ceramic Capacitors MLCC - SMD/SMT", "16V 22uF X5R ±20%"),
                         {"Capacitance": "22uF", "Rated Voltage": "16V", "Tolerance": "±20%", "Temperature Coefficient": "X5R"})
        self.assertEqual(d("Resistors / Chip Resistor - Surface Mount",
                           "-55℃~+155℃ 124kΩ 50V 62.5mW Thick Film Resistor ±1% ±100ppm/℃"),
                         {"Resistance": "124kΩ", "Power": "62.5mW", "Tolerance": "±1%"})
        self.assertEqual(d("Transistors / MOSFETs", "5.8mΩ@10V 75V"), {})
        self.assertEqual(d("Inductors / Power Inductors", "10mΩ 12mΩ 1uH"), {"Inductance": "1uH"})  # two values: unknown


class Database(unittest.TestCase):
    """A database built by the code of `update` from one shard and a small stock file."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.enterContext(mock.patch.multiple(local, DIR=self.dir, DB=self.dir / "db.sqlite"))
        import gzip
        lut = [["Capacitance", {"format": "${c}", "values": {"c": [1e-5, "capacitance"]}}],
               ["Rated Voltage", {"format": "${v}", "values": {"v": [25.0, "voltage"]}}],
               ["Rated Voltage", {"format": "${v}", "values": {"v": [10.0, "voltage"]}}],
               ["Package", {"format": "${p}", "values": {"p": ["0805", "identifier"]}}]]
        shard = [{"lcsc": 0, "mfr": 1, "description": 2, "attributes": 3, "stock": 4},
                 ["C1", "CAP-25", "cap", [0, 1, 3], 7], ["C2", "CAP-10", "cap", [0, 2, 3], 7], ["C3", "GONE", "cap", [0, 1, 3], 7]]
        stock = sqlite3.connect(self.dir / "s.db")
        cols = ("LCSC Part", "First Category", "Second Category", "MFR.Part", "Package", "Manufacturer", "Library Type",
                "Description", "Datasheet", "Price", "Stock")
        stock.execute(f"CREATE TABLE parts ({','.join(repr(c) for c in cols)})")
        stock.execute("CREATE TABLE meta (last_update)")
        stock.execute("INSERT INTO meta VALUES ('2026-12-21T15:14:33')")
        mlcc = ("Capacitors", "Multilayer Ceramic Capacitors MLCC - SMD/SMT")
        stock.executemany(f"INSERT INTO parts VALUES ({','.join('?' * 11)})", [
            ("C1", *mlcc, "CAP-25", "0805", "M", "Basic", "", "/", "1-99:0.02,100-:0.01", "500"),
            ("C2", *mlcc, "CAP-10", "0805", "M", "Extended", "", "/", "1-:0.02", "900"),
            ("C4", *mlcc, "NEW-50", "0805", "M", "Preferred", "50V 10uF X5R ±10%", "https://x/a.pdf", "1-:0.03", "40"),
            ("C9900000001", *mlcc, "NEW-50", "0805", "M", "Extended", "50V 10uF", "/", "", "99")])
        stock.commit()
        stock.close()
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as z:
            z.write(self.dir / "s.db", local.STOCK_DB)
        data = packed.getvalue()
        files = {"manifest.json": json.dumps(dict(version=4, files={}, attributesLut="lut", created="x",
                                                  categories=[dict(category="Caps", subcategory="MLCC", shards=["a"])])).encode(),
                 "lut": gzip.compress(json.dumps(lut).encode()),
                 "a": gzip.compress("\n".join(map(json.dumps, shard)).encode()), local.STOCK_CHUNKS: b"2",
                 f"{local.STOCK_DB}.zip.001": data[:100], f"{local.STOCK_DB}.zip.002": data[100:]}
        self.enterContext(mock.patch.object(local, "fetch", lambda name, sha256=None, base=None: files[name]))
        self.enterContext(mock.patch.object(local, "stock_mark", lambda chunks: "m"))
        self.enterContext(mock.patch("sys.stderr", io.StringIO()))
        self.status = local.cmd_update(argparse.Namespace(yes=True))

    def search(self, **options):
        a = argparse.Namespace(**{**dict(keyword=None, attr=[], min=[], max=[], category=None, package=None, basic=False,
                                         in_stock=True, limit=20), **options})
        return [r["lcsc"] for r in local.cmd_search(a)["items"]]

    def test_update(self):
        self.assertEqual((self.status["components"], self.status["usable"], self.status["stock_date"][:10]), (4, True, "2026-12-21"))
        self.assertEqual([p.name for p in self.dir.iterdir() if p.is_dir()], [])  # temporary files are gone

    def test_search(self):
        self.assertEqual(self.search(attr=["Capacitance=10uF"], min=["Voltage Rating=25V"]), ["C1", "C4"])  # live name works
        self.assertEqual(self.search(attr=["Capacitance=10uF"], max=["Rated Voltage=10V"]), ["C2"])
        self.assertEqual(self.search(attr=["rated voltage=10V", "Rated Voltage=50V"]), ["C4", "C2"])
        self.assertEqual(self.search(keyword="new ceramic"), ["C4"])
        self.assertRaises(SystemExit, self.search, attr=["Colour=red"])

    def test_stock_is_of_the_second_database(self):
        db = local.open_db()
        self.addCleanup(db.close)
        r = local.by_code("C1", db)
        self.assertEqual((r["type"], r["jlc_stock"], r["prices"]), ("basic", 500, "1+: $0.02, 100+: $0.01"))
        self.assertEqual(local.by_code("C3", db)["jlc_stock"], 0)  # known, no longer sold
        self.assertIsNone(local.by_code("C9900000001", db))
        self.assertIsNone(local.by_mpn("?", db))  # not "any part without an MPN"

    def test_bom_source(self):
        bom.local_db.cache_clear()
        self.addCleanup(bom.local_db.cache_clear)
        with mock.patch.object(bom, "local", local):
            r = bom.from_local(dict(lcsc="", mpn="cap 25"))
        self.assertEqual((r["sku"], r["stock"], r["breaks"]), ("C1", 500, [(1, .02), (100, .01)]))

    def test_old_database_is_refused(self):
        db = sqlite3.connect(local.DB)
        db.execute("PRAGMA user_version = 1")
        db.close()
        self.assertRaises(SystemExit, local.open_db)


if __name__ == "__main__":
    unittest.main()

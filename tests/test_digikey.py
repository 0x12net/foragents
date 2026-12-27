import io
import json
import unittest
import zipfile

from util import FIXTURES, load

dk = load("shared", "digikey")
ds = load("shared", "datasheet")


def fixture(name):
    return json.loads((FIXTURES / f"digikey_{name}.json").read_text(encoding="utf-8"))


class Choose(unittest.TestCase):
    def test_norm_ignores_punctuation(self):
        self.assertEqual(dk.norm("105017-0001"), dk.norm("1050170001"))
        self.assertEqual(dk.norm("b2b-ph-k-s(lf)(sn)"), "B2BPHKSLFSN")

    def test_exact_match_wins(self):
        c = dk.candidates("B2B-PH-K-S", fixture("search_B2B-PH-K-S"))
        self.assertEqual([p["ManufacturerProductNumber"] for p in c], ["B2B-PH-K-S"])

    def test_partial_number_lists_all(self):
        c = dk.candidates("TPS62130", fixture("search_TPS62130"))
        self.assertEqual(len(c), 5)  # fixture taken with Limit 5
        self.assertIn("TPS62130ARGTT", [p["ManufacturerProductNumber"] for p in c])


class Media(unittest.TestCase):
    def test_plain_step(self):
        steps = dk.step_links(fixture("61300311121")["media"])
        self.assertEqual(len(steps), 1)
        self.assertTrue(steps[0][1].endswith(".stp"))  # the .igs and TraceParts are not STEP downloads

    def test_zipped_step(self):
        steps = dk.step_links(fixture("1050170001")["media"])
        self.assertEqual([t for t, _ in steps], ["1050170001 STP"])
        self.assertTrue(steps[0][1].endswith("_stp.zip"))

    def test_groups_and_datasheet(self):
        rec = fixture("1050170001")
        g = dk.media_groups(rec["media"])
        self.assertIn("Product Drawings", g)
        self.assertEqual(len(g["EDA Models"]), 2)
        self.assertEqual(dk.datasheets(rec)[0], "https://www.molex.com/pdm_docs/sd/1050170001_sd.pdf")

    def test_package_param(self):
        p = fixture("1050170001")["product"]
        self.assertEqual(dk.param(p, "Mounting Type"), "Surface Mount, Right Angle; Through Hole")
        self.assertEqual(dk.param(p, "No Such Parameter"), "")


class Urls(unittest.TestCase):
    def test_ti_redirect_unwrapped(self):
        u = ("https://www.ti.com/general/docs/suppproductinfo.tsp?distId=10&gotoUrl="
             "http%253A%252F%252Fwww.ti.com%252Flit%252Fgpn%252Ftps62130")
        self.assertEqual(dk.https(u), "https://www.ti.com/lit/gpn/tps62130")

    def test_protocol_relative(self):
        self.assertEqual(dk.https("//mm.digikey.com/a.pdf"), "https://mm.digikey.com/a.pdf")

    def test_challenge_page_is_not_a_file(self):
        self.assertTrue(ds.is_page(b"<!DOCTYPE html><html><title>Challenge Validation</title>"))
        self.assertFalse(ds.is_page(b"ISO-10303-21;\nHEADER;"))
        self.assertFalse(ds.is_page(b"%PDF-1.4"))


class DocFiles(unittest.TestCase):
    def test_same_name_other_url(self):
        f = dk.doc_files([("datasheet", "https://www.molex.com/pdm_docs/sd/1050170001_sd.pdf"),
                          ("drawing", "https://www.molex.com/salesdrawingpdf/105/1050170001_sd.pdf"),
                          ("3D drawing", "https://www.molex.com/3dcadmodelspdf/105/1050170001")])
        self.assertEqual([n for _, _, n in f], ["1050170001_sd.pdf", "drawing_1050170001_sd.pdf", "1050170001.pdf"])


class Unzip(unittest.TestCase):
    def zipped(self, files):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return b.getvalue()

    def test_largest_step_taken(self):
        data = self.zipped({"readme.txt": "x", "a/small.stp": "ISO-10303-21;s", "a/full.STEP": "ISO-10303-21;" + "x" * 100})
        step, name = dk.unzip_step(data, 1)
        self.assertEqual(name, "a/full.STEP")
        self.assertTrue(step.startswith(b"ISO-10303-21"))

    def test_zip_without_step(self):
        self.assertIsNone(dk.unzip_step(self.zipped({"model.igs": "x"}), 1)[0])
        self.assertIsNone(dk.unzip_step(b"not a zip", 1)[0])


if __name__ == "__main__":
    unittest.main()

"""The helper modules of shared/, shared/datasheet.py and the common output of the catalog scripts."""
import contextlib
import io
import os
import re
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from util import load

script_runtime = load("shared", "script_runtime")
part_numbers = load("shared", "part_numbers")
kicad_files = load("shared", "kicad_files")
kicad_cli = load("shared", "kicad_cli")
ds = load("shared", "datasheet")
catalog = load("kicad-bom", "catalog")
dk = load("shared", "digikey")
ee = load("shared", "easyeda")
klt = load("shared", "klt")


def quiet(test, code, func, *args, **kw):
    """func exits with this code; -> what it said on stderr."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()), test.assertRaises(SystemExit) as e:
        func(*args, **kw)
    test.assertEqual(e.exception.code, code)
    return err.getvalue()

PDF = b"%PDF-1.7 x"
PAGE = b'<!DOCTYPE html><title>RP2040 | Datasheet | Raspberry Pi</title><a href="https://datasheet.lcsc.com/a/b.pdf?c=1&amp;d=2">'
PART = dict(lcsc="C1", mpn="M", manufacturer=None, package="0402", type="basic", jlc_stock=5, prices="1+: $0.1, 10+: $0.05",
            description="10k 1% -55℃~125℃")


class Common(unittest.TestCase):
    def test_lcsc_code(self):
        self.assertEqual([part_numbers.lcsc_code(x) for x in ("c2040", " 2040 ", "RP2040", "")], ["C2040", "C2040", None, None])

    def test_sexpr(self):
        t = kicad_files.sexpr('(a (b "x \\"y\\" (z)") (b 2) (c))')
        self.assertEqual([k[1] for k in kicad_files.kids(t, "b")], ['x \\"y\\" (z)', "2"])
        self.assertIsNone(kicad_files.kid(t, "d"))


class Failures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_run_gives_a_message(self):
        self.assertIn("nope", quiet(self, 2, script_runtime.run, lambda: open(self.dir / "nope")))
        self.assertIn("bad regular expression", quiet(self, 2, script_runtime.run, lambda: re.compile("(")))
        quiet(self, 1, script_runtime.run, lambda: 1)

    def test_write_atomic(self):
        f, link = self.dir / "a", self.dir / "b"
        script_runtime.write_atomic(f, "x\r\n")
        self.assertEqual(f.read_bytes(), b"x\r\n")
        f.chmod(0o640)
        link.symlink_to(f)
        script_runtime.write_atomic(link, b"y")
        self.assertTrue(link.is_symlink())
        self.assertEqual((f.read_bytes(), f.stat().st_mode & 0o777), (b"y", 0o640))
        with mock.patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            script_runtime.write_atomic(f, "z")
        self.assertEqual((f.read_bytes(), sorted(x.name for x in self.dir.iterdir())), (b"y", ["a", "b"]))

    def test_damaged_cache_is_no_cache(self):
        (self.dir / "a.json").write_text('{"product": {')
        self.assertIsNone(script_runtime.read_json(self.dir / "a.json"))

    def test_secret_file(self):
        f = self.dir / "secrets.env"
        f.write_text("# x\nexport A_KEY='a=b'\nB_KEY = c\n")
        f.chmod(0o600)
        with mock.patch.object(script_runtime, "SECRETS", f):
            self.assertEqual([script_runtime.secret(k) for k in ("A_KEY", "B_KEY", "C_KEY")], ["a=b", "c", ""])

    def test_flatpak_paths(self):
        kicad_cli.check_flatpak_paths([Path.home() / "x", "/media/usb/x.kicad_pcb"])
        self.assertIn("cannot access", quiet(self, 2, kicad_cli.check_flatpak_paths, ["/opt/x"]))

    def test_easyeda_record_of_another_shape(self):
        for rec in ({"dataStr": {"shape": ["P~show"]}}, {"dataStr": None, "subparts": 3}):
            self.assertIn("unexpected EasyEDA record", quiet(self, 2, ee.parse_sym, rec))

    def test_klt_setup_names_the_failed_step(self):
        e = klt.subprocess.CalledProcessError(128, ["git", "fetch"])
        with mock.patch.object(klt, "install", side_effect=e):
            self.assertIn("git fetch", quiet(self, 2, klt.setup, True))


class DigiKey(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_model_url_is_downloaded_again(self):
        links = [{"MediaType": "CAD Models", "Title": "m", "Url": f"https://x/{n}.step"} for n in "ab"]
        rec = {"query": "M", "product": {"ManufacturerProductNumber": "M"}, "media": links}
        asked = []

        def fetch(url, mb):
            asked.append(url)
            return b"ISO-10303-21; " + url.encode(), ""

        def model(url=None):
            with contextlib.redirect_stdout(io.StringIO()):
                dk.cmd_model(mock.Mock(pn="M", refresh=False, url=url, max_mb=1))
            return (self.dir / "models/M.step").read_text()[14:]
        with mock.patch.multiple(dk, DATA=self.dir, find=lambda *a: rec, fetch=fetch):
            self.assertEqual([model(), model(), model("https://x/b.step"), model("https://x/b.step")],
                             ["https://x/a.step"] * 2 + ["https://x/b.step"] * 2)
        self.assertEqual(asked, ["https://x/a.step", "https://x/b.step"])

    def test_three_files_of_one_name(self):
        names = [n for *_, n in dk.doc_files([("3D drawing", f"https://x/{i}/sd.pdf") for i in range(3)])]
        self.assertEqual(len(set(names)), 3)

    def test_same_media_once(self):
        self.assertEqual(dk.media_groups([{"Url": "https://x/a"}] * 2), {"?": [("", "https://x/a")]})

    def test_damaged_zip(self):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("a.step", "ISO-10303-21 0123456789")
        data = b.getvalue().replace(b"0123456789", b"0123456780", 1)
        self.assertIsNone(dk.unzip_step(data, 1)[0])


class KicadText(unittest.TestCase):
    def test_block_skips_quoted_brackets(self):
        t = '(a (b "x) \\" (") (c)) (b)'
        i, j = kicad_files.block(t, "b")
        self.assertEqual(t[i:j], '(b "x) \\" (")')
        self.assertIsNone(kicad_files.block(t, "d"))
        self.assertRaises(ValueError, kicad_files.block, "(a (b)", "a")


class Datasheet(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.enterContext(mock.patch.object(ds, "SHEETS", self.dir))

    def get(self, answers, *args, **kw):
        """from_lcsc with {url: bytes or None}; the URLs asked for are kept in self.asked."""
        self.asked = []

        def raw(url, max_mb):
            self.asked.append(url)
            data = answers.get(url)
            return data, "" if data else "HTTP 404", False
        with mock.patch.object(ds, "fetch_raw", raw):
            return ds.from_lcsc(*args, **kw)

    def test_lcsc_page_gives_name_and_file(self):
        page, pdf = "https://www.lcsc.com/datasheet/C2040.pdf", "https://datasheet.lcsc.com/a/b.pdf?c=1&d=2"
        path, err = self.get({page: PAGE, pdf: PDF}, "C2040")
        self.assertEqual((path, err), (self.dir / "RP2040" / "C2040_RP2040.pdf", ""))
        self.assertEqual(self.get({}, "C2040"), (path, ""))  # saved: no request
        self.assertEqual(self.asked, [])

    def test_catalog_link_first_then_lcsc(self):
        page, pdf = "https://www.lcsc.com/datasheet/C7.pdf", "https://datasheet.lcsc.com/a/b.pdf?c=1&d=2"
        self.assertEqual(self.get({"https://x/d.pdf": PDF}, "C7", url="https://x/d.pdf", mpn="A/B")[0],
                         self.dir / "A_B" / "C7_A_B.pdf")
        path, _ = self.get({page: PAGE, pdf: PDF}, "C7", url="https://x/gone.pdf", mpn="A/B", refresh=True)
        self.assertTrue(path)
        self.assertEqual(self.asked, ["https://x/gone.pdf", page, pdf])

    def test_older_flat_file_is_used(self):
        old = self.dir / "C5_OLD.pdf"
        old.write_bytes(PDF)
        self.assertEqual(self.get({}, "C5"), (old, ""))

    def test_no_datasheet(self):
        path, err = self.get({"https://www.lcsc.com/datasheet/C9.pdf": b"<!DOCTYPE html><title>x</title>"}, "C9")
        self.assertIsNone(path)
        self.assertIn("no PDF on the page", err)


class Net(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.enterContext(mock.patch.multiple(ds, NET_VENV=self.dir / "v", NET_OK=self.dir / "v" / "ok",
                                              NET_LOCK=self.dir / "lock"))

    def test_links(self):
        self.assertEqual(ds.web_url("http://x.com/a b.pdf?q=1%20"), "https://x.com/a%20b.pdf?q=1%20")
        for bad in ("file:///etc/passwd", "/a.pdf", "", "ftp://x/y"):
            self.assertEqual(ds.web_url(bad), "")
            self.assertEqual(ds.fetch(bad, 1), (None, "not an https link"))

    def test_one_install_at_a_time(self):
        self.assertTrue(ds.take_lock())
        self.assertFalse(ds.take_lock())
        old = time.time() - 1000
        os.utime(ds.NET_LOCK, (old, old))
        self.assertTrue(ds.take_lock())  # a dead install

    def test_venv_of_an_older_python_is_given_up(self):
        ds.NET_VENV.mkdir()
        ds.NET_OK.write_text(ds.CFFI)
        with mock.patch.object(ds, "have_cffi", return_value=False), \
                mock.patch.dict(os.environ, FORAGENTS_NET_VENV="1"):
            ds.reexec_in_net_venv()
        self.assertFalse(ds.net_ready())

    def test_no_key_is_not_an_error(self):
        digikey = load("shared", "digikey")
        with mock.patch.dict("sys.modules", digikey=digikey), mock.patch.object(digikey, "has_key", return_value=False), \
                mock.patch.object(digikey, "cached", return_value=None):
            self.assertEqual(ds.from_digikey("X"), (None, "DigiKey skipped: no API key"))


class Catalog(unittest.TestCase):
    def test_brief(self):
        self.assertEqual(catalog.brief(PART), "C1 | 10k 1% | 0402 | basic | 5 | $0.1 | M")
        self.assertIsNone(catalog.quantity("1.2.3V"))
        self.assertTrue(catalog.brief(PART | {"manufacturer": "UNI"}).endswith("M (UNI)"))


if __name__ == "__main__":
    unittest.main()

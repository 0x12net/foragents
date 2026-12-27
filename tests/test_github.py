"""shared/github.py: paths and links of downloads, the token, the circuit around a part."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from util import load

gh = load("shared", "github")
INFO = dict(stargazers_count=3, license={"spdx_id": "MIT"}, pushed_at="2026-01-02T00:00:00Z")


def net(name, *pins):
    return f'<net name="{name}">' + "".join(f'<node ref="{r}" pin="{p}"/>' for r, p in pins) + "</net>"


COMPS = "".join(f'<comp ref="{r}"><value>{v}</value><libsource part="{v}"/></comp>' for r, v in
                (("U1", "TPS54331DR"), ("R1", "10k"), ("R2", "1k"), ("C1", "4n7"), ("C9", "1u"), ("J1", "Conn")))
XML = f"<export><components>{COMPS}</components><nets>" + net("COMP", ("U1", 6), ("C1", 1)) \
    + net("mid", ("C1", 2), ("R2", 1)) + net("FB", ("U1", 5), ("R1", 1)) + net("EN", ("J1", 1), ("R1", 2), ("J1", 3)) \
    + net("GND", ("U1", 7), ("R2", 2), *(("C9", i) for i in range(9))) + "</nets></export>"


def call(func, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = func(mock.Mock(**kw))
        except SystemExit as e:
            code = e.code
    return code, out.getvalue()


class Circuit(unittest.TestCase):
    def test_fragment(self):
        parts, nets = gh.read_netlist(XML)
        self.assertEqual(gh.matching(parts, "tps-54331"), ["U1"])
        self.assertEqual(gh.matching(parts, "?"), [])
        text = "\n".join(gh.fragment(parts, nets, "U1"))
        self.assertIn("6  -> COMP: C1 4n7", text)
        self.assertIn("GND: rail, 11 pins", text)
        self.assertIn("R2 1k", text)  # in series behind C1
        self.assertNotIn("C9 1u", text)  # only on the rail
        self.assertNotIn("J1 Conn", text)  # behind R1, on a net of three pins


class Paths(unittest.TestCase):
    def test_stays_in_its_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.assertEqual(gh.inside(root, "a/../b/c.kicad_sch"), root / "b/c.kicad_sch")
            for bad in ("../x", "/etc/x", "a/../../x", "a\\..\\x", "."):
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    gh.inside(root, bad)

    def test_links(self):
        self.assertEqual(gh.parse_link("https://github.com/o/r/blob/main/a%20b/x.kicad_sch#L3"), ("o/r", "main", "a b/x.kicad_sch"))
        self.assertIsNone(gh.parse_link("https://evil.example/o/r/blob/main/x.kicad_sch"))
        self.assertEqual(gh.repo_name("https://github.com/o/r.git"), "o/r")
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            gh.repo_name("o/..")

    def test_get_takes_the_sheets_and_names_the_source(self):
        files = {"hw/main.kicad_sch": b'(property "Sheetfile" "sub/a.kicad_sch") (property "Sheetfile" "../../../x.kicad_sch")',
                 "hw/sub/a.kicad_sch": b'(property "Sheetfile" "gone.kicad_sch")'}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(
                gh, ROOT=Path(tmp), repo_info=lambda r: INFO | {"license": None}, commit_of=lambda *a: "c" * 40,
                raw=lambda repo, sha, path: files.get(path)):
            code, out = call(gh.cmd_get, repo="o/r", path="hw/main.kicad_sch", ref=None)
            got = sorted(p.name for p in Path(tmp).rglob("*") if p.is_file())
        self.assertEqual((code, got), (0, ["a.kicad_sch", "main.kicad_sch", "main.kicad_sch.source"]))
        self.assertIn("NO LICENSE: look only", out)
        self.assertIn("gone.kicad_sch is not in the repository", out)


class Search(unittest.TestCase):
    def test_without_token(self):
        with mock.patch.object(gh, "secret", return_value=""), mock.patch.object(gh, "api") as api:
            code, out = call(gh.cmd_search, words=["TPS54331"], kind="sch", repo=None, limit=5)
        self.assertEqual((code, api.called), (2, False))
        self.assertIn("github.com/search?type=code", out)

    def test_with_token(self):
        items = [{"repository": {"full_name": "o/r"}, "path": p} for p in "abcde"]
        with mock.patch.object(gh, "secret", return_value="T"), mock.patch.object(gh, "repo_info", return_value=INFO), \
                mock.patch.object(gh, "api", return_value={"total_count": 5, "items": items}) as api:
            code, out = call(gh.cmd_search, words=["AB-1", "x"], kind="sch", repo=None, limit=5)
        self.assertEqual(code, 0)
        self.assertEqual(api.call_args.kwargs["q"], '"AB-1" x extension:kicad_sch')
        self.assertIn("o/r | 3 stars | MIT", out)
        self.assertIn("  c\n  … 2 more: --repo o/r", out)

    def test_token_only_to_the_api(self):
        sent = []

        def urlopen(req, timeout):
            sent.append((req.host, req.has_header("Authorization"), req.unredirected_hdrs.get("Authorization")))
            return contextlib.nullcontext(io.BytesIO(json.dumps({}).encode()))
        with mock.patch.object(gh, "secret", return_value="T"), mock.patch.object(gh.urllib.request, "urlopen", urlopen):
            gh.request(gh.API + "/x")
            gh.request(gh.RAW + "/x")
        self.assertEqual(sent, [("api.github.com", True, "Bearer T"), ("raw.githubusercontent.com", False, None)])


if __name__ == "__main__":
    unittest.main()

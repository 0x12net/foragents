"""kicad-fab and kicad-project: impedance against JLCPCB's calculator, generated and edited files."""
import contextlib
import io
import json
import re
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest import mock

from util import FIXTURES, load

fs = load("kicad-fab", "fabsetup")
create = load("kicad-project", "create")
CODE = "JLC04161H-7628"


def run(*args, main=fs.main):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch("sys.argv", ["fabsetup.py", *map(str, args)]), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        code = main()
    return code, out.getvalue() + err.getvalue()


def point_error(p):
    a, n = p["arg"], p["below"]
    layers = [(a[f"H{i}"], a[f"Er{i}"]) for i in range(1, 5) if f"H{i}" in a]
    fs.solver.ETCH = a["W1"] - a["W2"]
    fs.solver.C1, fs.solver.C2 = a.get("C1", 1.0), a.get("C2", 0.6)
    z = fs.solver.z(a["W1"], 0, 0, s=a.get("S1"), d=a.get("D1"), t=a["T1"], below=layers[:n], above=layers[n:],
                    mask="C1" in a, side=fs.solver.C2)
    return abs(z / p["jlc"] - 1)


def create_and_show(folder, code):
    result = run(folder, "--stackup", code, "--interfaces", "USB,ETH,PCIE,HDMI,DSI,CAN,RS485,RF", "--license", "S", "--title", 'A "B"', "--write", main=create.main)
    return result, run("show", Path(folder) / "hardware")[1]


class Impedance(unittest.TestCase):
    def test_against_jlcpcb(self):
        points = json.loads((FIXTURES / "jlc_impedance" / "points.json").read_text())["points"]
        good = [p for p in points if "suspect" not in p]
        kinds = {}
        for p in good:
            kinds.setdefault(p["kind"], []).append(p)
        chosen = [x for v in kinds.values() for x in v[::6]]  # every kind; all points take half a minute
        with ProcessPoolExecutor(4) as pool:
            errors = list(pool.map(point_error, chosen, chunksize=4))
        for p, e in zip(chosen, errors):
            with self.subTest(p["kind"], code=p["code"]):
                self.assertLess(e, 0.01)

    def test_inner_layer_order_does_not_matter(self):
        _, stack = fs.jlc_stack(CODE)
        trace, _ = fs.trace_settings(False, 0.0152)
        a, b = (fs.impedance(fs.geometry(stack, n), trace, 0.2) for n in ("In1.Cu", "In2.Cu"))
        self.assertAlmostEqual(a, b, places=6)


class Files(unittest.TestCase):
    @classmethod
    def setUpClass(cls):  # once: the impedances of a project take seconds
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run(tmp, "--stackup", CODE, "--interfaces", "USB,ETH,PCIE,HDMI,CAN", "--project-only", "--name", "dev", "--write", main=create.main)
            assert code == 0, out
            cls.files = {f.name: f.read_text() for f in Path(tmp).iterdir()}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for name, content in self.files.items():
            (self.dir / name).write_text(content)
        self.pro, self.pcb = self.dir / "dev.kicad_pro", self.dir / "dev.kicad_pcb"

    def test_dry_run_writes_nothing(self):
        before = self.pcb.read_bytes(), self.pro.read_bytes()
        run("set-stackup", self.dir, "JLC04161H-3313")
        run("set-class", self.dir, "USB", "--pair-width", .2)
        self.assertEqual(before, (self.pcb.read_bytes(), self.pro.read_bytes()))

    def test_set_stackup_round_trip(self):
        before = self.pcb.read_text()
        self.assertEqual(run("set-stackup", self.dir, "JLC04161H-3313", "--write")[0], 0)
        got = fs.read_stackup(self.pcb.read_text())
        want = fs.jlc_stack("JLC04161H-3313")[1]
        self.assertEqual([(x["kind"], x["t"], x.get("er")) for x in got], [(x["kind"], x["t"], x.get("er")) for x in want])
        run("set-stackup", self.dir, CODE, "--write")
        self.assertEqual(before, self.pcb.read_text())  # nothing else changed

    def test_set_stackup_keeps_colours(self):
        t = self.pcb.read_text()
        mask = '(type "Top Solder Mask")'
        t = t.replace(mask, mask + '\n\t\t\t\t(color "Black")', 1).replace("(dielectric_constraints yes)", "(dielectric_constraints no)")
        self.pcb.write_text(t)
        run("set-stackup", self.dir, "JLC04161H-3313", "--write")
        run("set-stackup", self.dir, CODE, "--write")
        self.assertIn('(color "Black")', t)
        self.assertEqual(self.pcb.read_text(), t)

    def test_wrong_numbers_and_files(self):
        for args in (("--gap", 0), ("--gap", -.1), ("--coplanar", 0)):
            with self.assertRaises(SystemExit) as e:
                run("z", self.dir, "--width", .2, *args)
            self.assertEqual(e.exception.code, 2)
        self.assertIn("add --diff", run("z", self.dir, "--target", 50, "--width", .2)[1])
        self.assertEqual(run("set-rules", self.dir, "--write")[0], 2)
        self.pcb.write_text("(kicad_pcb (version 1))")
        self.assertEqual(run("show", self.dir)[0], 2)
        self.pro.write_text("[]")
        self.assertEqual(run("show", self.dir)[0], 2)

    def test_ground_beside_the_trace_is_shown(self):
        self.assertRegex(run("show", self.dir)[1], r"USB .*Zdiff 95\.\d \(90\.0\)")
        self.assertRegex(run("z", self.dir, "--target", 90, "--gap", .127)[1], r"beside at 0\.127 mm: .* for 90 ohm width 0\.17")

    def test_via_only_leaves_the_project_file(self):
        before = self.pro.stat().st_mtime_ns
        run("set-rules", self.dir, "--via", .5, "--drill", .25, "--write")
        self.assertEqual(before, self.pro.stat().st_mtime_ns)

    def test_layer_count_must_match(self):
        self.assertEqual(run("set-stackup", self.dir, "JLC06161H-3313", "--write")[0], 1)

    def test_open_project_is_refused(self):
        (self.dir / "~dev.kicad_pcb.lck").touch()
        self.assertEqual(run("set-class", self.dir, "USB", "--pair-width", .2, "--write")[0], 4)

    def test_set_class(self):
        run("set-class", self.dir, "LVDS", "--pair-width", .177, "--pair-gap", .127, "--pattern", "/*LVDS*", "--write")
        net = json.loads(self.pro.read_text())["net_settings"]
        c = net["classes"][-1]
        self.assertEqual((c["name"], c["diff_pair_width"], c["track_width"]), ("LVDS", .177, .127))
        self.assertEqual(len({x["priority"] for x in net["classes"]}), len(net["classes"]))
        self.assertEqual(net["netclass_patterns"][-1], {"netclass": "LVDS", "pattern": "/*LVDS*"})
        self.assertRegex(run("show", self.dir, "--coplanar", .127)[1], r"LVDS .*Zdiff 90\.0")

    def test_set_rules(self):
        dru = self.dir / "dev.kicad_dru"
        before = dru.read_text()
        self.assertEqual(run("set-rules", self.dir, "--via", .5, "--drill", .25, "--write")[0], 0)
        changed = [(a, b) for a, b in zip(before.splitlines(), dru.read_text().splitlines()) if a != b]
        self.assertEqual([b.strip() for _, b in changed],
                         ["(constraint hole_size (min 0.25mm))", "(constraint via_diameter (min 0.5mm))"])
        dru.write_text(before + '(rule "W" (constraint track_width (min 0.127mm)) (condition "A.Type == \'track\'"))\n'
                       '(rule "S" (constraint clearance (min 0.127mm)) (condition "A.Type == \'track\' && B.Type != \'zone\'"))\n'
                       '(rule "P" (constraint clearance (min 0.127mm)) (condition "A.Type == \'Pad\' && B.Type == \'Pad\'"))\n')
        run("set-rules", self.dir, "--track", .15, "--clearance", .16, "--write")  # an older project: rules follow Board Setup
        self.assertEqual(dru.read_text().count("(constraint clearance (min 0.16mm))"), 2)
        self.assertIn("(constraint track_width (min 0.15mm))", dru.read_text())
        self.assertEqual(json.loads(self.pro.read_text())["board"]["design_settings"]["rules"]["min_track_width"], .15)
        dru.unlink()
        self.assertEqual(run("set-rules", self.dir, "--track", .2, "--via", .5, "--drill", .3, "--write")[0], 0)
        self.assertIn("(constraint via_diameter (min 0.5mm))", dru.read_text())
        self.assertFalse({"track", "clearance"} & set(fs.general_minimums(dru)))  # nothing hides classes and profiles
        self.assertIn("track_width 0.127 < 0.2 (Board Setup min_track_width)", run("show", self.dir)[1])

    def test_set_rule(self):
        dru = self.dir / "dev.kicad_dru"
        before = dru.read_text()
        self.assertEqual(run("set-rule", self.dir, "Trace to V-Cut", "edge_clearance", "--min", .5, "--write")[0], 0)
        self.assertEqual(dru.read_text(), before.replace("(constraint edge_clearance (min 0.4mm))",
                                                         "(constraint edge_clearance (min 0.5mm))"))
        for args in (("Trace to Outline", "edge_clearance", "--min", 1),  # only in a comment
                     ("Trace to V-Cut", "clearance", "--min", 1), ("Trace to V-Cut", "edge_clearance", "--max", 1)):
            self.assertEqual(run("set-rule", self.dir, *args, "--write")[0], 2, args)

    def test_remove_pattern_and_class(self):
        def net():
            return json.loads(self.pro.read_text())["net_settings"]
        run("set-class", self.dir, "ADC/DAC", "--remove-pattern", "/DAC*", "--write")
        self.assertEqual([p["pattern"] for p in net()["netclass_patterns"] if p["netclass"] == "ADC/DAC"], ["/ADC*"])
        run("set-class", self.dir, "ADC/DAC", "--delete", "--write")
        self.assertNotIn("ADC/DAC", [c["name"] for c in net()["classes"]] + [p["netclass"] for p in net()["netclass_patterns"]])
        self.assertEqual(run("set-class", self.dir, "Default", "--delete", "--write")[0], 2)

    def test_set_profile(self):
        pro = json.loads(self.pro.read_text())
        pro["tuning_profiles"] = {"meta": {"version": 0}, "tuning_profiles_impedance_geometric": [{
            "profile_name": "usb", "type": 0, "target_impedance": 50.0, "enable_time_domain_tuning": True, "via_overrides": [],
            "via_prop_delay": 7, "layer_entries": [{"signal_layer": "F.Cu", "width": 0, "diff_pair_gap": 0, "delay": 5}]}]}
        next(c for c in pro["net_settings"]["classes"] if c["name"] == "USB")["tuning_profile"] = ""
        self.pro.write_text(json.dumps(pro))
        self.assertEqual(run("set-profile", self.dir, "USB", "--target", 90, "--layers", "F.Cu", "--write")[0], 0)
        (p,) = fs.profiles_of(json.loads(self.pro.read_text()))  # filled in, not a second one
        self.assertEqual((p["profile_name"], p["type"], p["via_prop_delay"], p["layer_entries"]), ("usb", 1, 7, [
            {"signal_layer": "F.Cu", "top_reference_layer": "UNDEFINED", "bottom_reference_layer": "In1.Cu", "width": 177000,
             "diff_pair_gap": 127000, "delay": 5}]))
        self.assertNotIn("OFF TARGET", run("show", self.dir)[1])
        self.assertIn("NOTE tuning profiles", run("set-stackup", self.dir, "JLC04161H-3313", "--write")[1])
        self.assertIn("OFF TARGET", run("show", self.dir)[1])
        self.assertEqual(run("set-profile", self.dir, "NONE", "--target", 90)[0], 2)
        self.assertEqual(run("set-profile", self.dir, "USB", "--target", 300)[0], 1)

    def test_conflicts(self):
        dru = self.dir / "dev.kicad_dru"
        dru.write_text('(version 1)\n# (rule "off" (constraint track_width (min 9mm)))\n'
                       '(rule "W" (constraint track_width (min 10mil)) (condition "A.Type == \'track\'"))\n'
                       '(rule "S" (constraint clearance (min 0.127mm)) '
                       '(condition "A.Type == \'track\' && B.Type != \'zone\'"))\n'
                       '(rule "HV" (constraint clearance (min 5mm)) (condition "A.NetClass == \'HV\'"))\n'
                       '(rule "Pads" (constraint clearance (min 1mm)) (condition "A.Type == \'Pad\' && B.Type == \'Pad\'"))\n')
        self.assertEqual(fs.general_minimums(dru), {"track": (10 * fs.MIL, "W"), "clearance": (.127, "S")})
        out = run("show", self.dir)[1]
        self.assertIn("track_width 0.127 < 0.254 (W)", out)
        self.assertNotIn("has no effect", out)
        run("set-class", self.dir, "HV", "--clearance", 1, "--write")
        self.assertNotIn("has no effect", run("show", self.dir)[1])  # the 5 mm rule of the class
        dru.write_text(dru.read_text().replace("(min 5mm)", "(min 0.5mm)"))
        self.assertIn("HV: clearance 1 has no effect", run("show", self.dir)[1])


class Create(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "probe"

    def create(self, stackup, *args):
        return run(self.dir, "--stackup", stackup, *args, main=create.main)

    def test_every_recommended_stackup(self):
        codes = ("JLC0216A", CODE, "JLC06161H-3313", "JLC041621-7628")
        with ProcessPoolExecutor(4) as pool:
            results = list(pool.map(create_and_show, [self.dir.with_name(c) for c in codes], codes))
        for code, ((status, out), shown) in zip(codes, results):
            with self.subTest(code):
                self.dir = self.dir.with_name(code)
                self.assertEqual(status, 0, out)
                texts = {f: f.read_text() for f in self.dir.rglob("*") if f.is_file()}
                for f, t in texts.items():
                    self.assertNotRegex(t, r"@[A-Z_]+@|SET!!!", f)
                hw = self.dir / "hardware"
                pcb = texts[hw / "main.kicad_pcb"]
                self.assertIn('(title "A \\"B\\"")', pcb)
                self.assertIn("vV.V.V-VVV", pcb)
                self.assertEqual([x["t"] for x in fs.read_stackup(pcb)], [x["t"] for x in fs.jlc_stack(code)[1]])
                self.assertIn("no conflicts", shown)
                ring = {"JLC0216A": "0.25", "JLC041621-7628": "0.254"}.get(code, "0.2")  # 2 layers, 2 oz, multilayer
                self.assertIn(f"(constraint annular_width (min {ring}mm))", texts[hw / "main.kicad_dru"])
                symbols = set(re.findall(r'\(uuid "([^"]+)"', texts[hw / "main.kicad_sch"]))
                self.assertLessEqual(set(re.findall(r'\(path "/([^"]+)"', pcb)), symbols)  # footprints stay linked
                self.assertIn(json.loads(texts[hw / "main.kicad_pro"])["sheets"][0][0], symbols)

    def test_only_chosen_interfaces(self):
        self.assertEqual(self.create(CODE, "--interfaces", "usb", "--write")[0], 0)
        classes = json.loads((self.dir / "hardware/main.kicad_pro").read_text())["net_settings"]["classes"]
        self.assertEqual([c["name"] for c in classes if c["diff_pair_width"]], ["USB"])
        table = (self.dir / "docs/impedance.md").read_text()
        self.assertNotIn("CAN", table)
        self.assertRegex(table, r"differential coplanar microstrip \| F.Cu, B.Cu \| [\d.]+ \| 0.127 \| 0.127 \|")
        self.assertRegex(table, r"differential coplanar stripline \| In1.Cu, In2.Cu \| [\d.]+ \| 0.127 \| 0.2 \|")
        for f in ("docs/impedance.md", "AGENTS.md"):
            self.assertIn("tuning profile", (self.dir / f).read_text())
        self.assertFalse((self.dir / "LICENSE").exists())

    def test_every_pair_has_a_class(self):
        nets = json.loads(create.asset("main.kicad_pro"))["net_settings"]
        names = [c["name"] for c in nets["classes"]]
        self.assertLessEqual(set(create.TARGETS) | {p["netclass"] for p in nets["netclass_patterns"]}, set(names))
        colors = [c["schematic_color"] for c in nets["classes"]]
        self.assertEqual(len(set(colors)), len(colors))

    def test_inner_zone_has_the_gap_of_the_calculation(self):
        zone = next(z for z in re.findall(r"\n\t\(zone\n.*?\n\t\)", create.asset("main.kicad_pcb"), re.S) if "@INNER_ZONE@" in z)
        self.assertIn(f"(clearance {fs.INNER_POUR:g})", zone)

    def test_profile_for_each_layer(self):
        self.assertEqual(self.create(CODE, "--interfaces", "USB,CAN", "--write")[0], 0)
        pro = json.loads((self.dir / "hardware/main.kicad_pro").read_text())
        usb, can = (next(p for p in fs.profiles_of(pro) if p["profile_name"] == n) for n in ("USB", "CAN"))
        self.assertEqual({e["signal_layer"]: (e["width"], e["diff_pair_gap"]) for e in usb["layer_entries"]},
                         dict.fromkeys(("F.Cu", "B.Cu"), (177000, 127000)) | dict.fromkeys(("In1.Cu", "In2.Cu"), (154000, 127000)))  # pour 0.2 mm beside
        self.assertEqual([e["signal_layer"] for e in can["layer_entries"]], ["F.Cu", "B.Cu", "In1.Cu", "In2.Cu"])
        self.assertEqual({c["name"]: c["tuning_profile"] for c in pro["net_settings"]["classes"] if c["tuning_profile"]},
                         {"USB": "USB", "CAN": "CAN"})

    def test_order_options_fit_the_layer_count(self):
        rows = [("USB", 90, ["F.Cu"], .177, .127, 90.0, True)], {}, False  # not under test
        self.enterContext(mock.patch.object(create, "impedances", return_value=rows))
        self.assertEqual(self.create("JLC06161H-3313", "--interfaces", "USB", "--finish", "HASL(with lead)")[0], 2)
        self.assertEqual(self.create("JLC06161H-3313", "--interfaces", "USB", "--via", ".45", "--drill", ".2", "--hs-code", "8543.70",
                                     "--write")[0], 0)
        text = (self.dir / "README.md").read_text()
        for line in ("Layers: `6`", "Surface Finish: `ENIG`", "Via Covering: `Epoxy Filled & Capped`", "PCB Thickness: `1.6mm`",
                     "Min via hole size/diameter: `0.2mm/(0.3/0.35mm)`", "Impedance Control: `±10%", "HS-Code: `8543.70`"):
            self.assertIn(line, text)

    def test_no_interfaces(self):
        self.assertEqual(self.create(CODE, "--interfaces", "none", "--write")[0], 0)
        self.assertFalse((self.dir / "docs").exists())

    def test_ids_differ_between_projects(self):
        one = create.new_ids(["11111111-1111-1111-1111-111111111111"] * 2)
        self.assertEqual(one[0], one[1])
        self.assertNotEqual(one, create.new_ids(["11111111-1111-1111-1111-111111111111"] * 2))

    def test_interfaces_are_asked_and_nothing_overwritten(self):
        rows = [("USB", 90, ["F.Cu"], .177, .127, 90.0, True)], {}, False  # not under test
        self.enterContext(mock.patch.object(create, "impedances", return_value=rows))
        with self.assertRaises(SystemExit) as e:
            self.create(CODE)
        self.assertEqual(e.exception.code, 2)
        self.assertEqual(self.create(CODE, "--interfaces", "USB,DDR")[0], 2)
        self.assertEqual(self.create(CODE, "--interfaces", "USB")[0], 0)
        self.assertFalse(self.dir.exists())  # dry run
        self.dir.mkdir()
        (self.dir / "README.md").write_text("mine")
        self.assertEqual(self.create(CODE, "--interfaces", "USB", "--write")[0], 1)
        self.assertEqual([x.name for x in self.dir.iterdir()], ["README.md"])


if __name__ == "__main__":
    unittest.main()

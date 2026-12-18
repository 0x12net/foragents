import tempfile
import unittest
from pathlib import Path

from util import load

kc = load("kicad-cli", "kicad")

NET = """(export
\t(version "E")
\t(components
\t\t(comp (ref "R1") (value "(not a net)"))
\t)
\t(nets
\t\t(net
\t\t\t(code "1")
\t\t\t(name "+3V3")
\t\t\t(class "Default")
\t\t\t(node (ref "R1") (pin "1") (pintype "passive"))
\t\t\t(node (ref "U1") (pin "8") (pinfunction "VCC") (pintype "power_in"))
\t\t)
\t\t(net
\t\t\t(code "2")
\t\t\t(name "Net-(U1-\\"A\\")")
\t\t\t(node (ref "R1") (pin "2") (pinfunction "") (pintype "passive"))
\t\t\t(node (ref "HDMI1") (pin "20") (pintype "passive"))
\t\t)
\t)
)
"""


class Netdiff(unittest.TestCase):
    def test_parse(self):
        nets = kc.netlist_nets(NET)
        self.assertEqual(nets["+3V3"], {"R1.1", "U1.8"})
        self.assertEqual(nets['Net-(U1-\\"A\\")'], {"R1.2", "HDMI1.20"})
        self.assertEqual(len(nets), 2)

    def test_identical_with_renames(self):
        a = kc.netlist_nets(NET)
        b = kc.netlist_nets(NET.replace('"HDMI1") (pin "20")', '"J1") (pin "SH")').replace('"+3V3"', '"/P/+3V3"'))
        only_a, only_b, renamed = kc.compare_nets(a, b, ["HDMI1.20=J1.SH"])
        self.assertEqual((only_a, only_b), ([], []))
        self.assertEqual(renamed, [("+3V3", "/P/+3V3")])
        self.assertTrue(kc.compare_nets(a, b)[0])  # without the pin rename: differs

    def test_ref_rename(self):
        a = kc.netlist_nets(NET)
        b = kc.netlist_nets(NET.replace('"R1"', '"R7"'))
        self.assertEqual(kc.compare_nets(a, b, ["R1=R7"])[:2], ([], []))


class OpenInKicad(unittest.TestCase):
    def test_lock_files(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(kc.open_in_kicad(d), [])
            (Path(d) / "~main.kicad_pcb.lck").write_text("{}")
            self.assertEqual(kc.open_in_kicad(Path(d) / "main.kicad_pro"), ["main.kicad_pcb"])


class RuleProbe(unittest.TestCase):
    def test_kind(self):
        self.assertEqual(kc.probe_kind('(kicad_pcb (segment (start 0 0)) (via (at 1 1)))'), "track")
        self.assertEqual(kc.probe_kind('(kicad_pcb\n\t(via\n\t\t(at 1 1)))'), "hole")
        self.assertEqual(kc.probe_kind('(pad "" np_thru_hole circle (drill 2))'), "hole")
        self.assertEqual(kc.probe_kind('(pad "1" thru_hole oval\n(drill oval 1 2))'), "hole")

    def test_none_on_empty_board(self):  # plot settings are not holes
        self.assertIsNone(kc.probe_kind('(kicad_pcb (setup (pcbplotparams (drillshape 1))) (viasonmask no))'))

    def test_every_probe_has_the_marker(self):
        for rule in kc.RULE_PROBES.values():
            self.assertIn('"agent_rule_probe"', rule)


if __name__ == "__main__":
    unittest.main()

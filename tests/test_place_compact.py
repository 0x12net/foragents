"""Compact and two-sided boards: rows at pins, turned cells, plugs, ways on other layers, what holds the size."""

import unittest

from util import load

load("kicad-pcb-place", "place")  # puts the package placing on the path

from placing.size import measured, told
from test_place_check import Case, board, chip, part, two


def port(net):
    """A connector whose body reaches far beyond its pads at the bottom."""
    out = part(8, 8, [("1", -1, -3, net), ("2", 1, -3, "GND")], hole=True)
    return out


class Rows(Case):
    def test_parts_stand_level_with_their_pins(self):
        pads = [("1", -2.5, -3, "A"), ("2", -2.5, 0, "B"), ("3", -2.5, 1, "C"), ("4", 2.5, 0, "D")]
        data = board(U1=part(6, 8, pads), R1=two("A", "X"), R2=two("B", "Y"), R3=two("C", "Z"))
        text = "place U1 at 20 15\nrow R3 R1 R2 beside U1 left inward align pins spacing 0.2"
        self.assertEqual(self.check(data, text)["findings"], [])
        ys = {r: self.layout.poses[r][1] - 60 for r in ("R1", "R2", "R3")}
        # R1 is level with its pin. R2 and R3 share the lack of room.
        self.assertAlmostEqual(ys["R1"], 12)
        self.assertAlmostEqual(ys["R2"], 14.9)
        self.assertAlmostEqual(ys["R3"], 16.1)

    def test_row_under_the_device(self):
        data = board(U1=chip("A", "B"), R1=two("A", "X"))
        report = self.check(data, "place U1 at 20 15\nrow R1 beside U1 left align pins back gap -3")
        self.assertEqual(report["findings"], [])
        self.assertAlmostEqual(self.layout.poses["R1"][0] - 100, 20)


class Turned(Case):
    def test_cell_on_the_other_face_is_a_mirror_image(self):
        parts = {f"U{i}": chip(f"A{i}", f"B{i}") for i in (1, 2)} | {f"R{i}": two(f"A{i}", f"X{i}") for i in (1, 2)}
        text = "cell one\nplace U1 at 0 0 rot 90\nplace R1 pads 1:U1.1 side left\nend\nput one at 10 15\n"
        report = self.check(board(**parts), text + "repeat one for U2 at 30 15 back")
        self.assertEqual((self.problems, report["findings"]), ([], []))
        for a, b in (("U1", "U2"), ("R1", "R2")):
            mine, theirs = (self.layout.shapes.placed(r, self.layout.poses[r])["pads"] for r in (a, b))
            self.assertEqual(self.layout.poses[b][3], "back")
            for p, q in zip(mine, theirs):
                self.assertAlmostEqual(p["at"][0] - 110, 130 - q["at"][0])
                self.assertAlmostEqual(p["at"][1], q["at"][1])

    def test_a_cell_at_a_device_follows_its_face(self):
        parts = {f"U{i}": chip(f"A{i}", f"B{i}") for i in (1, 2)} | {f"R{i}": two(f"A{i}", f"X{i}") for i in (1, 2)}
        text = "place U1 at 10 15\nplace U2 at 30 15\ncell one\nplace R1 pads 1:U1.1\nend\nrepeat one for U2 back"
        self.check(board(**parts), text)
        self.assertIn("follows the face of U2", self.problems[0]["error"])


class Plugs(Case):
    data = staticmethod(lambda: board(J1=port("A"), J2=port("B"), C1=two("X", "Y")))

    def test_neighbours_on_one_edge(self):
        text = "place J1 edge left at 8\nplace J2 edge left at {}\nplug 12 J1 J2"
        self.assertEqual(self.check(self.data(), text.format(20))["findings"], [])
        row = self.only(self.check(self.data(), text.format(19)), "plug")
        self.assertIn("11.00 mm from middle to middle, they need 12.00", row["text"])
        # The other face is no help: plugs are thicker than a board.
        self.only(self.check(self.data(), text.format("19 back")), "plug")

    def test_two_edges(self):
        text = "place J1 edge left at 8\nplace J2 edge {} at {}\nplug 12 J1 J2"
        self.assertEqual(self.check(self.data(), text.format("right", 8))["findings"], [])

    def test_part_before_the_opening(self):
        report = self.check(self.data(), "place J1 at 20 10\nplace C1 at 20 17\nplug 12 J1")
        self.assertIn("C1 stands", self.only(report, "plug")["text"])


class Edges(Case):
    def test_overhang_at_a_rounded_corner(self):
        data = board(J1=chip("X"))
        # The corner of the outline is cut by 1 mm.
        data["outline"] = [[[101, 60], [140, 60], [140, 90], [100, 90], [100, 61]]]
        self.assertEqual(self.check(data, "place J1 edge left at 2 overhang 1")["findings"], [])
        self.only(self.check(data, "place J1 at 0.5 2"), "outside")

    def test_new_outline_inherits_nothing(self):
        data = board(J1=chip("X"))
        data["parts"]["J1"]["pose"] = [100, 70, 0, "front"]
        self.assertTrue(self.only(self.check(data, "gap 0.1"), "outside")["inherited"])
        from placing.check import check

        self.layout.resized = True
        self.assertNotIn("inherited", check(self.layout, self.steps)["findings"][0])


class Layers(Case):
    data = staticmethod(lambda: board(J1=two("G", "IN"), Q1=two("IN", "O"), R1=two("X", "Y"), H1=port("Z")))
    start = "place J1 at 5 10\nplace Q1 at 25 10\nplace R1 at 15 10 rot 90\n"

    def test_way_on_another_layer(self):
        self.only(self.check(self.data(), self.start + "path J1.2 Q1.1"), "path")
        for layer in ("back", "inner"):
            report = self.check(self.data(), self.start + f'path J1.2 Q1.1 via {layer} width 1.5 "3 A"')
            self.assertEqual(report["findings"], [])
            self.assertEqual(report["paths"][0]["lane_mm"], 1.5)
        report = self.check(self.data(), self.start + "place H1 at 10.1 13\npath J1.2 Q1.1 via inner width 1.5")
        self.assertIn("on inner is blocked by H1", self.only(report, "path")["text"])

    def test_search_leaves_the_wide_way_free(self):
        text = "place J1 at 5 10\nplace Q1 at 25 10\npath J1.2 Q1.1 width 3\nplace R1 at 15 11.6"
        self.only(self.check(self.data(), text), "path")
        self.assertEqual(self.check(self.data(), text.replace(" width 3", ""))["findings"], [])


class Size(Case):
    def test_the_fullest_row(self):
        data = board(size=(12, 30), A1=chip("A"), A2=chip("B"), A3=chip("C"), A4=chip("D"))
        self.check(data, "place A1 at 2 10\nplace A2 at 7 11\nplace A3 at 9 20\nplace A4 at 9 20 back")
        row = measured(self.layout)
        self.assertEqual(row["faces"]["front"]["width"], (4.0, ["A1", "A2"]))
        self.assertEqual(row["faces"]["back"]["width"], (8.0, ["A4"]))
        self.assertEqual(row["area_mm2"], 64)
        self.assertIn("width is held by A1 A2: 4 mm free", told(row))

    def test_overhang_counts_to_the_edge(self):
        self.check(board(size=(12, 30), A1=chip("A")), "place A1 edge left at 10 overhang 1")
        self.assertEqual(measured(self.layout)["faces"]["front"]["width"][0], 9)


if __name__ == "__main__":
    unittest.main()

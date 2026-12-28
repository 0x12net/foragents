"""Placement steps without KiCad, on parts made of rectangles."""

import tempfile
import unittest
from pathlib import Path

from util import load

load("kicad-pcb-place", "place")  # puts the package placing on the path

from placing import geometry as geo
from placing.check import check
from placing.engine import Layout
from placing.steps import parse


def rect(x, y, w, h):
    return [
        [x - w / 2, y - h / 2],
        [x + w / 2, y - h / 2],
        [x + w / 2, y + h / 2],
        [x - w / 2, y + h / 2],
    ]


def part(court, pads, pose=(0, -50, 0, "front"), hole=False, **extra):
    """pads maps a number to x, y, width, height and net."""

    def shape(sign, face):
        rows = [
            {
                "num": n.split("#")[0],
                "name": n,
                "net": net,
                "at": [sign * x, y],
                "faces": ["front", "back"] if hole else [face],
                "hole": hole,
                "copper": True,
                "shape": rect(sign * x, y, w, h),
            }
            for n, (x, y, w, h, net) in pads.items()
        ]
        ring = [[sign * x, y] for x, y in (court if isinstance(court, list) else rect(0, 0, *court))]
        return {"courts": {face: [ring]}, "drawn": True, "pads": rows}

    return {
        "footprint": "Test:Part",
        "value": "x",
        "uuid": "0",
        "path": "/0",
        "locked": False,
        "dnp": False,
        "pose": list(pose),
        "shapes": {"front": shape(1, "front"), "back": shape(-1, "back")},
    } | extra


def chip(a, b, **extra):
    """An 0402 part."""
    pads = {"1": (-0.48, 0, 0.56, 0.62, a), "2": (0.48, 0, 0.56, 0.62, b)}
    return part((1.86, 0.94), pads, **extra)


def device(nets, **extra):
    """Eight pins in two rows, pin 1 at the top left like an SO-8."""
    pads = {}
    for i, net in enumerate(nets):
        left = i < 4
        row = i if left else 7 - i
        pads[str(i + 1)] = (-2.4 if left else 2.4, -1.905 + 1.27 * row, 1.6, 0.6, net)
    return part((7, 5.4), pads, **extra)


def board(parts, width=40, height=30, **extra):
    x, y = 100, 60
    ring = [[x, y], [x + width, y], [x + width, y + height], [x, y + height]]
    return {"outline": [ring], "areas": [], "tracks": 0, "parts": parts} | extra


def demo():
    nets = ["VCC", "GND", "IN", "EN", "GND", "OUT", "FB", "VCC"]
    return board(
        {
            "U1": device(nets),
            "C1": chip("VCC", "GND"),
            "C2": chip("VCC", "GND"),
            "C3": chip("VCC", "GND"),
            "R1": chip("FB", "OUT"),
            "R2": chip("FB", "GND"),
            "J1": part((6, 8), {"1": (0, -2, 1, 1, "VCC"), "2": (0, 2, 1, 1, "GND")}, hole=True),
        }
    )


def applied(data, text):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "steps.txt"
        path.write_text(text)
        steps, problems = parse(path)
    layout = Layout(data)
    return layout, steps, problems + layout.run(steps)


class Geometry(unittest.TestCase):
    def test_rotation_follows_kicad(self):
        self.assertEqual(geo.turned([(1, 0)], 90), [(0, -1)])
        x, y = geo.turned([(1, 0)], 45)[0]
        self.assertAlmostEqual(x, 0.5**0.5)
        self.assertAlmostEqual(y, -(0.5**0.5))

    def test_meeting_rings(self):
        a = rect(0, 0, 2, 2)
        self.assertFalse(geo.meet(a, rect(2, 0, 2, 2)))
        self.assertTrue(geo.meet(a, rect(1.99, 0, 2, 2)))
        self.assertTrue(geo.meet(a, rect(0, 0, 1, 1)))
        self.assertTrue(geo.meet(a, a))
        self.assertTrue(geo.meet(rect(0, 0, 4, 1), rect(0, 0, 1, 4)))
        self.assertAlmostEqual(geo.nearest(a, rect(3, 0, 2, 2))[0], 1)

    def test_cover_contains_the_ring(self):
        step = [[0, 0], [4, 0], [4, 1], [2, 1], [2, 3], [0, 3]]
        self.assertEqual(geo.cover(step), [(0, 0, 4, 1), (0, 1, 2, 3)])
        slot = [[0, 0], [6, 0], [6, 3], [4, 3], [4, 1], [2, 1], [2, 3], [0, 3]]
        self.assertEqual(len(geo.cover(slot)), 3)
        diamond = [[0, -1], [1, 0], [0, 1], [-1, 0]]
        for x, y in [(0.7, 0.3), (0, 0.99), (-0.5, -0.5)]:
            self.assertTrue(any(a <= x <= c and b <= y <= d for a, b, c, d in geo.cover(diamond)))


class Steps(unittest.TestCase):
    def test_pads_face_pins(self):
        layout, _, problems = applied(
            demo(),
            """
            place U1 at 20 15
            place C1 pads 1:U1.1 2:U1.2 side left
            place C2 pads 1:U1.1 2:U1.2 side left   # second one behind the first
            place C3 pads 1:U1.8 2:U1.5 side right
            """,
        )
        self.assertEqual(problems, [])
        gaps = {tuple(row[:2]): row[2] for row in layout.gaps()}
        self.assertEqual(len(gaps), 6)
        self.assertLess(max(gaps["C1.1", "U1.1"], gaps["C1.2", "U1.2"]), 0.8)
        self.assertGreater(gaps["C2.1", "U1.1"], gaps["C1.1", "U1.1"])
        # The rotation puts pad 1 up, next to pin 1.
        self.assertEqual(layout.poses["C1"][2], 270)
        self.assertLess(layout.poses["C1"][0], layout.poses["U1"][0] - 3.5)
        self.assertGreater(layout.poses["C3"][0], layout.poses["U1"][0] + 3.5)
        self.free(layout)

    def free(self, layout):
        refs = list(layout.poses)
        rings = {r: layout.shapes.placed(r, layout.poses[r])["courts"] for r in refs}
        for i, a in enumerate(refs):
            for b in refs[:i]:
                for face in rings[a].keys() & rings[b].keys():
                    self.assertFalse(geo.meet(rings[a][face][0], rings[b][face][0]), (a, b))

    def test_wrong_net_names_the_right_pad(self):
        layout, _, problems = applied(
            demo(),
            "place U1 at 20 15\nplace C1 pads 2:U1.1 side left\nplace C2 pads 1:U1.1",
        )
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["at"], "steps.txt:2")
        self.assertIn("C1.2 is on GND, U1.1 is on VCC", problems[0]["error"])
        self.assertIn("C1.1 is on that net", problems[0]["error"])
        self.assertNotIn("C1", layout.poses)
        self.assertIn("C2", layout.poses)

    def test_all_problems_are_reported(self):
        _, _, problems = applied(
            demo(),
            """place U9 at 1 1
            place C1 pads 1:U1.1
            place U1 at 20 fifteen
            row R1 R2 beside C1 left
            fly U1
            place U1 at 5
            place C2 at 1 1
            place C2 at 2 2""",
        )
        errors = {p["at"]: p["error"] for p in problems}
        self.assertEqual(len(errors), 7, errors)
        self.assertIn("Unknown part", errors["steps.txt:1"])
        self.assertIn("U1 is not placed yet", errors["steps.txt:2"])
        self.assertIn("'fifteen'", errors["steps.txt:3"])
        self.assertIn("failed at steps.txt:2", errors["steps.txt:4"])
        self.assertIn("already placed at steps.txt:7", errors["steps.txt:8"])

    def test_edges_and_overhang(self):
        layout, _, problems = applied(
            demo(),
            "place J1 edge left at 10\nplace U1 edge right at 12 rot 90 overhang 1.5",
        )
        self.assertEqual(problems, [])
        self.assertEqual(layout.relative(layout.poses["J1"])[:2], [3, 10])
        self.assertAlmostEqual(layout.relative(layout.poses["U1"])[0], 40 + 1.5 - 2.7)

    def test_connector_turns_its_open_side_to_the_edge(self):
        data = demo()
        for shape in data["parts"]["J1"]["shapes"].values():
            for rings in shape["courts"].values():
                rings[0] = [[x, y + 2] for x, y in rings[0]]
        turns = {"bottom": 0, "right": 90, "top": 180, "left": 270}
        for side, turn in turns.items():
            layout, _, problems = applied(data, f"place J1 edge {side} at 15")
            self.assertEqual(problems, [])
            self.assertEqual(layout.poses["J1"][2], turn)
            self.assertEqual(layout.device("J1")["open_side"], side)
        layout, _, _ = applied(data, "place J1 edge left at 15 rot 0")
        self.assertEqual(layout.poses["J1"][2], 0)
        self.assertIsNone(layout.device("U1")["open_side"])

    def test_face_follows_the_neighbor(self):
        layout, _, problems = applied(
            demo(),
            """place U1 at 20 15 back
            place C1 pads 1:U1.1
            place C2 pads 1:U1.1 front
            row R1 R2 beside U1 top""",
        )
        self.assertEqual(problems, [])
        faces = {r: layout.poses[r][3] for r in ("C1", "C2", "R1", "R2")}
        self.assertEqual(faces, {"C1": "back", "C2": "front", "R1": "back", "R2": "back"})

    def test_center_and_other_rotation(self):
        data = demo()
        for shape in data["parts"]["J1"]["shapes"].values():
            for rings in shape["courts"].values():
                rings[0] = [[x, y + 2] for x, y in rings[0]]
        layout, _, problems = applied(data, "place J1 at 20 15 center rot 90")
        self.assertEqual(problems, [])
        self.assertEqual(layout.device("J1")["courtyard"], [16, 12, 24, 18])
        self.assertEqual(layout.device("U1", 90)["pins"][0]["side"], "bottom")
        self.assertIsNone(layout.device("J1", 0)["placed"])

    def test_turn_a_pin_to_a_side(self):
        for face in ("front", "back"):
            for side in ("left", "right", "top", "bottom"):
                layout, _, problems = applied(demo(), f"place U1 at 20 15 rot 2:{side} {face}")
                self.assertEqual(problems, [])
                pins = {p["pin"]: p["side"] for p in layout.device("U1")["pins"]}
                self.assertEqual(pins["2"], side)

    def test_room_for_later_coordinates(self):
        text = "place U1 at 20 15\nplace C1 pads 1:U1.1 2:U1.2 side left"
        first, _, _ = applied(demo(), text)
        x, y = first.relative(first.poses["C1"])[:2]
        layout, _, problems = applied(demo(), f"{text}\nplace C2 at {x} {y} rot 90")
        self.assertEqual(problems, [])
        boxes = [layout.shapes.placed(r, layout.poses[r])["box"] for r in ("C1", "C2")]
        self.assertGreater(geo.box_gap(*boxes), 0)

    def test_coordinate_from_a_pin(self):
        text = "place J1 edge left at 15\nplace U1 at 25 1:J1.2\nplace C1 at 2:U1.8 9"
        layout, _, problems = applied(demo(), text)
        self.assertEqual(problems, [])

        def at(ref, pin):
            return layout.pads(ref, pin, layout.poses[ref])[0]["at"]

        self.assertAlmostEqual(at("U1", "1")[1], at("J1", "2")[1])
        self.assertAlmostEqual(at("C1", "2")[0], at("U1", "8")[0])
        layout, _, problems = applied(demo(), "place U1 at 25 15\nplace J1 edge left at 1:U1.6")
        self.assertEqual(problems, [])
        self.assertAlmostEqual(at("J1", "1")[1], at("U1", "6")[1])
        _, _, problems = applied(demo(), "place U1 at 25 1:J1.2")
        self.assertIn("J1 is not placed yet", problems[0]["error"])

    def test_row(self):
        layout, _, problems = applied(
            demo(),
            "place U1 at 20 15\nrow R1 R2 C1 beside U1 top rot 90 gap 0.5 spacing 0.2",
        )
        self.assertEqual(problems, [])
        spots = [layout.relative(layout.poses[r]) for r in ("R1", "R2", "C1")]
        for spot in spots:
            self.assertAlmostEqual(spot[1], 15 - 2.7 - 0.5 - 0.93)
        self.assertAlmostEqual(spots[1][0], 20)
        self.assertAlmostEqual(spots[1][0] - spots[0][0], 1.14)

    def test_grid(self):
        text = "grid C1 C2 C3 R1 R2 columns 3 at 10 5 pitch 3 2 rot 90\nplace U1 at 30 20"
        layout, _, problems = applied(demo(), text)
        self.assertEqual(problems, [])
        spots = [tuple(layout.relative(layout.poses[r])[:3]) for r in ("C1", "C3", "R2")]
        self.assertEqual(spots, [(10, 5, 90), (16, 5, 90), (13, 7, 90)])
        layout, steps, problems = applied(demo(), "grid C1 U1 C2 J1 columns 2 at 10 8\nplace C3 pads 1:J1.1")
        self.assertEqual(problems, [])
        kinds = [f["kind"] for f in check(layout, steps)["findings"]]
        self.assertNotIn("overlap", kinds)
        # The room is kept for steps before the grid.
        text = "place U1 at 20 15\nplace C1 pads 1:U1.1\n"
        plain, _, _ = applied(demo(), text)
        x, y = plain.relative(plain.poses["C1"])[:2]
        taken, _, problems = applied(demo(), f"{text}grid C2 columns 1 at {x} {y}")
        self.assertEqual(problems, [])
        self.assertNotEqual(taken.poses["C1"], plain.poses["C1"])

    def test_align(self):
        start = "place C1 at 10 5\nplace C2 at 10.4 8\nplace C3 at 10.3 11\n"
        start += "place U1 at 30 20\n"

        def xs(text, code=0):
            layout, _, problems = applied(demo(), start + text)
            self.assertEqual(len(problems), code, problems)
            refs = [layout.relative(layout.poses[r])[0] for r in ("C1", "C2", "C3")]
            return refs, problems, layout

        refs, _, layout = xs("align C1 C2 C3 x")
        self.assertEqual(refs, [10.3] * 3)
        self.assertEqual(layout.placed_by["C1"], "steps.txt:1, aligned at steps.txt:5")
        self.assertEqual(layout.placed_by["C3"], "steps.txt:3")
        self.assertEqual(xs("align C2 C3 x to C1")[0], [10] * 3)
        # A part without room stays, the others follow.
        refs, problems, _ = xs("place R1 at 11.9 5\nalign C1 C2 C3 x to R1", 1)
        self.assertEqual(refs, [10, 11.9, 11.9])
        self.assertIn("C1 would meet R1", problems[0]["error"])
        refs, problems, _ = xs(
            "place R1 at 14 5\nplace R2 at 13 8\nwant C2.2 R2.1 1.3\nalign C2 C3 x to C1",
            1,
        )
        self.assertEqual(refs, [10, 10.4, 10])
        self.assertIn("C2 would miss its limits", problems[0]["error"])
        # Kept parts give the line.
        self.assertEqual(
            xs('align C1 C2 C3 x\nkeep C2 at 12 8 after "align C1 C2 C3 x"')[0],
            [12] * 3,
        )

    def test_align_mistakes(self):
        start = "place C1 at 10 5\nplace C2 at 10.4 8\n"
        for line, error in (
            ("align C1 C2", "align needs x or y"),
            ("align C1 C1 x", "C1 is named twice"),
            ("grid C3 R1 columns 1 at 5 5 pitch 3 0", "pitch needs"),
            ("align C1 x", "at least two parts"),
            ("align C1 C3 x", "C3 is not placed yet"),
            ("grid C3 at 5 5", "columns N"),
            ("grid C3 columns 1", "at X Y"),
            ("grid C3 C1 columns 1 at 5 5", "C1 is already placed"),
        ):
            _, _, problems = applied(demo(), start + line)
            self.assertIn(error, problems[0]["error"])

    def test_move_keeps_the_group_together(self):
        start = "place U1 at 14 15\nplace C1 pads 1:U1.1 2:U1.2 side left\nplace R1 at 20 22 rot 90 back\n"
        before, _, _ = applied(demo(), start)
        after, _, problems = applied(
            demo(),
            start + "move U1 C1 R1 by 6 -1.5 rot 90\nplace C2 pads 1:U1.8 2:U1.5",
        )
        self.assertEqual(problems, [])
        self.assertEqual(after.relative(after.poses["U1"]), [20, 13.5, 90, "front"])
        # 6 right and 7 down of the device turn to 7 right and 6 up.
        self.assertEqual(after.relative(after.poses["R1"]), [27, 7.5, 180, "back"])
        gaps = [{tuple(r[:2]): r[2] for r in x.gaps()} for x in (before, after)]
        for key in (("C1.1", "U1.1"), ("C1.2", "U1.2")):
            self.assertAlmostEqual(gaps[0][key], gaps[1][key], places=2)
        self.assertLess(gaps[1]["C2.1", "U1.8"], 1)
        self.assertEqual(after.placed_by["C1"], "steps.txt:2, moved at steps.txt:4")
        self.free(after)

    def test_move_is_all_or_nothing(self):
        start = "place U1 at 14 15\nplace C1 at 20 5\n"
        for refs, cause in (
            ("U1 C2", "C2 is not placed yet"),
            ("U1 X9", "Unknown part X9"),
            ("U1 U1", "U1 is named twice"),
        ):
            layout, _, problems = applied(demo(), f"{start}move {refs} by 1 0")
            self.assertEqual(len(problems), 1, refs)
            self.assertIn(cause, problems[0]["error"])
            self.assertEqual(layout.relative(layout.poses["U1"])[0], 14)
        _, _, problems = applied(demo(), start + "move U1 by 1")
        self.assertIn("by DX DY", problems[0]["error"])
        _, _, problems = applied(demo(), start + "move U1 by 1 1:C1.1")
        self.assertIn("Expected a number", problems[0]["error"])
        data = demo()
        data["parts"]["J1"] |= {"pose": [110, 70, 0, "front"], "locked": True}
        _, _, problems = applied(data, start + "move U1 J1 by 1 0")
        self.assertIn("J1 is locked", problems[0]["error"])

    def test_move_parts_of_the_source_board(self):
        data = demo()
        data["parts"]["C1"]["pose"] = [110, 70, 0, "front"]
        layout, _, problems = applied(data, "move C1 by 2 0")
        self.assertEqual(problems, [])
        self.assertEqual(layout.relative(layout.poses["C1"])[:2], [12, 10])
        self.assertEqual(layout.placed_by["C1"], "steps.txt:1")

    def test_kept_parts_stand_still(self):
        steps = "place U1 at 20 15\nplace C1 pads 1:U1.1\nplace C2 pads 1:U1.1\n"
        first, _, _ = applied(demo(), steps)
        x, y, angle, _ = first.relative(first.poses["C2"])
        line = f"keep C2 at {x} {y} rot {angle}\n"
        # Without C1 the second capacitor would take the better place.
        less = "place U1 at 20 15\nplace C2 pads 1:U1.1\n"
        free, _, _ = applied(demo(), less)
        held, _, problems = applied(demo(), less + line)
        self.assertEqual(problems, [])
        self.assertNotEqual(free.poses["C2"], first.poses["C2"])
        self.assertEqual(held.poses["C2"], first.poses["C2"])
        self.assertEqual(held.links["C2"], first.links["C2"])
        # Its room is reserved for the whole file.
        early = "place U1 at 20 15\nplace C1 pads 1:U1.1\n"
        x, y, angle, _ = first.relative(first.poses["C1"])
        text = f"{early}place C2 pads 1:U1.1\nkeep C2 at {x} {y} rot {angle}\n"
        swapped, _, problems = applied(demo(), text)
        self.assertEqual(problems, [])
        self.assertEqual(swapped.poses["C2"], first.poses["C1"])
        self.assertEqual(swapped.poses["C1"], first.poses["C2"])

    def test_kept_parts_with_coordinates(self):
        start = "place U1 at 20 15\nplace C1 at 10 10\n"
        for text, error in (
            (f"{start}keep C1 at 10 10", None),
            (f"{start}keep C1 at 10 11", "C1 is kept at 10 11 by steps.txt:3"),
            (f"{start}keep C1 at 10 10 back", "C1 is kept"),
            (f"{start}keep C1 at 9 9\nkeep C1 at 10 10", None),
            (f'{start}move C1 by 2 0\nkeep C1 at 12 10 after "move C1 by 2 0"', None),
            (
                f"{start}move C1 U1 by 2 0 rot 90\n" + 'keep C1 at 12 10 after "move C1 U1 by 2 0 rot 90"',
                "Keep all parts of a turned move",
            ),
            (f"{start}keep C2 at 5 5", "No step places C2"),
            (f"{start}keep X9 at 5 5", "Unknown part X9"),
            (f"{start}keep C1 at 5", "keep needs at X Y"),
        ):
            layout, _, problems = applied(demo(), text)
            if error:
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(error, problems[0]["error"])
            else:
                self.assertEqual(problems, [])
                self.assertEqual(layout.poses["C1"][1], 70)

    def test_move_as_far_as_it_fits(self):
        start = "place C1 at 10 10\nplace C2 at 10 12\nplace R1 at 10 15\n"
        layout, _, problems = applied(demo(), start + "move C1 C2 by 0 5 fit")
        self.assertEqual(problems, [])
        ys = [layout.relative(layout.poses[r])[1] for r in ("C1", "C2")]
        # Courtyards are 0.94 mm high.
        self.assertAlmostEqual(ys[1], 15 - 0.95, delta=0.06)
        self.assertAlmostEqual(ys[1] - ys[0], 2)
        layout, _, _ = applied(demo(), start + "move C1 C2 by 0 1 fit")
        self.assertEqual(layout.relative(layout.poses["C1"])[1], 11)
        _, _, problems = applied(demo(), "place C2 at 10 14.05\nplace R1 at 10 15\nmove C2 by 0 2 fit")
        self.assertIn("No room to move: C2 would meet R1", problems[0]["error"])

    def test_pads_keep_a_declared_distance(self):
        text = "place U1 at 20 15\nplace R1 at 14.5 13\n{}place C1 pads 1:U1.1\n"
        near, _, _ = applied(demo(), text.format(""))
        for source in ("", ' "assumed"', ' "DS p. 4, quiet part"'):
            if source == ' "assumed"':
                source = " source assumed"
            far, steps, problems = applied(demo(), text.format(f"away 3 C1 from R1{source}\n"))
            self.assertEqual(problems, [])
            self.assertNotEqual(far.poses["C1"], near.poses["C1"])
            self.assertEqual(check(far, steps)["findings"], [])
        # A pad limit wins, and the finding stays.
        text = text.format("away 9 C1 from R1\nwant C1.1 U1.1 0.5\n")
        both, steps, _ = applied(demo(), text)
        self.assertEqual([f["kind"] for f in check(both, steps)["findings"]], ["away"])

    def test_hold_all_then_shift_some(self):
        """The usual way to change a finished layout."""
        start = "place U1 at 20 15\nplace C1 at 10 10\nplace C2 at 10.4 13\n"
        kept = "keep U1 at 20 15 rot 0\nkeep C1 at 10 10 rot 0\nkeep C2 at 10.4 13 rot 0\n"
        edits = "move U1 by 0 3 # down\nalign C2 x to C1\n"
        layout, _, problems = applied(demo(), kept + start + edits)
        self.assertEqual(problems, [])
        places = {r: layout.relative(p)[:2] for r, p in layout.poses.items()}
        self.assertEqual(places, {"U1": [20, 18], "C1": [10, 10], "C2": [10, 13]})
        self.assertEqual(layout.shifts["U1"], ["move U1 by 0 3"])
        # Held again after that run, the same steps change nothing more.
        kept = 'keep U1 at 20 18 after "move U1 by 0 3"\nkeep C1 at 10 10\nkeep C2 at 10 13 after "align C2 x to C1"\n'
        again, _, problems = applied(demo(), kept + start + edits)
        self.assertEqual((problems, again.poses), ([], layout.poses))
        more, _, problems = applied(demo(), kept + start + edits + "move U1 by 0 3")
        self.assertEqual(problems, [])
        self.assertEqual(more.relative(more.poses["U1"])[:2], [20, 21])

    def test_sites_without_neighbors(self):
        text = "place U1 at 20 15\nplace C1 pads 1:U1.1 side left\n"
        layout, _, _ = applied(demo(), text + "place C2 pads 1:U1.1 side left")
        links = [("1", "U1", "1")]
        gaps = []
        for without in ((), ("C1",)):
            state, _, _ = applied(demo(), text + "place C2 pads 1:U1.1 side left")
            found = state.query("C2", links, side="left", without=without)
            gaps.append(found["sites"][0]["gaps"]["C2.1 U1.1"])
        self.assertLess(gaps[1], gaps[0])
        with self.assertRaisesRegex(ValueError, "cannot be left out"):
            layout.query("C2", links, without=["U1"])

    def test_kept_parts_of_a_cell(self):
        cell = "cell a\nplace U1 at 0 0\nplace C1 pads 1:U1.1\nend\nput a at {} 15\n"
        first, _, _ = applied(demo(), cell.format(20))
        lines = ""
        for ref in ("U1", "C1"):
            x, y, angle, _ = first.relative(first.poses[ref])
            lines += f"keep {ref} at {x} {y} rot {angle}\n"
        again, _, problems = applied(demo(), cell.format(20) + lines)
        self.assertEqual((problems, again.poses), ([], first.poses))
        _, _, problems = applied(demo(), cell.format(22) + lines)
        self.assertIn("U1 is kept at 20 15", problems[0]["error"])

    def test_stays_on_the_board(self):
        layout, _, problems = applied(
            demo(),
            "place U1 at 3.6 15\nplace C1 pads 1:U1.1 2:U1.2 side left\nplace C2 pads 1:U1.1 2:U1.2",
        )
        self.assertEqual([p["at"] for p in problems], ["steps.txt:2"])
        self.assertIn("No free place for C1, 1.86 x 0.94 mm", problems[0]["error"])
        self.assertIn("taken by outline", problems[0]["error"])
        self.assertGreater(layout.relative(layout.poses["C2"])[0], 0.4)
        self.free(layout)

    def test_back_side_and_holes(self):
        data = demo()
        layout, _, problems = applied(
            data,
            "place J1 at 20 15\nplace C1 pads 1:J1.1 back\nplace C2 pads 1:J1.1",
        )
        self.assertEqual(problems, [])
        self.assertEqual(layout.poses["C1"][3], "back")
        pads = layout.shapes.placed("C1", layout.poses["C1"])["box"]
        hole = layout.pads("J1", "1", layout.poses["J1"])[0]["shape"]
        self.assertGreater(geo.box_gap(pads, geo.bounds(hole)), 0.009)
        # Under the front courtyard, which only the front part has to avoid.
        self.assertLess(abs(layout.poses["C1"][0] - layout.poses["J1"][0]), 3)
        front = layout.shapes.placed("C2", layout.poses["C2"])["courts"]["front"][0]
        body = layout.shapes.placed("J1", layout.poses["J1"])["courts"]["front"][0]
        self.assertFalse(geo.meet(front, body))

    def test_start_empty_keeps_locked_parts(self):
        data = demo()
        data["parts"]["U1"] |= {"pose": [120, 75, 0, "front"], "locked": True}
        data["parts"]["C1"]["pose"] = [105, 65, 0, "front"]
        self.assertEqual(Layout(data).poses.keys(), {"U1", "C1"})
        layout, _, problems = applied(data, "start empty\nplace U1 at 3 3")
        self.assertEqual(layout.poses.keys(), {"U1"})
        self.assertIn("locked", problems[0]["error"])

    def test_device_lists_rotated_pins(self):
        layout, _, _ = applied(demo(), "place U1 at 20 15 rot 90")
        found = layout.device("U1")
        pin = found["pins"][0]
        self.assertEqual((pin["net"], pin["side"]), ("VCC", "bottom"))
        self.assertAlmostEqual(pin["at"][0][1], 17.4)
        self.assertEqual(found["size"], [5.4, 7])
        self.assertIn("C1.1", found["nets"]["VCC"])
        self.assertIsNone(layout.device("C1")["placed"])

    def test_include(self):
        with tempfile.TemporaryDirectory() as folder:
            top, more = Path(folder) / "top.txt", Path(folder) / "more.txt"
            top.write_text("include more.txt\n\nplace U1 at 1 1\n")
            more.write_text('want C1.1 U1.1 1.5 "DS p. 12"\ninclude top.txt\n')
            steps, problems = parse(top)
        self.assertEqual([s.where for s in steps], ["more.txt:1", "top.txt:3"])
        self.assertEqual(steps[0].opts["source"], "DS p. 12")
        self.assertEqual({p["at"] for p in problems}, {"more.txt:2"})

    def test_missing_include_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            top, away = Path(folder) / "sub" / "top.txt", Path(folder) / "needs.txt"
            top.parent.mkdir()
            top.write_text("include needs.txt\n")
            with self.assertRaisesRegex(ValueError, "top.txt:1: needs.txt not found"):
                parse(top)
            away.write_text("margin 1\n")
            self.assertEqual(len(parse(top, folder)[0]), 1)

"""Run inside KiCad Python. Read the geometry of a board and write part poses."""

import difflib
import json
import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import pcbnew as k
from netlist import native_net, parse

FACES = (("front", k.F_CrtYd, k.F_Cu), ("back", k.B_CrtYd, k.B_Cu))
ORIGIN = k.VECTOR2I(0, 0)
ROOTS = (
    os.getenv("KICAD10_FOOTPRINT_DIR", "/usr/share/kicad/footprints"),
    "/app/extensions/Library/footprints",
)


def load(name, libraries):
    lib, sep, model = name.partition(":")
    if not sep or not model or not lib or "/" in name:
        raise ValueError(f"Invalid footprint ID {name!r}")
    paths = [Path(libraries[lib])] if lib in libraries else [Path(d) / (lib + ".pretty") for d in ROOTS]
    for path in paths:
        if (path / (model + ".kicad_mod")).is_file():
            f = k.FootprintLoad(str(path), model)
            if f:
                f.SetFPIDAsString(name)
                f.SetPosition(ORIGIN)
                return f
    raise ValueError(f"Missing footprint {name}. Check libraries.")


def polygons(poly):
    rings = []
    for i in range(poly.OutlineCount()):
        for chain in [
            poly.COutline(i),
            *(poly.CHole(i, j) for j in range(poly.HoleCount(i))),
        ]:
            rings.append([(k.ToMM(chain.CPoint(j).x), k.ToMM(chain.CPoint(j).y)) for j in range(chain.PointCount())])
    return rings


def expected_pins(nets):
    pins = defaultdict(dict)
    for name, nodes in nets.items():
        for r, number in nodes:
            pins[r][number] = name
    return pins


def mismatches(part, expected, footprint):
    for kind, value, actual in (
        ("footprint", part["footprint"], footprint.GetFPIDAsString()),
        ("path", part["path"], footprint.GetPath().AsString()),
    ):
        if value != actual:
            yield {"kind": kind, "schematic": value, "board": actual}
    found = set()
    for pad in footprint.Pads():
        number = pad.GetNumber()
        value = expected.get(number, "")
        actual = pad.GetNetname()
        if value.replace("{slash}", "/") != actual.replace("{slash}", "/"):
            yield {"kind": "net", "pad": number, "schematic": value, "board": actual}
        found.add(number)
    for number in sorted(expected.keys() - found):
        yield {
            "kind": "missing_pad",
            "pad": number,
            "schematic": expected[number],
            "board": None,
        }


def nm(value):
    return round(value * 1e6)


def named(footprints):
    """Footprints by reference. Missing or repeated ones get their UUID."""
    footprints = list(footprints)
    count = Counter(f.GetReference() for f in footprints)
    return {
        ref if (ref := f.GetReference()) and count[ref] == 1 else f"{ref or 'part'}@{f.m_Uuid.AsString()[:8]}": f
        for f in footprints
    }


def rounded(rings):
    return [[[round(x, 6), round(y, 6)] for x, y in ring] for ring in rings]


def face_of(f):
    return "back" if f.IsFlipped() else "front"


def pad_shape(pad, layer):
    poly = k.SHAPE_POLY_SET()
    pad.TransformShapeToPolygon(poly, layer, 0, nm(0.01), k.ERROR_INSIDE)
    rings = rounded(polygons(poly))
    if rings:
        return rings[0]
    at = pad.GetPosition()
    r = max(pad.GetDrillSize().x, pad.GetDrillSize().y) / 2e6
    x, y = at.x / 1e6, at.y / 1e6
    return [[x - r, y - r], [x + r, y - r], [x + r, y + r], [x - r, y + r]]


def body(f):
    """Box of the drawing on the fabrication layer, for pictures only."""
    boxes = [
        item.GetBoundingBox()
        for item in f.GraphicalItems()
        if item.GetLayer() in (k.F_Fab, k.B_Fab) and isinstance(item, k.PCB_SHAPE)
    ]
    if not boxes:
        return None
    return [
        round(v / 1e6, 3)
        for v in (
            min(b.GetLeft() for b in boxes),
            min(b.GetTop() for b in boxes),
            max(b.GetRight() for b in boxes),
            max(b.GetBottom() for b in boxes),
        )
    ]


def shape(f):
    """Courtyards and pads at the origin with zero rotation."""
    f.BuildCourtyardCaches()
    courts = {}
    for face, layer, _ in FACES:
        rings = rounded(polygons(f.GetCourtyard(layer)))
        if rings:
            courts[face] = rings
    drawn = bool(courts)
    if not drawn:
        b = f.GetBoundingBox(False)
        x, y, u, v = (c / 1e6 for c in (b.GetLeft(), b.GetTop(), b.GetRight(), b.GetBottom()))
        courts[face_of(f)] = [[[x, y], [u, y], [u, v], [x, v]]]
    pads = []
    for pad in f.Pads():
        faces = [name for name, _, cu in FACES if pad.IsOnLayer(cu)]
        hole = pad.GetDrillSize().x > 0
        if not faces and not hole:
            continue
        at = pad.GetPosition()
        pads.append(
            {
                "num": pad.GetNumber(),
                "at": [round(at.x / 1e6, 6), round(at.y / 1e6, 6)],
                "faces": faces or ["front", "back"],
                "hole": hole,
                "copper": bool(faces) and pad.GetAttribute() != k.PAD_ATTRIB_NPTH,
                "clearance": (pad.GetLocalClearance() or f.GetLocalClearance() or 0) / 1e6,
                "shape": pad_shape(pad, k.F_Cu if "front" in faces else k.B_Cu),
            }
        )
    return {"courts": courts, "drawn": drawn, "pads": pads, "body": body(f)}


def read(board):
    parts = {}
    for key, f in named(board.GetFootprints()).items():
        at = f.GetPosition()
        nets = [
            p.GetNetname().replace("{slash}", "/") for p in f.Pads() if p.IsOnCopperLayer() or p.GetDrillSize().x > 0
        ]
        functions = {p.GetNumber(): p.GetPinFunction() for p in f.Pads()}
        types = {p.GetNumber(): p.GetPinType() for p in f.Pads()}
        shapes = {}
        for face in ("front", "back"):
            copy = k.FOOTPRINT(f)
            if face_of(copy) != face:
                copy.Flip(copy.GetPosition(), k.FLIP_DIRECTION_LEFT_RIGHT)
            copy.SetPosition(ORIGIN)
            copy.SetOrientationDegrees(0)
            shapes[face] = shape(copy)
            for pad, net in zip(shapes[face]["pads"], nets, strict=True):
                pad["net"] = net
                pad["name"] = functions[pad["num"]]
                pad["type"] = types[pad["num"]]
        parts[key] = {
            "footprint": f.GetFPIDAsString(),
            "value": f.GetValue(),
            "uuid": f.m_Uuid.AsString(),
            "path": f.GetPath().AsString(),
            "locked": f.IsLocked(),
            "dnp": f.IsDNP(),
            "pose": [at.x / 1e6, at.y / 1e6, f.GetOrientationDegrees(), face_of(f)],
            "shapes": shapes,
        }
    poly = k.SHAPE_POLY_SET()
    if not board.GetBoardPolygonOutlines(poly, False) or not poly.OutlineCount():
        raise ValueError("The board needs a closed outline on Edge.Cuts")
    areas = []
    for z in board.Zones():
        if z.GetIsRuleArea() and z.GetDoNotAllowFootprints():
            faces = [n for n, _, cu in FACES if z.IsOnLayer(cu)]
            for ring in rounded(polygons(z.Outline())):
                areas.append({"name": z.GetZoneName(), "faces": faces, "ring": ring})
    return {
        "outline": rounded(polygons(poly)),
        "areas": areas,
        "tracks": len(list(board.GetTracks())),
        "parts": parts,
    }


def write(board, poses):
    """Move footprints. Tracks and zone fills cannot stay valid after that."""
    items = named(board.GetFootprints())
    for ref, (x, y, angle, face) in poses.items():
        f = items[ref]
        if face_of(f) != face:
            f.Flip(f.GetPosition(), k.FLIP_DIRECTION_LEFT_RIGHT)
        f.SetPosition(k.VECTOR2I(nm(x), nm(y)))
        f.SetOrientationDegrees(angle)
    tracks = list(board.GetTracks())
    for item in tracks:
        board.Delete(item)
    filled = [z for z in board.Zones() if not z.GetIsRuleArea() and z.IsFilled()]
    for zone in filled:
        zone.UnFill()
    return {"removed_tracks": len(tracks), "unfilled_zones": len(filled)}


def outline(board, width, height, radius, corner=(100, 60), pen=0.05):
    """Draw a rectangle on Edge.Cuts."""
    x, y = corner
    u, v, r = x + width, y + height, radius
    lines = [
        ((x + r, y), (u - r, y)),
        ((u, y + r), (u, v - r)),
        ((u - r, v), (x + r, v)),
        ((x, v - r), (x, y + r)),
    ]
    h = r * (1 - 0.5**0.5)
    arcs = [
        ((u - r, y), (u - h, y + h), (u, y + r)),
        ((u, v - r), (u - h, v - h), (u - r, v)),
        ((x + r, v), (x + h, v - h), (x, v - r)),
        ((x, y + r), (x + h, y + h), (x + r, y)),
    ]
    for points in lines + (arcs if r else []):
        item = k.PCB_SHAPE(board)
        item.SetLayer(k.Edge_Cuts)
        item.SetWidth(k.FromMM(pen))
        spots = [k.VECTOR2I(nm(a), nm(b)) for a, b in points]
        if len(spots) == 2:
            item.SetShape(k.SHAPE_T_SEGMENT)
            item.SetStart(spots[0])
            item.SetEnd(spots[1])
        else:
            item.SetShape(k.SHAPE_T_ARC)
            item.SetArcGeometry(*spots)
        board.Add(item)


def resize(board, width, height, radius):
    """Give a board another rectangular outline. Zones that reached the old edge follow."""
    poly = k.SHAPE_POLY_SET()
    if not board.GetBoardPolygonOutlines(poly, False) or poly.OutlineCount() != 1 or poly.HoleCount(0):
        raise ValueError("The step outline needs a board of one piece without cutouts. Change this one in KiCad")
    ring = polygons(poly)[0]
    left, top = (min(p[i] for p in ring) for i in (0, 1))
    right, bottom = (max(p[i] for p in ring) for i in (0, 1))
    drawings = list(board.GetDrawings())
    edges = [d for d in drawings if d.GetLayer() == k.Edge_Cuts]
    if not edges:
        raise ValueError("A footprint draws the outline of this board. Change it in KiCad")
    pen = max(k.ToMM(edges[0].GetWidth()), 0.01)

    def within(item, u, v):
        b = item.GetBoundingBox()
        ends = zip((b.GetLeft(), b.GetTop(), -b.GetRight(), -b.GetBottom()), (left, top, -u, -v))
        return all(a >= nm(limit) for a, limit in ends)

    u, v = left + width, top + height
    lost = [
        d.GetText() if hasattr(d, "GetText") else d.GetClass()
        for d in drawings
        if d.GetLayer() != k.Edge_Cuts and within(d, right, bottom) and not within(d, u, v)
    ]
    for item in edges:
        board.Delete(item)
    outline(board, width, height, radius, (left, top), pen)
    followed = 0
    for zone in board.Zones():
        shape, moved = zone.Outline(), False
        for index in range(shape.TotalVertices()):
            p = shape.CVertex(index)
            x = p.x + nm(u - right) * (p.x >= nm(right) - 1000)
            y = p.y + nm(v - bottom) * (p.y >= nm(bottom) - 1000)
            if (x, y) != (p.x, p.y):
                shape.SetVertex(index, k.VECTOR2I(x, y))
                moved = True
        if moved:
            zone.HatchBorder()
            followed += 1
    return {
        "from": [round(right - left, 3), round(bottom - top, 3)],
        "to": [width, height],
        "zones": followed,
        "outside": lost,
    }


def take_over(board, parts, found, of):
    """Bring the parts of a board to the schematic, as Update PCB from Schematic does."""
    paths = {part["path"]: ref for ref, part in parts.items()}
    footprints = list(board.GetFootprints())
    for f in footprints:
        ref, now = f.GetReference(), paths.get(f.GetPath().AsString())
        if now and now != ref:
            raise ValueError(f"{ref} of the board is {now} in the schematic. Update the board in KiCad first")
    removed, stay, nets, values = [], [], [], []
    for f in footprints:
        ref = f.GetReference()
        if ref not in parts:
            # Parts without a path were drawn on the board only.
            if f.GetPath().AsString().strip("/"):
                (stay if f.IsLocked() else removed).append(ref)
                if not f.IsLocked():
                    board.Delete(f)
            continue
        part, rows = parts[ref], found[ref]
        if lost := [r["pad"] for r in rows if r["kind"] == "missing_pad"]:
            raise ValueError(
                f"The footprint of {ref} on the board has no pad {lost[0]}. Update the board in KiCad first"
            )
        if any(r["kind"] == "path" for r in rows):
            f.SetPath(k.KIID_PATH(part["path"]))
        if any(r["kind"] == "net" for r in rows):
            nets.append(ref)
        pins = {p["number"]: p for p in part.get("pins", [])}
        for pad in f.Pads():
            number = pad.GetNumber()
            pin = pins.get(number, {})
            pad.SetPinFunction(pin.get("function") or "")
            pad.SetPinType(pin.get("type") or "")
            if (ref, number) in of:
                pad.SetNet(of[ref, number])
            else:
                pad.SetNetCode(0)
        fields = {name: value for name, value in part["fields"].items() if name != "Datasheet"}
        known = {n: f.GetField(n).GetText() if f.HasField(n) else None for n in fields}
        if f.GetValue() != part["value"] or f.IsDNP() != part["dnp"] or known != fields:
            values.append(ref)
        f.SetValue(part["value"])
        f.SetDNP(part["dnp"])
        f.SetExcludedFromBOM(part["exclude_bom"])
        for name, value in fields.items():
            fresh = known[name] is None
            f.SetField(name, value)
            if fresh:
                f.GetField(name).SetVisible(False)
    return {"removed": sorted(removed), "locked": sorted(stay), "nets": sorted(nets), "values": sorted(values)}


def not_found(lost, parts, libraries):
    """Say how to supply footprints that were not found."""
    rows = []
    for lib, names in sorted(lost.items()):
        folders = [Path(libraries[lib])] if lib in libraries else []
        folders += [Path(root) / f"{lib}.pretty" for root in ROOTS]
        known = {p.stem for f in folders if f.is_dir() for p in f.glob("*.kicad_mod")}
        if not known:
            rows.append(f"Library {lib} is unknown, it has {', '.join(sorted(names))}. Add a step: library {lib} PATH")
            continue
        for name in sorted(names):
            refs = [r for r, p in parts.items() if p["footprint"] == name]
            like = difflib.get_close_matches(name.partition(":")[2], known, 3, 0.6)
            hint = f", similar: {', '.join(like)}" if like else ""
            rows.append(
                f"{name} of {', '.join(refs)} is not in library {lib}{hint}. "
                f"Choose another with: footprint {refs[0]} {lib}:NAME"
            )
    text = "Missing footprints. " + ". ".join(rows)
    return text + ". The command device needs --file for these steps"


def create(folder, request):
    """Add every missing schematic part to a board, parked below the outline."""
    parts, nets = parse(ET.parse(folder / "netlist.xml"))
    changes = {}
    if request["board"]:
        board = k.LoadBoard(request["board"])
        if request["outline"]:
            changes["outline"] = resize(board, *request["outline"])
    else:
        board = k.BOARD()
        outline(board, *request["outline"])
    present = {f.GetReference(): f for f in board.GetFootprints()}
    expected = expected_pins(nets)
    found = {
        ref: list(mismatches(parts[ref], expected.get(ref, {}), present[ref]))
        for ref in sorted(present.keys() & parts.keys())
    }
    # The board counts for its own parts. Another footprint alone does not disturb the placement.
    other = {
        ref: [row["schematic"], row["board"]]
        for ref, rows in found.items()
        for row in rows
        if row["kind"] == "footprint"
    }
    stale = {
        ref: kinds for ref, rows in found.items() if (kinds := [r["kind"] for r in rows if r["kind"] != "footprint"])
    }
    if stale and not request["update"]:
        names = ", ".join(f"{ref} ({', '.join(sorted(set(kinds)))})" for ref, kinds in stale.items())
        raise ValueError(
            f"The board does not match the schematic: {names}. "
            "The step update takes the changes of the schematic over, on the copy of the run"
        )
    missing = {r: c for r, c in parts.items() if r not in present}
    empty = sorted(r for r, c in missing.items() if not c["footprint"])
    if empty:
        raise ValueError(f"Assign footprints for {', '.join(empty)}")
    for ref, name in request["footprints"].items():
        if ref in present:
            if present[ref].GetFPIDAsString() != name:
                raise ValueError(
                    f"footprint {ref}: the board has {present[ref].GetFPIDAsString()} already. "
                    "Change it in the schematic and update the board"
                )
            continue
        if ref not in missing:
            raise ValueError(f"footprint {ref}: no such part in the schematic")
        if missing[ref]["footprint"] != name:
            other[ref] = [missing[ref]["footprint"], name]
        missing[ref]["footprint"] = name
    lost = {}
    for name in {c["footprint"] for c in missing.values()}:
        try:
            load(name, request["libraries"])
        except ValueError:
            lost.setdefault(name.partition(":")[0], []).append(name)
    if lost:
        raise ValueError(not_found(lost, missing, request["libraries"]))
    known = {str(n).replace("{slash}", "/"): str(n) for n in board.GetNetsByName()}
    of = {}
    for name, pins in nets.items():
        net = board.FindNet(known[name]) if name in known else None
        if not net:
            net = k.NETINFO_ITEM(board, native_net(name))
            board.Add(net)
        of |= dict.fromkeys(pins, net)
    if request["update"] and request["board"]:
        changes["update"] = take_over(board, parts, found, of)
    box = board.GetBoardEdgesBoundingBox()
    left, x, y, low = (
        box.GetLeft(),
        box.GetLeft(),
        box.GetBottom() + nm(10),
        0,
    )
    for ref, part in missing.items():
        # A copy would repeat the UUIDs, and KiCad reports faults by UUID.
        f = load(part["footprint"], request["libraries"])
        board.Add(f)
        f.SetReference(ref)
        f.SetValue(part["value"])
        for name, value in part["fields"].items():
            f.SetField(name, value)
            f.GetField(name).SetVisible(False)
        f.SetPath(k.KIID_PATH(part["path"]))
        f.SetSheetname(part["sheet"])
        f.SetSheetfile(part["file"])
        f.SetDNP(part["dnp"])
        f.SetExcludedFromBOM(part["exclude_bom"])
        pins = {p["number"]: p for p in part.get("pins", [])}
        numbers = {p.GetNumber() for p in f.Pads()}
        if absent := sorted(pins.keys() - numbers):
            raise ValueError(f"{part['footprint']} has no pad {ref}.{absent[0]}")
        for pad in f.Pads():
            number = pad.GetNumber()
            if number in pins:
                pad.SetPinFunction(pins[number]["function"] or "")
                pad.SetPinType(pins[number]["type"] or "")
            if (ref, number) in of:
                pad.SetNet(of[ref, number])
        b = f.GetBoundingBox(False)
        if x > left and x + b.GetWidth() > box.GetRight():
            x, y, low = left, y + low + nm(1), 0
        f.SetPosition(k.VECTOR2I(x - b.GetLeft(), y - b.GetTop()))
        x += b.GetWidth() + nm(1)
        low = max(low, b.GetHeight())
    return board, {"added": sorted(missing), "other_footprints": other, **changes}


def main(folder):
    request = json.loads((folder / "request.json").read_text())
    if request["action"] == "create":
        board, result = create(folder, request)
        board.Save(request["out"])
    elif request["action"] == "resize":
        board = k.LoadBoard(request["board"])
        result = {"added": [], "other_footprints": {}, "outline": resize(board, *request["outline"])}
        board.Save(request["out"])
    elif request["action"] == "read":
        result = read(k.LoadBoard(request["board"]))
    else:
        board = k.LoadBoard(request["board"])
        before = read(board)
        result = write(board, request["poses"])
        board.Save(request["out"])
        after = read(k.LoadBoard(request["out"]))
        for ref, part in before["parts"].items():
            part["pose"] = request["poses"].get(ref, part["pose"])
        for ref, part in after["parts"].items():
            want = before["parts"][ref]
            near = max(abs(a - b) for a, b in zip(part["pose"][:2], want["pose"]))
            turn = abs((part["pose"][2] - want["pose"][2] + 180) % 360 - 180)
            pins = [[(p["num"], p["net"]) for p in q["shapes"]["front"]["pads"]] for q in (part, want)]
            same = ("footprint", "value", "uuid", "path", "locked", "dnp")
            if (
                near > 2e-6
                or turn > 1e-3
                or pins[0] != pins[1]
                or part["pose"][3] != want["pose"][3]
                or any(part[n] != want[n] for n in same)
            ):
                raise ValueError(f"The saved board differs from the layout at {ref}")
        if before["parts"].keys() != after["parts"].keys():
            raise ValueError("The saved board has other parts")
    (folder / "answer.json").write_text(json.dumps(result))


# Always a program of its own, started by runs.py with KiCad's Python.
try:
    main(Path(sys.argv[1]))
except ValueError as exc:
    sys.exit(str(exc))

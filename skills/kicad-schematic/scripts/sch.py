#!/usr/bin/env python3
"""Draw in a KiCad 10 schematic as text: list what lies on a sheet, find pin ends, apply an edit plan, check the wiring
style, look at a part of the sheet.

  sch.py list main.kicad_sch [--box 90,165,160,200]    # symbols, labels and power symbols with positions (mm, y down)
  sch.py pins main.kicad_sch U8 R32                    # end of every pin, the way out of the part, what is on it
  sch.py check main.kicad_sch                          # bends and junctions on a pin end, labels beside their wire, uneven
                                                       # fields; exit 1 on findings
  sch.py edit main.kicad_sch plan.txt [--write]        # plan -> a copy of the project in <data> with its
                                                       # nets, ERC and picture compared; --write: the file itself
  sch.py view main.kicad_sch [--box x0,y0,x1,y1]       # PNG of the sheet or of a part of it

The plan language is in references/edit-plan.md. Files must be written by KiCad (tab-indented).
Exit codes: 0 done, 1 findings, 2 wrong input or a tool missing, 4 open in KiCad.
"""
import argparse
import hashlib
import json
import math
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[3] / "shared")]
import klt  # noqa: E402
from kicad_cli import check_flatpak_paths, find_cli  # noqa: E402
from kicad_files import block, natural  # noqa: E402
from script_runtime import DATA, die, run, write_atomic  # noqa: E402

GRID = 1.27  # mm, 50 mil
NUM = r"(-?[\d.]+)"
LINE = 2.54  # mm between the lines of a part's fields
CHAR = 0.79  # a narrow estimate of a letter's width, in text sizes
WIDTH = 0.85  # its mean
SIZE = re.compile(rf"\(size {NUM} {NUM}\)")
OUT = DATA / "kicad" / "sch"
KICAD = Path(__file__).resolve().parents[2] / "kicad-cli" / "scripts" / "kicad.py"
AT = re.compile(rf"\(at {NUM} {NUM}(?: {NUM})?\)")
ITEM = re.compile(r"\n\t\((\w+)[ \n].*?\n\t\)(?=\n)", re.S)  # an object of the sheet, by KiCad's indentation
XY = re.compile(rf"\(xy {NUM} {NUM}\)")
STR = r'"((?:[^"\\]|\\.)*)"'


def num(v):
    return f"{round(v, 4) + 0:g}"


def near(p):
    return round(p[0], 3) + 0, round(p[1], 3) + 0


def quoted(v):
    return v.replace("\\", "\\\\").replace('"', '\\"')


def prop(b, name):
    m = re.search(rf'\(property "{re.escape(quoted(name))}" {STR}', b)
    return m[1] if m else ""


def turn(x, y, rot, mirror):
    """A point of a symbol (y up) as an offset on the sheet (y down)."""
    t = math.radians(rot)
    x, y = x, -y
    x, y = x * math.cos(t) + y * math.sin(t), -x * math.sin(t) + y * math.cos(t)
    return (x, -y) if mirror == "x" else (-x, y) if mirror == "y" else (x, y)


class Symbol:
    def __init__(self, text):
        self.text = text
        self.lib = re.search(rf"\(lib_id {STR}\)", text)[1]
        name = re.search(rf"\(lib_name {STR}\)", text)
        self.key = name[1] if name else self.lib  # its entry in lib_symbols
        x, y, rot = AT.search(text).groups()
        self.x, self.y, self.rot = float(x), float(y), float(rot or 0)
        m = re.search(r"\n\t\t\(mirror ([xy])\)", text)
        self.mirror = m[1] if m else ""
        m = re.search(r"\n\t\t\(unit (\d+)\)", text)
        self.unit = int(m[1]) if m else 1
        self.ref, self.value = prop(text, "Reference"), prop(text, "Value")


class Sheet:
    def __init__(self, text):
        self.text = text
        if not re.match(r"\(kicad_sch\n\t\(version ", text):
            die("not a schematic in KiCad's own format: save it once in KiCad 10")
        self.libs_cache = None

    # ----- objects
    def head(self):
        """End of lib_symbols: the objects of the sheet come after it."""
        b = block(self.text, "lib_symbols")
        return b[1] if b else 0

    def items(self, *kinds):
        """[(start, end, kind, text)]"""
        return [(m.start(), m.end(), m[1], m[0]) for m in ITEM.finditer(self.text, self.head()) if m[1] in kinds]

    def symbols(self):
        return [Symbol(t) for *_, t in self.items("symbol")]

    def find(self, ref):
        hits = [(a, b, Symbol(t)) for a, b, _, t in self.items("symbol") if prop(t, "Reference") == ref]
        if not hits:
            raise ValueError(f"no symbol {ref} on this sheet")
        return hits

    def one(self, ref):
        hits = self.find(ref)
        if len(hits) > 1:
            raise ValueError(f"{ref} has {len(hits)} units on this sheet: edit it in KiCad")
        return hits[0]

    def swap(self, a, b, new):
        self.text = self.text[:a] + new + self.text[b:]

    def add(self, new):
        i = self.text.find("\n\t(sheet_instances")
        if i < 0:
            i = self.text.find("\n\t(embedded_fonts", self.head())
        if i < 0:
            i = self.text.rindex("\n)")
        self.swap(i, i, new)

    # ----- pins
    def lib_pins(self):
        """{lib_symbols name: [(number, name, x, y, angle, unit)]}; unit 0: in every unit."""
        if self.libs_cache is None:
            self.libs_cache = {}
            b = block(self.text, "lib_symbols")
            part = self.text[b[0]:b[1]] if b else ""
            for m in re.finditer(rf"\n\t\t\(symbol {STR}.*?\n\t\t\)(?=\n)", part, re.S):
                pins = []
                for u in re.finditer(r'\n\t\t\t\(symbol "[^"]*_(\d+)_(\d+)".*?\n\t\t\t\)', m[0], re.S):
                    if int(u[2]) > 1:
                        continue  # De Morgan body
                    for p in re.findall(r"\n\t\t\t\t\(pin .*?\n\t\t\t\t\)", u[0], re.S):
                        x, y, rot = AT.search(p).groups()
                        pins.append((re.search(rf"\(number {STR}", p)[1], re.search(rf"\(name {STR}", p)[1],
                                     float(x), float(y), float(rot or 0), int(u[1])))
                self.libs_cache[m[1]] = pins
        return self.libs_cache

    def pins(self, s):
        """[(number, name, end point, unit vector out of the part)] of a placed symbol."""
        out = []
        for number, name, x, y, rot, unit in self.lib_pins().get(s.key, []):
            if unit not in (0, s.unit):
                continue
            dx, dy = turn(x, y, s.rot, s.mirror)
            t = math.radians(rot)
            ox, oy = turn(-math.cos(t), -math.sin(t), s.rot, s.mirror)
            out.append((number, name, near((s.x + dx, s.y + dy)), (round(ox), round(oy))))
        return out

    def pin(self, ref, number):
        for *_, s in self.find(ref):
            for p in self.pins(s):
                if p[0] == number:
                    return p
        raise ValueError(f"{ref} has no pin {number} here (pins {ref} lists them)")

    # ----- wires
    def wires(self):
        out = []
        for *_, t in self.items("wire"):
            a, b = XY.findall(t)[:2]
            out.append((near((float(a[0]), float(a[1]))), near((float(b[0]), float(b[1])))))
        return out

    def junctions(self):
        return {near(tuple(map(float, AT.search(t).groups()[:2]))) for *_, t in self.items("junction")}

    def meetings(self):
        """Points where a junction belongs: three or more branches, at least one of them ending there."""
        wires = self.wires()
        ends = {}
        for a, b in wires:
            for p in (a, b):
                ends[p] = ends.get(p, 0) + 1
        for _, p in {(s.ref, p[2]) for s in self.symbols() for p in self.pins(s)}:  # a stack of one part counts once
            ends[p] = ends.get(p, 0) + 1
        return {p for p, n in ends.items() if n + 2 * sum(inside(p, a, b) for a, b in wires) >= 3}

    def fix_junctions(self, before):
        """Junctions for the changed wiring; those the edit made needless go, others stay as drawn."""
        want, have = self.meetings(), self.junctions()
        for a, b, _, t in reversed(self.items("junction")):
            p = near(tuple(map(float, AT.search(t).groups()[:2])))
            if p not in want and p in before:
                self.swap(a, b, "")
        for x, y in sorted(want - have - before):
            self.add(f'\n\t(junction\n\t\t(at {num(x)} {num(y)})\n\t\t(diameter 0)\n\t\t(color 0 0 0 0)\n'
                     f'\t\t(uuid "{uuid.uuid4()}")\n\t)')

    def texts(self):
        """[(what, box)] of the visible texts, estimated from their length: x0, y0, x1, y1."""
        out = []
        for s in self.symbols():
            for name, value, x, y, rot, justify, size in visible(s.text):
                way = turn(math.cos(math.radians(rot)), math.sin(math.radians(rot)), s.rot, s.mirror)
                side = 0 if not {"left", "right"} & justify else -1 if "right" in justify else 1
                what = f"{s.ref} {name}" if not s.ref.startswith("#") else f"{value} at {num(s.x)},{num(s.y)}"
                out.append((what, text_box(x, y, way, side, len(value), size, 0)))
        for *_, t in self.items("label"):
            name = re.match(rf"\n\t\(label {STR}", t)[1]
            x, y, rot = AT.search(t).groups()
            a = math.radians(float(rot or 0))
            out.append((f"label {name} at {x},{y}",
                        text_box(float(x), float(y), (math.cos(a), -math.sin(a)), 1, len(name), text_size(t), 1)))
        return out

    def bodies(self):
        """[(reference, box)] of the parts whose symbol has a rectangle."""
        out, lib = [], self.lib_rects()
        for s in self.symbols():
            for unit, x0, y0, x1, y1 in lib.get(s.key, []):
                if unit in (0, s.unit):
                    (ax, ay), (bx, by) = turn(x0, y0, s.rot, s.mirror), turn(x1, y1, s.rot, s.mirror)
                    out.append((s.ref, (s.x + min(ax, bx), s.y + min(ay, by), s.x + max(ax, bx), s.y + max(ay, by))))
        return out

    def lib_rects(self):
        b = block(self.text, "lib_symbols")
        part, out = self.text[b[0]:b[1]] if b else "", {}
        for m in re.finditer(rf"\n\t\t\(symbol {STR}.*?\n\t\t\)(?=\n)", part, re.S):
            for u in re.finditer(r'\n\t\t\t\(symbol "[^"]*_(\d+)_\d+".*?\n\t\t\t\)', m[0], re.S):
                for r in re.finditer(rf"\(rectangle\s+(?:\(private\)\s*|private\s+)?\(start {NUM} {NUM}\)\s*\(end {NUM} {NUM}\)", u[0]):
                    out.setdefault(m[1], []).append((int(u[1]), *map(float, r.groups())))
        return out

    def clashes(self):
        """[(text, other text, part or frame line it runs into)]."""
        texts, bodies, out = self.texts(), self.bodies(), []
        for i, (a, p) in enumerate(texts):
            out += [(a, b) for b, q in texts[i + 1:] if overlap(p, q)]
            out += [(a, f"the body of {ref}") for ref, q in bodies if a.split()[0] != ref and overlap(p, q)]
        for a, p in texts:
            if a.startswith("label "):
                continue  # lies on its wire
            for (x0, y0), (x1, y1) in self.wires():
                q = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
                if overlap((p[0] + 0.1, p[1] + 0.1, p[2] - 0.1, p[3] - 0.1), q):
                    out.append((a, f"the wire at {num(x0)},{num(y0)}"))
        for *_, t in self.items("polyline"):
            pts = [(float(x), float(y)) for x, y in XY.findall(t)]
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                q = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
                out += [(a, f"the line at {num(x0)},{num(y0)}") for a, p in texts if overlap(p, q)]
        return out

    def findings(self):
        """Breaches of the drawing style at pins, labels and fields: {key: message}."""
        wires, dots, out = self.wires(), self.junctions(), {}
        for s in self.symbols():
            for number, _, p, way in self.pins(s):
                at = [(a, b) if a == p else (b, a) for a, b in wires if p in (a, b)]
                bad = []
                if p in dots:
                    bad.append("junction on the pin end")
                elif any(inside(p, a, b) for a, b in wires):
                    bad.append("a wire passes over the pin end")
                if any((b[0] - a[0]) * way[0] + (b[1] - a[1]) * way[1] < GRID - 0.01 for a, b in at):
                    bad.append("the wire bends on the pin end")
                if bad:
                    out[s.ref, number] = f"{s.ref}.{number} ({num(p[0])}, {num(p[1])}): {', '.join(bad)}"
        for s in self.symbols():
            if not s.ref.startswith("#") and uneven(s):
                out["fields", s.ref] = f"{s.ref}: fields not line by line, {num(LINE)} mm apart in one column"
        for a, b in self.clashes():
            out["text", a, b] = f"text {a} runs into {b}"
        for *_, t in self.items("label"):
            name = re.match(rf"\n\t\(label {STR}", t)[1]
            x, y, rot = AT.search(t).groups()
            size = text_size(t)
            p, t = near((float(x), float(y))), math.radians(float(rot or 0))
            way = round(math.cos(t)), -round(math.sin(t))  # the text runs this way from its anchor
            if not covered(p, way, len(name) * CHAR * size, wires):
                out["label", name, p] = (f"label {name} ({num(p[0])}, {num(p[1])}): the wire does not run under the whole "
                                         "text; lengthen it or turn the label")
        return out


def visible(symbol):
    """[(field, value, x, y, own angle, {justify words}, text size)] of the visible fields in the text of a placed symbol."""
    out, pos = [], 0
    while (p := block(symbol, "property", pos)):
        pos, t = p[1], symbol[p[0]:p[1]]
        name, value = re.match(rf"\(property {STR} {STR}", t).groups()
        if value and "(hide yes)" not in t:
            x, y, rot = AT.search(t).groups()
            j = re.search(r"\(justify ([^)]*)\)", t)
            out.append((name, value, float(x), float(y), float(rot or 0), set(j[1].split()) if j else set(), text_size(t)))
    return out


def text_size(t):
    m = SIZE.search(t)
    return float(m[2]) if m else 1.27


def text_box(x, y, way, side, letters, size, above):
    """Box of a text: it runs along `way` from (x, y) (side 1), up to it (-1) or stands centred on it (0);
    above: it lies on the line through (x, y) instead of centred on it. A little small, to be sure of a clash."""
    length, half = letters * WIDTH * size, size / 2
    low, high = 0.3 * size, 1.1 * size
    a, b = {1: (0, length), -1: (-length, 0), 0: (-length / 2, length / 2)}[side]
    if abs(way[0]) > 0.5:
        lo, hi = sorted((x + a * way[0], x + b * way[0]))
        return lo + 0.2, y - (high if above else half), hi - 0.2, y - low if above else y + half
    lo, hi = sorted((y + a * way[1], y + b * way[1]))
    return x - (high if above else half), lo + 0.2, x - low if above else x + half, hi - 0.2


def overlap(p, q):
    return p[0] < q[2] and q[0] < p[2] and p[1] < q[3] and q[1] < p[3]


def shown(s):
    """[(name, x, y, vertical)] of the visible fields of a part."""
    return [(name, x, y, (rot + s.rot) % 180 == 90) for name, _, x, y, rot, *_ in visible(s.text)]


def uneven(s):
    """Three or more visible fields that are no column with equal steps, or two in a column closer than a line."""
    f = shown(s)
    if len(f) < 2 or len({v for *_, v in f}) > 1:
        return False
    across, along = zip(*((y, x) if v else (x, y) for _, x, y, v in f))
    along = sorted(along)
    steps = [b - a for a, b in zip(along, along[1:])]
    one_column = max(across) - min(across) < 0.05
    if len(f) == 2:
        return one_column and steps[0] < LINE - 0.3  # KiCad's own placement of two fields: 2.31 mm
    return not one_column or any(abs(d - LINE) > 0.05 for d in steps)


def covered(p, way, length, wires):
    """Wires run from p in the direction `way` for `length` without a gap."""
    end = 0
    parts = []
    for a, b in wires:
        along = sorted((q[0] - p[0]) * way[0] + (q[1] - p[1]) * way[1] for q in (a, b))
        if all(abs((q[0] - p[0]) * way[1] - (q[1] - p[1]) * way[0]) < 0.01 for q in (a, b)):
            parts.append(along)
    for lo, hi in sorted(parts):
        if lo <= end + 0.01:
            end = max(end, hi)
    return end >= length - 0.01


def inside(p, a, b):
    """p on the wire a-b, not at its ends."""
    if p in (a, b):
        return False
    if a[0] == b[0] == p[0]:
        return min(a[1], b[1]) < p[1] < max(a[1], b[1])
    return a[1] == b[1] == p[1] and min(a[0], b[0]) < p[0] < max(a[0], b[0])


# ---------- edit plan ----------

def library_symbol(lib_id, project):
    """The lib_symbols entry of LIB:NAME from the project's and the user's library tables."""
    lib, _, name = lib_id.partition(":")
    for nick, path in klt.libraries("symbols", project):
        if nick != lib:
            continue
        files = [path / f"{name}.kicad_sym", *sorted(path.glob("*.kicad_sym"))] if path.is_dir() else [path]
        for f in files:
            m = f.is_file() and re.search(rf'\n\t\(symbol "{re.escape(name)}"\n.*?\n\t\)(?=\n)',
                                          f.read_text(encoding="utf-8"), re.S)
            if m:
                base = re.search(rf"\(extends {STR}\)", m[0])
                if base:
                    raise ValueError(f"{lib_id} is derived: use {lib}:{base[1]} and give value=, Footprint=, Datasheet=")
                return m[0].replace(f'(symbol "{name}"', f'(symbol "{lib_id}"', 1).replace("\n", "\n\t")
        raise ValueError(f"no symbol {name} in the library {lib}")
    raise ValueError(f"no symbol library {lib} in the library tables")


def field(name, value, x, y, hide):
    return (f'\n\t\t(property "{quoted(name)}" "{quoted(value)}"\n\t\t\t(at {num(x)} {num(y)} 0)'
            + ("\n\t\t\t(hide yes)" if hide else "") + "\n\t\t\t(show_name no)\n\t\t\t(do_not_autoplace no)"
            "\n\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t)\n\t\t)")


def set_fields(b, values):
    for name, value in values.items():
        if name == "dnp":
            if value not in ("yes", "no"):
                raise ValueError("dnp=yes or dnp=no")
            b = re.sub(r"\(dnp \w+\)", f"(dnp {value})", b, count=1)
            continue
        name = {"value": "Value", "footprint": "Footprint", "datasheet": "Datasheet"}.get(name, name)
        if name == "Reference":
            raise ValueError("a reference is not a field: annotate in KiCad")
        m = re.search(rf'(\(property "{re.escape(quoted(name))}" "){STR[1:-1]}(")', b)
        if m:
            b = b[:m.end(1)] + quoted(value) + b[m.start(3):]
        else:
            x, y = map(float, AT.search(b).groups()[:2])
            i, pos = None, 0
            while (p := block(b, "property", pos)):
                i = pos = p[1]
            b = b[:i] + field(name, value, x, y, True) + b[i:]
    return b


def shift(b, dx, dy):
    """All positions of a placed symbol: the symbol and its fields."""
    return AT.sub(lambda m: f"(at {num(float(m[1]) + dx)} {num(float(m[2]) + dy)}{' ' + m[3] if m[3] else ''})", b)


def fresh(b, ref):
    """A copy as a new part: own uuids and reference."""
    b = re.sub(r'\(uuid "[^"]*"\)', lambda m: f'(uuid "{uuid.uuid4()}")', b)
    b = re.sub(r'(\(property "Reference" )"[^"]*"', lambda m: f'{m[1]}"{ref}"', b, count=1)
    return re.sub(r'\(reference "[^"]*"\)', f'(reference "{ref}")', b)


class Plan:
    """Runs the lines of an edit plan on a Sheet."""

    def __init__(self, sheet, path):
        self.sheet, self.path = sheet, path

    def new_ref(self, ref):
        if ref in {s.ref for s in self.sheet.symbols()}:
            raise ValueError(f"{ref} exists already")
        return ref

    def power_ref(self):
        used = {s.ref for s in self.sheet.symbols()}
        return next(r for r in (f"#PWR{i:03}" for i in range(1, 100000)) if r not in used)

    def instances(self, ref):
        for *_, t in self.sheet.items("symbol"):
            b = block(t, "instances")
            if b:
                self.single(t)
                return re.sub(r'\(reference "[^"]*"\)', f'(reference "{ref}")', re.sub(
                    r"\(unit \d+\)", "(unit 1)", t[b[0]:b[1]]))
        if "\n\t(sheet_instances" not in self.sheet.text:
            raise ValueError("an empty sub-sheet: place its first symbol in KiCad")
        root = re.search(r'\n\t\(uuid "([^"]*)"\)', self.sheet.text)[1]
        pros = sorted(self.path.parent.glob("*.kicad_pro"))
        name = pros[0].stem if len(pros) == 1 else self.path.stem
        return (f'(instances\n\t\t\t(project "{name}"\n\t\t\t\t(path "/{root}"\n\t\t\t\t\t(reference "{ref}")\n'
                "\t\t\t\t\t(unit 1)\n\t\t\t\t)\n\t\t\t)\n\t\t)")

    @staticmethod
    def single(t):
        if len(re.findall(r"\n\t+\(path ", t)) > 1:
            raise ValueError("a sheet used several times: its new parts need a reference per use, place them in KiCad")

    def point(self, word):
        """x,y or REF.PIN, or REF.PIN>N: N grid steps out of the pin."""
        m = re.fullmatch(rf"{NUM},{NUM}", word)
        if m:
            return near((float(m[1]), float(m[2])))
        m = re.fullmatch(r"([^.\s]+)\.([^>\s]+)(?:>(\d+))?", word)
        if not m:
            raise ValueError(f"'{word}': x,y or REF.PIN or REF.PIN>steps")
        _, _, p, way = self.sheet.pin(m[1], m[2])
        n = int(m[3] or 0) * GRID
        return near((p[0] + way[0] * n, p[1] + way[1] * n))

    def do(self, line):
        words = [] if line.lstrip().startswith("#") else shlex.split(line)  # `#PWR01` is a reference
        if not words:
            return
        cmd, args = words[0], words[1:]
        f = getattr(self, "op_" + cmd, None)
        if not f:
            raise ValueError(f"unknown command '{cmd}'")
        opts = {}
        while args and re.match(r"[\w ]+=", args[-1]) and cmd != "label":
            k, v = args.pop().split("=", 1)
            opts[k] = v
        f(args, dict(reversed(opts.items())))

    @staticmethod
    def want(args, n, usage):
        if len(args) != n:
            raise ValueError(f"usage: {usage}")
        return args

    def op_symbol(self, args, opts):
        lib_id, ref, x, y = self.want(args, 4, "symbol LIB:NAME REF X Y [rot=90] [mirror=x|y] [field=value]")
        x, y, rot, mirror = float(x), float(y), int(opts.pop("rot", 0)), opts.pop("mirror", "")
        if rot not in (0, 90, 180, 270) or mirror not in ("", "x", "y"):
            raise ValueError("rot=0|90|180|270, mirror=x|y")
        ref = self.power_ref() if ref == "#PWR" else self.new_ref(ref)
        sh = self.sheet
        if lib_id not in sh.lib_pins():
            entry = library_symbol(lib_id, self.path.parent)
            b = block(sh.text, "lib_symbols")
            if not b:
                raise ValueError("no lib_symbols in the file")
            empty = sh.text[b[0]:b[1]] == "(lib_symbols)"
            if empty:
                sh.swap(b[0], b[1], f"(lib_symbols{entry}\n\t)")
            else:
                i = sh.text.rindex("\n", b[0], b[1])
                sh.swap(i, i, entry)
            sh.libs_cache = None
        i = sh.text.index(f'\n\t\t(symbol "{lib_id}"')
        lib = sh.text[i:sh.text.index("\n\t\t)\n", i)]
        out = (f'\n\t(symbol\n\t\t(lib_id "{lib_id}")\n\t\t(at {num(x)} {num(y)} {rot})'
               + (f"\n\t\t(mirror {mirror})" if mirror else "")
               + "\n\t\t(unit 1)\n\t\t(body_style 1)\n\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)"
               f'\n\t\t(in_pos_files yes)\n\t\t(dnp no)\n\t\t(uuid "{uuid.uuid4()}")')
        for name in ("Reference", "Value", "Footprint", "Datasheet", "Description"):
            m = re.search(rf'\n\t\t\t\(property "{name}".*?\n\t\t\t\)', lib, re.S)
            px, py = map(float, AT.search(m[0]).groups()[:2]) if m else (0, 0)
            dx, dy = turn(px, py, rot, mirror)
            hide = name not in ("Reference", "Value") or bool(m and "(hide yes)" in m[0])
            value = ref if name == "Reference" else re.sub(r"\\(.)", r"\1", prop(lib, name))
            out += field(name, value, x + dx, y + dy, hide)
        for n in dict.fromkeys(p[0] for p in sh.lib_pins()[lib_id]):
            out += f'\n\t\t(pin "{n}"\n\t\t\t(uuid "{uuid.uuid4()}")\n\t\t)'
        sh.add(set_fields(out + "\n\t\t" + self.instances(ref) + "\n\t)", opts))
        for name in ("Reference", "Value"):
            if rot in (90, 270):
                self.level(ref, name)

    def level(self, ref, name):
        """Text of a turned symbol stays horizontal."""
        a, b, s = self.sheet.one(ref)
        self.sheet.swap(a, b, self.retext(s, name))

    @staticmethod
    def retext(s, name, x=None, y=None, side=None):
        i = s.text.find(f'(property "{name}"')
        if i < 0:
            raise ValueError(f"{s.ref} has no field {name}")
        p = block(s.text, "property", i)
        t = s.text[p[0]:p[1]]
        old = AT.search(t)
        angle = 90 if s.rot in (90, 270) else 0  # a field's angle adds to that of its symbol
        t = AT.sub(f"(at {num(x) if x is not None else old[1]} {num(y) if y is not None else old[2]} {angle})", t, count=1)
        if side:
            way = turn(math.cos(math.radians(angle)), math.sin(math.radians(angle)), s.rot, s.mirror)
            if way[0] < -0.5 and side != "center":  # KiCad turns the alignment with the part: ask for the side seen
                side = "right" if side == "left" else "left"
            t = re.sub(r"\n\t+\(justify[^)]*\)", "", t)
            if side != "center":
                t = re.sub(r"(\n\t\t\t\t\)\n\t\t\t\))", f"\n\t\t\t\t)\n\t\t\t\t(justify {side})\n\t\t\t)", t, count=1)
        return s.text[:p[0]] + t + s.text[p[1]:]

    def op_clone(self, args, opts):
        src, ref, x, y = self.want(args, 4, "clone SOURCE REF X Y [field=value]")
        *_, s = self.sheet.one(src)
        self.single(s.text)
        ref = self.power_ref() if ref == "#PWR" else self.new_ref(ref)
        self.sheet.add(set_fields(shift(fresh(s.text, ref), float(x) - s.x, float(y) - s.y), opts))

    def op_power(self, args, opts):
        name, at = self.want(args, 2, "power NAME POINT [rot=…] [like=NAME]")
        x, y = self.point(at)
        like = opts.pop("like", name)
        rot = opts.pop("rot", None)
        if opts:
            raise ValueError(f"power: unknown {', '.join(opts)}")
        have = [s for s in self.sheet.symbols() if s.ref.startswith("#PWR") and s.value == like]
        have = [s for s in have if rot is None or s.rot == float(rot)]
        if not have:
            raise ValueError(f"no power symbol {like}{f' with rot={rot}' if rot else ''} on this sheet to copy: like=, "
                             "or symbol power:NAME #PWR X Y")
        s = min(have, key=lambda s: (s.rot != 0, bool(s.mirror)))
        self.single(s.text)
        self.sheet.add(set_fields(shift(fresh(s.text, self.power_ref()), x - s.x, y - s.y), {"Value": name}))

    def op_move(self, args, opts):
        ref, x, y = self.want(args, 3, "move REF X Y")
        a, b, s = self.sheet.one(ref)
        self.sheet.swap(a, b, shift(s.text, float(x) - s.x, float(y) - s.y))

    def op_delete(self, args, opts):
        for ref in args:
            for a, b, _ in reversed(self.sheet.find(ref)):
                self.sheet.swap(a, b, "")

    def op_set(self, args, opts):
        ref, = self.want(args, 1, "set REF field=value …")
        for a, b, s in reversed(self.sheet.find(ref)):
            self.sheet.swap(a, b, set_fields(s.text, opts))

    def op_text(self, args, opts):
        ref, name, x, y, side = self.want(args, 5, "text REF FIELD X Y left|right|center")
        if side not in ("left", "right", "center"):
            raise ValueError("left, right or center: the side of the text its position is at")
        a, b, s = self.sheet.one(ref)
        self.sheet.swap(a, b, self.retext(s, name, float(x), float(y), side))

    def op_hide(self, args, opts):
        ref, *names = args if len(args) > 1 else self.want(args, 2, "hide REF FIELD …")
        for a, b, s in reversed(self.sheet.find(ref)):
            for name in names:
                i = s.text.find(f'(property "{quoted(name)}"')
                if i < 0:
                    raise ValueError(f"{ref} has no field {name}")
                p = block(s.text, "property", i)
                t = s.text[p[0]:p[1]]
                if "(hide yes)" not in t:
                    t = AT.sub(lambda m: m[0] + "\n\t\t\t(hide yes)", t, count=1)
                    s.text = s.text[:p[0]] + t + s.text[p[1]:]
            self.sheet.swap(a, b, s.text)

    def op_fields(self, args, opts):
        ref, x, y, side = self.want(args, 4, "fields REF X Y left|right|center")
        names = [n for n, *_ in shown(self.sheet.one(ref)[2])]
        first = [n for n in ("Reference", "Value") if n in names]
        for i, name in enumerate(first + [n for n in names if n not in first]):
            self.op_text([ref, name, x, str(float(y) + i * LINE), side], {})

    def op_wire(self, args, opts):
        pts, corner = [], ""
        for w in args:
            if w in ("-", "|"):
                corner = w
                continue
            p = self.point(w)
            if pts and pts[-1][0] != p[0] and pts[-1][1] != p[1]:
                if not corner:
                    raise ValueError(f"{w} is not in line with the point before it: put - (across first) or | (up or "
                                     "down first) between them")
                pts.append((p[0], pts[-1][1]) if corner == "-" else (pts[-1][0], p[1]))
            if not pts or p != pts[-1]:
                pts.append(p)
            corner = ""
        if len(pts) < 2:
            raise ValueError("a wire needs two points")
        for a, b in zip(pts, pts[1:]):
            self.sheet.add(f"\n\t(wire\n\t\t(pts\n\t\t\t(xy {num(a[0])} {num(a[1])}) (xy {num(b[0])} {num(b[1])})\n\t\t)"
                           "\n\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type default)\n\t\t)"
                           f'\n\t\t(uuid "{uuid.uuid4()}")\n\t)')

    def op_unline(self, args, opts):
        self.op_unwire(args, opts, "polyline")

    def op_unwire(self, args, opts, kind="wire"):
        box, = self.want(args, 1, "unwire (or unline) x0,y0,x1,y1")
        box, n = parse_box(box), 0
        for a, b, _, t in reversed(self.sheet.items(kind)):
            if all(in_box((float(x), float(y)), box) for x, y in XY.findall(t)):
                self.sheet.swap(a, b, "")
                n += 1
        if not n:
            raise ValueError(f"no {kind} lies whole in this box")

    def op_label(self, args, opts):
        if len(args) == 2:
            args.append("0")
        name, at, rot = self.want(args, 3, "label NAME POINT [0|90|180|270]")
        x, y = self.point(at)
        side = "right" if rot in ("180", "270") else "left"
        self.sheet.add(f'\n\t(label "{quoted(name)}"\n\t\t(at {num(x)} {num(y)} {int(rot)})\n\t\t(effects\n\t\t\t(font\n'
                       f"\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n\t\t\t(justify {side} bottom)\n\t\t)\n"
                       f'\t\t(uuid "{uuid.uuid4()}")\n\t)')

    def op_unlabel(self, args, opts):
        name, at = self.want(args, 2, "unlabel NAME x,y")
        for a, b, _, t in self.sheet.items("label"):
            if re.match(rf"\n\t\(label {STR}", t)[1] == quoted(name) and \
                    near(tuple(map(float, AT.search(t).groups()[:2]))) == self.point(at):
                return self.sheet.swap(a, b, "")
        raise ValueError(f"no label {name} at {at}")


    def op_nc(self, args, opts):
        for w in args:
            x, y = self.point(w)
            self.sheet.add(f'\n\t(no_connect\n\t\t(at {num(x)} {num(y)})\n\t\t(uuid "{uuid.uuid4()}")\n\t)')

    def op_line(self, args, opts):
        if len(args) < 2:
            raise ValueError("usage: line x,y x,y …")
        pts = " ".join("(xy {} {})".format(*map(num, self.point(w))) for w in args)
        old = [re.search(r"\n\t\t\(stroke.*?\n\t\t\)", t, re.S)[0] for *_, t in self.sheet.items("polyline")]
        stroke = max(set(old), key=old.count) if old else "\n\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type default)\n\t\t)"
        self.sheet.add(f'\n\t(polyline\n\t\t(pts\n\t\t\t{pts}\n\t\t){stroke}\n\t\t(fill\n\t\t\t(type none)\n\t\t)'
                       f'\n\t\t(uuid "{uuid.uuid4()}")\n\t)')

    def op_paper(self, args, opts):
        size, = self.want(args, 1, "paper A5|A4|A3|A2")
        if size not in ("A5", "A4", "A3", "A2"):
            raise ValueError("A5, A4, A3 or A2")
        self.sheet.text = re.sub(r"\n\t\(paper [^\n]*\)", f'\n\t(paper "{size}")', self.sheet.text, count=1)


def apply(text, plan, path):
    """(new text, new findings) of a schematic text after the lines of a plan."""
    sheet = Sheet(text)
    before, old = sheet.meetings(), sheet.findings()
    job = Plan(sheet, path)
    for i, line in enumerate(plan.splitlines(), 1):
        try:
            job.do(line)
        except ValueError as e:
            die(f"plan line {i}: {line.strip()}\n  {e}")
    sheet.fix_junctions(before)
    return sheet.text, [m for k, m in sheet.findings().items() if old.get(k) != m]


# ---------- commands ----------

def schematic(path):
    p = Path(path)
    if p.suffix != ".kicad_sch" or not p.is_file():
        die(f"no schematic {p}: name the .kicad_sch file of the sheet")
    return p.resolve()


def parse_box(s):
    try:
        x0, y0, x1, y1 = map(float, s.split(","))
    except ValueError:
        raise ValueError(f"'{s}': a box is x0,y0,x1,y1 in mm")
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def in_box(p, box):
    return box[0] - 0.001 <= p[0] <= box[2] + 0.001 and box[1] - 0.001 <= p[1] <= box[3] + 0.001


def cmd_list(a):
    sh, box = Sheet(schematic(a.file).read_text(encoding="utf-8")), a.box and parse_box(a.box)
    for s in sorted(sh.symbols(), key=lambda s: natural(s.ref)):
        if not box or in_box((s.x, s.y), box):
            print(f"{s.ref} | {s.value} | {num(s.x)},{num(s.y)} rot={num(s.rot)}"
                  + (f" mirror={s.mirror}" if s.mirror else "") + f" | {s.lib}")
    for *_, kind, t in sh.items("label", "global_label", "hierarchical_label", "text", "no_connect"):
        x, y, _ = AT.search(t).groups()
        if not box or in_box((float(x), float(y)), box):
            m = re.match(rf"\n\t\(\w+ {STR}", t)
            print(f"{kind} {m[1] if m else ''} | {x},{y}")
    if box:
        for p, q in sh.wires():
            if in_box(p, box) or in_box(q, box):
                print(f"wire {num(p[0])},{num(p[1])} {num(q[0])},{num(q[1])}")


def cmd_pins(a):
    sh = Sheet(schematic(a.file).read_text(encoding="utf-8"))
    ends = {p for w in sh.wires() for p in w}
    side = {(1, 0): "right", (-1, 0): "left", (0, 1): "down", (0, -1): "up"}
    for ref in a.refs:
        if ":" in ref:  # a library symbol, not placed yet: as it would lie at 0,0 without a turn
            text, _ = apply(sh.text, f"symbol {ref} NEW 0 0", Path(a.file).resolve())
            sh, ref = Sheet(text), "NEW"
        for *_, s in sh.find(ref):
            for number, name, p, way in sorted(sh.pins(s), key=lambda p: natural(p[0])):
                print(f"{ref}.{number} {name} | {num(p[0])},{num(p[1])} | out: {side.get(way, way)} | "
                      + ("wired" if p in ends else "no wire"))


def cmd_check(a):
    found = Sheet(schematic(a.file).read_text(encoding="utf-8")).findings()
    print("\n".join(found.values()) if found else "OK: pins, labels and fields follow the style")
    return 1 if found else 0


def work_copy(sch):
    """The project without boards and backups in <data>: kicad-cli and view read the edited sheet there."""
    d = OUT / f"{sch.parent.parent.name}_{sch.parent.name}_{hashlib.sha1(str(sch.parent).encode()).hexdigest()[:6]}"
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    for f in sch.parent.iterdir():
        if f.suffix in (".kicad_sch", ".kicad_pro", ".kicad_sym", ".kicad_dru") or f.name.endswith("-lib-table"):
            shutil.copy(f, d / f.name)
        elif f.is_dir() and f.suffix in (".pretty", ".kicad_symdir"):
            shutil.copytree(f, d / f.name)
    return d


def changed_box(old, new):
    """The area of the objects an edit added, removed or changed, with a margin; None if nothing moved."""
    def objects(text):
        out = {}
        for *_, t in Sheet(text).items("symbol", "wire", "label", "polyline", "junction", "no_connect"):
            out[re.sub(r'\(uuid "[^"]*"\)', "", t)] = [(float(p[0]), float(p[1])) for p in XY.findall(t)] or \
                [tuple(map(float, AT.search(t).groups()[:2]))]
        return out
    a, b = objects(old), objects(new)
    pts = [p for k in a.keys() ^ b.keys() for p in (a.get(k) or b[k])]
    if not pts:
        return None
    xs, ys = zip(*pts)
    return max(min(xs) - 15, 0), max(min(ys) - 12, 0), max(xs) + 15, max(ys) + 12


def top_sheet(sch):
    pros = sorted(sch.parent.glob("*.kicad_pro"))
    top = pros[0].with_suffix(".kicad_sch") if len(pros) == 1 else sch
    return top if top.is_file() else sch


def erc_counts(sch, out):
    """{(severity, type): number} of an ERC of the whole project."""
    cli, flatpak = find_cli()
    if flatpak:
        check_flatpak_paths([sch, out])
    r = subprocess.run([*cli, "sch", "erc", "--format", "json", "--severity-all", "-o", str(out), str(sch)],
                       capture_output=True, text=True)
    if r.returncode or not out.is_file():
        raise ValueError(f"kicad-cli sch erc: {(r.stderr or r.stdout).strip()}")
    n = {}
    for sheet in json.loads(out.read_text(encoding="utf-8")).get("sheets", []):
        for v in sheet.get("violations", []):
            n[v["severity"], v["type"]] = n.get((v["severity"], v["type"]), 0) + 1
    return n


def report(old, new, box):
    """What an edit did: nets, ERC and a picture. The tools run side by side."""
    def nets():
        if not list(old.parent.glob("*.kicad_pro")):
            return "nets: no .kicad_pro beside the sheet, not compared"
        r = subprocess.run([sys.executable, str(KICAD), f"--data={DATA}", "netdiff", str(old.parent), str(new.parent)],
                           capture_output=True, text=True)
        return (r.stdout + r.stderr).strip()

    def erc():
        with ThreadPoolExecutor() as two:
            a, b = two.map(lambda s: erc_counts(top_sheet(s[0]), new.parent / s[1]),
                           ((old, "erc_before.json"), (new, "erc_after.json")))
        more = [f"{sev} {t}: {a.get((sev, t), 0)} -> {n}" for (sev, t), n in sorted(b.items()) if n > a.get((sev, t), 0)]
        less = [f"{sev} {t}: {n} -> {b.get((sev, t), 0)}" for (sev, t), n in sorted(a.items()) if n > b.get((sev, t), 0)]
        return "ERC: " + ("; ".join(["NEW " + x for x in more] + less) or f"unchanged ({sum(b.values())} findings)")

    def picture():
        return f"picture: {render(new, new.parent / 'edit.png', box)}" if shutil.which("pdftoppm") else \
            "picture: pdftoppm not found (poppler)"

    with ThreadPoolExecutor() as pool:
        for job in [pool.submit(f) for f in (nets, erc, picture)]:
            try:
                print(job.result())
            except ValueError as e:
                print(f"NOT CHECKED: {e}")


def cmd_edit(a):
    sch = schematic(a.file)
    plan = sys.stdin.read() if a.plan == "-" else Path(a.plan).read_text(encoding="utf-8")
    new, found = apply(sch.read_text(encoding="utf-8"), plan, sch)
    print("\n".join(f"STYLE {m}" for m in found) if found else "wiring style: OK")
    if a.write:
        if list(sch.parent.glob("~*.lck")):  # any sheet: KiCad saves the whole project
            print("ERROR: the project is open in KiCad, which would overwrite the edit: save and close it, then repeat. "
                  "Nothing written.", file=sys.stderr)
            return 4
        if found and not a.force:
            print("ERROR: wiring findings above: correct the plan (or --force). Nothing written.", file=sys.stderr)
            return 1
        write_atomic(sch, new)
        print(f"wrote {sch}")
    else:
        d = work_copy(sch)
        write_atomic(d / sch.name, new)
        print(f"copy with the edit: {d / sch.name}")
        report(sch, d / sch.name, changed_box(sch.read_text(encoding="utf-8"), new))
        print("project unchanged; --write to edit it")
    return 1 if found else 0


def cmd_view(a):
    sch = schematic(a.file)
    if not shutil.which("pdftoppm"):
        die("pdftoppm not found: install poppler")
    OUT.mkdir(parents=True, exist_ok=True)
    print(render(sch, Path(a.out).resolve() if a.out else OUT / f"{sch.stem}.png", a.box and parse_box(a.box), a.dpi))


def render(sch, png, box=None, dpi=None):
    """PNG of a sheet or of a part of it."""
    pdf = png.with_suffix(".pdf")
    cli, flatpak = find_cli()
    if flatpak:
        check_flatpak_paths([sch, pdf])
    r = subprocess.run([*cli, "sch", "export", "pdf", "--pages", "1", "-o", str(pdf), str(sch)],
                       capture_output=True, text=True)
    if r.returncode or not pdf.is_file():
        raise ValueError(f"kicad-cli: {(r.stderr or r.stdout).strip()}")
    crop = []
    dpi = dpi or (220 if box and box[2] - box[0] < 130 else 130)
    if box:
        x0, y0, x1, y1 = (round(v * dpi / 25.4) for v in box)
        crop = ["-x", str(x0), "-y", str(y0), "-W", str(x1 - x0), "-H", str(y1 - y0)]
    subprocess.run(["pdftoppm", "-r", str(dpi), "-f", "1", "-l", "1", *crop, "-png", "-singlefile", str(pdf),
                    str(pdf.with_suffix(""))], check=True, capture_output=True)
    pdf.unlink()
    return png


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("file")
    p.add_argument("--box", help="x0,y0,x1,y1 in mm; also lists its wires")
    p = sub.add_parser("pins")
    p.add_argument("file")
    p.add_argument("refs", nargs="+")
    p = sub.add_parser("check")
    p.add_argument("file")
    p = sub.add_parser("edit")
    p.add_argument("file")
    p.add_argument("plan", help="plan file, or - for stdin")
    p.add_argument("--write", action="store_true", help="edit the file itself, not a copy")
    p.add_argument("--force", action="store_true", help="write in spite of wiring findings")
    p = sub.add_parser("view")
    p.add_argument("file")
    p.add_argument("--box")
    p.add_argument("--dpi", type=int)
    p.add_argument("-o", "--out", help="PNG to write (default: <data>/kicad/sch/<sheet>.png, replaced by each call)")
    a = ap.parse_args()
    return {"list": cmd_list, "pins": cmd_pins, "check": cmd_check, "edit": cmd_edit, "view": cmd_view}[a.cmd](a)


if __name__ == "__main__":
    run(main)

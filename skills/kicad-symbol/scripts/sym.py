#!/usr/bin/env python3
"""KiCad 10 schematic symbols: find existing ones, check a pin table, generate a symbol with
the official CSV generator (pin stacks of hidden pins), check it against KLC, render it, add it to a
library.

  sym.py find 'STM32G0' [--lib 'MCU_*'] [--pins 20]   # official + lib-table libraries
  sym.py show MCU_ST_STM32G0:STM32G031F4Px             # fields and pins of one symbol; or <file>.kicad_sym:NAME
  sym.py verify part.csv --pins 9                      # pin table checks (9 = package pads incl. EP)
  sym.py gen part.csv                                  # -> <data>/kicad-lib/sym/<NAME>.kicad_sym
  sym.py check <data>/kicad-lib/sym/NAME.kicad_sym        # KLC, pads, layout + PNG of every unit
  sym.py install <data>/kicad-lib/sym/NAME.kicad_sym --to <path>/MyLib.kicad_sym   # or MyLib.kicad_symdir

Writes only into <data> (the plugin's data dir, klt.py status), except `install`.
Exit codes: 0 done, 1 findings (verify, check) or the generator failed, 2 wrong input or tools missing.
"""
import argparse
import atexit
import csv
import fnmatch
import math
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3] / "shared")]
import klt  # noqa: E402
from kicad_files import natural  # noqa: E402
from script_runtime import run, write_atomic  # noqa: E402

PIN_TYPES = {"input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified",
             "power_in", "power_out", "open_collector", "open_emitter", "no_connect"}
SIDES = {"left", "right", "top", "bottom"}
POWER_RE = re.compile(r"^(V(CC|DD|SS|EE|BAT|BUS|IN|S)\w*|[ADP]?V(CC|DD)\w*|[ADP]?GND\w*|VSS\w*|EP|PAD)$", re.I)
META_REQUIRED = ["name", "reference", "datasheet", "description", "keywords"]
TOP_SYM = re.compile(r'^\t\(symbol "((?:[^"\\]|\\.)*)"', re.M)


# ---------- library text helpers ----------

TOP_END = re.compile(r"^\t\)\n", re.M)


def top_blocks(text):
    """[(name, start, end)] of top-level symbols; end is after their closing "\\t)" line.
    Relies on KiCad's tab indentation (every KiCad-written library has it): fast on 200 MB."""
    out = []
    for m in TOP_SYM.finditer(text):
        e = TOP_END.search(text, m.end())
        if not e:
            klt.die("library is not in KiCad's tab-indented format")
        out.append((m.group(1), m.start(), e.end()))
    return out


def prop(block, name):
    m = re.search(r'\(property "' + re.escape(name) + r'" "((?:[^"\\]|\\.)*)"', block)
    return m.group(1) if m else ""


# ---------- find / show ----------

def iter_symbols(lib_glob=None, project=None, name_rx=None):
    """(nick, name, block); the block is cut only for names matching name_rx."""
    for nick, path in klt.libraries("symbols", project):
        if lib_glob and not fnmatch.fnmatch(nick.lower(), lib_glob.lower()):
            continue
        for f in sorted(path.glob("*.kicad_sym")) if path.is_dir() else [path]:  # .kicad_symdir: a file per symbol
            text = f.read_text(encoding="utf-8", errors="replace")
            for m in TOP_SYM.finditer(text):
                if name_rx and not name_rx.search(m.group(1)):
                    continue
                e = TOP_END.search(text, m.end())
                yield nick, m.group(1), text[m.start(): e.end() if e else len(text)]


def pin_numbers(block):
    nums = []
    for n in re.findall(r'\(number "((?:[^"\\]|\\.)*)"', block):
        nums += n[1:-1].split(",") if n.startswith("[") and n.endswith("]") else [n]
    return nums


def cmd_find(a):
    rx = re.compile(a.pattern, re.I)
    hits = 0
    for nick, name, block in iter_symbols(a.lib, a.project, rx):
        ext = re.search(r'\(extends "([^"]*)"', block)
        n = len(set(pin_numbers(block)))
        if a.pins is not None and (ext or n != a.pins):
            continue
        pins = f"extends {ext.group(1)}" if ext else f"{n} pins"
        print(f"{nick}:{name} | {pins} | {prop(block, 'Footprint') or '-'} | {prop(block, 'Description')[:80]}")
        hits += 1
        if hits >= a.limit:
            print(f"... more than {a.limit}: narrow the pattern or raise --limit")
            break
    if not hits:
        print("no symbols found")


def find_block(ref, project=None):
    if ":" not in ref:
        klt.die("use LIB:NAME as `find` prints it, or <file>.kicad_sym:NAME")
    lib, name = ref.rsplit(":", 1) if ".kicad_sym:" in ref else ref.split(":", 1)
    if lib.endswith(".kicad_sym"):
        if not Path(lib).is_file():
            klt.die(f"no file {lib}")
        text = Path(lib).read_text(encoding="utf-8", errors="replace")
        for m in TOP_SYM.finditer(text):
            if m.group(1) == name:
                e = TOP_END.search(text, m.end())
                return text[m.start(): e.end() if e else len(text)]
        klt.die(f"symbol {name} not found in {lib}")
    for nick, n, block in iter_symbols(lib, project, re.compile("^" + re.escape(name) + "$")):
        if nick == lib and n == name:
            return block
    klt.die(f"symbol {ref} not found")


ORIENT = {"0": "left", "180": "right", "270": "top", "90": "bottom"}  # pin angle -> body side


def cmd_show(a):
    block = find_block(a.ref, a.project)
    ext = re.search(r'\(extends "([^"]*)"', block)
    if ext:
        print(f"extends {ext.group(1)} (pins are in the parent)")
    for p in re.findall(r'\(property "((?:[^"\\]|\\.)*)" "((?:[^"\\]|\\.)*)"', block):
        print(f"{p[0]}: {p[1]}")
    print("pins (unit number name type style side length):")
    for unit in re.finditer(r'\n\t\t\(symbol "[^"]*_(\d+)_(\d+)"', block):
        start = unit.end()
        nxt = re.compile(r'\n\t\t\(symbol "').search(block, start)
        sub = block[start: nxt.start() if nxt else len(block)]
        for pm in re.finditer(r'\(pin (\w+) (\w+)\s*\(at [-\d.]+ [-\d.]+ (\d+)\)\s*\(length ([\d.]+)\)(.*?)'
                              r'\(name "((?:[^"\\]|\\.)*)".*?\(number "((?:[^"\\]|\\.)*)"', sub, re.S):
            hidden = " hidden" if re.search(r"\(hide yes\)", pm.group(5)) else ""
            print(f"  u{unit.group(1)} {pm.group(7)} {pm.group(6)} {pm.group(1)} {pm.group(2)} "
                  f"{ORIENT.get(pm.group(3), pm.group(3))} {pm.group(4)}{hidden}")


# ---------- verify ----------

def parse_csv(path):
    """-> (metadata dict, header list, [(line, row dict)]); mirrors from_csv_generator.py."""
    meta, header, rows = {}, None, []
    in_meta = True
    # comment lines are dropped, not blanked: an empty line ends the metadata
    lines = [(n, ln) for n, ln in enumerate(Path(path).read_text(encoding="utf-8").splitlines(keepends=True), 1)
             if not ln.startswith("# ")]
    reader = csv.reader(ln for _, ln in lines)
    for row in reader:
        lineno = lines[reader.line_num - 1][0]
        if in_meta:
            if not row or not row[0].strip():
                in_meta = False
            else:
                meta[row[0].strip().lower()] = row[1].strip() if len(row) > 1 else ""
            continue
        if not row or all(c == "" for c in row):
            continue
        if header is None:
            header = [h.strip().lower() for h in row if h.strip()]
            continue
        rows.append((lineno, {h: (row[i].strip() if i < len(row) else "") for i, h in enumerate(header)}))
    return meta, header or [], rows


def expand_numbers(field):
    nums, errs = [], []
    for part in field.split(","):
        part = part.strip()
        if not part:
            continue
        lo, dash, hi = part.partition("-")
        if dash:
            if not (lo.isdigit() and hi.isdigit()):
                errs.append(f"range '{part}': only numeric ranges work (the generator mangles letter "
                            "ranges like A1-A5); list the pins")
                continue
            nums += [str(n) for n in range(int(lo), int(hi) + 1)]
        else:
            nums.append(part)
    return nums, errs


def verify(path, pins_expected=None):
    meta, header, rows = parse_csv(path)
    errs, warns = [], []
    for k in META_REQUIRED:
        if not meta.get(k):
            errs.append(f"metadata '{k}' missing or empty")
    if meta.get("datasheet") and not re.match(r"https?://", meta["datasheet"]):
        warns.append("datasheet is not a URL")
    allowed = {"name", "reference", "footprint", "footprint_filter", "datasheet", "description", "keywords",
               "generator_split_pin_names", "generator_min_aspect_ratio"}
    for k in meta:
        if k not in allowed:  # the generator rejects unknown keys (template.csv says "Footprint Filter")
            errs.append(f"metadata key '{k}' unknown; allowed: {', '.join(sorted(allowed))}")
    if not meta.get("footprint_filter"):
        warns.append("footprint_filter missing (KLC S5.2)")
    for k in ("pin", "name", "type", "side"):
        if k not in header:
            errs.append(f"pin header lacks column '{k}'")
    if errs:
        return errs, warns, meta, {}
    by_num, by_name = {}, {}
    units = {r.get("unit", "") for _, r in rows if r.get("type", "").lower() != "space"}
    for ln, r in rows:
        typ = r["type"].lower().replace(" ", "_")
        where = f"line {ln}"
        if typ == "space":
            continue
        if typ not in PIN_TYPES:
            errs.append(f"{where}: type '{r['type']}' is not a KiCad pin type")
        if r["side"].lower() not in SIDES:
            errs.append(f"{where}: side '{r['side']}' must be left/right/top/bottom")
        if "unit" in header and len(units) > 1 and not r.get("unit"):
            errs.append(f"{where}: unit empty in a multi-unit symbol")
        nums, nerrs = expand_numbers(r["pin"])
        errs += [f"{where}: {e}" for e in nerrs]
        if not nums and not nerrs:
            errs.append(f"{where}: no pin number (use type 'space' for a gap)")
        name, *alts = r["name"].split(";")
        for n in nums:
            if n in by_num:
                errs.append(f"{where}: pin {n} duplicates line {by_num[n][0]}")
            by_num[n] = (ln, name, typ, r.get("unit", ""))
        for nm in [name] + alts:
            if not nm:
                errs.append(f"{where}: empty pin name (use the pin number or NC)")
            if re.search(r"[^\x21-\x7e]", nm):
                warns.append(f"{where}: '{nm}' has spaces or non-ASCII characters (footnote marks?)")
            if re.search(r"(\(\d\)|\*|†|‡)$", nm):
                warns.append(f"{where}: '{nm}' ends like a footnote mark")
            if re.match(r"^(/|n[A-Z])|#$|_[nN]$|_B$", nm):
                warns.append(f"{where}: '{nm}' looks active-low: KLC writes ~{{NAME}} (overbar)")
        if typ != "no_connect" and re.fullmatch(r"N\.?C\.?", name, re.I):
            warns.append(f"{where}: '{name}' should be type no_connect")
        if typ == "no_connect" and not re.fullmatch(r"N\.?C\.?|DNC", name, re.I):
            warns.append(f"{where}: no_connect pin named '{name}'")
        if POWER_RE.match(name) and typ not in ("power_in", "power_out", "passive"):
            warns.append(f"{where}: '{name}' looks like a supply pin but is {typ} (KLC S4.4)")
        key = (r.get("unit", ""), name)
        if typ != "no_connect" and key in by_name and by_name[key][1] != typ:
            errs.append(f"{where}: '{name}' is {typ} here, {by_name[key][1]} on line {by_name[key][0]}: "
                        "same-name pins are stacked and need one type")
        by_name.setdefault(key, (ln, typ))
    if pins_expected is not None:
        if len(by_num) != pins_expected:
            errs.append(f"{len(by_num)} pin numbers, package has {pins_expected} pads")
        if all(n.isdigit() for n in by_num):
            missing = [str(i) for i in range(1, pins_expected + 1) if str(i) not in by_num]
            if missing:
                errs.append(f"missing pin numbers: {', '.join(missing)}")
    return errs, warns, meta, by_num


def cmd_verify(a):
    errs, warns, meta, by_num = verify(a.csv, a.pins)
    for w in warns:
        print(f"WARNING: {w}")
    for e in errs:
        print(f"ERROR: {e}")
    stacks = {}
    for n, (ln, name, typ, unit) in by_num.items():
        if typ != "no_connect":
            stacks.setdefault(f"{unit}:{name}" if unit else name, []).append(n)
    stacked = {k: sorted(v, key=natural) for k, v in stacks.items() if len(v) > 1}
    print(f"{meta.get('name', '?')}: {len(by_num)} pins"
          + (f"; stacks: {'; '.join(f'{k} [{chr(44).join(v)}]' for k, v in stacked.items())}" if stacked else ""))
    sys.exit(1 if errs else 0)


# ---------- gen ----------

def normalize_stacks(lib_path):
    """Pin stacks as separate pins at one position (not native "[a,b]" numbers): the lowest
    number visible, the others hidden. Hidden pins of a power stack (power_in/power_out) are
    passive: a hidden power_in pin joins the global net of its name (KLC S4.4, S4.6); other
    stacks keep one type."""
    sys.path.insert(0, str(klt.KLT / "library_utils/common"))
    from kicad_sym import KicadLibrary  # official parser/writer
    lib = KicadLibrary.from_file(lib_path)
    stacks = []
    for sym in lib.symbols:
        for pins in sym.get_pinstacks().values():
            if len(pins) < 2 or any(p.etype == "no_connect" for p in pins):
                continue
            pins = sorted(pins, key=lambda p: natural(p.number))
            shown = next((p for p in pins if not p.is_hidden), pins[0])
            etype = shown.etype
            for i, p in enumerate(pins):
                p.is_hidden = i > 0
                p.etype = "passive" if i > 0 and etype in ("power_in", "power_out") else etype
            stacks.append(f"{pins[0].name} [{','.join(p.number for p in pins)}]")
    tmp = lib_path.with_suffix(".tmp.kicad_sym")
    lib.write_as_file(tmp, overwrite=True)  # refuses to write onto its own source file
    tmp.replace(lib_path)
    return stacks


PITCH = 2.54  # 100 mil: pin pitch and the gap from an outer pin to the body edge
CHAR = 1.2  # mm per character of a pin name (1.27 mm font, a little above the average)
NAME_GAP = 0.51  # pin name offset from the body edge


def text_width(name):
    return CHAR * len(re.sub(r"~\{([^}]*)\}", r"\1", name))


def min_half_width(pins, top, bottom, lines=()):
    """Smallest half width of a body centred on x = 0 in which no names touch; pins = visible pins
    of one unit, lines = x of vertical lines in the body (isolation). None: at this height the names of a
    top and a bottom pin touch, or one is longer than the body."""
    side = [p for p in pins if p.rotation in (0, 180)]
    ends = [p for p in pins if p.rotation in (90, 270)]
    if any(top - bottom < NAME_GAP + text_width(p.name) + 0.8 for p in ends):
        return None  # the name would stick out of the opposite edge
    for t in ends:
        for b in ends:
            if t.rotation == 270 and b.rotation == 90 and abs(t.posx - b.posx) < 1.6 \
                    and top - bottom < text_width(t.name) + text_width(b.name) + 2.5:
                return None
    rows = {}
    for p in side:
        rows.setdefault(round(p.posy, 3), {})[p.rotation] = text_width(p.name)
    length = side[0].length if side else PITCH
    half = 2 * PITCH + round(-length % PITCH, 2) % PITCH  # pin ends stay on the 100 mil grid

    def fits(half):
        if any(sum(r.values()) + 3 > 2 * half for r in rows.values()):
            return False
        if any(abs(p.posx) > half - PITCH + 0.01 for p in ends):
            return False
        for p in side:
            inner = half - NAME_GAP - text_width(p.name)  # |x| of the inner end of the name
            sign = -1 if p.rotation == 0 else 1
            if any(inner < sign * x + 0.8 for x in lines):
                return False
            for e in ends:
                edge, d = (top, -1) if e.rotation == 270 else (bottom, 1)
                far = edge + d * (NAME_GAP + text_width(e.name))
                if min(edge, far) - 0.9 < p.posy < max(edge, far) + 0.9 and inner < sign * e.posx + 0.95:
                    return False
        return True
    while not fits(half):
        half += PITCH
    return half


def fit_body(pins, max_height, lines=()):
    """(half width, top, bottom, dy) of the smallest body for the visible pins of one unit, not
    higher than max_height; dy moves the side pins. Equal gaps above and below; a body over
    20.32 mm stays centred on the origin (KLC S3.1), its gaps may then differ by one pitch."""
    side = [p for p in pins if p.rotation in (0, 180)]
    ends = any(p.rotation in (90, 270) for p in pins)
    off = round(-side[0].length % PITCH, 2) % PITCH if ends else 0
    hi, lo = max(p.posy for p in side), min(p.posy for p in side)
    best = None
    for k in range(1, 6):
        above = k * PITCH + off
        height = hi - lo + 2 * above
        odd = round((height - 2 * off) / PITCH) % 2
        if odd and height > 20.4:
            height, odd = height + PITCH, 0
        if best and height > max_height + 0.01:
            break
        top = (height + PITCH) / 2 if odd else height / 2
        dy = top - above - hi
        moved = [replace(p, posy=p.posy + dy) if p.rotation in (0, 180) else p for p in pins]
        half = min_half_width(moved, top, top - height, lines)
        if half and (best is None or half * height < best[0] - 0.01):
            best = (half * height, half, top, top - height, dy)
    return best and best[1:]


def spread_pairs(pins):
    """Two neighbouring pins alone on the sides (or on the top or bottom) -> +-100 mil: symmetric."""
    for turn, axis in (((0, 180), "posy"), ((270,), "posx"), ((90,), "posx")):
        group = [p for p in pins if p.rotation in turn]
        at = sorted({round(getattr(p, axis), 3) for p in group if not p.is_hidden})
        if len(at) == 2 and abs(at[1] - at[0] - PITCH) < 0.01:
            for p in group:
                v = round(getattr(p, axis), 3)
                if v in at:
                    setattr(p, axis, -PITCH if v == at[0] else PITCH)


def is_nc(p):
    return p.is_hidden and p.etype == "no_connect"


def place_nc(ncs, visible, half, top, bottom):
    """Hidden NC pins onto the outline: the bottom edge, then the top edge, then free rows of the
    sides, then a 50 mil grid inside. They take no room, so they never make the body larger."""
    xs = [i * PITCH * s for i in range(int((half - 0.1) / PITCH) + 1) for s in ((1, -1) if i else (1,))]
    used = {(p.rotation, round(p.posx if p.rotation in (90, 270) else p.posy, 2)) for p in visible}
    first = max((p.posy for p in visible if p.rotation in (0, 180)), default=0)
    first += PITCH * int((top - first - 0.1) / PITCH)
    rows = [round(first - PITCH * i, 2) for i in range(int((first - bottom - 0.1) / PITCH) + 1)]
    free = [(x, bottom, 90) for x in xs if (90, round(x, 2)) not in used]
    free += [(x, top, 270) for x in xs if (270, round(x, 2)) not in used]
    free += [(x, y, a) for a, x in ((180, half), (0, -half)) for y in reversed(rows) if (a, y) not in used]
    n = int((half - PITCH) / (PITCH / 2))
    free += [(i * PITCH / 2, y, 0) for y in rows for i in range(-n, n + 1)]
    if len(ncs) > len(free):
        klt.die(f"{len(ncs)} NC pins, room for {len(free)}: move them to a unit of their own", 1)
    for p, (x, y, a) in zip(ncs, free):
        p.posx, p.posy, p.rotation = round(x, 4), round(y, 4), a


def place_fields(sym, bodies):
    """Reference and Value right above the body, clear of the top pins; bodies = {unit: (half, top)}."""
    fields = {p.name: p for p in sym.properties}
    ref, val = fields["Reference"], fields["Value"]
    half, top = bodies[min(bodies)][0], max(t for _, t in bodies.values())
    tops = [p.posx for p in sym.pins if p.rotation == 270 and not p.is_hidden]
    line = [round(top + PITCH * (i + 0.5), 4) for i in range(3)]
    ref_at, val_at = (-half, line[0], "left"), (half, line[0], "right")
    if len(bodies) > 1:
        i = 1 if tops else 0  # above the numbers of the top pins
        ref_at, val_at = (-half, line[i + 1], "left"), (-half, line[i], "left")
    elif tops:
        val_at = (max(tops) + PITCH / 2, line[0], "left")
        if min(tops) - 1.7 < -half + text_width(ref.value + "?"):
            ref_at = (-half, line[1], "left")
    elif text_width(val.value) + 4.5 > 2 * half:
        ref_at, val_at = (-half, line[1], "left"), (-half, line[0], "left")
    for p, (x, y, justify) in ((ref, ref_at), (val, val_at)):
        p.posx, p.posy, p.rotation = round(x, 4), y, 0
        p.effects.h_justify = justify


def house_body(lib_path):
    """House style of a generated symbol: outline width 0 (KiCad default, KLC S3.3 differs) and the
    smallest symmetric body its visible pins and names allow (fit_body); the generator makes it
    much larger. Hidden NC pins go onto the outline, Reference and Value right above the body."""
    sys.path.insert(0, str(klt.KLT / "library_utils/common"))
    from kicad_sym import KicadLibrary
    lib = KicadLibrary.from_file(lib_path)
    for sym in lib.symbols:
        bodies = {}
        for r in sym.rectangles:
            r.stroke_width = 0
            pins = [p for p in sym.pins if p.unit == r.unit and p.body_style_idx == r.body_style_idx]
            ncs = [p for p in pins if is_nc(p)]
            pins = [p for p in pins if not is_nc(p)]
            spread_pairs(pins)
            visible = [p for p in pins if not p.is_hidden]
            height = abs(r.starty - r.endy)
            old_bottom = min(r.starty, r.endy)
            if any(p.rotation in (0, 180) for p in visible):
                half, top, bottom, dy = fit_body(visible, height) or klt.die(
                    f"{sym.name}: names of top and bottom pins touch: move some to the sides", 1)
            else:  # supply unit with top and bottom pins only
                half = max((abs(p.posx) for p in visible), default=0) + PITCH
                need = [max((text_width(p.name) for p in visible if p.rotation == a), default=0) for a in (90, 270)]
                top = PITCH * max(2, math.ceil((sum(need) + 2.5) / PITCH / 2))
                bottom, dy = -top, 0
            for p in pins:
                if p.rotation in (0, 180):
                    p.posx, p.posy = (half + p.length) * (-1 if p.rotation == 0 else 1), p.posy + dy
                else:
                    p.posy = top + p.length if p.rotation == 270 else bottom - p.length
                p.posx, p.posy = round(p.posx, 4), round(p.posy, 4)
            place_nc(ncs, visible, half, top, bottom)
            r.startx, r.starty, r.endx, r.endy = (round(v, 4) for v in (-half, top, half, bottom))
            if not bodies:
                for prop in sym.properties:
                    if prop.name in ("Datasheet", "Description"):
                        prop.posy = round(prop.posy + bottom - old_bottom, 4)
            bodies[r.unit] = half, top
        if bodies:
            place_fields(sym, bodies)
    tmp = lib_path.with_suffix(".tmp.kicad_sym")
    lib.write_as_file(tmp, overwrite=True)
    tmp.replace(lib_path)


def layout_findings(sym):
    """Messages for a body larger than its visible pins and names need, pins out of balance, and
    Reference or Value across a pin or away from the body. Symbols with drawings inside: fields only."""
    out, boxes = [], {}
    drawn = bool(sym.arcs or sym.circles or sym.texts)
    for r in sym.rectangles:
        if r.unit in boxes:
            drawn = True  # a second rectangle is a drawing
        x0, x1 = sorted((r.startx, r.endx))
        y0, y1 = sorted((r.starty, r.endy))
        if r.unit not in boxes or (x1 - x0) * (y1 - y0) > (boxes[r.unit][1] - boxes[r.unit][0]) * (
                boxes[r.unit][3] - boxes[r.unit][2]):
            boxes[r.unit] = x0, x1, y0, y1
    lines = [p.points[0].x for p in sym.polylines]
    drawn |= any(len({round(q.x, 3) for q in p.points}) > 1 for p in sym.polylines)
    for unit, (x0, x1, y0, y1) in sorted(boxes.items()):
        pins = [p for p in sym.pins if p.unit in (unit, 0) and p.body_style_idx in (0, 1) and not p.is_hidden]
        if unit == 0:
            pins = [p for p in sym.pins if not p.is_hidden]
        side = [p.posy for p in pins if p.rotation in (0, 180)]
        where = f"unit {unit}: " if len(boxes) > 1 else ""
        if drawn or not side:
            continue
        above, below = y1 - max(side), min(side) - y0
        if abs(above - below) > PITCH + 0.01:
            out.append(f"{where}gap above the first pin {above:.2f} mm, below the last one {below:.2f} mm: "
                       "make them equal (hidden pins do not count)")
        elif len(set(side)) == 2 and abs(max(side) - min(side) - PITCH) < 0.01 and abs(above - below) > 0.01:
            out.append(f"{where}the only two rows are off centre: put them at +2.54 and -2.54 mm")
        for p in pins:
            if p.rotation in (90, 270) and NAME_GAP + text_width(p.name) > y1 - y0 + 0.5:
                out.append(f"{where}name of pin {p.number} is longer than the body is high")
        fit = fit_body(pins, y1 - y0, lines)
        if fit:
            w, h = 2 * fit[0], fit[1] - fit[2]
            if w * h < 0.75 * (x1 - x0) * (y1 - y0) and (x1 - x0 - w > 5 or y1 - y0 - h > 5):
                out.append(f"{where}body {x1 - x0:.1f} x {y1 - y0:.1f} mm, its visible pins and names "
                           f"need {w:.1f} x {h:.1f} mm")
    if not boxes:
        return out
    x0, x1, y0, y1 = boxes[min(boxes)]
    high = max(b[3] for b in boxes.values())
    ends = [p for p in sym.pins if p.rotation in (90, 270) and not p.is_hidden]
    for f in sym.properties:
        if f.name not in ("Reference", "Value") or f.is_hidden or f.rotation:
            continue
        w = text_width(f.value + ("?" if f.name == "Reference" else ""))
        just = f.effects.h_justify if f.effects else "center"
        a = f.posx - {"left": 0, "right": w}.get(just, w / 2)
        for p in ends:
            tip, foot = sorted((p.posy, p.posy + p.length * (-1 if p.rotation == 270 else 1)))
            if tip - 0.1 < f.posy < foot + 0.1 and a < p.posx + 0.2 and a + w > p.posx - 1.5:
                out.append(f"{f.name} crosses pin {p.number}")
                break
        if a > x1 + PITCH or a + w < x0 - PITCH or f.posy > high + 4 * PITCH:
            out.append(f"{f.name} is away from the body")
    return out


def check_layout(lib, component):
    """Print layout_findings of the file's symbols; True if there are any."""
    sys.path.insert(0, str(klt.KLT / "library_utils/common"))
    from kicad_sym import KicadLibrary
    bad = False
    for sym in KicadLibrary.from_file(lib).symbols:
        if component and sym.name != component:
            continue
        for msg in layout_findings(sym):
            print(f"LAYOUT {sym.name}: {msg}")
            bad = True
    return bad


def cmd_gen(a):
    klt.require_klt()
    errs, warns, meta, _ = verify(a.csv)
    for w in warns:
        print(f"WARNING: {w}")
    if errs:
        print("\n".join(f"ERROR: {e}" for e in errs))
        klt.die("fix the pin table first (sym.py verify)", 1)
    out_dir = klt.OUT / "sym"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{meta['name']}.kicad_sym"
    gen = klt.KLT / "library_utils/symbol-generators/from_csv_generator.py"
    cmd = [sys.executable, "-E", "-s", str(gen), "-o", str(out), str(Path(a.csv).resolve())]
    if a.min_aspect_ratio:
        cmd[4:4] = ["--min-aspect-ratio", str(a.min_aspect_ratio)]
    out.unlink(missing_ok=True)
    r = subprocess.run(cmd, cwd=out_dir, capture_output=True, text=True)
    log = (r.stdout + r.stderr).strip()
    if r.returncode or not out.exists():
        print(log[-3000:])
        klt.die("generator failed", 1)
    for ln in log.splitlines():
        if not ln.startswith("Written"):
            print(ln)
    for s in normalize_stacks(out):
        print(f"stack: {s}")
    house_body(out)
    print(out)


# ---------- check ----------

def footprint_index(project=None, extra=()):
    """Dir of <nick>.pretty symlinks to every footprint library, for the S5.1 footprint check.
    extra: .pretty dirs not in the KiCad tables (nickname = dir name)."""
    klt.OUT.mkdir(parents=True, exist_ok=True)
    idx = Path(tempfile.mkdtemp(prefix="fp-index-", dir=klt.OUT))  # its own: several checks may run at once
    atexit.register(shutil.rmtree, idx, ignore_errors=True)
    try:
        libs = dict(klt.libraries("footprints", project))
        for d in extra:
            d = Path(d)
            if d.suffix != ".pretty" or not d.is_dir():
                klt.die(f"--fp-lib {d}: not a <lib>.pretty directory")
            libs[d.name[: -len(".pretty")]] = d
        for nick, path in libs.items():
            (idx / f"{nick}.pretty").symlink_to(path.resolve(), target_is_directory=True)
    except OSError:
        return None  # no symlinks (Windows without privileges): skip the footprint check
    return idx


def fp_pads(text):
    """(numbers of the electrical pads, numbers of the MP pads); unnumbered and NPTH pads are left out."""
    # old library files have the number without quotes: (pad 1 smd ...)
    nums = {q or n for q, n, typ in re.findall(r'\(pad (?:"([^"]*)"|([^\s"]+)) (\w+)', text)
            if (q or n) and typ != "np_thru_hole"}
    mp = {n for n in nums if n.startswith("MP")}
    return nums - mp, mp


def pin_pad_diff(pins, text):
    """Messages for pin numbers without a pad and pads without a pin (MP pads need none)."""
    pads, mp = fp_pads(text)
    out = []
    if set(pins) - pads - mp:
        out.append("pins without a pad: " + ", ".join(sorted(set(pins) - pads - mp, key=natural)))
    if pads - set(pins):
        out.append("pads without a pin: " + ", ".join(sorted(pads - set(pins), key=natural)))
    return out


def check_pads(lib, component, idx):
    """Compare each symbol's pin numbers with the pads of its Footprint; True if something differs."""
    text = lib.read_text(encoding="utf-8")
    blocks = {n: text[s:e] for n, s, e in top_blocks(text)}
    bad = False
    for name, block in blocks.items():
        if component and name != component:
            continue
        ref = prop(block, "Footprint")
        if not ref:
            print(f"pins/pads {name}: no Footprint, not compared")
            continue
        nick, _, fp = ref.partition(":")
        f = idx / f"{nick}.pretty" / f"{fp}.kicad_mod"
        if not f.exists():
            print(f"pins/pads {name}: {ref} not found, not compared (--project, --fp-lib)")
            bad = True
            continue
        parent = block
        while (ext := re.search(r'\(extends "([^"]*)"', parent)) and ext.group(1) in blocks:
            parent = blocks[ext.group(1)]
        diff = pin_pad_diff(pin_numbers(parent), f.read_text(encoding="utf-8"))
        for d in diff:
            print(f"PINS/PADS {name} vs {ref}: {d}")
        if not diff:
            print(f"pins/pads {name}: match {ref}")
        bad |= bool(diff)
    return bad


def cmd_check(a):
    klt.require_klt()
    lib = Path(a.file).resolve()
    if lib.suffix != ".kicad_sym" or not lib.exists():
        klt.die(f"{lib}: not a .kicad_sym file")
    checker = klt.KLT / "library_utils/klc-check/check_symbol.py"
    cmd = [sys.executable, "-E", "-s", str(checker), "-vv", "--nocolor"]
    idx = footprint_index(a.project, a.fp_lib)
    if idx:
        cmd += ["--footprints", str(idx)]
    else:
        print("WARNING: footprint index unavailable: S5.1 (footprint exists) and pins against pads not checked")
    if a.component:
        cmd += ["-c", a.component]
    r = subprocess.run(cmd + [str(lib)], cwd=klt.OUT, capture_output=True, text=True)
    print((r.stdout + r.stderr).rstrip())
    worst = 1 if r.returncode else 0
    if idx and check_pads(lib, a.component, idx):
        worst = 1
    if check_layout(lib, a.component):
        worst = 1
    if not a.no_render:
        render = klt.OUT / "render"
        render.mkdir(parents=True, exist_ok=True)
        args = ["sym", "export", "svg", "-o", str(render)]
        if a.component:
            args += ["-s", a.component]
        code, outp = klt.run_cli(args + [str(lib)])
        svgs = re.findall(r"to '([^']+\.svg)'", outp)
        if code or not svgs:
            print(f"render failed: {outp.strip()}")
            worst = 1
        for svg in svgs:
            svg = Path(svg) if Path(svg).is_absolute() else render / Path(svg).name
            png = klt.svg_to_png(svg, svg.with_suffix(".png"), width=700)
            if png:
                svg.unlink()  # keep one image per unit
            print(f"render: {png or svg}{'' if png else ' (no rsvg-convert/magick: SVG only)'}")
    sys.exit(worst)


# ---------- install ----------

def lib_version(text):
    m = re.search(r"\(version (\d+)\)", text)
    return int(m.group(1)) if m else 0


def install_dir(st, dest, a):
    """A folder library: every symbol is a library file of its own, <name>.kicad_sym."""
    blocks = top_blocks(st)
    new = [b for b in blocks if a.component in (None, b[0])]
    if not new:
        klt.die("no symbol to install")
    files = []
    for name, s, e in new:
        if re.search(r'[/\\:*?"<>|]', name):
            klt.die(f"{name}: not usable as a file name; add it in the Symbol Editor")
        f = dest / f"{name}.kicad_sym"
        parent = re.search(r'\(extends "([^"]*)"', st[s:e])
        if parent and not (dest / f"{parent.group(1)}.kicad_sym").exists() and parent.group(1) not in [n for n, *_ in new]:
            klt.die(f"{name} extends {parent.group(1)}, which is not in {dest}")
        if f.exists() and not a.replace:
            klt.die(f"{f} exists; --replace only after the user agreed")
        files.append((f, st[:blocks[0][1]] + st[s:e] + ")\n"))
    for f, text in files:
        write_atomic(f, text)
        print(f"{f.stem} -> {f}")


def cmd_install(a):
    src, dest = Path(a.file), Path(a.to)
    if not src.exists() or src.suffix != ".kicad_sym":
        klt.die(f"{src}: not a .kicad_sym file")
    if dest.suffix not in (".kicad_sym", ".kicad_symdir") or not dest.exists():
        klt.die(f"{dest}: not an existing .kicad_sym or .kicad_symdir library (create it in KiCad first)")
    st = src.read_text(encoding="utf-8")
    if dest.is_dir():
        return install_dir(st, dest, a)
    dt = dest.read_text(encoding="utf-8")
    if '(symbol "' in dt and not top_blocks(dt):
        klt.die(f"{dest} is not in KiCad's tab-indented format: open and save it in KiCad 10 first")
    if lib_version(dt) < lib_version(st):
        klt.die(f"{dest} has format {lib_version(dt)}, older than {lib_version(st)}: "
                "open and save it in KiCad 10 first (with the user's consent)")
    new = top_blocks(st)
    if a.component:
        new = [b for b in new if b[0] == a.component]
    if not new:
        klt.die("no symbol to install")
    for name, s, e in new:
        block = st[s:e]
        parent = re.search(r'\(extends "([^"]*)"', block)
        existing = {n: (bs, be) for n, bs, be in top_blocks(dt)}
        if parent and parent.group(1) not in existing:
            klt.die(f"{name} extends {parent.group(1)}, which is not in {dest}")
        if name in existing:
            if not a.replace:
                klt.die(f"{name} already in {dest}; --replace only after the user agreed")
            bs, be = existing[name]
            dt = dt[:bs] + block + dt[be:]
        else:  # KiCad keeps symbols sorted by name; insert in order to keep the git diff small
            pos = next((bs for n, bs, _ in top_blocks(dt) if natural(n.lower()) > natural(name.lower())), None)
            if pos is None:
                end = dt.rstrip().rfind(")")
                head = dt[:end].rstrip()  # an empty library may be one line
                dt, pos = head + "\n" + dt[end:], len(head) + 1
            dt = dt[:pos] + block + dt[pos:]
        print(f"{name} -> {dest}")
    write_atomic(dest, dt)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find", help="search symbol names (regex, case-insensitive)")
    f.add_argument("pattern")
    f.add_argument("--lib", help="library nickname glob, e.g. 'MCU_*'")
    f.add_argument("--pins", type=int, help="exact number of pin numbers (derived symbols skipped)")
    f.add_argument("--project", help="KiCad project dir: include its sym-lib-table")
    f.add_argument("--limit", type=int, default=40)
    s = sub.add_parser("show", help="fields and pins of one symbol")
    s.add_argument("ref", help="LIB:NAME")
    s.add_argument("--project")
    v = sub.add_parser("verify", help="check a pin table CSV")
    v.add_argument("csv")
    v.add_argument("--pins", type=int, help="pads of the package, exposed/mechanical pads included")
    g = sub.add_parser("gen", help="generate a symbol from a pin table CSV")
    g.add_argument("csv")
    g.add_argument("--min-aspect-ratio", type=float, help="body width/height lower bound")
    c = sub.add_parser("check", help="KLC check + render PNG")
    c.add_argument("file", help=".kicad_sym file")
    c.add_argument("-c", "--component", help="only this symbol")
    c.add_argument("--project", help="KiCad project dir: its footprint libraries count for S5.1")
    c.add_argument("--fp-lib", action="append", default=[],
                   help="<lib>.pretty not in the KiCad tables (e.g. <data>/kicad-lib/<lib>.pretty), for S5.1")
    c.add_argument("--no-render", action="store_true")
    i = sub.add_parser("install", help="add symbols to an existing .kicad_sym or .kicad_symdir library")
    i.add_argument("file")
    i.add_argument("--to", required=True, help="target .kicad_sym or .kicad_symdir")
    i.add_argument("-c", "--component", help="only this symbol")
    i.add_argument("--replace", action="store_true", help="replace a symbol with the same name")
    a = ap.parse_args()
    {"find": cmd_find, "show": cmd_show, "verify": cmd_verify, "gen": cmd_gen,
     "check": cmd_check, "install": cmd_install}[a.cmd](a)


if __name__ == "__main__":
    run(main)

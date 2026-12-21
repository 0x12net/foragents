#!/usr/bin/env python3
"""KiCad 10 schematic symbols: find existing ones, check a pin table, generate a symbol with
the official CSV generator (pin stacks of hidden pins), check it against KLC, render it, add it to a
library.

  sym.py find 'STM32G0' [--lib 'MCU_*'] [--pins 20]   # official + lib-table libraries
  sym.py show MCU_ST_STM32G0:STM32G031F4Px             # fields and pins of one symbol
  sym.py verify part.csv --pins 9                      # pin table checks (9 = package pads incl. EP)
  sym.py gen part.csv                                  # -> <data>/kicad-lib/sym/<NAME>.kicad_sym
  sym.py check <data>/kicad-lib/sym/NAME.kicad_sym        # KLC + PNG render of every unit
  sym.py install <data>/kicad-lib/sym/NAME.kicad_sym --to <path>/MyLib.kicad_sym

Writes only into <data> (the plugin's data dir, klt.py status), except `install`.
"""
import argparse
import csv
import fnmatch
import io
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import klt  # noqa: E402

PIN_TYPES = {"input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified",
             "power_in", "power_out", "open_collector", "open_emitter", "no_connect"}
SIDES = {"left", "right", "top", "bottom"}
POWER_RE = re.compile(r"^(V(CC|DD|SS|EE|BAT|BUS|IN|S)\w*|[ADP]?V(CC|DD)\w*|[ADP]?GND\w*|VSS\w*|EP|PAD)$", re.I)
META_REQUIRED = ["name", "reference", "datasheet", "description", "keywords"]
TOP_SYM = re.compile(r'^\t\(symbol "((?:[^"\\]|\\.)*)"', re.M)


def natural(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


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
        text = path.read_text(encoding="utf-8", errors="replace")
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
        klt.die("use LIB:NAME as `find` prints it")
    lib, name = ref.split(":", 1)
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
    lines = [ln for ln in Path(path).read_text(encoding="utf-8").splitlines(keepends=True)]
    for lineno, row in enumerate(csv.reader(io.StringIO("".join(
            ln if not ln.startswith("# ") else "\n" for ln in lines))), 1):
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
        if typ in ("power_in", "power_out") and r["side"].lower() in ("left", "right") \
                and re.match(r"^[ADP]?GND|^VSS", name, re.I):
            warns.append(f"{where}: ground pin '{name}' on the {r['side']} side: KLC S4.2 puts it at the bottom")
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


def house_body(lib_path):
    """House style of the body rectangle (KLC S3.3 differs on purpose): outline width 0 (KiCad
    default), and one pin pitch (100 mil) from the outermost pin to the body edge: the generator
    leaves 200 mil. An edge that carries pins (top/bottom pins for the top/bottom edge) stays
    where it is. Reference/Value above the body and the fields below it move with the edges."""
    sys.path.insert(0, str(klt.KLT / "library_utils/common"))
    from kicad_sym import KicadLibrary
    lib = KicadLibrary.from_file(lib_path)
    changed = []
    for sym in lib.symbols:
        dtop = dbot = 0.0
        for r in sym.rectangles:
            r.stroke_width = 0
            pins = [p for p in sym.pins if p.unit == r.unit and p.body_style_idx == r.body_style_idx]
            side = {o: [p for p in pins if p.rotation == o] for o in (0, 90, 180, 270)}
            lr = side[0] + side[180]  # pins on the left/right edges
            tb = side[90] + side[270]  # pins on the bottom/top edges
            x0, x1 = sorted((r.startx, r.endx))
            y0, y1 = sorted((r.starty, r.endy))
            if lr:
                ny1 = y1 if side[270] else round(max(p.posy for p in lr) + PITCH, 4)
                ny0 = y0 if side[90] else round(min(p.posy for p in lr) - PITCH, 4)
                if r.unit in (0, 1):
                    dtop, dbot = ny1 - y1, ny0 - y0
                y0, y1 = ny0, ny1
            if tb:
                x1 = x1 if side[180] else round(max(p.posx for p in tb) + PITCH, 4)
                x0 = x0 if side[0] else round(min(p.posx for p in tb) - PITCH, 4)
            r.startx, r.starty, r.endx, r.endy = x0, y1, x1, y0
        for prop in sym.properties:
            if prop.name in ("Reference", "Value"):
                prop.posy = round(prop.posy + dtop, 4)
            elif prop.name in ("Datasheet", "Description"):
                prop.posy = round(prop.posy + dbot, 4)
        changed.append(sym.name)
    tmp = lib_path.with_suffix(".tmp.kicad_sym")
    lib.write_as_file(tmp, overwrite=True)
    tmp.replace(lib_path)
    return changed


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
    idx = klt.OUT / "fp-index"
    if idx.exists():
        shutil.rmtree(idx)
    idx.mkdir(parents=True)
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
        print("WARNING: footprint index unavailable: S5.1 (footprint exists) not checked")
    if a.component:
        cmd += ["-c", a.component]
    r = subprocess.run(cmd + [str(lib)], cwd=klt.OUT, capture_output=True, text=True)
    print((r.stdout + r.stderr).rstrip())
    worst = 1 if r.returncode else 0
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


def cmd_install(a):
    src, dest = Path(a.file), Path(a.to)
    if not src.exists() or src.suffix != ".kicad_sym":
        klt.die(f"{src}: not a .kicad_sym file")
    if dest.suffix != ".kicad_sym" or not dest.exists():
        klt.die(f"{dest}: not an existing .kicad_sym library (create it in KiCad first)")
    st, dt = src.read_text(encoding="utf-8"), dest.read_text(encoding="utf-8")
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
                pos = dt.rstrip().rfind(")")
                pos = dt.rfind("\n", 0, pos) + 1
            dt = dt[:pos] + block + dt[pos:]
        print(f"{name} -> {dest}")
    dest.write_text(dt, encoding="utf-8")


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
    i = sub.add_parser("install", help="add symbols to an existing .kicad_sym library")
    i.add_argument("file")
    i.add_argument("--to", required=True, help="target .kicad_sym")
    i.add_argument("-c", "--component", help="only this symbol")
    i.add_argument("--replace", action="store_true", help="replace a symbol with the same name")
    a = ap.parse_args()
    {"find": cmd_find, "show": cmd_show, "verify": cmd_verify, "gen": cmd_gen,
     "check": cmd_check, "install": cmd_install}[a.cmd](a)


if __name__ == "__main__":
    main()

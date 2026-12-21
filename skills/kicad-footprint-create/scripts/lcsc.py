#!/usr/bin/env python3
"""LCSC/EasyEDA part data as a cross-check: footprint pads, symbol pins, 3D model (STEP).

EasyEDA's library (easyeda.com/api/products/<C>/components) holds a footprint, a symbol and a
STEP model for most LCSC parts, drawn by LCSC or by users. JLCPCB places parts by these
footprints. They are a second opinion, not a source: the datasheet stays the source.

  lcsc.py fp C2040                                 # pads (mm, y down, EasyEDA origin), extents, 3D model
  lcsc.py fp C2040 --compare X.kicad_mod           # or LIB:NAME: pads matched by number, best of 0/90/180/270°
  lcsc.py sym C2040                                # pins: number, name, EasyEDA type
  lcsc.py sym C2040 --compare part.csv             # or X.kicad_sym -c NAME, or LIB:NAME
  lcsc.py model C2040 [--for X.kicad_mod [--write]] # STEP -> <data>/models/C2040.step; KiCad offset/rotation

Network: one GET per part to easyeda.com (cached in <data>/lcsc/<C>.json; --refresh re-reads),
`model` one more to modules.easyeda.com. Undocumented public API, no login; no bulk requests.
Exit codes: 0 ok / no differences, 1 differences found, 2 error (network, no EasyEDA data, bad input).

Source: shared/lcsc.py at the repository root. The copies in skills/*/scripts/ are written by
tools/sync_shared.py: edit the source, then run it.
"""
import argparse
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path


def _data_dir():
    """--data=<dir> anywhere in argv (SKILL.md passes ${CLAUDE_PLUGIN_DATA}: Bash commands never get it as a
    variable), else $CLAUDE_PLUGIN_DATA, else the plugin's standard data dir, the same path Claude Code
    gives the plugin (scripts run by hand, tests, a skill outside the plugin). Taken out of argv and put
    into the environment, so scripts imported later (klt) and child processes use the same dir."""
    for i, arg in enumerate(sys.argv[1:], 1):
        if arg.startswith("--data="):
            del sys.argv[i]
            if arg[7:]:  # empty: the skill runs outside a plugin, ${CLAUDE_PLUGIN_DATA} expanded to ""
                os.environ["CLAUDE_PLUGIN_DATA"] = arg[7:]
            break
    if os.environ.get("CLAUDE_PLUGIN_DATA"):
        return Path(os.environ["CLAUDE_PLUGIN_DATA"])
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return config / "plugins" / "data" / "foragents-0x12net"  # <plugin>-<marketplace>: plugin.json, marketplace.json


DATA = _data_dir()
API = "https://easyeda.com/api/products/{code}/components?version=6.4.19.5"
STEP_URL = "https://modules.easyeda.com/qAxj6KHrDKw4blvCG8QJPs7Y/{uuid}"
UA = "Mozilla/5.0 (X11; Linux x86_64) foragents"
MM = 0.254  # one EasyEDA unit = 10 mil
TOL = 0.05  # mm: position and size differences reported above this
STEP_MAX_MB = 60
LAYERS = {"1": "F.Cu", "2": "B.Cu", "3": "F.SilkS", "4": "B.SilkS", "11": "THT", "12": "Document",
          "13": "F.Fab", "99": "Body", "100": "Leads", "101": "Polarity"}
PIN_TYPES = {"0": "unspecified", "1": "input", "2": "output", "3": "bidirectional", "4": "power"}


def die(msg, code=2):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def norm_code(code):
    c = code.strip().upper()
    if not re.fullmatch(r"C?\d+", c):
        die(f"'{code}' is not an LCSC number (C2040)")
    return c if c.startswith("C") else "C" + c


# ---------- download ----------

def get(url, max_mb=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            if max_mb and int(r.headers.get("Content-Length") or 0) > max_mb * 2 ** 20:
                die(f"{url}: larger than {max_mb} MB (--max-mb)")
            data = r.read((max_mb or 64) * 2 ** 20 + 1)
    except urllib.error.HTTPError as e:
        die(f"{url}: HTTP {e.code}; EasyEDA may be down or the API changed: work from the datasheet")
    except (urllib.error.URLError, TimeoutError) as e:
        die(f"{url}: {getattr(e, 'reason', e)}; no network? work from the datasheet")
    if max_mb and len(data) > max_mb * 2 ** 20:
        die(f"{url}: larger than {max_mb} MB (--max-mb)")
    return data


def load(code, refresh=False):
    """EasyEDA component record of an LCSC part (cached)."""
    cache = DATA / "lcsc" / f"{code}.json"
    if cache.exists() and not refresh:
        return json.loads(cache.read_text(encoding="utf-8"))
    try:
        d = json.loads(get(API.format(code=code)))
    except ValueError:
        die(f"{code}: EasyEDA answered with something other than JSON; the API changed? work from the datasheet")
    r = d.get("result") if isinstance(d, dict) else None
    if not d.get("success") or not isinstance(r, dict) or "dataStr" not in r:
        die(f"{code}: EasyEDA has no symbol/footprint for this part (or no such LCSC number)")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    return r


# ---------- footprint ----------

def fnum(s, default=0.0):
    try:
        return float(s)
    except (TypeError, ValueError):
        return default


def package(rec):
    p = rec.get("packageDetail") or {}
    if not p.get("dataStr"):
        die("this part has no footprint in EasyEDA")
    return p


def parse_fp(rec):
    """-> dict: name, pads [{num, shape, x, y, w, h, rot, drill, slot, layer}], extents {layer: bbox},
    model {uuid, title, origin, z, rotation} or None. mm, y down, relative to the EasyEDA origin."""
    p = package(rec)
    ds = p["dataStr"]
    ox, oy = fnum(ds["head"].get("x")), fnum(ds["head"].get("y"))

    def xy(x, y):
        return (fnum(x) - ox) * MM, (fnum(y) - oy) * MM

    pads, ext, model = [], {}, None

    def add(layer, pts):
        if pts:
            ext.setdefault(LAYERS.get(layer, layer), []).extend(pts)

    for s in ds.get("shape", []):
        f = s.split("~")
        kind = f[0]
        if kind == "PAD" and len(f) > 11:
            x, y = xy(f[2], f[3])
            hole_r, slot = fnum(f[9]) * MM, fnum(f[13]) * MM if len(f) > 13 else 0.0
            pads.append({"num": f[8], "shape": f[1].lower(), "x": x, "y": y, "w": fnum(f[4]) * MM,
                         "h": fnum(f[5]) * MM, "rot": fnum(f[11]) % 360, "drill": 2 * hole_r,
                         "slot": slot if slot > 2 * hole_r + 1e-6 else 0.0,
                         "layer": LAYERS.get(f[6], f[6])})
        elif kind == "HOLE" and len(f) > 3:
            x, y = xy(f[1], f[2])
            d = 2 * fnum(f[3]) * MM
            pads.append({"num": "", "shape": "npth", "x": x, "y": y, "w": d, "h": d, "rot": 0.0,
                         "drill": d, "slot": 0.0, "layer": "NPTH"})
        elif kind == "TRACK" and len(f) > 4:
            v = f[4].split()
            add(f[2], [xy(v[i], v[i + 1]) for i in range(0, len(v) - 1, 2)])
        elif kind == "CIRCLE" and len(f) > 5:
            (cx, cy), r = xy(f[1], f[2]), fnum(f[3]) * MM
            add(f[5], [(cx - r, cy - r), (cx + r, cy + r)])
        elif kind == "RECT" and len(f) > 7:
            (x, y), w, h = xy(f[1], f[2]), fnum(f[3]) * MM, fnum(f[4]) * MM
            add(f[7], [(x, y), (x + w, y + h)])
        elif kind in ("ARC", "SOLIDREGION") and len(f) > 3:  # path end points: approximate extent
            layer, path = (f[2], f[4]) if kind == "ARC" else (f[1], f[3])
            v = re.findall(r"-?\d+(?:\.\d+)?", re.sub(r"A\s*(\S+\s+){5}", "", path))
            add(layer, [xy(v[i], v[i + 1]) for i in range(0, len(v) - 1, 2)])
        elif kind == "SVGNODE":
            try:
                a = json.loads(s.split("~", 1)[1]).get("attrs", {})
            except ValueError:
                continue
            if a.get("uuid"):
                cx, cy = (a.get("c_origin") or "0,0").split(",")[:2]
                model = {"uuid": a["uuid"], "title": a.get("title", ""), "origin": xy(cx, cy),
                         "z": fnum(a.get("z")) * MM,
                         "rotation": [fnum(v) for v in (a.get("c_rotation") or "0,0,0").split(",")[:3]]}
    bboxes = {k: (min(x for x, _ in v), min(y for _, y in v), max(x for x, _ in v), max(y for _, y in v))
              for k, v in ext.items()}
    return {"name": p.get("title") or ds["head"].get("c_para", {}).get("package", ""), "pads": pads,
            "extents": bboxes, "model": model}


def eff_size(w, h, rot):
    """(w, h) along x/y for pads turned by a multiple of 90°, else as drawn."""
    return (h, w) if round(rot) % 180 == 90 else (w, h)


def pn(p):
    """Pad number for output: "" for unnumbered (NPTH, mechanical)."""
    return p["num"] or '""'


def g(v):
    return f"{v:.3f}".rstrip("0").rstrip(".") if abs(v) >= 5e-4 else "0"


def pad_line(p):
    drill = "-" if not p["drill"] else g(p["drill"]) + (f" slot {g(p['slot'])}" if p["slot"] else "")
    rot = f" r{g(p['rot'])}" if p["rot"] else ""
    return (f"  {pn(p)} {p['layer']} {p['shape']} {g(p['x'])} {g(p['y'])}{rot} | "
            f"{g(p['w'])} x {g(p['h'])} | drill {drill}")


def print_fp(code, rec, fp, show_all):
    c = package(rec)["dataStr"]["head"].get("c_para", {})
    print(f"{code}: {rec.get('title', '')} | footprint {fp['name']} | contributor {c.get('Contributor', '-')}")
    link = c.get("link") or ""
    if link:
        print(f"datasheet (EasyEDA): {link}")
    pads = sorted(fp["pads"], key=lambda p: natural(p["num"]))
    print(f"pads: {len(pads)} ({len({p['num'] for p in pads if p['num']})} numbered); "
          "mm, y down, from the EasyEDA origin; size as drawn, before rotation")
    if len(pads) > 60 and not show_all:
        groups = {}
        for p in pads:
            w, h = eff_size(p["w"], p["h"], p["rot"])
            k = (p["layer"], p["shape"], g(w), g(h), g(p["drill"]))
            groups[k] = groups.get(k, 0) + 1
        for (lay, sh, w, h, d), n in sorted(groups.items(), key=lambda kv: -kv[1]):
            print(f"  {n} x {lay} {sh} {w} x {h} (along x, y) drill {d}")
        print("  (--all lists every pad)")
    else:
        for p in pads:
            print(pad_line(p))
    xs, ys = [p["x"] for p in pads], [p["y"] for p in pads]
    if pads:
        print(f"pad centres: x {g(min(xs))}..{g(max(xs))}, y {g(min(ys))}..{g(max(ys))}; "
              f"centre ({g((min(xs) + max(xs)) / 2)}, {g((min(ys) + max(ys)) / 2)})")
    for lay in ("Body", "F.Fab", "Document", "F.SilkS", "Leads"):
        if lay in fp["extents"]:
            x0, y0, x1, y1 = fp["extents"][lay]
            print(f"{lay} extent: x {g(x0)}..{g(x1)}, y {g(y0)}..{g(y1)} ({x1 - x0:.2f} x {y1 - y0:.2f} mm)")
    m = fp["model"]
    print(f"3D model: {m['title']} (uuid {m['uuid']}): `model {code}` downloads it" if m else "3D model: none")


# ---------- KiCad footprint ----------

TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


def sexpr(text):
    stack, cur = [], []
    for m in TOKEN.finditer(text):
        if m.group(1):
            stack.append(cur)
            cur = []
        elif m.group(2):
            done, cur = cur, stack.pop()
            cur.append(done)
        elif m.group(3) is not None:
            cur.append(m.group(3))
        elif m.group(4):
            cur.append(m.group(4))
    return cur[0] if cur else []


def kid(node, name):
    return next((c for c in node if isinstance(c, list) and c and c[0] == name), None)


def resolve(ref, kind, suffix):
    """A file path, or LIB:NAME from the KiCad tables -> (path, name or None)."""
    p = Path(ref)
    if p.suffix == suffix and p.exists():
        return p, None
    if ":" in ref and not p.exists():
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        try:
            import klt  # noqa: E402 (copied next to this script)
        except ImportError:
            die("LIB:NAME needs klt.py next to this script; give a file path")
        lib, name = ref.split(":", 1)
        for nick, path in klt.libraries(kind):
            if nick == lib:
                f = path / f"{name}{suffix}" if kind == "footprints" else path
                if f.exists():
                    return f, name
        die(f"{ref} not found in the KiCad library tables")
    die(f"{ref}: no such {suffix} file (or LIB:NAME)")


def kicad_pads(path):
    pads = []
    for p in sexpr(path.read_text(encoding="utf-8")):
        if not (isinstance(p, list) and p and p[0] == "pad"):
            continue
        at, size, drill = kid(p, "at"), kid(p, "size"), kid(p, "drill")
        d = [float(v) for v in (drill or [])[1:] if re.fullmatch(r"-?[\d.]+", str(v))]
        w, h = float(size[1]), float(size[2])
        rot = float(at[3]) % 360 if len(at) > 3 else 0.0
        layers = " ".join((kid(p, "layers") or [])[1:])
        if p[2] in ("smd", "connect") and ".Cu" not in layers:
            continue  # paste or mask only: EasyEDA draws no such pads
        layer = "NPTH" if p[2] == "np_thru_hole" else ("THT" if p[2] == "thru_hole" else "F.Cu")
        pads.append({"num": p[1], "shape": p[3], "x": float(at[1]), "y": float(at[2]), "w": w, "h": h, "rot": rot,
                     "drill": min(d) if d else 0.0, "slot": max(d) if len(d) > 1 and max(d) != min(d) else 0.0,
                     "layer": layer})
    return pads


def turn(x, y, deg):
    """Turn (x, y) (y down) by deg counter-clockwise as seen from the top."""
    a = math.radians(deg)
    return x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a)


def placed(e, deg, t):
    """EasyEDA pad turned by deg and moved by t: KiCad frame; along-x/y size."""
    x, y = turn(e["x"], e["y"], deg)
    w, h = eff_size(e["w"], e["h"], e["rot"])
    w, h = eff_size(w, h, deg)
    return x + t[0], y + t[1], w, h


def median(v):
    v = sorted(v)
    return (v[(len(v) - 1) // 2] + v[len(v) // 2]) / 2


def align(kpads, epads):
    """KiCad pads = EasyEDA pads turned deg° counter-clockwise (top view) and moved by the translation.
    Best of 0/90/180/270°: (deg, translation, mean residual, pairs used). Pairs: numbers found once on
    both sides; without any, all pads by bounding-box centre."""
    kn, en = {}, {}
    for p in kpads:
        kn.setdefault(p["num"], []).append(p)
    for p in epads:
        en.setdefault(p["num"], []).append(p)
    pairs = [(kn[n][0], en[n][0]) for n in kn if n and len(kn[n]) == 1 and len(en.get(n, [])) == 1]
    best = None
    for deg in (0, 90, 180, 270):
        if pairs:
            ts = [(k["x"] - turn(e["x"], e["y"], deg)[0], k["y"] - turn(e["x"], e["y"], deg)[1]) for k, e in pairs]
            t = (median([a for a, _ in ts]), median([b for _, b in ts]))  # one moved pad does not shift the rest
            res = sum(math.hypot(a - t[0], b - t[1]) for a, b in ts) / len(ts)
        else:
            ex = [turn(e["x"], e["y"], deg) for e in epads]
            kx = [(k["x"], k["y"]) for k in kpads]
            c = lambda v: ((min(a for a, _ in v) + max(a for a, _ in v)) / 2, (min(b for _, b in v) + max(b for _, b in v)) / 2)  # noqa: E731
            t = (c(kx)[0] - c(ex)[0], c(kx)[1] - c(ex)[1])
            res = 0.0
        if best is None or res < best[2] - 1e-9:
            best = (deg, t, res, len(pairs))
    return best


NEAR = 0.5  # mm: pads this close after the fit are the same pad even when their numbers differ


def numbers(nums):
    nums = sorted(nums, key=natural)
    return ", ".join(nums[:12]) + (f" … ({len(nums)})" if len(nums) > 12 else "")


def pad_diff(k, e, deg, t, tol):
    """Differences of one KiCad pad and one EasyEDA pad, as text without pad numbers."""
    x, y, w, h = placed(e, deg, t)
    kw, kh = eff_size(k["w"], k["h"], k["rot"])
    out = []
    if math.hypot(x - k["x"], y - k["y"]) > tol:
        out.append(f"EasyEDA centre off by ({g(x - k['x'])}, {g(y - k['y'])})")
    if abs(kw - w) > tol or abs(kh - h) > tol:
        out.append(f"size {g(kw)} x {g(kh)} vs {g(w)} x {g(h)}")
    if abs(k["drill"] - e["drill"]) > tol or abs(k["slot"] - e["slot"]) > tol:
        out.append(f"drill {g(k['drill'])}" + (f" slot {g(k['slot'])}" if k["slot"] else "")
                   + f" vs {g(e['drill'])}" + (f" slot {g(e['slot'])}" if e["slot"] else ""))
    if (k["layer"] == "F.Cu") != (e["layer"] == "F.Cu"):
        out.append(f"kind {k['layer']} vs {e['layer']}")
    return "; ".join(out)


def compare_fp(kpads, epads, tol=TOL):
    """-> (deg, t, residual, pairs used, lines of differences). Pads match by number (the nearest of the
    same number), else by position within NEAR (numbering differs). Equal differences are grouped."""
    deg, t, res, npairs = align(kpads, epads)

    def dist(k, e):
        x, y, _, _ = placed(e, deg, t)
        return math.hypot(x - k["x"], y - k["y"])

    groups = {}  # difference text -> KiCad pad numbers
    eleft, kleft = list(epads), []
    for k in sorted(kpads, key=lambda p: (not p["num"], natural(p["num"]))):
        cands = [e for e in eleft if e["num"] == k["num"] and (k["num"] or dist(k, e) <= NEAR)]
        if not cands:
            kleft.append(k)
            continue
        e = min(cands, key=lambda e: dist(k, e))
        eleft.remove(e)
        d = pad_diff(k, e, deg, t, tol)
        if d:
            groups.setdefault(d, []).append(pn(k))
    used = set()
    for k in kleft:  # numbering differs: nearest EasyEDA pad (one may cover several stacked KiCad pads)
        near = sorted((e for e in epads if dist(k, e) <= NEAR), key=lambda e: dist(k, e))
        near = [e for e in near if id(e) in {id(x) for x in eleft}] or near
        if not near:
            groups.setdefault("not in EasyEDA", []).append(f"{pn(k)} ({g(k['x'])},{g(k['y'])})")
            continue
        e = near[0]
        used.add(id(e))
        d = pad_diff(k, e, deg, t, tol)
        groups.setdefault(f"numbered {pn(e)} in EasyEDA" + (f"; {d}" if d else ""), []).append(pn(k))
    diffs = [f"pad{'s' if len(v) > 1 else ''} {numbers(v)}: {msg}" for msg, v in groups.items()]
    for e in eleft:
        if id(e) not in used:
            x, y, _, _ = placed(e, deg, t)
            diffs.append(f"EasyEDA pad {pn(e)} at {g(x)},{g(y)}: not in the KiCad footprint")
    return deg, t, res, npairs, diffs


def cmd_fp(a):
    code = norm_code(a.code)
    rec = load(code, a.refresh)
    fp = parse_fp(rec)
    if not a.compare:
        print_fp(code, rec, fp, a.all)
        return
    path, _ = resolve(a.compare, "footprints", ".kicad_mod")
    kp = kicad_pads(path)
    deg, t, res, npairs, diffs = compare_fp(kp, fp["pads"], a.tol)
    print(f"{path.name} vs {code} {fp['name']}: {len(kp)} pads vs {len(fp['pads'])}")
    print(f"EasyEDA footprint = this one turned {(-deg) % 360}° counter-clockwise (top view); "
          f"EasyEDA origin at ({g(t[0])}, {g(t[1])}) in this footprint (mm, y down)"
          + (f"; fit on {npairs} pads (median), mean residual {res:.3f} mm" if npairs else "; no common pad numbers: fit by extent"))
    if deg or math.hypot(*t) > a.tol:
        print("NOTE: JLCPCB places by the EasyEDA footprint: rotation or origin differ, check the CPL")
    for d in diffs:
        print(f"DIFF {d}")
    print(f"{len(diffs)} difference(s) over {a.tol} mm" if diffs else f"pads match within {a.tol} mm")
    sys.exit(1 if diffs else 0)


# ---------- symbol ----------

def natural(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def parse_sym(rec):
    """-> [(unit, number, name, type)] from every unit (EasyEDA `subparts` for multi-unit parts)."""
    units = [sp.get("dataStr") for sp in rec.get("subparts") or []] or [rec["dataStr"]]
    pins = []
    for u, ds in enumerate(units, 1):
        for s in (ds or {}).get("shape", []):
            if not s.startswith("P~"):
                continue
            seg = s.split("^^")
            head = seg[0].split("~")
            name = seg[3].split("~")[4] if len(seg) > 3 and len(seg[3].split("~")) > 4 else ""
            number = seg[4].split("~")[4] if len(seg) > 4 and len(seg[4].split("~")) > 4 else ""
            pins.append((u if len(units) > 1 else 0, number.strip() or head[3], name.strip(),
                         PIN_TYPES.get(head[2], head[2])))
    return sorted(pins, key=lambda p: (p[0], natural(p[1])))


def norm_name(n):
    n = re.sub(r"~\{([^}]*)\}", r"\1", n)  # KiCad overbar
    return re.sub(r"[^0-9A-Z]", "", n.upper())


def csv_pins(path):
    """Pin table CSV (kicad-symbol-create): {number: name}."""
    import csv
    import io
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    rows = list(csv.reader(io.StringIO("".join("\n" if ln.startswith("# ") else ln for ln in lines))))
    i = next((i for i, r in enumerate(rows) if not r or not r[0].strip()), len(rows))
    rows = [r for r in rows[i + 1:] if r and any(c.strip() for c in r)]
    if not rows:
        die(f"{path}: no pin table")
    head = [h.strip().lower() for h in rows[0]]
    if "pin" not in head or "name" not in head:
        die(f"{path}: the pin table needs columns pin, name")
    out = {}
    for r in rows[1:]:
        r = dict(zip(head, (c.strip() for c in r)))
        if r.get("type", "").lower() == "space":
            continue
        for part in r["pin"].split(","):
            lo, dash, hi = part.strip().partition("-")
            nums = [str(n) for n in range(int(lo), int(hi) + 1)] if dash and lo.isdigit() and hi.isdigit() else [part.strip()]
            for n in nums:
                if n:
                    out[n] = r["name"].split(";")[0]
    return out


def kicad_sym_pins(path, name):
    """{number: name} of symbol `name` (the only one if None) in a .kicad_sym."""
    text = path.read_text(encoding="utf-8")
    tops = re.findall(r'^\t\(symbol "((?:[^"\\]|\\.)*)"', text, re.M)
    if name is None:
        if len(tops) != 1:
            die(f"{path} has {len(tops)} symbols: give -c NAME")
        name = tops[0]
    m = re.search(r'^\t\(symbol "' + re.escape(name) + r'"(.*?)^\t\)$', text, re.M | re.S)
    if not m:
        die(f"symbol {name} not in {path}")
    block = m.group(1)
    ext = re.search(r'\(extends "([^"]*)"', block)
    if ext:  # a derived symbol has its parent's pins
        return kicad_sym_pins(path, ext.group(1))
    out = {}
    for pm in re.finditer(r'\(pin \w+ \w+.*?\(name "((?:[^"\\]|\\.)*)".*?\(number "((?:[^"\\]|\\.)*)"', block, re.S):
        nm, num = pm.groups()
        for n in num[1:-1].split(",") if num.startswith("[") else [num]:
            out[n] = nm
    return out


def compare_sym(ours, theirs):
    """ours, theirs: {number: name} -> lines of differences."""
    diffs = []
    for n in sorted(set(ours) | set(theirs), key=natural):
        if n not in theirs:
            diffs.append(f"pin {n} {ours[n]}: not in EasyEDA")
        elif n not in ours:
            diffs.append(f"pin {n}: EasyEDA has {theirs[n]}, ours has no such pin")
        elif norm_name(ours[n]) != norm_name(theirs[n]):
            diffs.append(f"pin {n}: {ours[n]} vs EasyEDA {theirs[n]}")
    return diffs


def cmd_sym(a):
    code = norm_code(a.code)
    rec = load(code, a.refresh)
    pins = parse_sym(rec)
    if not a.compare:
        c = rec["dataStr"]["head"].get("c_para", {})
        print(f"{code}: {rec.get('title', '')} | {c.get('Manufacturer', '-')} {c.get('Manufacturer Part', '')} | "
              f"package {c.get('package', '-')} | {len(pins)} pins")
        print("pins (" + ("unit " if any(p[0] for p in pins) else "") + "number name EasyEDA-type):")
        for u, n, nm, t in pins:
            print(f"  {f'u{u} ' if u else ''}{n} {nm} {t}")
        return
    if a.compare.endswith(".csv"):
        ours = csv_pins(Path(a.compare))
        label = Path(a.compare).name
    else:
        path, name = resolve(a.compare, "symbols", ".kicad_sym")
        ours = kicad_sym_pins(path, a.c or name)
        label = f"{path.name}:{a.c or name or ''}"
    theirs = {}
    for _, n, nm, _ in pins:
        theirs.setdefault(n, nm)
    diffs = compare_sym(ours, theirs)
    print(f"{label} vs {code}: {len(ours)} pins vs {len(theirs)}; names compared without case and punctuation")
    for d in diffs:
        print(f"DIFF {d}")
    print(f"{len(diffs)} difference(s)" if diffs else "pin numbers and names match")
    sys.exit(1 if diffs else 0)


# ---------- 3D model ----------

VERTEX = re.compile(r"VERTEX_POINT\s*\(\s*'[^']*'\s*,\s*(#\d+)")
POINT = re.compile(r"(#\d+)\s*=\s*CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*([-\d.E+]+)\s*,\s*([-\d.E+]+)\s*,"
                   r"\s*([-\d.E+]+)")


def step_box(text):
    """(x0, y0, z0, x1, y1, z1) of the model's vertices (mm): the box EasyEDA places by (the same as its
    OBJ mesh; plain CARTESIAN_POINTs add curve control points and overshoot). None if unreadable."""
    pts = {i: (float(x), float(y), float(z)) for i, x, y, z in POINT.findall(text)}
    v = [pts[i] for i in VERTEX.findall(text) if i in pts] or list(pts.values())
    if not v:
        return None
    return tuple(min(p[i] for p in v) for i in range(3)) + tuple(max(p[i] for p in v) for i in range(3))


def kicad_placement(model, box, deg=0.0, t=(0.0, 0.0)):
    """EasyEDA centres the model's XY box, puts its bottom at z = 0, turns it by c_rotation, then moves it
    to c_origin and raises it by z. -> KiCad (offset, rotate) as written in the .kicad_mod (model y up,
    file rotation negated), for the EasyEDA footprint (deg 0, t 0) or for a footprint that equals the
    EasyEDA one turned deg° counter-clockwise, with the EasyEDA origin at t (y down): `align`."""
    rx, ry, rz = model["rotation"]
    cx, cy, cz = (box[0] + box[3]) / 2, (box[1] + box[4]) / 2, box[2]
    a = math.radians(rz)
    ox, oy = model["origin"]
    off = (ox - (cx * math.cos(a) - cy * math.sin(a)), -oy - (cx * math.sin(a) + cy * math.cos(a)))  # y up
    b = math.radians(deg)  # into the KiCad footprint's frame
    off = (off[0] * math.cos(b) - off[1] * math.sin(b) + t[0], off[0] * math.sin(b) + off[1] * math.cos(b) - t[1])
    return (off[0], off[1], model["z"] - cz), (-rx, -ry, (180 - rz - deg) % 360 - 180)


def write_placement(path, off, rot):
    """Set offset and rotate of the first model of a .kicad_mod in the data dir."""
    if DATA.resolve() not in path.resolve().parents:
        die(f"{path}: --write changes footprints in {DATA} only (fp.py install copies them out)")
    text = path.read_text(encoding="utf-8")
    i = text.find("(model ")
    if i < 0:
        die(f"{path}: no 3D model; set its path first (fp.py copy/gen --model)")
    for key, xyz in (("offset", off), ("rotate", rot)):
        j = text.find(f"({key}", i)
        if j < 0:
            die(f"{path}: model without ({key} …): save it in KiCad 10 first")
        val = " ".join(g(v) for v in xyz)
        text = text[:j] + re.sub(r"\(xyz [^)]*\)", f"(xyz {val})", text[j:], count=1)
    path.write_text(text, encoding="utf-8")


def cmd_model(a):
    code = norm_code(a.code)
    rec = load(code, a.refresh)
    fp = parse_fp(rec)
    m = fp["model"]
    if not m:
        die(f"{code}: EasyEDA has no 3D model for this footprint")
    out = DATA / "models" / f"{code}.step"
    if not out.exists() or a.refresh:
        data = get(STEP_URL.format(uuid=m["uuid"]), a.max_mb)
        if not data.lstrip().startswith(b"ISO-10303-21"):
            die(f"{code}: the model download is not a STEP file")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
    box = step_box(out.read_text(encoding="utf-8", errors="replace"))
    if box is None:
        die(f"{out}: no points found; not a readable STEP", 1)
    print(f"{out} ({out.stat().st_size // 1024} KB): {m['title']}, "
          f"{box[3] - box[0]:.2f} x {box[4] - box[1]:.2f} x {box[5] - box[2]:.2f} mm")
    if m["rotation"][0] or m["rotation"][1]:
        print(f"WARNING: EasyEDA turns this model about x/y too ({m['rotation']}): offset below is approximate")
    if not a.for_fp:
        off, rot = kicad_placement(m, box)
        print(f"placement for the EasyEDA footprint (its origin): offset {' '.join(g(v) for v in off)} "
              f"rotate {' '.join(g(v) for v in rot)}")
        return
    path, _ = resolve(a.for_fp, "footprints", ".kicad_mod")
    deg, t, res, npairs, diffs = compare_fp(kicad_pads(path), fp["pads"])
    if diffs:
        print(f"NOTE: {len(diffs)} pad difference(s) with the EasyEDA footprint (`fp --compare`): "
              "the model sits as on the EasyEDA pads")
    off, rot = kicad_placement(m, box, deg, t)
    print(f"placement for {path.name} (EasyEDA footprint = it turned {(-deg) % 360}°, EasyEDA origin at {g(t[0])},{g(t[1])}): "
          f"offset {' '.join(g(v) for v in off)} rotate {' '.join(g(v) for v in rot)}")
    if a.write:
        write_placement(path, off, rot)
        print(f"wrote offset and rotate into {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--refresh", action="store_true", help="download again instead of the cache")
    f = sub.add_parser("fp", parents=[common], help="footprint pads and extents; --compare with a KiCad footprint")
    f.add_argument("code", help="LCSC number, e.g. C2040")
    f.add_argument("--compare", metavar="FP", help=".kicad_mod path or LIB:NAME")
    f.add_argument("--tol", type=float, default=TOL, help=f"mm (default {TOL})")
    f.add_argument("--all", action="store_true", help="list every pad above 60")
    s = sub.add_parser("sym", parents=[common], help="symbol pins; --compare with a pin table or a KiCad symbol")
    s.add_argument("code")
    s.add_argument("--compare", metavar="SYM", help="pin table .csv, .kicad_sym (-c NAME) or LIB:NAME")
    s.add_argument("-c", help="symbol name in a .kicad_sym with several")
    m = sub.add_parser("model", parents=[common], help=f"download the STEP model to {DATA / 'models'}")
    m.add_argument("code")
    m.add_argument("--max-mb", type=int, default=STEP_MAX_MB)
    m.add_argument("--for", dest="for_fp", metavar="FP", help="placement for this KiCad footprint (.kicad_mod or LIB:NAME)")
    m.add_argument("--write", action="store_true", help="write offset and rotate into the --for file (in <data> only)")
    a = ap.parse_args()
    {"fp": cmd_fp, "sym": cmd_sym, "model": cmd_model}[a.cmd](a)


if __name__ == "__main__":
    main()

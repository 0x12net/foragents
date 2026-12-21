#!/usr/bin/env python3
"""KiCad 10 footprints: find existing ones, generate new ones with the official generators,
check them against KLC, render them, copy them into a library.

  fp.py find 'SOIC-8_' [--pads 8] [--lib 'Package_SO*']     # official + lib-table libraries
  fp.py show Package_SO:SOIC-8_3.9x4.9mm_P1.27mm             # pads, courtyard, model (+ exists?)
  fp.py models 'QFN-16.*3x3mm'                               # 3D model files in the model dirs
  fp.py gen gullwing spec.yaml --lib MyLib --model '${MY_3DMODEL_DIR}/{name}.step' [--3d]   # --3d: + STEP
  fp.py copy Package_SO:SOIC-8_3.9x4.9mm_P1.27mm --lib MyLib --model '<path>'   # official FP + model
  fp.py check <data>/kicad-lib/MyLib.pretty/X.kicad_mod      # KLC, model exists, PNG + 3D PNGs
  fp.py install X.kicad_mod --to <path>/MyLib.pretty [--model-file X.step]   # --force to overwrite

Writes only into <data> (the plugin's data dir, klt.py status), except `install`.
"""
import argparse
import fnmatch
import math
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import klt  # noqa: E402

FAMILIES = {  # family -> (generator, keys the script sets in default_parameters)
    "gullwing": ("package/gullwing", "override_lib_name"),  # SOIC, SSOP, TSSOP, MSOP, QFP, SOT
    "no_lead": ("package/no_lead", "library"),  # QFN, DFN, SON
    "grid_array": ("package/grid_array", None),  # BGA, LGA, CSP: library Package_<package_type>
    "box": ("converter_ACDC_DCDC", "library_name"),  # pad table + body box: anything else
}
RENDER_LAYERS = "F.Cu,F.SilkS,F.Fab,F.CrtYd,Edge.Cuts"
SHOW_PADS = 40  # `show` lists pads up to this count, else a summary (--all lists them)


# ---------- minimal s-expression reader ----------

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


def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def kid(node, name):
    k = kids(node, name)
    return k[0] if k else None


def num(x):
    return float(x)


# ---------- find / show ----------

def iter_footprints(lib_glob=None, project=None):
    for nick, path in klt.libraries("footprints", project):
        if lib_glob and not fnmatch.fnmatch(nick.lower(), lib_glob.lower()):
            continue
        for f in sorted(path.glob("*.kicad_mod")):
            yield nick, f


def cmd_find(a):
    rx = re.compile(a.pattern, re.I)
    hits = 0
    for nick, f in iter_footprints(a.lib, a.project):
        if not rx.search(f.stem):
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        pads = {n for n in re.findall(r'\(pad\s+"([^"]*)"', text) if n}
        if a.pads is not None and len(pads) != a.pads:
            continue
        descr = re.search(r'\(descr\s+"((?:[^"\\]|\\.)*)"', text)
        print(f"{nick}:{f.stem} | {len(pads)} pads | {(descr.group(1) if descr else '')[:90]}")
        hits += 1
        if hits >= a.limit:
            print(f"... more than {a.limit}: narrow the pattern or raise --limit")
            break
    if not hits:
        print("no footprints found")


def resolve_fp(ref, project=None):
    """LIB:NAME or a .kicad_mod path -> Path."""
    p = Path(ref)
    if p.suffix == ".kicad_mod" and p.exists():
        return p
    if ":" in ref:
        lib, name = ref.split(":", 1)
        for nick, path in klt.libraries("footprints", project):
            if nick == lib and (path / f"{name}.kicad_mod").exists():
                return path / f"{name}.kicad_mod"
    klt.die(f"footprint {ref} not found (use LIB:NAME as `find` prints it, or a .kicad_mod path)")


def bbox(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def graphic_points(node):
    pts = []
    for key in ("start", "end", "center", "mid"):
        k = kid(node, key)
        if k:
            pts.append((num(k[1]), num(k[2])))
    pk = kid(node, "pts")
    if pk:
        pts += [(num(x[1]), num(x[2])) for x in kids(pk, "xy")]
    return pts


def cmd_show(a):
    f = resolve_fp(a.ref, a.project)
    fp = sexpr(f.read_text(encoding="utf-8"))
    print(f"{f}")
    for key in ("descr", "tags"):
        k = kid(fp, key)
        print(f"{key}: {k[1] if k else '-'}")
    attr = kid(fp, "attr")
    print(f"attr: {' '.join(attr[1:]) if attr else '-'}")
    pads = kids(fp, "pad")
    if len(pads) > SHOW_PADS and not a.all:
        pad_summary(pads)
        pads = []
    else:
        print("pads (number type shape x y [rot] | size w h | drill | layers):")
    for p in pads:
        at = kid(p, "at")
        size = kid(p, "size")
        drill = kid(p, "drill")
        layers = kid(p, "layers")
        number = p[1] or '""'  # unnumbered: mechanical/NPTH
        print(f"  {number} {p[2]} {p[3]} {' '.join(at[1:])} | {' '.join(size[1:])} | "
              f"{' '.join(str(x) for x in drill[1:]) if drill else '-'} | {' '.join(layers[1:]) if layers else ''}")
    by_layer = {}
    for g in fp:
        if isinstance(g, list) and g and str(g[0]).startswith("fp_"):
            lay = kid(g, "layer")
            if lay:
                by_layer.setdefault(lay[1], []).extend(graphic_points(g))
    for lay in ("F.CrtYd", "F.Fab", "F.SilkS", "B.CrtYd"):
        if by_layer.get(lay):
            x0, y0, x1, y1 = bbox(by_layer[lay])
            print(f"{lay} extent: x {x0:g}..{x1:g}, y {y0:g}..{y1:g} ({x1 - x0:.2f} x {y1 - y0:.2f} mm)")
    for path, real, ok in model_status(f, a.project):
        print(f"model: {path}" + (f" -> {real} [{'ok' if ok else 'MISSING'}]" if path else " [MISSING]"))


def pad_summary(pads):
    """Grouped pad facts for large footprints: kinds, numbering, pitch, rows and columns."""
    numbers = {p[1] for p in pads if p[1]}
    print(f"pads: {len(pads)} ({len(numbers)} numbered; `show --all` lists them)")
    groups = {}
    for p in pads:
        drill = kid(p, "drill")
        key = (p[2], p[3], " ".join(kid(p, "size")[1:]), " ".join(str(x) for x in drill[1:]) if drill else "-",
               " ".join((kid(p, "layers") or ["", ""])[1:]))
        groups[key] = groups.get(key, 0) + 1
    for (typ, shape, size, drill, layers), n in sorted(groups.items(), key=lambda kv: -kv[1]):
        print(f"  {n} x {typ} {shape} | size {size} | drill {drill} | {layers}")
    xy = [(num(kid(p, "at")[1]), num(kid(p, "at")[2])) for p in pads]
    for axis, vals in (("x", sorted({round(x, 4) for x, _ in xy})), ("y", sorted({round(y, 4) for _, y in xy}))):
        steps = sorted({round(b - a, 4) for a, b in zip(vals, vals[1:])})
        print(f"  {axis}: {len(vals)} positions {vals[0]:g}..{vals[-1]:g}, steps {' '.join(f'{d:g}' for d in steps[:6])}")
    letters = sorted({re.sub(r"\d+$", "", n) for n in numbers})
    if len(letters) > 1:
        print(f"  rows: {' '.join(letters)}")


def model_status(f, project=None, lib_dir=None):
    """[(model path as written, resolved path, file exists)]; [(None, None, False)] if no model.
    ${KIPRJMOD} without --project: the folder holding the .pretty (lib_dir, else the file's)."""
    vars = klt.path_vars(project)
    vars.setdefault("KIPRJMOD", str((lib_dir or f.parent).parent))
    return model_status_text(f.read_text(encoding="utf-8"), vars)


def model_status_text(text, vars):
    out = []
    for m in kids(sexpr(text), "model"):
        real = Path(klt.expand(m[1], vars))
        out.append((m[1], real, "${" not in str(real) and real.is_file()))
    return out or [(None, None, False)]


def cmd_models(a):
    """Search 3D model files: the official dir and every ${*3DMODEL*} dir KiCad knows."""
    rx = re.compile(a.pattern, re.I)
    roots = {k: Path(v) for k, v in klt.path_vars(a.project).items() if "3DMODEL" in k and Path(v).is_dir()}
    hits = 0
    for var, root in sorted(roots.items()):
        for f in sorted(root.rglob("*")):
            if f.suffix.lower() in (".step", ".stp", ".wrl") and rx.search(f.stem):
                print(f"${{{var}}}/{f.relative_to(root).as_posix()}")
                hits += 1
                if hits >= a.limit:
                    print(f"... more than {a.limit}: narrow the pattern")
                    return
    if not hits:
        print(f"no models found in {', '.join(f'${{{k}}}' for k in roots) or 'no model dirs'}")


# ---------- gen / copy ----------

MODEL_BLOCK = ('\t(model "{}"\n\t\t(offset\n\t\t\t(xyz 0 0 0)\n\t\t)\n\t\t(scale\n\t\t\t(xyz 1 1 1)\n'
               '\t\t)\n\t\t(rotate\n\t\t\t(xyz 0 0 0)\n\t\t)\n\t)\n')


def set_model(text, model, name):
    """Point the (first) 3D model at `model` ({name} = footprint name); add a model if there is none."""
    path = model.replace("{name}", name)
    if '(model "' in text:
        return re.sub(r'\(model "[^"]*"', lambda m: '(model "' + path + '"', text, count=1)
    end = text.rstrip().rfind(")")
    return text[:end] + MODEL_BLOCK.format(path) + text[end:]


# Keys of a `box` spec that the official generator lacks; fp.py removes them from the spec it
# passes on and applies them to the result.
BOX_EXTRA = re.compile(r"^[ \t]+(pad_shape|model_rotate)[ \t]*:[ \t]*(.+?)[ \t]*(?:#.*)?$")


def split_box_extras(spec):
    """(spec without the extra keys, {footprint name: {key: value}})."""
    extras, name, lines = {}, None, []
    for ln in spec.splitlines(keepends=True):
        top = re.match(r"^([^\s#][^:]*):", ln)
        if top:
            name = top.group(1).strip().strip("'\"")
        m = BOX_EXTRA.match(ln)
        if m and name:
            extras.setdefault(name, {})[m.group(1)] = m.group(2)
            continue
        lines.append(ln)
    return "".join(lines), extras


def circle_pads(t):
    """Square SMD roundrect pads -> circle (datasheet lands drawn as circles)."""
    def one(m):
        w, h = m.group(3), m.group(4)
        if float(w) != float(h):
            return m.group(0)
        body = re.sub(r"\n\t+\(roundrect_rratio [^)]*\)", "", m.group(0))
        return body.replace(" smd roundrect", " smd circle", 1)
    return re.sub(r'\(pad "([^"]*)" smd roundrect\n(\t+\(at [^)]*\)\n)\t+\(size ([\d.]+) ([\d.]+)\)'
                  r'(?:.|\n)*?\n\t\)', one, t)


def roundrect_pads(t, ratio=0.25):
    """Rectangular SMD pads -> roundrect (team rule: rounded-rectangle pads)."""
    def one(m):
        return m.group(1) + " smd roundrect" + m.group(2) + f"\n\t\t(roundrect_rratio {ratio})" + m.group(3)
    return re.sub(r'(\(pad "[^"]*") smd rect(\n(?:\t\t[^\n]*\n)*?\t\t\(layers [^\n]*\))(\n)', one, t)


def set_model_rotate(t, xyz):
    vals = [v.strip() for v in xyz.strip("[] ").split(",")]
    if len(vals) != 3:
        klt.die(f"model_rotate needs [x, y, z], got {xyz}")
    i = t.find("(model ")
    j = t.find("(rotate", i)
    if i < 0 or j < 0:
        return t
    return t[:j] + re.sub(r"\(xyz [^)]*\)", f"(xyz {' '.join(vals)})", t[j:], count=1)


def fab_chamfer_to_pin1(t):
    """The box generator always cuts the top-left F.Fab corner; move the cut to pin 1's corner."""
    pad = re.search(r'\(pad "1" [^\n]*\n\t+\(at (-?[\d.]+) (-?[\d.]+)', t)
    if not pad:
        return t
    px, py = float(pad.group(1)), float(pad.group(2))
    for m in re.finditer(r"\(fp_poly\n\t+\(pts\n((?:\t+\(xy [^)]*\)\n){5})(?:.|\n)*?\(layer \"F\.Fab\"\)", t):
        pts = [tuple(map(float, xy.split())) for xy in re.findall(r"\(xy ([^)]*)\)", m.group(1))]
        xs, ys = [x for x, _ in pts], [y for _, y in pts]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        right, bottom = px > cx, py > cy
        if not right and not bottom:
            return t  # pin 1 top-left: the generator's cut is right
        c = round(abs(pts[0][0] - x0), 6) or round(abs(pts[-1][1] - y0), 6)
        cornx, corny = (x1 if right else x0), (y1 if bottom else y0)
        sx, sy = (-1 if right else 1), (-1 if bottom else 1)
        # walk the rectangle from the cut corner, as the generator does
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        k = ring.index((cornx, corny))
        ring = ring[k:] + ring[:k]
        a, b = ring[1], ring[3]
        p_first = (cornx + sx * c, corny) if a[1] == corny else (cornx, corny + sy * c)
        p_last = (cornx, corny + sy * c) if a[1] == corny else (cornx + sx * c, corny)
        new = [p_first, ring[1], ring[2], ring[3], p_last]
        ind = re.match(r"\t+", m.group(1)).group(0)
        f = lambda v: f"{v:.6f}".rstrip("0").rstrip(".") if v else "0"
        block = "".join(f"{ind}(xy {f(x)} {f(y)})\n" for x, y in new)
        return t[:m.start(1)] + block + t[m.end(1):]
    return t


def postprocess(path, lib_dirs, model, family=None, extras=None):
    t = path.read_text(encoding="utf-8")
    t = set_model(t, model, path.stem)
    if family == "box":
        t = fab_chamfer_to_pin1(t)
        ex = (extras or {}).get(path.stem, {})
        if ex.get("pad_shape") == "circle":
            t = circle_pads(t)
        elif ex.get("pad_shape"):
            klt.die(f"pad_shape: only 'circle' is supported, got {ex['pad_shape']}")
        if ex.get("model_rotate"):
            t = set_model_rotate(t, ex["model_rotate"])

    def fix_tags(m):  # the generator adds the library nickname to the tags
        words = [w for w in m.group(1).split() if w not in lib_dirs]
        return '(tags "' + " ".join(words) + '"'
    t = re.sub(r'\(tags "([^"]*)"', fix_tags, t, count=1)
    path.write_text(t, encoding="utf-8")


def cmd_gen(a):
    klt.require_klt(venv=True, cad=a.with_3d)
    gen, lib_key = FAMILIES[a.family]
    if a.with_3d and a.family == "box":
        klt.die("--3d: the box generator makes no models")
    spec = Path(a.spec).read_text(encoding="utf-8")
    extras = {}
    if a.family == "box":
        spec, extras = split_box_extras(spec)
    if re.search(r"^default_parameters\s*:", spec, re.M):
        klt.die("remove default_parameters from the spec: the script sets the library itself")
    stamp = f"_foragents_{int(time.time() * 1000)}"
    data_dir = klt.KLT / "data" / gen
    if not data_dir.is_dir():
        klt.die(f"no data dir {data_dir}: kicad-library-tools layout changed")
    tmp_yaml = data_dir / f"{stamp}.yaml"
    head = f"default_parameters:\n  {lib_key}: '{a.lib}'\n" if lib_key else ""
    out = klt.OUT / f"gen{stamp}"
    out.mkdir(parents=True)
    try:
        tmp_yaml.write_text(head + spec, encoding="utf-8")
        r = subprocess.run([str(klt.venv_python()), "src/generators/generate.py", "-v", "-g", gen,
                            "-c", f"*{stamp}*", "-f", str(out / "fp"), "-j", "1"]
                           + (["-m", str(out / "3d")] if a.with_3d else []),
                           cwd=klt.KLT, capture_output=True, text=True)
    finally:
        tmp_yaml.unlink(missing_ok=True)
    made = sorted(out.rglob("*.kicad_mod"))
    log = r.stdout + r.stderr
    if r.returncode or not made or "Generation failed" in log:
        errs = [ln for ln in log.splitlines() if re.search(r"Error|exception|Traceback|WARNING", ln, re.I)]
        print("\n".join(errs[-25:]) or log[-3000:])
        shutil.rmtree(out, ignore_errors=True)
        klt.die("generation failed (see above); fix the spec", 1)
    for ln in log.splitlines():  # generator warnings about the spec are worth reading
        if re.search(r"warn", ln, re.I):
            print(ln)
    dest_dir = klt.OUT / f"{a.lib}.pretty"
    dest_dir.mkdir(parents=True, exist_ok=True)
    lib_dirs = {p.parent.name[: -len(".pretty")] for p in made} | {a.lib}
    for f in made:
        postprocess(f, lib_dirs, a.model, a.family, extras)
        dest = dest_dir / f.name
        shutil.move(str(f), dest)
        print(dest)
    if a.with_3d:
        steps = sorted(out.rglob("*.step"))
        if not steps:
            print("WARNING: no 3D model made: the spec lacks 3D data (see references/generator-specs.md)")
        models = klt.OUT / "models"
        models.mkdir(parents=True, exist_ok=True)
        for st in steps:
            shutil.move(str(st), models / st.name)
            print(models / st.name)
    shutil.rmtree(out, ignore_errors=True)


def cmd_copy(a):
    """Copy an existing FP (official or any library) into <data>/kicad-lib/<lib>.pretty/ with a model."""
    src = resolve_fp(a.ref, a.project)
    name = a.name or src.stem
    t = src.read_text(encoding="utf-8")
    if name != src.stem:
        t = t.replace(f'(footprint "{src.stem}"', f'(footprint "{name}"', 1)
    dest_dir = klt.OUT / f"{a.lib}.pretty"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{name}.kicad_mod"
    t = set_model(t, a.model, name)
    if not a.keep_pads:
        t = roundrect_pads(t)
    dest.write_text(t, encoding="utf-8")
    print(dest)


# ---------- check ----------

POINT = re.compile(r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*([-\d.Ee+]+)\s*,\s*([-\d.Ee+]+)\s*,\s*([-\d.Ee+]+)\s*\)")


def model_extent(f, real):
    """Approximate extent of the STEP model as placed in the FP, FP coordinates (y down), mm:
    bbox of all CARTESIAN_POINTs (control points included; assemblies with moved parts mislead)
    after the FP's scale, rotation and offset. None for non-STEP or unreadable files."""
    if real.suffix.lower() not in (".step", ".stp"):
        return None
    try:
        text = real.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    unit = 25.4 if "SI_UNIT(.MILLI.,.METRE.)" not in text.replace(" ", "") and "INCH" in text.upper() else 1.0
    pts = [tuple(float(v) * unit for v in m.groups()) for m in POINT.finditer(text)]
    if not pts:
        return None
    model = kid(sexpr(f.read_text(encoding="utf-8")), "model")

    def xyz(key, default):
        k = kid(model, key) if model else None
        k = kid(k, "xyz") if k else None
        return [float(v) for v in k[1:4]] if k else default
    sc, off, rot = xyz("scale", [1, 1, 1]), xyz("offset", [0, 0, 0]), xyz("rotate", [0, 0, 0])
    out = [place_point(p, sc, rot, off) for p in pts]
    xs, ys, zs = zip(*out)
    return min(xs), min(ys), max(xs), max(ys), min(zs), max(zs)


def place_point(p, sc, rot, off):
    """Model point -> FP coordinates (y down) as KiCad places it: scale, then turn by -rx about X,
    -ry about Y, -rz about Z (the file's angles, negated; the 3D dialog shows them negated), then offset."""
    x, y, z = p[0] * sc[0], p[1] * sc[1], p[2] * sc[2]
    a = math.radians(-rot[0])
    y, z = y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)
    a = math.radians(-rot[1])
    x, z = x * math.cos(a) + z * math.sin(a), -x * math.sin(a) + z * math.cos(a)
    a = math.radians(-rot[2])
    x, y = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
    return x + off[0], -(y + off[1]), z + off[2]  # model y up -> FP y down


def layer_extents(f):
    by = {}
    for g in sexpr(f.read_text(encoding="utf-8")):
        if isinstance(g, list) and g and str(g[0]).startswith("fp_"):
            lay = kid(g, "layer")
            if lay:
                by.setdefault(lay[1], []).extend(graphic_points(g))
    return {k: bbox(v) for k, v in by.items() if v}


def report_model_fit(f, real):
    """Print the model extent against F.Fab / F.SilkS / F.CrtYd; return True if something needs a look."""
    ext = model_extent(f, real)
    if not ext:
        print("model fit: extent unknown (not a readable STEP): check the 3D renders")
        return False
    x0, y0, x1, y1, z0, z1 = ext
    lay = layer_extents(f)
    print(f"model extent: x {x0:.2f}..{x1:.2f}, y {y0:.2f}..{y1:.2f} ({x1 - x0:.2f} x {y1 - y0:.2f} mm), "
          f"z {z0:.2f}..{z1:.2f}")
    flags = []
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    for name in ("F.Fab", "F.SilkS", "F.CrtYd"):
        if name in lay:
            a0, b0, a1, b1 = lay[name]
            print(f"  {name}: {a1 - a0:.2f} x {b1 - b0:.2f} mm, centre ({(a0 + a1) / 2:+.2f}, {(b0 + b1) / 2:+.2f}); "
                  f"model {x1 - x0 - (a1 - a0):+.2f} x {y1 - y0 - (b1 - b0):+.2f} mm")
    if "F.Fab" in lay:
        a0, b0, a1, b1 = lay["F.Fab"]
        if abs(cx - (a0 + a1) / 2) > 0.1 or abs(cy - (b0 + b1) / 2) > 0.1:
            flags.append(f"model centre ({cx:+.2f}, {cy:+.2f}) is off the F.Fab centre: offset or rotation")
        if (x1 - x0) < (a1 - a0) - 0.1 or (y1 - y0) < (b1 - b0) - 0.1:
            flags.append("model smaller than F.Fab: wrong model or F.Fab")
    if "F.CrtYd" in lay:
        a0, b0, a1, b1 = lay["F.CrtYd"]
        if x0 < a0 - 0.05 or y0 < b0 - 0.05 or x1 > a1 + 0.05 or y1 > b1 + 0.05:
            flags.append("model sticks out of the courtyard")
    if z0 < -0.05:
        holes = "(drill" in f.read_text(encoding="utf-8")
        flags.append(f"model goes {-z0:.2f} mm below the board surface "
                     + ("(pins or pegs through the board: fine; the body itself must not)" if holes else "(z offset?)"))
    for fl in flags:
        print(f"  CHECK: {fl}")
    return bool(flags)


BOARD_LAYERS = ('(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (1 "F.Mask" user) (13 "F.Paste" user) '
                '(5 "F.SilkS" user "F.Silkscreen") (25 "Edge.Cuts" user))')
XRAY_OPACITY = 0.35  # model opacity in the "xray" view: leads and balls show through the body


def render_3d(f, png, view="iso"):
    """3D render of the FP alone on a small board (courtyard + 1 mm) with copper, mask and silk.
    view: iso | top | xray (top view, raytraced, model see-through: leads and balls over the pads).
    Returns png or None."""
    text = f.read_text(encoding="utf-8")
    # the temp board's project dir is not the library's: resolve ${KIPRJMOD} as model_status does
    text = text.replace("${KIPRJMOD}", f.resolve().parent.parent.as_posix())
    if view == "xray":
        text = re.sub(r'(\(model "[^"]*")', rf"\1 (opacity {XRAY_OPACITY})", text, count=1)
    fp = sexpr(text)
    pts = [p for g in fp if isinstance(g, list) and g and str(g[0]).startswith("fp_")
           and (kid(g, "layer") or [None, None])[1] == "F.CrtYd" for p in graphic_points(g)]
    x0, y0, x1, y1 = bbox(pts) if pts else (-5, -5, 5, 5)
    body = re.sub(r'^\t\((version|generator|generator_version) [^\n]*\n', "", text, flags=re.M)
    body = body.replace('(footprint "', '(footprint "fp:', 1)
    edge = (f'(gr_rect (start {x0 - 1:g} {y0 - 1:g}) (end {x1 + 1:g} {y1 + 1:g}) '
            '(stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts"))\n')
    board = ('(kicad_pcb (version 20260206) (generator "foragents") (generator_version "10.0")\n'
             '(general (thickness 1.6))\n' + BOARD_LAYERS + '\n' + body + edge + ")\n")
    work = png.parent / "_3d"
    work.mkdir(exist_ok=True)
    try:
        pcb = work / f"{f.stem}.kicad_pcb"
        pcb.write_text(board, encoding="utf-8")
        args = {"iso": ["--rotate", "-45,0,45", "--perspective", "-w", "900", "-h", "700"],
                "top": ["-w", "900", "-h", "700"],
                "xray": ["--quality", "high", "-w", "1400", "-h", "1400"]}[view]  # options must not repeat
        code, outp = klt.run_cli(["pcb", "render", *klt.cli_vars(), "--side", "top", *args,
                                  "--background", "opaque", "-o", str(png), str(pcb)])
        return png if code == 0 and png.exists() else None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def render_cropped(f, svg, png, width=900, margin=0.2):
    """PNG framed on the courtyard: a long Value text on F.Fab otherwise shrinks small parts
    to a few pixels. kicad-cli gives every layer export of one footprint the same page, so the
    courtyard-only export locates the frame. Needs rsvg-convert + magick; None -> caller falls back."""
    if not (shutil.which("rsvg-convert") and shutil.which("magick")):
        return None
    crt_dir = svg.parent / "_crtyd"
    crt_dir.mkdir(exist_ok=True)
    try:
        code, _ = klt.run_cli(["fp", "export", "svg", "--fp", f.stem, "-l", "F.CrtYd",
                               "-o", str(crt_dir), str(f.parent.resolve())])
        crt_svg, crt_png, big = crt_dir / svg.name, crt_dir / "crt.png", crt_dir / "big.png"
        if code or not crt_svg.exists():
            return None
        W = 6000
        for s, p in ((crt_svg, crt_png), (svg, big)):
            if subprocess.run(["rsvg-convert", "-w", str(W), "-b", "white", str(s), "-o", str(p)],
                              capture_output=True).returncode:
                return None
        r = subprocess.run(["magick", str(crt_png), "-format", "%@ %w %h", "info:"],
                           capture_output=True, text=True)
        m = re.fullmatch(r"(\d+)x(\d+)\+(\d+)\+(\d+) (\d+) (\d+)", r.stdout.strip())
        if r.returncode or not m:
            return None  # no courtyard drawn
        w, h, x, y, pw, ph = map(int, m.groups())
        dx, dy = int(w * margin), int(h * margin)
        x0, y0 = max(0, x - dx), max(0, y - dy)
        x1, y1 = min(pw, x + w + dx), min(ph, y + h + dy)
        geom = f"{x1 - x0}x{y1 - y0}+{x0}+{y0}"
        ok = subprocess.run(["magick", str(big), "-crop", geom, "+repage", "-resize", f"{width}x{width}",
                             str(png)], capture_output=True).returncode == 0
        return png if ok else None
    finally:
        shutil.rmtree(crt_dir, ignore_errors=True)


def cmd_check(a):
    klt.require_klt()
    files = []
    for x in a.files:
        p = Path(x)
        files += sorted(p.glob("*.kicad_mod")) if p.is_dir() else [p]
    for f in files:
        if f.suffix != ".kicad_mod" or not f.exists():
            klt.die(f"{f}: not a .kicad_mod file")
        if f.parent.suffix != ".pretty":
            klt.die(f"{f}: must be inside a <lib>.pretty directory (kicad-cli renders by library)")
    checker = klt.KLT / "library_utils/klc-check/check_footprint.py"
    worst = 0
    render = klt.OUT / "render"
    render.mkdir(parents=True, exist_ok=True)
    for f in files:
        # -E -s: no user site/env; the checker imports its sibling modules
        r = subprocess.run([sys.executable, "-E", "-s", str(checker), "-vv", "--nocolor", str(f.resolve())],
                           cwd=klt.OUT, capture_output=True, text=True)
        print((r.stdout + r.stderr).rstrip())
        worst = max(worst, 1 if r.returncode else 0)
        for path, real, ok in model_status(f):
            if not ok:  # every FP needs a 3D model (SKILL.md)
                print(f"3D MODEL MISSING: {path or 'no model in the footprint'}" + (f" ({real})" if real else ""))
                worst = 1
            elif report_model_fit(f, real):
                worst = 1
        if a.no_render:
            continue
        code, outp = klt.run_cli(["fp", "export", "svg", "--fp", f.stem, "-l", a.layers,
                                  "-o", str(render), str(f.parent.resolve())])
        svg = render / f"{f.stem}.svg"
        if code or not svg.exists():
            print(f"render failed: {outp.strip()}")
            worst = max(worst, 1)
            continue
        png = render_cropped(f, svg, render / f"{f.stem}.png") or klt.svg_to_png(svg, render / f"{f.stem}.png")
        if png:
            svg.unlink()  # keep one image per view
        print(f"render: {png or svg}{'' if png else ' (no rsvg-convert/magick: SVG only)'}")
        for view, suffix in (("iso", "_3d"), ("top", "_3d_top"), ("xray", "_3d_xray")):
            png3d = render_3d(f, render / f"{f.stem}{suffix}.png", view)
            print(f"render 3D {view}: {png3d or 'failed'}")
    sys.exit(worst)


# ---------- install ----------

def cmd_install(a):
    src, dest_dir = Path(a.file), Path(a.to)
    if src.suffix != ".kicad_mod" or not src.exists():
        klt.die(f"{src}: not a .kicad_mod file")
    if dest_dir.suffix != ".pretty" or not dest_dir.is_dir():
        klt.die(f"{dest_dir}: not an existing <lib>.pretty directory")
    dest = dest_dir / src.name
    if dest.exists() and not a.force:
        klt.die(f"{dest} exists; --force only after the user agreed to replace it")
    text = src.read_text(encoding="utf-8")
    if a.model:
        text = set_model(text, a.model, src.stem)
    model_dest = None
    if a.model_file:
        mf = Path(a.model_file)
        if not mf.is_file():
            klt.die(f"{mf}: no such model file")
        vars = klt.path_vars(None)
        vars.setdefault("KIPRJMOD", str(dest_dir.parent))
        path, model_dest, _ = model_status_text(text, vars)[0]
        if not path or "${" in str(model_dest):
            klt.die(f"model path {path} of the footprint does not resolve to a file path: set it first (copy --model)")
        official = klt.official_dir("3dmodels")
        if official and official.resolve() in model_dest.resolve().parents:
            klt.die("the model path points into the official library: never write there")
        if model_dest.exists() and not a.force:
            klt.die(f"{model_dest} exists; --force only after the user agreed to replace it")
    dest.write_text(text, encoding="utf-8")
    print(dest)
    if model_dest:
        model_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mf, model_dest)
        print(model_dest)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find", help="search footprint names (regex, case-insensitive)")
    f.add_argument("pattern")
    f.add_argument("--pads", type=int, help="exact number of distinct pad numbers")
    f.add_argument("--lib", help="library nickname glob, e.g. 'Package_*'")
    f.add_argument("--project", help="KiCad project dir: include its fp-lib-table")
    f.add_argument("--limit", type=int, default=40)
    s = sub.add_parser("show", help="pads, extents and model of one footprint")
    s.add_argument("ref", help="LIB:NAME or path to .kicad_mod")
    s.add_argument("--all", action="store_true", help=f"list every pad even above {SHOW_PADS}")
    s.add_argument("--project")
    g = sub.add_parser("gen", help="run an official generator on a YAML spec")
    g.add_argument("family", choices=FAMILIES)
    g.add_argument("spec", help="YAML spec file (see references/generator-specs.md)")
    g.add_argument("--lib", required=True, help="nickname of the target library (ask the owner)")
    g.add_argument("--model", required=True,
                   help="3D model path, {name} = footprint name, e.g. '${MY_3DMODEL_DIR}/{name}.step'")
    g.add_argument("--3d", dest="with_3d", action="store_true",
                   help="also make the STEP model (official CadQuery generator) into <data>/kicad-lib/models/")
    cp = sub.add_parser("copy", help="copy an existing footprint into the output dir and set its 3D model")
    cp.add_argument("ref", help="LIB:NAME or path to .kicad_mod")
    cp.add_argument("--lib", required=True, help="nickname of the target library (ask the owner)")
    cp.add_argument("--model", required=True, help="3D model path, {name} = footprint name")
    cp.add_argument("--name", help="new footprint name (default: same)")
    cp.add_argument("--keep-pads", action="store_true", help="keep rectangular pads (default: make them roundrect)")
    cp.add_argument("--project")
    mo = sub.add_parser("models", help="search 3D model files (regex on the file name)")
    mo.add_argument("pattern")
    mo.add_argument("--project")
    mo.add_argument("--limit", type=int, default=40)
    c = sub.add_parser("check", help="KLC check + render PNG")
    c.add_argument("files", nargs="+", help=".kicad_mod files or .pretty dirs")
    c.add_argument("--layers", default=RENDER_LAYERS)
    c.add_argument("--no-render", action="store_true")
    i = sub.add_parser("install", help="copy a footprint into a .pretty library")
    i.add_argument("file")
    i.add_argument("--to", required=True, help="target <lib>.pretty directory")
    i.add_argument("--model", help="set the 3D model path of the installed copy, {name} = footprint name, "
                   "e.g. '${MY_3DMODEL_DIR}/{name}.step' (checked with an absolute <data> path before)")
    i.add_argument("--model-file", help="also copy this STEP to the footprint's model path")
    i.add_argument("--force", action="store_true", help="overwrite an existing footprint or model")
    a = ap.parse_args()
    {"find": cmd_find, "show": cmd_show, "models": cmd_models, "gen": cmd_gen, "copy": cmd_copy,
     "check": cmd_check, "install": cmd_install}[a.cmd](a)


if __name__ == "__main__":
    main()

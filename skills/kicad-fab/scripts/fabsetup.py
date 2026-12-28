#!/usr/bin/env python3
"""Fabrication setup of a KiCad project: stackup, net classes, trace impedance, design rules overview.

Works on any KiCad project (any file names, any fab). Reads by default; `set-stackup`, `set-class`,
`set-profile`, `set-rules` and `set-rule` print what they would do and write only with --write. No network. Lengths in mm.
Exit codes: 0 done, 1 not reachable / would fail, 2 wrong input, 4 the project is open in KiCad.
"""
import argparse
import copy
import functools
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "impedance"))
import solver  # noqa: E402

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3] / "shared")]
from kicad_files import block, open_locks  # noqa: E402
from script_runtime import write_atomic  # noqa: E402 (also takes --data=<dir> out of argv)

DB = Path(__file__).resolve().parent / "impedance" / "jlc_stackups.json"
DRU = Path(__file__).resolve().parent / "jlcpcb.kicad_dru"
MIL = 0.0254
OZ_MM = 0.035
MASK_MM = 0.01
DEFAULT_CLEARANCE = 0.127  # gap of a ground pour when no project gives one
INNER_POUR = 0.2  # least gap of a ground pour to tracks on inner layers, mm (JLCPCB recommendation; zones of kicad-project)
DEFAULT_TRACK = 0.127  # thinnest track when Board Setup has no minimum
GAP_MAX = 0.4  # wider pairs are no longer coupled: then the pair keeps this gap and is reported
LOSS_TANGENT = 0.02  # generic FR4: the fab's data has none


class Fail(Exception):
    def __init__(self, text, code=2):
        super().__init__(text)
        self.code = code


# ---------- S-expressions: positions only, so that edits leave the rest of the file untouched

def number(text, key):
    m = re.search(r"\(" + key + r"\s+([-\d.eE]+)", text)
    return float(m.group(1)) if m else None


def string(text, key):
    m = re.search(r"\(" + key + r'\s+"([^"]*)"', text)
    return m.group(1) if m else None


def copper_names(text):
    found = block(text, "layers")
    if not found:
        raise Fail("no (layers …) in the board file: open and save it in KiCad 10 once")
    a, b = found
    names = re.findall(r'\(\d+\s+"([^"]+\.Cu)"', text[a:b])
    return sorted(names, key=lambda n: (n == "B.Cu", n != "F.Cu", int(re.sub(r"\D", "", n) or 0)))


def read_stackup(text):
    """[{kind: cu|core|prepreg, name, t (mm), er, material}] from top to bottom; None: not set in Board Setup."""
    s = block(text, "setup")
    st = block(text[s[0]:s[1]], "stackup") if s else None
    if not st:
        return None
    body, out, pos = text[s[0]:s[1]][st[0]:st[1]], [], 1
    while (b := block(body, "layer", pos)):
        t, pos = body[b[0]:b[1]], b[1]
        name, kind = re.match(r'\(layer\s+"([^"]*)"', t).group(1), string(t, "type") or ""
        if kind == "copper":
            out.append(dict(kind="cu", name=name, t=number(t, "thickness") or OZ_MM))
        elif kind in ("core", "prepreg"):
            for sub in re.split(r"\baddsublayer\b", t):
                h, er = number(sub, "thickness"), number(sub, "epsilon_r")
                if h is None or er is None:
                    raise Fail(f"stackup layer '{name}' has no thickness or epsilon_r: set them in Board Setup")
                out.append(dict(kind=kind, name=name, t=h, er=er, material=string(sub, "material") or ""))
    return out if any(x["kind"] == "cu" for x in out) else None


# ---------- JLCPCB stackups

def db():
    return json.loads(DB.read_text(encoding="utf-8"))


def jlc_stack(code, outer=None, inner=None):
    d = db()
    hits = [s for s in d["stackups"] if s["code"].lower() == code.lower()
            and outer in (None, s["outer_oz"]) and inner in (None, s["inner_oz"])]
    if not hits:
        raise Fail(f"no JLCPCB stackup '{code}' with this copper: see `stackups`")
    variants = {json.dumps(s["stack"]) for s in hits}
    if len(variants) > 1:
        raise Fail(f"'{code}' has {len(variants)} variants, choose with --outer-oz/--inner-oz: " + "; ".join(
            f"outer {s['outer_oz']:g} inner {s['inner_oz']:g} oz, {s['thickness']:g} mm" for s in hits))
    s, out = hits[0], []
    n = s["layers"]
    for name, t in s["stack"]:
        if name == "cu":
            k = sum(x["kind"] == "cu" for x in out)
            out.append(dict(kind="cu", name="F.Cu" if not k else "B.Cu" if k == n - 1 else f"In{k}.Cu", t=t))
        else:
            kind = "core" if " core " in name or " bare " in name else "prepreg"
            out.append(dict(kind=kind, name="", t=t, er=d["materials"][name], material=name))
    return s, out


def trace_settings(outer, copper_mm):
    """Finished thickness, etch and mask of the JLCPCB table entry nearest to the copper of the stackup."""
    rows = [r for r in db()["trace"] if r["side"] == ("outer" if outer else "inner")]
    # equal weight twice (1 oz from a 1/3 or 1/2 oz foil): the calculator's default is the 1/2 oz one
    row = min(rows, key=lambda r: (round(abs(r["oz"] * OZ_MM - copper_mm), 3), r["base_oz"] != 0.5))
    return row, abs(row["oz"] * OZ_MM - copper_mm) > 0.012


# ---------- impedance

def geometry(stack, layer, refs=None):
    """Solver layers of a trace on `layer`: below/above [(mil, er)] seen from its copper base, outer or not."""
    cu = [i for i, x in enumerate(stack) if x["kind"] == "cu"]
    names = [stack[i]["name"] for i in cu]
    if layer not in names:
        raise Fail(f"no copper layer '{layer}' in the stackup: {', '.join(names)}")
    me = names.index(layer)
    outer = me in (0, len(names) - 1)
    for r in refs or []:
        if r not in names or r == layer:
            raise Fail(f"reference layer '{r}': choose from {', '.join(n for n in names if n != layer)}")

    def side(step):
        """Dielectrics from the trace to its reference plane on one side; crossed copper counts as dielectric."""
        near = me + step
        want = [names.index(r) for r in refs or [] if (names.index(r) - me) * step > 0]
        if len(want) > 1:
            raise Fail("two reference layers on the same side of the trace")
        if not 0 <= near < len(names) or (refs and not want):
            return None
        end, out, i = cu[want[0] if want else near], [], cu[me] + step
        while i != end:
            x = stack[i]
            er = x.get("er") or next(stack[j]["er"] for j in (i - step, i + step) if "er" in stack[j])
            out.append([x["t"] / MIL, er, x["kind"]])
            i += step
        return out

    up, down = side(-1), side(1)
    if not up and not down:
        raise Fail("no reference plane")
    if outer:
        below, above = (down or up), None
    else:
        if not (up and down):
            raise Fail("an inner layer needs a reference on both sides: name both with --ref")
        # the trace stands on the core and is pressed into the prepreg, which then includes its copper
        below, above = (up, down) if up[0][2] == "core" and down[0][2] != "core" else (down, up)
        above[0][0] += stack[cu[me]]["t"] / MIL

    def merge(lay):
        out = []
        for t, er, _ in lay or []:
            if out and out[-1][1] == er:
                out[-1] = (out[-1][0] + t, er)
            else:
                out.append((t, er))
        return out
    return dict(below=merge(below[::-1]), above=merge(above), outer=outer, copper=stack[cu[me]]["t"])


def impedance(geo, trace, width, gap=None, coplanar=None, mask=True, etch=None):
    solver.ETCH = trace["etch_mil"] if etch is None else etch / MIL
    solver.C1, solver.C2 = trace["mask_mil"][:2]
    if width / MIL <= solver.ETCH * 1.2:
        raise Fail(f"width {width:g} mm is not wider than the etch loss")
    return solver.z(width / MIL, 0, 0, s=gap and gap / MIL, d=coplanar and coplanar / MIL, t=trace["t_mil"],
                    below=geo["below"], above=geo["above"], mask=mask and geo["outer"], side=solver.C2)


def solve(f, target, lo, hi):
    """x in [lo, hi] with f(x) = target for a monotonic f; None if out of range (then the values at the ends).

    Each f is a field solution (0.1-0.4 s): false position over log x (impedance is nearly linear in it), Illinois variant.
    """
    a, b = math.log(lo), math.log(hi)
    fa, fb = f(lo) - target, f(hi) - target
    if fa * fb > 0:
        return None, (fa + target, fb + target)
    x, side = a, 0
    for _ in range(30):
        x = (a * fb - b * fa) / (fb - fa)
        fx = f(math.exp(x)) - target
        if abs(fx) < 0.02 or b - a < 1e-4:
            break
        if fx * fa > 0:
            a, fa, fb, side = x, fx, fb / (2 if side == 1 else 1), 1
        else:
            b, fb, fa, side = x, fx, fa / (2 if side == -1 else 1), -1
    return math.exp(x), None


def pair(f, target, track, clearance):
    """(width, gap, ohm, reached): the smallest gap first; if the track would be too thin, the thinnest track, wider gap."""
    width, _ = solve(lambda w: f(w, clearance), target, track, 1.0)
    gap = clearance
    if width is None:
        width = track
        gap, _ = solve(lambda g: f(track, g), target, clearance, GAP_MAX)
    if gap is None:
        gap = GAP_MAX if f(track, GAP_MAX) < target else clearance
    width, gap = round(width, 3), round(gap, 3)
    z = f(width, gap)
    return width, gap, z, abs(z / target - 1) < 0.02


def pour_gap(clearance, outer):
    """Gap of a ground pour beside a track: the class clearance, on inner layers at least INNER_POUR."""
    return clearance if outer else max(clearance, INNER_POUR)


def layer_solvers(stack, clearance, coplanar=None):
    """[(layers, f(width, gap) -> ohm)] for layers of the same build, outer first; True when copper has no trace data.

    Ground copper beside: at `pour_gap`, or at `coplanar` on every layer.
    """
    groups, guess = {}, False
    for name in [x["name"] for x in stack if x["kind"] == "cu"]:
        geo = geometry(stack, name)
        key = (not geo["outer"], geo["copper"], *sorted([tuple(geo["below"]), tuple(geo["above"])]))
        groups.setdefault(key, (geo, []))[1].append(name)
    out = []
    for key, (geo, names) in groups.items():
        trace, far = trace_settings(geo["outer"], geo["copper"])
        guess |= far
        near = coplanar or pour_gap(clearance, geo["outer"])
        # the ends of the search are the same for every target
        f = functools.lru_cache(maxsize=None)(
            lambda w, g=None, geo=geo, trace=trace, near=near: impedance(geo, trace, w, g, near))
        out.append((names, f, key[0]))
    return [x[:2] for x in sorted(out, key=lambda x: x[2])], guess


def layer_values(stack, solvers, target, track, clearance):
    """[(layer, layer above, layer below, width, gap, ohm, reached)]; clearance None: a single track, gap 0."""
    names = [x["name"] for x in stack if x["kind"] == "cu"]
    around = ["UNDEFINED", *names, "UNDEFINED"]  # KiCad's name for no layer
    out = []
    for layers, f in solvers:
        if clearance is None:
            width = round(solve(f, target, track, 3.0)[0] or track, 3)
            values = width, 0, f(width), abs(f(width) / target - 1) < 0.02
        else:
            values = pair(f, target, track, clearance)
        out += [(n, around[names.index(n)], around[names.index(n) + 2], *values) for n in layers]
    return out


def grouped(name, target, entries):
    """Table rows (name, target, layers, width, gap, ohm, reached): layers with equal values together."""
    rows = {}
    for layer, _, _, *values in entries:
        rows.setdefault(tuple(values), []).append(layer)
    return [(name, target, layers, *values) for values, layers in rows.items()]


def profiles_of(pro):
    return pro.get("tuning_profiles", {}).get("tuning_profiles_impedance_geometric") or []


def set_profile(pro, name, target, entries):
    """Tuning profile of a net class (format of KiCad 10.0: lengths in nm); the class itself gets the outer values."""
    c = next(x for x in pro["net_settings"]["classes"] if x["name"] == name)
    width, gap = entries[0][3:5]
    c.update({"diff_pair_width": width, "diff_pair_gap": gap} if gap else {"track_width": width})
    good = [e for e in entries if e[6]]
    if not good:
        return None
    block = pro.setdefault("tuning_profiles", {})
    block.setdefault("meta", {"version": 0})
    profiles = block["tuning_profiles_impedance_geometric"] = profiles_of(pro)
    # the user's own spelling and delays stay
    p = next((x for x in profiles if x["profile_name"].lower() in ((c.get("tuning_profile") or name).lower(), name.lower())), None)
    if p is None:
        p = {"profile_name": name, "enable_time_domain_tuning": False, "via_prop_delay": 0, "via_overrides": []}
        profiles.append(p)
    delay = {x["signal_layer"]: x["delay"] for x in p.get("layer_entries", [])}
    p.update(type=1 if gap else 0, target_impedance=float(target), layer_entries=[
        {"signal_layer": n, "top_reference_layer": up, "bottom_reference_layer": down, "width": round(w * 1e6),
         "diff_pair_gap": round(g * 1e6), "delay": delay.get(n, 0)} for n, up, down, w, g, *_ in good])
    c["tuning_profile"] = p["profile_name"]
    severities = pro["board"]["design_settings"].setdefault("rule_severities", {})
    if severities.get("tuning_profile_track_geometries", "ignore") == "ignore":
        severities["tuning_profile_track_geometries"] = "warning"  # not an error: pairs part at pads
    return p


# ---------- project files

def project(path):
    p = Path(path)
    if p.is_dir():
        found = sorted(p.glob("*.kicad_pro"))
        if len(found) != 1:
            main = [x for x in found if x.stem == "main"]
            if not main:
                raise Fail(f"{len(found)} .kicad_pro in {p}: name the file" + "".join(f"\n  {x.name}" for x in found))
            found = main
        p = found[0]
    p = p.with_suffix(".kicad_pro")
    if not p.exists():
        raise Fail(f"no {p}")
    return p


def refuse_open(pro):
    locks = open_locks(pro.parent, pro.stem)
    if locks:
        raise Fail(f"open in KiCad ({', '.join(locks)}): it would overwrite the edit. Save and close the project "
                   "first; after a crash, delete the lock file", 4)


def read_board(pro):
    pcb = pro.with_suffix(".kicad_pcb")
    if not pcb.exists():
        raise Fail(f"no board file {pcb}")
    with open(pcb, encoding="utf-8", newline="") as f:
        return pcb, f.read()


def read_pro(pro):
    d = json.loads(pro.read_text(encoding="utf-8"))
    if not isinstance(d, dict):
        raise Fail(f"{pro} is not a KiCad project file")
    return d


def write(path, text):
    write_atomic(path, text)


def fmt(v):
    return f"{round(v, 6):g}"


def stackup_text(stack, old=""):
    """The (stackup …) block: new copper and dielectrics; silkscreen, paste and mask layers (colour, material,
    thickness) and the settings after the layers are the old block's own text."""
    old = old.replace("\r\n", "\n")
    kept, pos = {}, 1
    while (b := block(old, "layer", pos)):
        pos = b[1]
        kept[re.match(r'\(layer\s+"([^"]*)"', old[b[0]:b[1]]).group(1)] = old[b[0]:b[1]]
    tail = [ln.strip() for ln in old[pos:old.rfind(")")].splitlines() if ln.strip()] if kept else []

    def layer(name, *items):
        return [f'\t\t\t(layer "{name}"', *(f"\t\t\t\t{x}" for x in items), "\t\t\t)"]

    def tech(name, *items):
        return [f"\t\t\t{kept[name]}"] if name in kept else layer(name, *items)

    def mask(name):
        t = number(kept.get(name, ""), "thickness")
        return MASK_MM if t is None else t
    top, bottom = mask("F.Mask"), mask("B.Mask")
    out = ["(stackup", *tech("F.SilkS", '(type "Top Silk Screen")'), *tech("F.Paste", '(type "Top Solder Paste")'),
           *tech("F.Mask", '(type "Top Solder Mask")', f"(thickness {fmt(top)})")]
    n, i = 0, 0
    while i < len(stack):
        x = stack[i]
        if x["kind"] == "cu":
            out += layer(x["name"], '(type "copper")', f"(thickness {fmt(x['t'])})")
            i += 1
            continue
        n += 1
        items, first = [f'(type "{x["kind"]}")'], True
        while i < len(stack) and stack[i]["kind"] != "cu":
            y = stack[i]
            items += ([] if first else ["addsublayer"]) + [
                f"(thickness {fmt(y['t'])})", f'(material "{y["material"]}")', f"(epsilon_r {fmt(y['er'])})",
                f"(loss_tangent {LOSS_TANGENT})"]
            first, i = False, i + 1
        out += layer(f"dielectric {n}", *items)
    out += tech("B.Mask", '(type "Bottom Solder Mask")', f"(thickness {fmt(bottom)})")
    out += tech("B.Paste", '(type "Bottom Solder Paste")') + tech("B.SilkS", '(type "Bottom Silk Screen")')
    out += [f"\t\t\t{x}" for x in tail or ['(copper_finish "None")', "(dielectric_constraints yes)"]]
    out.append("\t\t)")
    return "\n".join(out), sum(x["t"] for x in stack) + top + bottom


def with_stackup(text, stack):
    names = copper_names(text)
    if len(names) != sum(x["kind"] == "cu" for x in stack):
        raise Fail(f"the board has {len(names)} copper layers, the stackup {sum(x['kind'] == 'cu' for x in stack)}: "
                   "change the layer count in KiCad (Board Setup → Physical Stackup) first", 1)
    nl = "\r\n" if "\r\n" in text else "\n"
    s = block(text, "setup")
    if not s:
        raise Fail("no (setup …) in the board file: open and save it in KiCad 10 once")
    old = block(text[s[0]:s[1]], "stackup")
    new, total = stackup_text(stack, text[s[0]:s[1]][old[0]:old[1]] if old else "")
    new = new.replace("\n", nl)
    if old:
        text = text[:s[0] + old[0]] + new + text[s[0] + old[1]:]
    else:
        at = s[0] + len("(setup")
        text = text[:at] + f"{nl}\t\t" + new + text[at:]
    g = block(text, "general")
    if g:
        text = text[:g[0]] + re.sub(r"\(thickness [^)]*\)", f"(thickness {fmt(total)})", text[g[0]:g[1]], count=1) \
            + text[g[1]:]
    return text, total


# ---------- commands

def print_stack(stack):
    for x in stack:
        print(f"  {x['name'] or '':12} {x['kind']:8} {x['t']:.4f} mm" + (f"  er {x['er']:g}  {x['material']}"
                                                                        if "er" in x else ""))
    print(f"  total {sum(x['t'] for x in stack):.3f} mm without solder mask")


def rules_of(path):
    text = blank_comments(path.read_text(encoding="utf-8"))
    pos = 0
    while (b := block(text, "rule", pos)):
        r, pos = text[b[0]:b[1]], b[1]
        name = re.match(r'\(rule\s+(?:"([^"]*)"|(\S+))', r)
        cond = re.search(r'\(condition\s+"((?:[^"\\]|\\.)*)"', r)
        yield (name.group(1) or name.group(2), re.findall(r"\(constraint\s+(\w+)((?:\s*\((?:min|max|opt)[^)]*\))*)", r),
               cond.group(1) if cond else "", bool(block(r, "layer")))


def general_minimums(dru):
    """{constraint: (mm, rule name)} of the rules that apply to every track or via. KiCad: the last match wins."""
    out = {}
    for name, cons, cond, layer in rules_of(dru):
        rest = re.sub(r"[AB]\.Type\s*[!=]=\s*'\w+'|&&|\s", "", cond)
        types = re.findall(r"A\.Type\s*==\s*'(\w+)'", cond)
        if layer or rest or "B.Type ==" in cond and "'track'" not in cond.split("B.Type ==")[1]:
            continue  # nets, areas, pads: not for every net class
        for kind, limits in cons:
            m = re.search(r"\(min\s+([\d.]+)\s*(mm|mil|in|um)?", limits)
            key = {"track_width": "track", "clearance": "clearance", "via_diameter": "via", "hole_size": "drill"}.get(kind)
            obj = "track" if key in ("track", "clearance") else "via"
            if m and key and (types and types[0].lower() == obj or not types and key != "drill"):
                out[key] = (float(m[1]) * {"mil": MIL, "in": 25.4, "um": .001}.get(m[2], 1), name)
    return out


def class_clearances(dru):
    """{net class: mm} of clearance rules for one whole class that stand after the general one: the last match wins."""
    out, general = {}, general_minimums(dru).get("clearance", (0, ""))[1]
    for name, cons, cond, layer in rules_of(dru):
        if name == general:
            out = {}
        m = re.fullmatch(r"\s*A\.(?:NetClass\s*==\s*|hasNetclass\()'([^']+)'\)?\s*", cond)
        for kind, limits in cons:
            v = re.search(r"\(min\s+([\d.]+)\s*mm", limits)
            if m and v and kind == "clearance" and not layer:
                out[m[1]] = float(v[1])
    return out


def conflicts(classes, dru, setup):
    """Net class values that the design rules reject or silently replace."""
    mins, own = (general_minimums(dru), class_clearances(dru)) if dru else ({}, {})
    for key, field in (("track", "min_track_width"), ("clearance", "min_clearance"), ("via", "min_via_diameter"),
                       ("drill", "min_through_hole_diameter")):
        if (setup.get(field) or 0) > mins.get(key, (0,))[0]:
            mins[key] = (setup[field], f"Board Setup {field}")
    out = []
    for c in classes:
        for field, key in (("track_width", "track"), ("diff_pair_width", "track"), ("clearance", "clearance"),
                           ("diff_pair_gap", "clearance"), ("via_diameter", "via"), ("via_drill", "drill")):
            v, (low, rule) = c.get(field) or 0, mins.get(key, (0, ""))
            if v and v < low - 1e-6:
                out.append(f"{c['name']}: {field} {v:g} < {low:g} ({rule})")
        low, rule = mins.get("clearance", (0, ""))
        if rule and not rule.startswith("Board Setup") and (c.get("clearance") or 0) > max(low, own.get(c["name"], 0)) + 1e-6:
            out.append(f"{c['name']}: clearance {c['clearance']:g} has no effect between tracks: the custom rule "
                       f"'{rule}' ({low:g}) replaces net class clearances; remove that rule (the limit is in Board Setup) or add one for the class after it")
    return out


def class_clearance(d, c):
    return c.get("clearance") or next((x.get("clearance") for x in d["net_settings"]["classes"] if x["name"] == "Default"), 0) \
        or DEFAULT_CLEARANCE


def show_profiles(d, stack, coplanar):
    level = d["board"]["design_settings"].get("rule_severities", {}).get("tuning_profile_track_geometries", "ignore")
    print(f"tuning profiles (DRC: {level}), with ground copper beside at "
          + (f"{coplanar:g} mm:" if coplanar else f"the class clearance, inner layers at least {INNER_POUR:g} mm:"))
    for c in d["net_settings"]["classes"]:
        p = next((x for x in profiles_of(d) if x["profile_name"] == c.get("tuning_profile")), None)
        if p is None:
            if c.get("tuning_profile"):
                print(f"  {c['name']}: profile '{c['tuning_profile']}' does not exist")
            continue
        solvers, _ = layer_solvers(stack, class_clearance(d, c), coplanar)
        for e in p["layer_entries"]:
            f = next((f for names, f in solvers if e["signal_layer"] in names), None)
            w, g = e["width"] / 1e6, e["diff_pair_gap"] / 1e6
            if f is None or w < .05 or p["type"] == 1 and not g:
                print(f"  {c['name']} {e['signal_layer']}: no width or gap, or no such layer: not checked")
                continue
            z = f(w, g if p["type"] == 1 else None)
            off = abs(z / p["target_impedance"] - 1) > 0.02 if p["target_impedance"] else False
            print(f"  {c['name']} {e['signal_layer']}: width {w:g}" + (f" gap {g:g}" if p["type"] == 1 else "")
                  + f" -> {z:.1f} ohm, target {p['target_impedance']:g}" + ("  OFF TARGET: set-profile" if off else ""))


def cmd_set_profile(a):
    pro = project(a.project)
    d = read_pro(pro)
    stack = read_stackup(read_board(pro)[1])
    if not stack:
        raise Fail("no stackup in the board: `set-stackup` first", 1)
    c = next((x for x in d.get("net_settings", {}).get("classes", []) if x["name"] == a.name), None)
    if c is None:
        raise Fail(f"no net class '{a.name}': `set-class` first")
    near = class_clearance(d, c)
    track = d.get("board", {}).get("design_settings", {}).get("rules", {}).get("min_track_width") or DEFAULT_TRACK
    solvers, guess = layer_solvers(stack, near, a.coplanar)
    entries = layer_values(stack, solvers, a.target, track, None if a.single else near)
    if a.layers:
        want = a.layers.split(",")
        if set(want) - {e[0] for e in entries}:
            raise Fail(f"--layers: choose from {', '.join(e[0] for e in entries)}")
        entries = [e for e in entries if e[0] in want]
    for _, _, layers, w, g, z, ok in grouped(a.name, a.target, entries):
        print(f"  {', '.join(layers)}: width {w:g}" + (f" gap {g:g}" if g else "") + f" -> {z:.1f} ohm"
              + ("" if ok else "  NOT REACHED: not in the profile"))
    if guess:
        print("  WARN no trace data for this copper: ask the fab for finished thickness and etch")
    p = set_profile(d, a.name, a.target, entries)
    if p is None:
        raise Fail(f"{a.target:g} ohm is not reachable on these layers with this track minimum and clearance", 1)
    print(f"  profile '{p['profile_name']}' for net class {a.name}; the class itself: values of {entries[0][0]}")
    print("  NOTE for the user: DRC compares width and gap with the profile, not the impedance; layers outside the profile are "
          "not checked")
    return finish(a, pro, [(pro, json.dumps(d, indent=2, ensure_ascii=False) + "\n")])


def cmd_show(a):
    pro = project(a.project)
    d = read_pro(pro)
    print(f"project {pro}")
    pcb, text = read_board(pro)
    stack = read_stackup(text)
    print(f"board: {len(copper_names(text))} copper layers, thickness {number(text, 'thickness'):g} mm")
    if stack:
        print("stackup (top to bottom):")
        print_stack(stack)
    else:
        print("stackup: NOT SET in the board file; an impedance cannot be calculated, KiCad's own values are defaults")
    net = d.get("net_settings", {})
    print("net classes (mm); Z0/Zdiff on the outer layer over the next copper layer, for the class width and gap"
          + (f", ground copper {a.coplanar:g} mm beside:" if a.coplanar else
             "; in brackets: with ground copper beside at the class clearance (a poured outer layer):"))
    if stack:
        geo = geometry(stack, "F.Cu")
        trace, _ = trace_settings(True, geo["copper"])
        z = functools.lru_cache(maxsize=None)(lambda w, g, cop: impedance(geo, trace, w, g, cop))  # classes repeat

        def both(w, g, clearance):
            """The impedance without and with ground copper beside: which one holds depends on the zones."""
            if a.coplanar or not clearance:
                return f"{z(w, g, a.coplanar):.1f}"
            return f"{z(w, g, None):.1f} ({z(w, g, clearance):.1f})"
        base = next((c.get("clearance") for c in net.get("classes", []) if c["name"] == "Default"), None)
    for c in net.get("classes", []):
        w, dw, dg = c.get("track_width") or 0, c.get("diff_pair_width") or 0, c.get("diff_pair_gap") or 0
        line = f"  {c['name']:24} track {w:g} clearance {c.get('clearance') or 0:g} via " \
               f"{c.get('via_diameter') or 0:g}/{c.get('via_drill') or 0:g} pair {dw:g} gap {dg:g}"
        if stack:
            near = c.get("clearance") or base
            line += f"  Z0 {both(w, None, near)}" if w > .05 else ""
            line += f"  Zdiff {both(dw, dg, near)}" if dw > .05 and dg > .03 else ""
        n = [p["pattern"] for p in net.get("netclass_patterns") or [] if p["netclass"] == c["name"]]
        print(line + (f"  nets {', '.join(n[:4])}{' …' if len(n) > 4 else ''}" if n else ""))
    if stack and any(c.get("tuning_profile") for c in net.get("classes", [])):
        show_profiles(d, stack, a.coplanar)
    ds = d.get("board", {}).get("design_settings", {}).get("rules", {})
    print("board setup minimums:", ", ".join(f"{k[4:]} {v:g}" for k, v in ds.items()
                                            if k.startswith("min_") and isinstance(v, (int, float)) and v) or "none")
    dru = pro.with_suffix(".kicad_dru")
    print(f"custom rules: {dru.name}" if dru.exists() else "custom rules: none")
    if dru.exists():
        for name, cons, *_ in rules_of(dru):
            print(f"  {name}: " + ", ".join(k + " ".join(v.split()).replace("(", " ").replace(")", "")
                                            for k, v in cons))
    bad = conflicts(net.get("classes", []), dru if dru.exists() else None, ds)
    print("net classes against the rules:", "no conflicts" if not bad else "")
    for x in bad:
        print(f"  CONFLICT {x}")
    return 0


def cmd_stackups(a):
    d = db()
    if a.code:
        s, stack = jlc_stack(a.code, a.outer_oz, a.inner_oz)
        print(f"{s['code']}: {s['layers']} layers, nominal {s['thickness']:g} mm, outer {s['outer_oz']:g} oz"
              + (f", inner {s['inner_oz']:g} oz" if s["layers"] > 2 else "")
              + (", extra charge" if s["extra_charge"] else ""))
        print_stack(stack)
        print(f"source: {d['source']}")
        return 0
    hits = [s for s in d["stackups"] if a.layers in (None, s["layers"]) and a.thickness in (None, s["thickness"])
            and a.outer_oz in (None, s["outer_oz"]) and (a.inner_oz in (None, s["inner_oz"]) or s["layers"] == 2)
            and not (a.no_charge and s["extra_charge"])]
    hits.sort(key=lambda s: (s["layers"], s["thickness"], s["extra_charge"], s["code"]))
    for s in hits[:a.limit]:
        gaps = []
        for name, t in s["stack"]:
            if name == "cu":
                gaps.append([])
            else:
                gaps[-1].append(f"{t:g}")
        print(f"{s['code']:20} {s['layers']}L {s['thickness']:g} mm outer {s['outer_oz']:g} oz"
              + (f" inner {s['inner_oz']:g} oz" if s["layers"] > 2 else "")
              + f"  gaps {' | '.join('+'.join(g) for g in gaps[:-1])}" + ("  extra charge" if s["extra_charge"] else ""))
    print(f"{len(hits)} stackups" + (f", {a.limit} shown" if len(hits) > a.limit else "") + f"; {d['source']}")
    return 0 if hits else 1


def cmd_z(a):
    near = None  # clearance of the project: the gap of a ground pour beside the trace
    if a.stackup:
        _, stack = jlc_stack(a.stackup, a.outer_oz, a.inner_oz)
        where = a.stackup
    else:
        pro = project(a.project)
        stack, where = read_stackup(read_board(pro)[1]), str(pro)
        near = next((c.get("clearance") for c in read_pro(pro).get("net_settings", {}).get("classes", [])
                     if c["name"] == "Default"), None)
        if not stack:
            raise Fail("the board has no stackup: `set-stackup`, or --stackup <code>, or enter the fab's layer data in "
                       "Board Setup → Physical Stackup", 1)
    geo = geometry(stack, a.layer, a.ref.split(",") if a.ref else None)
    trace, guess = trace_settings(geo["outer"], geo["copper"])
    f = lambda w, g: impedance(geo, trace, w, g, a.coplanar, not a.no_mask, a.etch)  # noqa: E731
    width, gap, diff = a.width, a.gap, a.gap is not None or a.diff
    if a.target:
        if diff and gap is None:
            if width is None:
                raise Fail("a pair needs --gap (solves the width) or --width (solves the gap)")
            gap, ends = solve(lambda g: f(width, g), a.target, 0.06, 1.5)
        elif width is None:
            width, ends = solve(lambda w: f(w, gap), a.target, 0.06, 3.0)
        elif gap is None:
            raise Fail("--target solves the width: leave out --width, or add --diff to solve the gap of a pair")
        else:
            raise Fail("--target with both --width and --gap: leave out the one to solve")
        if ends:
            print(f"{a.target:g} ohm not reachable: {ends[0]:.1f} to {ends[1]:.1f} ohm over the range tried")
            return 1
        width, gap = round(width, 3), gap and round(gap, 3)
    elif width is None or (a.diff and gap is None):
        raise Fail("give --width (and --gap for a pair), or --target")
    z = f(width, gap)
    lay = " + ".join(f"{t * MIL:.4f} (er {e:g})" for t, e in geo["below"])
    up = " + ".join(f"{t * MIL:.4f} (er {e:g})" for t, e in geo["above"])
    print(f"{'Zdiff' if diff else 'Z0'} {z:.2f} ohm: width {width:g}" + (f" gap {gap:g}" if diff else "")
          + (f" coplanar gap {a.coplanar:g}" if a.coplanar else "") + f" mm on {a.layer}, {where}")
    print(f"  dielectric to the plane {lay}" + (f", to the other plane {up}, copper included" if up else ""))
    etch = trace["etch_mil"] * MIL if a.etch is None else a.etch
    print(f"  trace {trace['t_mil'] * MIL:.4f} mm thick, top {etch:.4f} mm narrower than the base, "
          + ("solder mask er 3.8" if geo["outer"] and not a.no_mask else "no solder mask"))
    if geo["outer"] and not a.coplanar:
        cop = near or DEFAULT_CLEARANCE
        text = f"  with ground copper beside at {cop:g} mm: " \
               f"{impedance(geo, trace, width, gap, cop, not a.no_mask, a.etch):.2f} ohm"
        if a.target and a.width is None:
            w, _ = solve(lambda w: impedance(geo, trace, w, gap, cop, not a.no_mask, a.etch), a.target, 0.06, 3.0)
            text += f"; for {a.target:g} ohm width {w:.3f}" if w else ""
        print(text + " (a poured layer: use this one, --coplanar)")
    if guess:
        print(f"  WARN: no trace data for {geo['copper']:g} mm copper, the nearest ({trace['oz']:g} oz) is used: "
              "ask the fab for finished thickness and etch")
    for sign in (-1, 1):
        w = width * (1 + .1 * sign)
        print(f"  width {'+' if sign > 0 else '-'}10 %: {f(w, gap and gap + width - w):.2f} ohm", end="")
    print()
    return 0


def cmd_set_stackup(a):
    pro = project(a.project)
    pcb, text = read_board(pro)
    s, stack = jlc_stack(a.code, a.outer_oz, a.inner_oz)
    old = read_stackup(text)
    new, total = with_stackup(text, stack)
    print(f"{pcb.name}: stackup {s['code']}, board thickness {number(text, 'thickness'):g} -> {fmt(total)} mm")
    print("before:" if old else "before: not set")
    if old:
        print_stack(old)
    print("after:")
    print_stack(stack)
    if profiles_of(read_pro(pro)):
        print("NOTE tuning profiles hold the values of the old stackup: `show`, then `set-profile` for each class")
    return finish(a, pro, [(pcb, new)])


def cmd_set_class(a):
    pro = project(a.project)
    d = read_pro(pro)
    net = d.setdefault("net_settings", {})
    classes = net.setdefault("classes", [])
    c = next((x for x in classes if x["name"] == a.name), None)
    values = {k: v for k, v in dict(track_width=a.width, clearance=a.clearance, via_diameter=a.via, via_drill=a.drill,
                                    diff_pair_width=a.pair_width, diff_pair_gap=a.pair_gap).items() if v is not None}
    if a.delete:
        if c is None or a.name == "Default":
            raise Fail(f"no net class '{a.name}' to delete" if c is None else "Default cannot be deleted")
        if values or a.pattern or a.remove_pattern:
            raise Fail("--delete goes alone")
        gone = [p["pattern"] for p in net.get("netclass_patterns") or [] if p["netclass"] == a.name]
        print(f"net class {a.name} deleted; its nets fall to Default or another matching class: {', '.join(gone) or '-'}")
        classes.remove(c)
        net["netclass_patterns"] = [p for p in net.get("netclass_patterns") or [] if p["netclass"] != a.name]
        return finish(a, pro, [(pro, json.dumps(d, indent=2, ensure_ascii=False) + "\n")])
    if not values and not a.pattern and not a.remove_pattern:
        raise Fail("nothing to set")
    if c is None and a.remove_pattern:
        raise Fail(f"no net class '{a.name}'")
    if c is None:
        base = next((x for x in classes if x["name"] == "Default"), None)
        if base is None:
            raise Fail("the project has no Default net class: open and save it in KiCad 10 once")
        c = copy.deepcopy(base)
        c["name"] = a.name
        if "priority" in base:
            c["priority"] = max([x.get("priority", -1) for x in classes if x["name"] != "Default"] or [-1]) + 1
        classes.append(c)
        print(f"new net class {a.name}, other values from Default")
    for k, v in values.items():
        print(f"  {k}: {c.get(k)} -> {v:g}")
        c[k] = v
    if {"track_width", "diff_pair_width", "diff_pair_gap"} & set(values):
        print("  NOTE for the user: one width and gap for all layers, not checked by DRC; per layer and checked: set-profile"
              + (f". The tuning profile '{c['tuning_profile']}' of this class goes first and is not changed here"
                 if c.get("tuning_profile") else ""))
    pats = net.get("netclass_patterns") or []
    for p in a.remove_pattern or []:
        if not any(x["pattern"] == p and x["netclass"] == a.name for x in pats):
            raise Fail(f"{a.name} has no net pattern '{p}'")
        pats = [x for x in pats if (x["pattern"], x["netclass"]) != (p, a.name)]
        print(f"  nets: - {p}")
    for p in a.pattern or []:
        other = [x["netclass"] for x in pats if x["pattern"] == p and x["netclass"] != a.name]
        if other:
            print(f"  WARN: '{p}' is also in {', '.join(other)}")
        if not any(x["pattern"] == p and x["netclass"] == a.name for x in pats):
            pats.append({"netclass": a.name, "pattern": p})
            print(f"  nets: + {p}")
    net["netclass_patterns"] = pats
    return finish(a, pro, [(pro, json.dumps(d, indent=2, ensure_ascii=False) + "\n")])


def dru_text(via, drill, layers, heavy):
    """The team's JLCPCB design rules, recommended values (heavy: 2 oz outer copper); track and clearance: Board Setup."""
    text = DRU.read_text(encoding="utf-8").replace("@ANNULAR@", "0.254" if heavy else "0.2" if layers > 2 else "0.25")
    return text.replace("@SLOT@", "0.35" if layers > 2 else "0.5").replace("@VIA@", f"{via:g}").replace("@DRILL@", f"{drill:g}")


def blank_comments(text):
    """The rules file with comments as spaces: same positions, no commented-out rules."""
    return re.sub(r'"(?:[^"\\]|\\.)*"|#[^\n]*', lambda m: m[0] if m[0][0] == '"' else " " * len(m[0]), text)


def with_rule(text, rule, constraint, low=None, high=None):
    """The rules file with new limits (mm) in one constraint of one rule, everything else untouched; and the old limits."""
    clean, pos, hits = blank_comments(text), 0, []
    while (b := block(clean, "rule", pos)):
        name = re.match(r'\(rule\s+(?:"([^"]*)"|(\S+))', clean[b[0]:b[1]])
        if (name[1] or name[2]) == rule:
            hits.append(b)
        pos = b[1]
    if len(hits) != 1:
        raise Fail(f"{len(hits)} rules named '{rule}': `show` lists the names")
    start, end = hits[0]
    found = [m for m in re.finditer(r"\(constraint\s+" + re.escape(constraint) + r"(?=[\s)])", clean[start:end])]
    if len(found) != 1:
        raise Fail(f"rule '{rule}' has {len(found)} constraints '{constraint}'")
    c0, c1 = (start + x for x in block(clean[start:end], "constraint", found[0].start()))
    old = new = text[c0:c1]
    for key, v in (("min", low), ("max", high)):
        if v is None:
            continue
        new, n = re.subn(r"\(" + key + r"\s+[^()]*\)", f"({key} {v:g}mm)", new)
        if n != 1:
            raise Fail(f"rule '{rule}', {constraint}: no single ({key} …) to change")
    return text[:c0] + new + text[c1:], " ".join(old.split()), " ".join(new.split())


def cmd_set_rule(a):
    pro = project(a.project)
    dru = pro.with_suffix(".kicad_dru")
    if not dru.exists():
        raise Fail(f"no {dru.name}: create it with `set-rules --via --drill`")
    if a.min is None and a.max is None:
        raise Fail("give --min or --max")
    with open(dru, encoding="utf-8", newline="") as f:
        text = f.read()
    text, old, new = with_rule(text, a.rule, a.constraint, a.min, a.max)
    print(f"  {dru.name} '{a.rule}': {old} -> {new}")
    return finish(a, pro, [(dru, text)])


def via_rule(dru):
    """Name of the general minimum via rule."""
    names = {k: v[1] for k, v in general_minimums(dru).items() if k in ("via", "drill")}
    if len(set(names.values())) != 1 or len(names) != 2:
        raise Fail(f"{dru.name}: no single rule with the minimum via and drill: use `set-rule` with the rule's name")
    return names["via"]


def limit_rules(dru, track, clearance):
    """(rule, constraint, new minimum) of general width and clearance rules, pad to pad included: older projects have them."""
    mins = general_minimums(dru)
    if track is not None and "track" in mins:
        yield mins["track"][1], "track_width", track
    if clearance is not None:
        for name, cons, cond, layer in rules_of(dru):
            pads = re.sub(r"\s", "", cond).lower() == "a.type=='pad'&&b.type=='pad'"
            if any(k == "clearance" for k, _ in cons) and not layer and (pads or name == mins.get("clearance", (0, ""))[1]):
                yield name, "clearance", clearance


def cmd_set_rules(a):
    if a.track is None and a.clearance is None and a.via is None and a.drill is None:
        raise Fail("nothing to set: --track, --clearance, --via, --drill")
    pro = project(a.project)
    d = read_pro(pro)
    rules = d.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rules", {})
    for key, v in (("min_track_width", a.track), ("min_clearance", a.clearance)):
        if v is not None:
            print(f"  Board Setup {key}: {rules.get(key)} -> {v:g}")
            rules[key] = v
    files, dru = [], pro.with_suffix(".kicad_dru")
    if a.track is not None or a.clearance is not None:
        files.append((pro, json.dumps(d, indent=2, ensure_ascii=False) + "\n"))
    if not dru.exists():
        if a.via is None or a.drill is None:
            raise Fail(f"no {dru.name}: give --via and --drill to create it")
        text = read_board(pro)[1]
        heavy = (read_stackup(text) or [{"t": 0}])[0]["t"] > 1.5 * OZ_MM
        files.append((dru, dru_text(a.via, a.drill, len(copper_names(text)), heavy)))
        print(f"  {dru.name}: new, JLCPCB rules, minimum via {a.via:g}/{a.drill:g}")
    else:
        with open(dru, encoding="utf-8", newline="") as f:
            text = f.read()
        before = text
        for rule, kind, v in limit_rules(dru, a.track, a.clearance):  # they replace the Board Setup minimums: keep both equal
            text, old, new = with_rule(text, rule, kind, v)
            print(f"  {dru.name} '{rule}': {old} -> {new}")
        for kind, v in (("via_diameter", a.via), ("hole_size", a.drill)):
            if v is not None:
                text, old, new = with_rule(text, via_rule(dru), kind, v)
                print(f"  {dru.name} '{via_rule(dru)}': {old} -> {new}")
        if text != before or a.via is not None or a.drill is not None:
            files.append((dru, text))
    return finish(a, pro, files)


def finish(a, pro, files):
    if not a.write:
        print("dry run: nothing written; repeat with --write")
        return 0
    refuse_open(pro)
    for path, text in files:
        write(path, text)
        print(f"wrote {path}")
    return 0


def above_zero(text):
    v = float(text)
    if not 0 < v < math.inf:
        raise argparse.ArgumentTypeError(f"{text}: must be above 0")
    return v


def not_negative(text):
    return 0.0 if float(text) == 0 else above_zero(text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, func, text):
        p = sub.add_parser(name, help=text, description=text)
        p.set_defaults(func=func)
        return p

    def oz(p):
        p.add_argument("--outer-oz", type=above_zero)
        p.add_argument("--inner-oz", type=above_zero)
    p = add("show", cmd_show, "stackup, net classes with impedance, minimums and custom rules of a project")
    p.add_argument("project", help=".kicad_pro or its folder")
    p.add_argument("--coplanar", type=above_zero, help="gap to ground copper beside the tracks, for the impedances")
    p = add("stackups", cmd_stackups, "JLCPCB stackups (rigid, 2-8 layers); with a code: its layers")
    p.add_argument("code", nargs="?")
    p.add_argument("--layers", type=int)
    p.add_argument("--thickness", type=above_zero, help="nominal board thickness, mm")
    p.add_argument("--no-charge", action="store_true", help="only without extra charge")
    p.add_argument("--limit", type=int, default=30)
    oz(p)
    p = add("z", cmd_z, "impedance of a trace or pair, or the width/gap for a target")
    p.add_argument("project", nargs="?", default=".", help="project whose board stackup is used")
    p.add_argument("--stackup", help="JLCPCB stackup code instead of the project's stackup")
    p.add_argument("--layer", default="F.Cu")
    p.add_argument("--ref", help="reference layers, e.g. In2.Cu or In1.Cu,In4.Cu (default: the next copper layers)")
    p.add_argument("--target", type=above_zero, help="ohm; solves the width, or the gap when --diff --width is given")
    p.add_argument("--width", type=above_zero)
    p.add_argument("--gap", type=above_zero, help="gap of a differential pair")
    p.add_argument("--diff", action="store_true", help="a pair; with --target and --width solves the gap")
    p.add_argument("--coplanar", type=above_zero, help="gap to ground copper on the same layer, on both sides")
    p.add_argument("--etch", type=not_negative, help="base width minus top width, from the fab")
    p.add_argument("--no-mask", action="store_true")
    oz(p)
    p = add("set-stackup", cmd_set_stackup, "write a JLCPCB stackup into the board")
    p.add_argument("project")
    p.add_argument("code")
    p.add_argument("--write", action="store_true")
    oz(p)
    p = add("set-class", cmd_set_class, "create or change a net class")
    p.add_argument("project")
    p.add_argument("name")
    for k in ("width", "clearance", "via", "drill", "pair-width", "pair-gap"):
        p.add_argument(f"--{k}", type=above_zero)
    p.add_argument("--pattern", action="append", help="net name pattern of the class, e.g. '/*USB*'; repeatable")
    p.add_argument("--write", action="store_true")
    p.add_argument("--remove-pattern", action="append", help="net name pattern to take out of the class; repeatable")
    p.add_argument("--delete", action="store_true", help="delete the class with its patterns")
    p = add("set-profile", cmd_set_profile, "tuning profile of a net class: width and gap for each layer, from a target impedance")
    p.add_argument("project")
    p.add_argument("name", help="net class")
    p.add_argument("--target", type=above_zero, required=True, help="ohm")
    p.add_argument("--single", action="store_true", help="single tracks, not pairs")
    p.add_argument("--layers", help="only these, e.g. F.Cu,B.Cu (default: every copper layer)")
    p.add_argument("--coplanar", type=above_zero, help="gap to ground copper beside the tracks, all layers (default: class clearance, "
                   f"inner layers at least {INNER_POUR:g})")
    p.add_argument("--write", action="store_true")
    p = add("set-rule", cmd_set_rule, "change the limits of one constraint in one rule of the .kicad_dru")
    p.add_argument("project")
    p.add_argument("rule", help="name of the rule, as `show` prints it")
    p.add_argument("constraint", help="hole_size, annular_width, clearance, edge_clearance, …")
    p.add_argument("--min", type=not_negative)
    p.add_argument("--max", type=not_negative)
    p.add_argument("--write", action="store_true")
    p = add("set-rules", cmd_set_rules, "limits: track and clearance in Board Setup (and in general rules of an older .kicad_dru), via and drill in the "
            ".kicad_dru (created with JLCPCB rules if there is none)")
    p.add_argument("project")
    for k in ("track", "clearance", "via", "drill"):
        p.add_argument(f"--{k}", type=above_zero)
    p.add_argument("--write", action="store_true")
    a = ap.parse_args()
    try:
        return a.func(a)
    except Fail as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return e.code
    except (OSError, ValueError) as e:  # ValueError: JSON, unbalanced brackets
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

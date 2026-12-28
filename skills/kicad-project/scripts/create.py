#!/usr/bin/env python3
"""New KiCad 10 hardware repository: project for a JLCPCB stackup, net classes with calculated impedance, design rules,
README, AGENTS.md, CI workflows. Prints the plan; writes only with --write and never over an existing file. No network.

Exit codes: 0 done, 1 files exist already, 2 wrong input.
"""
import argparse
import datetime
import json
import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kicad-fab" / "scripts"))
import fabsetup as fs  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / "assets"
LICENSES = {"S": "CERN-OHL-S-2.0", "W": "CERN-OHL-W-2.0", "P": "CERN-OHL-P-2.0"}
TARGETS = {"USB": 90, "ETH": 95, "PCIE": 85, "HDMI": 100, "MIPI": 100, "CAN": 120, "RS485": 120}  # differential, ohm, by net class
SINGLE = "50 ohm single"  # no net class, only for docs/impedance.md
INTERFACES = {"USB": "USB", "ETH": "ETH", "PCIE": "PCIE", "HDMI": "HDMI", "CSI": "MIPI", "DSI": "MIPI", "CAN": "CAN",
              "RS485": "RS485", "RF": SINGLE}
LIMITS = (
    "A net class has one width and gap for all layers: those of the outer layers. The values of each layer are in the tuning "
    "profile of the class (Board Setup > Tuning Profiles).",
    "DRC compares width and gap with the profile, not the impedance: a missing plane, no ground copper beside the tracks or another "
    "stackup go unnoticed. Stackup changed: calculate again.",
    "Another width or gap than in the profile is a warning, not an error, because pairs part at pads: read the warnings of DRC.",
    "A layer that is not in the profile is not checked.",
)


def asset(name):
    return (ASSETS / name).read_text(encoding="utf-8")


def quoted(text):
    """Text for a quoted string of a KiCad file."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def fill(text, values):
    return re.sub(r"@([A-Z_]+)@", lambda m: values[m.group(1)], text)


def new_ids(texts):
    """The same new uuid for the same old one in every file: symbols, footprints and sheets stay linked."""
    ids = {}
    return [re.sub(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b",
                   lambda m: ids.setdefault(m.group(0), str(uuid.uuid4())), t) for t in texts]


def chosen(text):
    """Rows to calculate for --interfaces."""
    names = [x.strip().upper() for x in text.split(",") if x.strip()]
    if names == ["NONE"]:
        return set()
    if not names or set(names) - set(INTERFACES):
        raise fs.Fail(f"--interfaces: {', '.join(INTERFACES)} separated by commas, or none; others: fabsetup.py of kicad-fab")
    return {INTERFACES[n] for n in names}


def impedances(stack, track, clearance, wanted):
    """Rows for docs/impedance.md, {net class: entries of its tuning profile}, copper without trace data."""
    solvers, guess = fs.layer_solvers(stack, clearance)
    rows, profiles = [], {}
    for name, target in TARGETS.items():
        if name in wanted:
            profiles[name] = fs.layer_values(stack, solvers, target, track, clearance)
            rows += fs.grouped(name, target, profiles[name])
    if SINGLE in wanted:
        rows += fs.grouped(SINGLE, 50, fs.layer_values(stack, solvers[:1], 50, track, None))
    return rows, profiles, guess


def kicad_files(name, text, stack, profiles, a):
    inner = [x["name"] for x in stack if x["kind"] == "cu"][1:-1]
    values = {k: quoted(v) for k, v in text.items()} | {
        "NAME": name, "INNER": "".join(f'\t\t({2 * i + 4} "{n}" power)\n' for i, n in enumerate(inner)),
        "INNER_ZONE": " ".join(f'"{n}"' for n in inner)}
    pcb = asset("main.kicad_pcb")
    if not inner:  # no zone without layers
        zones = re.findall(r"\n\t\(zone\n.*?\n\t\)", pcb, re.S)
        pcb = pcb.replace(next(z for z in zones if "@INNER_ZONE@" in z), "")
    pcb, _ = fs.with_stackup(fill(pcb, values), stack)
    pro = json.loads(fill(asset("main.kicad_pro"), {"NAME": name}))
    rules = pro["board"]["design_settings"]["rules"]
    rules["min_track_width"], rules["min_clearance"] = a.track, a.clearance
    pro["board"]["design_settings"]["track_widths"][1] = a.track
    pro["board"]["design_settings"]["via_dimensions"][1] = {"diameter": a.via, "drill": a.drill}
    for c in pro["net_settings"]["classes"]:
        c.update(clearance=a.clearance, via_diameter=a.via, via_drill=a.drill)
        c["track_width"] = a.track if c["track_width"] else 0.0  # 0: from Default
    for n, entries in profiles.items():
        fs.set_profile(pro, n, TARGETS[n], entries)
    pro, sch, pcb = new_ids([json.dumps(pro, indent=2) + "\n", fill(asset("main.kicad_sch"), values), pcb])
    return {f"{name}.kicad_pro": pro, f"{name}.kicad_sch": sch, f"{name}.kicad_pcb": pcb,
            f"{name}.kicad_dru": fs.dru_text(a.via, a.drill, sum(x["kind"] == "cu" for x in stack), stack[0]["t"] > 1.5 * fs.OZ_MM)}


def impedance_md(s, rows, a, today):
    out = [f"# Impedance, {s['code']}", "", "Coplanar: with ground copper on the same layer on both sides of the line, at the "
           "gap in the column To pour. Reference: the next copper layer, on inner layers both neighbours; they must be solid "
           "ground under and over the tracks. Outer layers with solder mask.", "",
           "| Net class | Target, ohm | Line type | Layers | Width, mm | Pair gap, mm | To pour, mm | Calculated, ohm |",
           "|---|---|---|---|---|---|---|---|"]
    for name, target, layers, w, g, z, ok in rows:
        for outer in (True, False):
            on = [n for n in layers if (n in ("F.Cu", "B.Cu")) == outer]
            if on:
                kind = f"{'differential' if g else 'single-ended'} coplanar {'microstrip' if outer else 'stripline'}"
                out.append(f"| {name} | {target} | {kind} | {', '.join(on)} | {w:g} | {f'{g:g}' if g else '–'} | "
                           f"{fs.pour_gap(a.clearance, outer):g} | {z:.1f}{'' if ok else ' (not reached)'} |")
    return "\n".join(out + ["", f"Calculated {today} by foragents kicad-project from JLCPCB's stackup data.", "", "**Warning**", "",
                            *(f"- {x}" for x in LIMITS), ""])


def agents_md(s, text, rows, profiles):
    done = ", ".join(dict.fromkeys(f"{r[0]} {r[1]} ohm" if r[4] else r[0] for r in rows))
    open_ = ", ".join(f"`{n}`" for n in TARGETS if n not in profiles)
    lines = [f"Controlled impedance: {done}. Width and gap for each layer: `docs/impedance.md`, with the limits of the check; for "
             "pairs also in the tuning profiles (Board Setup), which the router and DRC use."
             if rows else "No interface with controlled impedance is planned."]
    if open_:
        lines.append(f"Net classes without a calculated pair: {open_}. Before routing such a pair, calculate it for this stackup and "
                     "enter it in the class, its tuning profile and `docs/impedance.md`.")
    return fill(asset("agents.md"), {"CODE": text["CODE"], "ABOUT": text["DESCRIPTION"] or "hardware project.",
                                     "LAYERS": str(s["layers"]), "INTERFACES": "\n- ".join(lines)})


def order(s, a, controlled):
    """[(section, [(option, value)])] of JLCPCB's order form, names and values as written there (2026-12-27)."""
    many = s["layers"] > 2
    vias = ((0.3, "0.3mm/(0.4/0.45mm)"), (0.25, "0.25mm/(0.35/0.4mm)"), (0.2, "0.2mm/(0.3/0.35mm)"), (0.15, "0.15mm/(0.25/0.3mm)"))
    via = next((v for d, v in vias if a.drill >= d - 1e-6), "0.1mm/(0.2/0.25mm)")
    return [
        ("Board", [("Base Material", "FR-4"), ("Layers", str(s["layers"]))]),
        ("PCB Specifications", [
            ("Different Design", "1"), ("Delivery Format", "Single PCB"), ("PCB Thickness", f"{s['thickness']:.1f}mm"),
            ("PCB Color", a.color), ("Silkscreen", "Black" if a.color == "White" else "White"),
            ("Material Type", "FR4 TG135"), ("Surface Finish", a.finish)]),
        ("High-spec Options", [
            ("Outer Copper Weight", f"{s['outer_oz']:g} oz"), *([("Inner Copper Weight", f"{s['inner_oz']:g} oz")] if many else []),
            ("Specify Stackup", "Yes"), ("Layer Stackup", s["code"]),
            ("Impedance Control", "±10% (±5Ω if value≤50Ω)" if many and controlled else "No requirement"),
            ("Via Covering", a.via_covering), ("Min via hole size/diameter", via),
            ("Board Outline Tolerance", "±0.2mm(Regular)"), ("Mark on PCB", "Remove Mark"), ("Gold Fingers", "No"),
            ("Castellated Holes", "No"), ("Press-Fit Hole", "No"), ("Edge Plating", "No")]),
        ("PCB Assembly", [
            ("PCBA Type", "Standard" if a.assembly == "Both" else "Economic"),
            ("Assembly Side", "Both Sides" if a.assembly == "Both" else f"{a.assembly} Side"),
            ("Edge Rails/Fiducials", "Added by JLCPCB"), ("Parts Selection", "By Customer (Self-Service)")]),
        ("Customs", [("HS-Code", a.hs_code or "not set")]),
    ]


def readme(s, text, a, controlled):
    lines = []
    for section, options in order(s, a, controlled):
        lines += [f"**{section}**", "", *(f"- {k}: `{v}`" for k, v in options), ""]
    return fill(asset("readme.md"), {"CODE": text["CODE"], "DESCRIPTION": text["DESCRIPTION"], "ORDER": "\n".join(lines).rstrip()})


def plan(a):
    """({relative path: text}, stackup, impedance rows, warnings)"""
    s, stack = fs.jlc_stack(a.stackup, a.outer_oz, a.inner_oz)
    heavy = s["outer_oz"] >= 2
    a.track = a.track or (0.2 if heavy else 0.127)
    a.clearance = a.clearance or (0.2 if heavy else 0.127)
    if not 0 < a.track <= 1 or not 0 < a.clearance < fs.GAP_MAX or not 0 < a.drill < a.via:
        raise fs.Fail("track up to 1 mm, clearance under 0.4 mm, drill smaller than the via")
    wanted = chosen(a.interfaces)
    a.finish = a.finish or ("ENIG" if s["layers"] >= 6 else "HASL(with lead)")
    a.via_covering = a.via_covering or ("Epoxy Filled & Capped" if s["layers"] >= 6 else "Plugged")
    if s["layers"] >= 6 and ("HASL" in a.finish or a.via_covering in ("Plugged", "Tented")):
        raise fs.Fail("from 6 layers JLCPCB offers no HASL finish and no Plugged or Tented vias")
    target = Path(a.dir)
    code = a.code or target.resolve().name
    try:
        today = datetime.date.fromisoformat(a.date).isoformat() if a.date else datetime.date.today().isoformat()
    except ValueError:
        raise fs.Fail("--date: YYYY-MM-DD") from None
    text = {"CODE": code, "BOARD_CODE": code.upper(), "TITLE": a.title or code, "DATE": today, "DESCRIPTION": a.description}
    rows, profiles, guess = impedances(stack, a.track, a.clearance, wanted)
    warn = [f"{n}: {t} ohm not reached on {', '.join(on)}, {z:.1f} ohm with width {w:g}" + (f" gap {g:g}" if g else "")
            + ("; not in the tuning profile" if n in profiles else "") for n, t, on, w, g, z, ok in rows if not ok]
    if guess:
        warn.append("no trace data for this copper: ask the fab for finished thickness and etch")
    if not a.hs_code and not a.project_only:
        warn.append("HS-Code in the README is not set: the owner gives it before the first order")
    if a.project_only:
        if not re.fullmatch(r"[\w.-]+", a.name):
            raise fs.Fail("--name: letters, digits, '-', '_', '.'")
        return kicad_files(a.name, text, stack, profiles, a), s, rows, warn
    files = {f"hardware/{k}": v for k, v in kicad_files("main", text, stack, profiles, a).items()}
    if rows:
        files["docs/impedance.md"] = impedance_md(s, rows, a, today)
    files |= {"README.md": readme(s, text, a, bool(rows)), "AGENTS.md": agents_md(s, text, rows, profiles), ".gitignore": asset("gitignore")}
    if a.license != "none":
        files["LICENSE"] = asset(f"licenses/{LICENSES[a.license]}.txt")
    for f in sorted((ASSETS / "github").rglob("*.y*ml")):
        files[f".github/{f.relative_to(ASSETS / 'github').as_posix()}"] = f.read_text(encoding="utf-8")
    return files, s, rows, warn


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir", help="repository folder; with --project-only the project folder")
    ap.add_argument("--stackup", required=True, help="JLCPCB code, e.g. JLC04161H-7628 (list: fabsetup.py stackups)")
    ap.add_argument("--outer-oz", type=float)
    ap.add_argument("--inner-oz", type=float)
    ap.add_argument("--code", help="project code (default: folder name)")
    ap.add_argument("--title", help="title block (default: the code)")
    ap.add_argument("--description", default="", help="what the board is, one line for README and AGENTS.md")
    ap.add_argument("--date", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--interfaces", required=True, help="interfaces with controlled impedance planned on the board, by commas: "
                    f"{', '.join(INTERFACES)} (RF: 50 ohm single-ended); or none")
    ap.add_argument("--license", choices=[*LICENSES, "none"], default="none",
                    help="only if the owner asked for one (default: none). CERN-OHL-2.0: S strong, W weak, P permissive")
    ap.add_argument("--track", type=float, help="minimum track, mm (default 0.127; 0.2 from 2 oz)")
    ap.add_argument("--clearance", type=float, help="minimum clearance, mm (default as --track)")
    ap.add_argument("--via", type=float, default=0.6)
    ap.add_argument("--drill", type=float, default=0.3)
    ap.add_argument("--color", default="Green")
    ap.add_argument("--finish", help="as in the order form (default: HASL(with lead); ENIG from 6 layers, which have no HASL)")
    ap.add_argument("--via-covering", help="as in the order form (default: Plugged; Epoxy Filled & Capped from 6 layers)")
    ap.add_argument("--assembly", default="Top", choices=["Top", "Bottom", "Both"])
    ap.add_argument("--hs-code", help="customs code of the assembled product, for the order")
    ap.add_argument("--project-only", action="store_true", help="only the KiCad files, for a repository of another layout")
    ap.add_argument("--name", default="main", help="project name with --project-only")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    try:
        files, s, rows, warn = plan(a)
        target = Path(a.dir)
        there = [f for f in files if (target / f).exists()]
        print(f"{target}: {s['code']}, {s['layers']} layers, {s['thickness']:g} mm, outer {s['outer_oz']:g} oz"
              + (", extra charge" if s["extra_charge"] else "")
              + f"; minimum track {a.track:g}, clearance {a.clearance:g}, via {a.via:g}/{a.drill:g} mm")
        for n, t, on, w, g, z, _ in rows:
            print(f"  {n:14} {t} ohm on {', '.join(on)}: width {w:g}" + (f" gap {g:g}" if g else "") + f" -> {z:.1f}")
        if rows:
            print("  NOTE for the user, coplanar lines with ground copper at the clearance, "
                  f"inner layers at least {fs.INNER_POUR:g} mm:", *LIMITS, sep="\n    - ")
        for w in warn:
            print(f"  WARN {w}")
        print("files:", ", ".join(files))
        if there:
            raise fs.Fail("exists already, nothing written: " + ", ".join(there), 1)
        if not a.write:
            print("dry run: nothing written; repeat with --write")
            return 0
        for f, content in files.items():
            (target / f).parent.mkdir(parents=True, exist_ok=True)
            fs.write(target / f, content)
        print(f"wrote {len(files)} files")
        return 0
    except fs.Fail as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return e.code
    except (OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

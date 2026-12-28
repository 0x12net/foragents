#!/usr/bin/env python3
"""BOM of a KiCad project: missing part numbers, stock and price for a batch, fields written back to the schematic.

  bom.py check hardware --qty 10                       # every line at JLCPCB, live
  bom.py check hardware --qty 50 --fresh               # right before an order: no saved answers
  bom.py check hardware --source local                 # the same from the local database: no requests, under a second
  bom.py check hardware --source jlcpcb,digikey
  bom.py fill hardware [--source digikey] [--write]    # empty mpn / supplier fields from the supplier's record
  bom.py set hardware R1,R2 mpn=0402WGF1002TCE lcsc=C25744 [--write]

PATH: .kicad_pro, .kicad_sch or the project folder (main.* preferred). Any project: the usual names of the fields are
known (mpn, MPN, "Manufacturer Part Number", lcsc, "LCSC Part #"…); --field mpn="My Name" for another one.
`fill` never changes a field that has a value; `set` does. Both print the plan and write only with --write.
Network: jlcpcb.com, one request per part without a saved answer (kept 6 h in <data>/bom/); api.digikey.com with the
user's key (common secrets.env), one or two requests per part, not saved.
Exit codes: 0 no findings, 1 findings (check) or nothing found (fill), 2 error, 4 the schematic is open in KiCad.

The idea and the supplier summary follow tools/bomverifier and tools/bomSummary.py of 0x12net/kici (4ad90db).
"""
import argparse
import atexit
import csv
import functools
import json
import math
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3] / "shared")]
import digikey  # noqa: E402
import jlcpcb  # noqa: E402
import local  # noqa: E402
from kicad_cli import check_flatpak_paths, find_cli  # noqa: E402
from kicad_files import block, natural, open_locks  # noqa: E402
from part_numbers import lcsc_code, norm_mpn, safe_name  # noqa: E402
from script_runtime import DATA, die, run, write_atomic  # noqa: E402

NAMES = {  # field -> names used in projects, compared without case and punctuation; the first is ours
    "mpn": ["mpn", "manufacturer part number", "manufacturer part", "mfr part", "mfr part number", "mfg part number",
            "part number", "manufacturer pn", "mfr pn", "pn"],
    "lcsc": ["lcsc", "lcsc part", "lcsc part number", "lcsc pn", "jlcpcb part", "jlc part", "jlcpcb"],
    "digikey": ["digikey", "digikey part number", "digi-key part number", "digikey pn", "digikey part", "digi-key pn"],
}
# footprints that are only copper or a hole; TestPoint_Keystone, TestPoint_Loop… are bought parts
BARE = re.compile(r"(?:TestPoint_(?:Pad|THTPad|Plated_Hole)|MountingHole_|Fiducial_|NetTie-|SolderJumper-)", re.I)
KEEP_S = 6 * 3600
PAUSE_S = 0.3  # between requests to jlcpcb.com: an undocumented API


# ---------- project ----------

def find_schematic(path):
    p = Path(path)
    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        pros = [x for x in pros if x.stem == "main"] or pros
        if len(pros) != 1:
            die(f"{len(pros)} .kicad_pro in {p}: name the file " + ", ".join(x.name for x in pros))
        p = pros[0]
    p = p.with_suffix(".kicad_sch")
    if not p.exists():
        die(f"no {p}")
    return p.resolve()


def export_netlist(sch):
    cli, flatpak = find_cli()
    DATA.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATA) as tmp:
        out = Path(tmp) / "bom.xml"
        if flatpak:
            check_flatpak_paths([sch, out])
        r = subprocess.run([*cli, "sch", "export", "netlist", "--format", "kicadxml", "-o", str(out), str(sch)],
                           capture_output=True, text=True)
        if not out.exists():
            die(f"kicad-cli cannot read {sch}: {(r.stderr or r.stdout).strip()[:300]}")
        return out.read_text(encoding="utf-8")


def plain(name):
    return re.sub(r"[^0-9a-z]", "", name.lower())


def field_names(present, custom):
    """{mpn: name of the field in this project}: --field, else the known name most parts fill, else ours."""
    out = {}
    for key, names in NAMES.items():
        known = {plain(n) for n in names}
        same = sorted((n for n in present if plain(n) in known), key=lambda n: (-present[n], n != names[0]))
        out[key] = custom.get(key) or (same[0] if same else names[0])
    return out


def read_parts(xml, custom=None):
    """([part], {key: field name}) of the parts to fit: not DNP, not excluded from the BOM, not power symbols."""
    parts, present = [], {}
    for c in ET.fromstring(xml).iterfind("./components/comp"):
        flags = {p.get("name") for p in c.iterfind("property")}
        if {"dnp", "exclude_from_bom"} & flags:
            continue
        fields = {f.get("name"): (f.text or "").strip() for f in c.iterfind("./fields/field")}
        for n, v in fields.items():
            present[n] = present.get(n, 0) + bool(v)
        parts.append(dict(ref=c.get("ref"), value=(c.findtext("value") or "").strip(),
                          footprint=(c.findtext("footprint") or "").strip(), fields=fields))
    names = field_names(present, custom or {})
    for p in parts:
        p.update({k: ("" if p["fields"].get(n) in (None, "~", "-") else p["fields"][n]) for k, n in names.items()})
    return parts, names


def group(parts):
    """BOM lines: parts with the same numbers, value and footprint."""
    lines = {}
    for p in parts:
        lines.setdefault((p["mpn"], p["lcsc"], p["digikey"], p["value"], p["footprint"]), []).append(p["ref"])
    out = [dict(mpn=k[0], lcsc=k[1], digikey=k[2], value=k[3], footprint=k[4], refs=sorted(r, key=natural))
           for k, r in lines.items()]
    return sorted(out, key=lambda x: natural(x["refs"][0]))


def bare_copper(part):
    """A test pad, mounting hole, fiducial, net tie or solder jumper without any part number: nothing to buy."""
    return not (part["mpn"] or part["lcsc"] or part["digikey"]) and bool(BARE.match(part["footprint"].split(":")[-1]))


# ---------- suppliers: a line -> dict(sku, mpn, stock, breaks [(qty, $)], kind, status) or None ----------

ANSWERS = {"fresh": False, "oldest": 0.0}  # --fresh; age in s of the oldest saved answer used in this run


def saved(key, ask):
    f = DATA / "bom" / "jlcpcb" / f"{safe_name(key)}.json"
    try:
        age = time.time() - f.stat().st_mtime
        if age < KEEP_S and not ANSWERS["fresh"]:
            r = json.loads(f.read_text(encoding="utf-8"))
            ANSWERS["oldest"] = max(ANSWERS["oldest"], age)
            return r
    except (OSError, ValueError):
        pass
    r = ask()
    time.sleep(PAUSE_S)
    f.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(f, json.dumps(r, ensure_ascii=False))
    return r


def from_jlcpcb(line):
    code = lcsc_code(line["lcsc"])
    if code:
        r = saved(code, lambda: jlcpcb.by_code(code))
    elif line["mpn"]:
        r = saved("mpn_" + norm_mpn(line["mpn"]), lambda: jlcpcb.by_mpn(line["mpn"]))
    else:
        return None
    return jlc_record(r)


@functools.cache
def local_db():
    db = local.open_db()
    atexit.register(db.close)
    return db


def from_local(line):
    """The same parts from the local database (local.py): no requests, stock of the database's date."""
    code = lcsc_code(line["lcsc"])
    return jlc_record(local.by_code(code, local_db()) if code else
                      local.by_mpn(line["mpn"], local_db()) if line["mpn"] else None)


def jlc_record(r):
    if not r:
        return None
    breaks = [(int(q), float(p)) for q, p in re.findall(r"(\d+)\+: \$([\d.eE-]+)", r["prices"] or "")]
    return dict(sku=r["lcsc"], mpn=r["mpn"] or "", stock=r["jlc_stock"] or 0, breaks=breaks, kind=r["type"], status="",
                package=r.get("package") or "")


def pick_digikey(product, sku=""):
    """The record of a DigiKey product: the packing named by sku, else the one with the smallest first quantity."""
    packs = [v for v in product.get("ProductVariations") or [] if v.get("DigiKeyProductNumber")]
    pack = next((v for v in packs if v["DigiKeyProductNumber"] == sku), None) or min(
        packs, key=lambda v: v.get("MinimumOrderQuantity") or math.inf, default={})
    return dict(sku=pack.get("DigiKeyProductNumber", ""), mpn=product.get("ManufacturerProductNumber") or "",
                stock=int(product.get("QuantityAvailable") or 0), kind="",
                breaks=[(b["BreakQuantity"], b["UnitPrice"]) for b in pack.get("StandardPricing") or []],
                status=(product.get("ProductStatus") or {}).get("Status") or "")


@functools.cache
def digikey_api():
    return digikey.Api()  # one token for the run


def from_digikey(line):
    pn = line["digikey"] or line["mpn"]
    if not pn:
        return None
    product = digikey_api().details(pn)
    if product is None or not line["digikey"] and norm_mpn(product.get("ManufacturerProductNumber") or "") != norm_mpn(pn):
        found = digikey.candidates(pn, digikey_api().keyword(pn))
        product = next((p for p in found if norm_mpn(p.get("ManufacturerProductNumber") or "") == norm_mpn(pn)), None)
    return pick_digikey(product, line["digikey"]) if product else None


SOURCES = {"jlcpcb": (from_jlcpcb, "lcsc"), "local": (from_local, "lcsc"), "digikey": (from_digikey, "digikey")}


def price_at(breaks, qty):
    """Unit price for qty; under the smallest quantity: the price of that quantity."""
    fit = [b for b in breaks if b[0] <= qty] or [min(breaks)] if breaks else []
    return max(fit)[1] if fit else None


def ask(lines, sources):
    """{source: [record or None per line]}. A source that fails (no key, no network, API changed) stops the run:
    a missing answer must not look like a missing part."""
    out = {}
    for s in sources:
        todo, seen, out[s] = SOURCES[s][0], {}, []
        for i, line in enumerate(lines, 1):
            key = line["mpn"], line["lcsc"], line["digikey"]
            if key not in seen:
                if sys.stderr.isatty():
                    print(f"\r{s} {i}/{len(lines)}", end="", file=sys.stderr)
                seen[key] = todo(line)
            out[s].append(seen[key])
    return out


# ---------- check ----------

def demand(needs, records):
    """{sku: pieces} over all lines: one part on several lines (another value text or footprint) shares its stock."""
    out = {}
    for need, r in zip(needs, records):
        if r:
            out[r["sku"]] = out.get(r["sku"], 0) + need
    return out


CHIP = re.compile(r"(?<![\d.])(01005|0201|0402|0603|0805|1008|1206|1210|1806|1808|1812|2010|2220|2512|2920)(?!\d)")
OUTLINE = re.compile(r"(?<![A-Z])T?(SOT|SOD|TO|SC)-?(\d+)(?:-(\d))?")
SAME = {"SC-70": "SOT-323", "SOT-25": "SOT-23-5", "SOT-26": "SOT-23-6", "SOT-23-3": "SOT-23", "SC-59": "SOT-23"}


def outline(name):
    """The case in a footprint or package name that can be compared for sure: a chip size (0402) or SOT-23-6; else ''.
    `_` ends a part of a footprint name; the metric twin of a chip size (`0402_1005Metric`) is dropped."""
    name = re.sub(r"_\d{4,5}Metric.*", "", name.split(":")[-1].upper().replace("METRIC", "Metric"))
    m = OUTLINE.search(name)
    if m:
        case = f"{m[1]}-{m[2]}" + (f"-{m[3]}" if m[3] else "")
        return SAME.get(case, case)
    m = CHIP.search(name)
    return m[1] if m else ""


def wrong_case(footprint, package):
    """The two cases if footprint and part surely differ. Only names of one kind are compared: makers and KiCad
    call the others (QFN, SOP, modules) too differently."""
    a, b = outline(footprint), outline(package)
    if not a or not b or a == b or a.isdigit() != b.isdigit():
        return None
    if not a.isdigit() and a.split("-")[0] != b.split("-")[0]:
        return None
    long, short = sorted((a, b), key=len, reverse=True)
    if long.startswith(short + "-") and short != "SOT-23":  # SOT-666 and SOT-666-6: the pins only spelled out
        return None
    return a, b


def findings(line, answers, need, totals=None):
    """Messages for one line. answers: {source: record or None}; totals: {source: pieces of that part on all lines}."""
    out = []
    if not line["mpn"]:
        out.append("no mpn")
    if line["lcsc"] and not lcsc_code(line["lcsc"]):
        out.append(f"lcsc '{line['lcsc']}' is not an LCSC number")
    for s, r in answers.items():
        own = SOURCES[s][1]
        if not r:
            out.append(f"{s}: not found" if line["mpn"] or line[own] else f"{s}: no number to look for")
            continue
        if line["mpn"] and norm_mpn(line["mpn"]) != norm_mpn(r["mpn"]):
            out.append(f"{s}: {line[own]} is {r['mpn']}, mpn says {line['mpn']}")
        total = (totals or {}).get(s, need)
        if r["stock"] < total:
            out.append(f"{s}: stock {r['stock']} of {total}" + (f" ({need} on this line)" if total != need else ""))
        if case := wrong_case(line.get("footprint", ""), r.get("package", "")):
            out.append(f"{s}: footprint is {case[0]}, the part comes in {case[1]} ({r['package']})")
        if r["status"] and r["status"] != "Active":
            out.append(f"{s}: {r['status']}")
    return out


def cmd_check(a):
    if "local" in a.source:
        local_db()  # missing: say so before the export
    ANSWERS["fresh"] = a.fresh
    parts, names = read_parts(export_netlist(find_schematic(a.path)), a.field)
    bare = [p["ref"] for p in parts if bare_copper(p)]
    parts = [p for p in parts if not bare_copper(p)]
    lines = group(parts)
    if not lines:
        die("no parts to fit in the schematic")
    answers = ask(lines, a.source)
    needs = [len(line["refs"]) * a.qty for line in lines]
    wanted = {s: demand(needs, answers[s]) for s in a.source}
    rows, bad, total = [], 0, {s: dict(cost=0.0, ok=0, priced=0) for s in a.source}
    for i, line in enumerate(lines):
        need = needs[i]
        got = {s: answers[s][i] for s in a.source}
        every = {s: wanted[s][r["sku"]] for s, r in got.items() if r}
        notes = findings(line, got, need, every)
        bad += bool(notes)
        row = dict(refs=" ".join(line["refs"]), need=need, value=line["value"], mpn=line["mpn"])
        for s, r in got.items():
            unit = price_at(r["breaks"], every[s]) if r else None
            total[s]["cost"] += (unit or 0) * need
            total[s]["priced"] += unit is not None
            total[s]["ok"] += bool(r and r["stock"] >= every[s])
            row |= {f"{s}_sku": r["sku"] if r else "", f"{s}_stock": r["stock"] if r else "",
                    f"{s}_unit_usd": "" if unit is None else unit}
            if s != "digikey":
                row[f"{s}_type"] = r["kind"] if r else ""
        row["findings"] = "; ".join(notes)
        rows.append(row)
    print(f"{len(parts)} parts, {len(lines)} lines, {a.qty} boards; fields: "
          + ", ".join(f"{k} = '{n}'" for k, n in names.items()))
    if bare:
        print(f"left out, only copper or a hole: {', '.join(sorted(bare, key=natural))}")
    shown = rows if a.all else [r for r in rows if r["findings"]]
    print("lines:" if a.all else f"lines with findings ({bad}; --all shows every line):")
    if shown:
        print("  " + " | ".join(rows[0]))
    for r in shown:
        print("  " + " | ".join(str(v) for v in [r["refs"] if len(r["refs"]) < 40 else r["refs"][:37] + "…",
                                                 *list(r.values())[1:]]))
    for s, t in total.items():
        print(f"{s}: {t['ok']} of {len(lines)} lines in stock; ${t['cost']:.2f} for the batch, "
              f"{t['priced']} lines with a price")
    if "jlcpcb" in a.source:
        old = ANSWERS["oldest"] / 60
        print(f"jlcpcb: answers of {time.strftime('%Y-%m-%d %H:%M')}" if not old else
              f"jlcpcb: saved answers, the oldest {old:.0f} min old; before an order repeat with --fresh")
    if "local" in a.source:
        print(f"local: JLCPCB data of {local.created_of(local_db())[:10]}; before an order check with --source jlcpcb")
    s = next((s for s in a.source if s != "digikey"), None)
    if s:
        kinds = [r[f"{s}_type"] for r in rows]
        ext = {r[f"{s}_sku"] for r in rows if r[f"{s}_type"] == "extended"}
        print(f"jlcpcb types: basic {kinds.count('basic')}, preferred {kinds.count('preferred')}, "
              f"extended {kinds.count('extended')} lines ({len(ext)} loading fees)")
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, rows[0])
            w.writeheader()
            w.writerows(rows)
        print(f"wrote {a.csv}")
    return 1 if bad else 0


# ---------- writing fields ----------

def sheets(sch):
    """The schematic and every sheet file below it."""
    todo, seen = [sch], []
    while todo:
        f = todo.pop()
        if f in seen or not f.exists():
            continue
        seen.append(f)
        todo += [(f.parent / n).resolve() for n in
                 re.findall(r'\(property "Sheetfile" "([^"]+)"', f.read_text(encoding="utf-8"))]
    return seen


def quoted(v):
    return v.replace("\\", "\\\\").replace('"', '\\"')


NEW_FIELD = '''
		(property "{name}" "{value}"
			(at {x} {y} 0)
			(show_name no)
			(do_not_autoplace no)
			(hide yes)
			(effects
				(font
					(size 1.27 1.27)
				)
			)
		)'''


def edit_symbol(sym, values):
    """The text of a placed symbol with these fields; everything else as it was."""
    for name, value in values.items():
        m = re.search(r'(\(property "' + re.escape(quoted(name)) + r'" ")((?:[^"\\]|\\.)*)(")', sym)
        if m:
            sym = sym[:m.start(2)] + quoted(value) + sym[m.end(2):]
            continue
        x, y = re.search(r"\(at ([-\d.]+) ([-\d.]+)", sym).groups()
        end, pos = None, 0
        while (b := block(sym, "property", pos)):
            end = pos = b[1]
        sym = sym[:end] + NEW_FIELD.format(name=quoted(name), value=quoted(value), x=x, y=y) + sym[end:]
    return sym


def references(sym, owner=None):
    """References of a placed symbol, several on a repeated sheet. owner = (project name, uuid of the root sheet):
    only that project's; a sheet copied from or shared with another project also carries the other's references."""
    found, pos = [], 0
    while (b := block(sym, "project", pos)):
        pos, p = b[1], sym[b[0]:b[1]]
        name = re.match(r'\(project\s+"((?:[^"\\]|\\.)*)"', p)
        found += [(name[1] if name else "", path, ref) for path, ref in
                  re.findall(r'\(path\s+"([^"]*)"\s*\(reference\s+"([^"]+)"\)', p)]
    if not found:  # no instance data of the usual form
        return set(re.findall(r'\(reference "([^"]+)"\)', sym))
    if owner:
        name, root = owner
        found = [x for x in found if not root or x[1].split("/")[1:2] == [root]]
        found = [x for x in found if x[0] == name] or found
    return {ref for *_, ref in found}


def edit_sheet(text, wanted, owner=None, shared=None):
    """(new text, refs found): wanted = {ref: {field name: value}}. shared (a list) gets the sets of references that
    one symbol of a repeated sheet has: a field change reaches all of them."""
    found, out, last = set(), [], 0
    lib = block(text, "lib_symbols")
    pos = lib[1] if lib else 0
    while (b := block(text, "symbol", pos)):
        pos = b[1]
        sym = text[b[0]:b[1]]
        every = references(sym, owner)
        refs = every & set(wanted)
        if refs and every - set(wanted) and shared is not None:
            shared.append((refs, every - set(wanted)))
        if refs:
            found |= refs
            out += [text[last:b[0]], edit_symbol(sym, {k: v for r in sorted(refs) for k, v in wanted[r].items()})]
            last = b[1]
    return "".join(out) + text[last:], found


def write_fields(sch, wanted, write):
    files, left, shared = [], set(wanted), []
    head = re.search(r'^\s*\(uuid\s+"?([0-9a-fA-F-]+)"?\)', sch.read_text(encoding="utf-8"), re.M)
    owner = sch.stem, head[1] if head else ""
    for f in sheets(sch):
        with open(f, encoding="utf-8", newline="") as h:
            text = h.read()
        new, found = edit_sheet(text, wanted, owner, shared)
        left -= found
        if new != text:
            files.append((f, new))
    for refs, others in shared:
        print(f"  NOTE: {', '.join(sorted(refs, key=natural))}: the same symbol on a repeated sheet is also "
              f"{', '.join(sorted(others, key=natural))}: the change reaches them too")
    if left:
        die("not in the schematic: " + ", ".join(sorted(left, key=natural)))
    if not files:
        print("nothing to change")
        return 0
    if not write:
        print(f"dry run: {', '.join(f.name for f, _ in files)} would change; repeat with --write")
        return 0
    locks = [x for f, _ in files for x in open_locks(f.parent, f.stem)] + open_locks(sch.parent, sch.stem)
    if locks:
        die(f"open in KiCad ({', '.join(sorted(set(locks)))}): it would overwrite the edit. Save and close it first", 4)
    for f, new in files:
        write_atomic(f, new)
        print(f"wrote {f}")
    return 0


def cmd_fill(a):
    sch = find_schematic(a.path)
    parts, names = read_parts(export_netlist(sch), a.field)
    lines = [x for x in group(parts) if (x["mpn"] or any(x[SOURCES[s][1]] for s in a.source))
             and not (x["mpn"] and all(x[SOURCES[s][1]] for s in a.source))]
    wanted = {}
    for s in a.source:
        own = SOURCES[s][1]
        todo = [x for x in lines if (x["mpn"] or x[own]) and not (x["mpn"] and x[own])]
        for x, r in zip(todo, ask(todo, [s])[s]):
            if not r:
                print(f"  {' '.join(x['refs'])}: {s} has no {x['mpn'] or x[own]}")
                continue
            new = {k: v for k, v in (("mpn", r["mpn"]), (own, r["sku"])) if v and not x[k]}
            x.update(new)  # the next source finds the part by the mpn from this one
            print(f"  {' '.join(x['refs'])} ({x['value']}): " + ", ".join(f"{names[k]} = {v}" for k, v in new.items()))
            for ref in x["refs"]:
                wanted.setdefault(ref, {}).update({names[k]: v for k, v in new.items()})
    if not wanted:
        print("no empty field could be filled")
        return 1
    return write_fields(sch, wanted, a.write)


def field_name(k, names, present):
    """The project's field for a name typed on the command line, whatever its case and punctuation."""
    for key, known in NAMES.items():
        if plain(k) in {plain(n) for n in known} | {plain(names[key])}:
            return names[key]
    return k if k in present else next((n for n in sorted(present) if plain(n) == plain(k)), k)


def lcsc_part(code):
    """The part with this LCSC number: from the local database if there is one, else one request (kept 6 h)."""
    if local.DB.exists() and (r := local.by_code(code, local_db())):
        return r
    return saved(code, lambda: jlcpcb.by_code(code))


def contradictions(pairs):
    """Messages for {(mpn, lcsc)} that name different parts. A failed lookup is said, it does not stop the edit."""
    out = []
    for mpn, lcsc in sorted(pairs):
        code = lcsc_code(lcsc)
        if not code:
            out.append(f"lcsc '{lcsc}' is not an LCSC number")
            continue
        try:
            r = lcsc_part(code)
        except SystemExit:  # said on stderr
            out.append(f"{code} against mpn {mpn or '-'}: NOT checked")
            continue
        if not r:
            out.append(f"{code}: no such part at JLCPCB")
        elif mpn and norm_mpn(mpn) != norm_mpn(r["mpn"] or ""):
            out.append(f"{code} is {r['mpn']}, mpn says {mpn}: two different parts")
    return out


def cmd_set(a):
    sch = find_schematic(a.path)
    parts, names = read_parts(export_netlist(sch), a.field)
    now = {p["ref"]: p["fields"] for p in parts}
    values, present = {}, {n for p in parts for n in p["fields"]}
    for v in a.values:
        if "=" not in v:
            die(f"'{v}': field=value")
        k, value = v.split("=", 1)
        if plain(k) in ("reference", "value", "footprint"):
            die(f"{k}: not a part number field; change it in KiCad")
        values[field_name(k, names, present)] = value
    refs = [r for r in re.split(r"[,\s]+", a.refs) if r]
    for r in refs:
        print(f"  {r}: " + ", ".join(f"{k}: '{now.get(r, {}).get(k, '')}' -> '{v}'" for k, v in values.items()))
    if {names["mpn"], names["lcsc"]} & set(values):
        after = [{**now.get(r, {}), **values} for r in refs]
        pairs = {(f.get(names["mpn"]) or "", f.get(names["lcsc"]) or "") for f in after}
        for msg in contradictions({p for p in pairs if p[1]}):
            print(f"  WARN: {msg}")
    return write_fields(sch, {r: dict(values) for r in refs}, a.write)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def sources(text):
        out = [x.strip().lower() for x in text.split(",") if x.strip()]
        if not out or set(out) - set(SOURCES):
            raise argparse.ArgumentTypeError(f"choose from {', '.join(SOURCES)}")
        return out

    def field(text):
        k, eq, n = text.partition("=")
        if k not in NAMES or not n:
            raise argparse.ArgumentTypeError(f"<{'|'.join(NAMES)}>=<name of the field in the project>")
        return k, n
    c = sub.add_parser("check", help="part numbers, stock, price, status of every BOM line")
    f = sub.add_parser("fill", help="fill empty mpn and supplier fields")
    s = sub.add_parser("set", help="write fields of the named parts")
    for p, func in ((c, cmd_check), (f, cmd_fill), (s, cmd_set)):
        p.add_argument("path", help=".kicad_pro, .kicad_sch or the project folder")
        p.add_argument("--field", type=field, action="append", default=[], help="mpn=<name of the field in the project>")
        p.set_defaults(func=func)
    for p in (c, f):
        p.add_argument("--source", type=sources, default=["jlcpcb"], help="jlcpcb (live), local (local.py), digikey; default: jlcpcb")
    c.add_argument("--qty", type=int, default=1, help="boards in the batch")
    c.add_argument("--all", action="store_true", help="every line, not only those with findings")
    c.add_argument("--fresh", action="store_true", help="ask jlcpcb.com again instead of answers saved up to 6 h ago")
    c.add_argument("--csv", help="also write the table to this file")
    s.add_argument("refs", help="R1,R2,C5")
    s.add_argument("values", nargs="+", help="field=value: mpn=…, lcsc=…, digikey=… or the field's own name")
    for p in (f, s):
        p.add_argument("--write", action="store_true")
    a = ap.parse_args()
    a.field = dict(a.field)
    if a.cmd == "check" and a.qty < 1:
        die("--qty: at least 1")
    sys.exit(a.func(a))


if __name__ == "__main__":
    run(main)

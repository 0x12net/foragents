#!/usr/bin/env python3
"""JLCPCB parts search in a local database: parameters with real limits, whole BOMs, no requests per part.

Two public databases, merged by `update` into one SQLite file:
  parameters as numbers   https://yaqwsx.github.io/jlcparts          (~500k parts; its stock is months old, not used)
  stock, price, type      https://bouni.github.io/kicad-jlcpcb-tools (~840k parts, all but long obsolete; days old)
Parts only in the second one have parameters when they can be read from the description (chip resistors, ceramic
capacitors, inductors); the others are found by words. Output format matches jlcpcb.py (the live catalog).

Database folder: $JLCPARTS_DIR, else <data>/jlcparts.
Exit codes: 0 done, 1 nothing found (detail), 2 error (no database, network, wrong input).

Examples:
  local.py status
  local.py update --yes
  local.py search --attr Capacitance=10uF --min "Rated Voltage=25V" --package 0805 --in-stock --brief
  local.py search ldo --attr "Output Voltage=3.3V" --min "Output Current=500mA" --in-stock --brief
  local.py values --category capacitor                 # parameter names; with a name: its values
  local.py detail C25744 C15850 --brief
"""
import argparse
import collections
import concurrent.futures
import contextlib
import datetime
import gzip
import hashlib
import http.client
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3] / "shared")]
from catalog import (brief_option, detail_result, filter_options, limit_option, parse_attrs, quantity,  # noqa: E402
                     short_name, show)
from part_numbers import lcsc_code, norm_mpn  # noqa: E402
from script_runtime import DATA, die, run  # noqa: E402

STOCK = "https://bouni.github.io/kicad-jlcpcb-tools"
STOCK_DB, STOCK_CHUNKS = "current-parts-fts5.db", "chunk_num_current_parts_fts5.txt"
BASE = "https://yaqwsx.github.io/jlcparts/data"
UA = "foragents-local/1.0"


DIR = Path(os.environ.get("JLCPARTS_DIR") or DATA / "jlcparts")
DB = DIR / "components.sqlite"

VERSION = 3  # of the schema below; an older database must be updated
SCHEMA = f"""
PRAGMA user_version = {VERSION};
CREATE TABLE components (
  id INTEGER PRIMARY KEY, lcsc TEXT, mpn TEXT, mpn_norm TEXT, manufacturer TEXT, package TEXT, type TEXT,
  stock INTEGER, prices TEXT, description TEXT, category TEXT, datasheet TEXT, attrs TEXT);
CREATE TABLE attrs (id INTEGER PRIMARY KEY, name TEXT, text TEXT, vals TEXT);
CREATE TABLE has (attr INTEGER, part INTEGER, PRIMARY KEY (attr, part)) WITHOUT ROWID;
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""
INDEXES = """
CREATE INDEX idx_mpn ON components(mpn_norm);
CREATE INDEX idx_attr ON attrs(name);
"""
# kind of a jlcparts value -> unit; the values are in these units without a prefix
UNITS = {"resistance": "Ω", "capacitance": "F", "inductance": "H", "voltage": "V", "current": "A", "power": "W",
         "frequency": "Hz", "time": "s", "charge": "C", "energy": "J", "percentage": "%", "temperature": "℃",
         "decibel": "dB", "temperature_coefficient": "ppm/℃"}
PREFIXED = {"Ω", "F", "H", "V", "A", "W", "Hz", "s", "C", "J"}
# jlcpcb.py (live catalog) name -> name here
SAME = {"voltage rating": "Rated Voltage", "current rating": "Rated Current", "dc resistance(dcr)": "DC Resistance",
        "power(watts)": "Power"}


def fetch(name, sha256=None, base=BASE):
    req = urllib.request.Request(f"{base}/{name}", headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            break
        except (OSError, http.client.HTTPException) as e:
            if attempt == 2:
                raise RuntimeError(f"{name}: {e}")
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError(f"{name}: sha256 mismatch")
    return data


def number(v, unit=""):
    """0.0625, "W" -> 62.5mW."""
    if unit not in PREFIXED or not v:
        return f"{v:g}{unit}"
    for prefix, f in (("G", 1e9), ("M", 1e6), ("k", 1e3), ("", 1), ("m", 1e-3), ("u", 1e-6), ("n", 1e-9), ("p", 1e-12)):
        if abs(v) >= f * (1 - 1e-9) and not (unit == "F" and prefix == "m"):
            break
    return f"{float(f'{v / f:.6g}'):g}{prefix}{unit}"


def attribute(spec):
    """(text, [[number, unit]]) of a jlcparts attribute: {"format": "${a} ~ ${b}", "values": {"a": [5.0, "voltage"]}}."""
    vals, words = [], {}
    for key, (v, kind, *_) in (spec.get("values") or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            unit = UNITS.get(kind, "")
            vals.append([v, unit])
            words[key] = number(v, unit)
        else:
            words[key] = str(v)
    if len(vals) == 2 == len(words) and vals[0][0] == -vals[1][0]:
        return "±" + number(abs(vals[0][0]), vals[0][1]), vals
    text = re.sub(r"\$\{([^}]*)\}", lambda m: words.get(m[1], "?"), spec.get("format") or " ".join(words.values()))
    return text, vals


def stock_mark(chunks):
    """What tells one build of the stock database from the next: size and date of its last chunk."""
    req = urllib.request.Request(f"{STOCK}/{STOCK_DB}.zip.{chunks:03d}", method="HEAD", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return f"{r.headers.get('Last-Modified')} {r.headers.get('Content-Length')}"


# category word -> parameters that its descriptions give without ambiguity: (name, pattern)
SI_NUMBER = r"(?<![\w.@~])\d[\d.]*[pnumkM]?"
FROM_TEXT = {
    "chip resistor": [("Resistance", SI_NUMBER + r"Ω(?![\w@/])"), ("Power", SI_NUMBER + r"W(?![\w@/])"),
                      ("Tolerance", r"±[\d.]+%(?!/)")],
    "multilayer ceramic": [("Capacitance", SI_NUMBER + r"F(?![\w@/])"), ("Rated Voltage", SI_NUMBER + r"V(?![\w@/~])"),
                           ("Tolerance", r"±[\d.]+%(?!/)"),
                           ("Temperature Coefficient", r"\b(?:C0G|NP0|X[5678][RSTP]|Y5[VPU]|U2J)\b")],
    "inductor": [("Inductance", SI_NUMBER + r"H(?![\w@/])"), ("DC Resistance", SI_NUMBER + r"Ω(?![\w@/])"),
                 ("Tolerance", r"±[\d.]+%(?!/)")],
}


def from_description(category, text):
    """[(name, text, [[number, unit]])] of a part without a parameter record; a value given twice is left out."""
    out = []
    for word, params in FROM_TEXT.items():
        if word not in category.lower():
            continue
        for name, pattern in params:
            found = set(re.findall(pattern, text))
            if len(found) != 1:
                continue
            value = found.pop()
            n = quantity(value.lstrip("±"))
            vals = [] if not n else [[-n[0], n[1]], [n[0], n[1]]] if value[0] == "±" else [list(n)]
            out.append((name, value if not n or value[0] == "±" else number(*n), vals))
        break
    return out


def merge_stock(db, chunks, next_attr):
    """Stock, price and type of every part from the stock database; parts missing in it have no stock. -> its date."""
    with tempfile.TemporaryDirectory(dir=DIR) as tmp:
        packed = Path(tmp) / "stock.zip"
        with open(packed, "wb") as f:
            for i in range(1, chunks + 1):  # a plain byte split of one zip
                f.write(fetch(f"{STOCK_DB}.zip.{i:03d}", base=STOCK))
        with zipfile.ZipFile(packed) as z:
            z.extract(STOCK_DB, tmp)
        packed.unlink()
        src = sqlite3.connect(Path(tmp) / STOCK_DB)
        date = src.execute("SELECT last_update FROM meta").fetchone()[0]
        have = dict(db.execute("SELECT lcsc, id FROM components"))
        part, new, update, ids, has, attrs = max(have.values(), default=0), [], [], {}, [], []
        for r in src.execute('SELECT "LCSC Part", "First Category", "Second Category", "MFR.Part", "Package", '
                             '"Manufacturer", "Library Type", "Description", "Datasheet", "Price", "Stock" FROM parts'):
            code, c1, c2, mpn, package, maker, kind, text, sheet, price, stock = r
            prices = ", ".join(f"{q}+: ${p}" for q, p in re.findall(r"(\d+)-\d*:([\d.]+)", price or ""))
            kind, stock = (kind or "").lower(), int(stock or 0)
            if code in have:
                update.append((kind, stock, prices, have[code]))
                continue
            if re.fullmatch(r"C99\d{8}", code):  # consigned by a customer, not for sale
                continue
            part += 1
            own = []
            for name, value, vals in from_description(f"{c1} / {c2}", text or ""):
                key = name, value
                if key not in ids:
                    ids[key] = next_attr + len(ids)
                    attrs.append((ids[key], name, value, json.dumps(vals)))
                own.append(ids[key])
            has += [(x, part) for x in own]
            new.append((part, code, mpn, norm_mpn(mpn or ""), maker, package, kind, stock, prices, text,
                        f"{c1} / {c2}", sheet if (sheet or "").startswith("http") else None, json.dumps(own)))
        src.close()
    db.executemany("UPDATE components SET type = ?, stock = ?, prices = ? WHERE id = ?", update)
    db.executemany("INSERT INTO components VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", new)
    db.executemany("INSERT INTO attrs VALUES (?,?,?,?)", attrs)
    db.executemany("INSERT INTO has VALUES (?,?)", has)
    return date


def cmd_update(a):
    try:
        return update(a)
    except (RuntimeError, OSError, http.client.HTTPException, sqlite3.Error, zipfile.BadZipFile, ValueError,
            KeyError) as e:
        DB.with_suffix(".tmp").unlink(missing_ok=True)
        die(f"update failed: {type(e).__name__}: {e}. The old database, if any, is unchanged; try later or work online")


def update(a):
    if not a.yes:
        die("update downloads two public parts databases (~220 MB; 1 GB free space while it works, ~0.5 GB after). "
                 "The first time only when the user agreed. Run with --yes.")
    DIR.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(fetch("manifest.json"))
    if manifest.get("version") != 4:
        print(f"warning: manifest version {manifest.get('version')}, expected 4", file=sys.stderr)
    chunks = int(fetch(STOCK_CHUNKS, base=STOCK))
    mark = stock_mark(chunks)
    now = cmd_status(a)
    if now.get("usable") and now["marks"] == [manifest.get("created"), mark] and now["skipped_shards"] == "0":
        print("already the latest data", file=sys.stderr)
        return now
    files = manifest["files"]
    lut_name = manifest["attributesLut"]
    lut = json.loads(gzip.decompress(fetch(lut_name, files.get(lut_name, {}).get("sha256"))))
    attrs = {i: (x[0], *attribute(x[1])) for i, x in enumerate(lut)
             if isinstance(x, list) and len(x) >= 2 and isinstance(x[1], dict)}

    jobs = [(name, c) for c in manifest["categories"] for name in c.get("shards", [])]
    tmp = DB.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;" + SCHEMA)  # a temporary file until complete
    db.executemany("INSERT INTO attrs VALUES (?,?,?,?)", ((i, n, t, json.dumps(v)) for i, (n, t, v) in attrs.items()))

    def load(job):
        name, cat = job
        return cat, gzip.decompress(fetch(name, files.get(name, {}).get("sha256"))).decode()

    db.executescript("CREATE UNIQUE INDEX idx_lcsc ON components(lcsc)")  # first: a part of two shards is kept once
    done = skipped = part = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for fut in concurrent.futures.as_completed([pool.submit(load, j) for j in jobs]):
            try:
                cat, text = fut.result()
            except RuntimeError as e:
                skipped += 1
                print(f"skipped {e}", file=sys.stderr)
                continue
            lines = [l for l in text.splitlines() if l]
            if not lines:
                continue
            sch = json.loads(lines[0])
            rows, has = [], []
            for line in lines[1:]:
                r = json.loads(line)
                g = lambda k: r[sch[k]] if k in sch and sch[k] < len(r) else None
                ids = [x for x in g("attributes") or [] if x in attrs]
                own = {attrs[x][0]: attrs[x][1] for x in ids}
                kind = own.get("Basic/Extended", "").lower()
                part += 1
                rows.append((part, lcsc_code(g("lcsc")), g("mfr"), norm_mpn(g("mfr") or ""), own.get("Manufacturer"),
                             own.get("Package"), kind if kind in ("basic", "preferred") else "extended",
                             0,  # stock, price, type: merge_stock
                             "", g("description"),
                             f"{cat.get('category')} / {cat.get('subcategory')}", g("datasheet"), json.dumps(ids)))
                has += [(x, part) for x in set(ids)]
            db.executemany("INSERT OR IGNORE INTO components VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            db.executemany("INSERT INTO has VALUES (?,?)", has)
            done += 1
            if done % 100 == 0:
                print(f"  {done}/{len(jobs)}", file=sys.stderr)
    print("stock and prices…", file=sys.stderr)
    stock_date = merge_stock(db, chunks, max(attrs, default=0) + 1)
    db.executescript(INDEXES)
    db.executemany("INSERT INTO meta VALUES (?,?)",
                   [("stock_date", stock_date), ("skipped_shards", str(skipped)),
                    ("marks", json.dumps([manifest.get("created"), mark]))])
    db.commit()
    db.close()
    tmp.replace(DB)
    return cmd_status(a)


def open_db():
    if not DB.exists():
        die(f"database not found: {DB}. Run `local.py update --yes`.")
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error as e:
        db.close()
        die(f"{DB}: {e}. Run `local.py update --yes`.")
    if version != VERSION:
        db.close()
        die(f"{DB} was made by an older version. Run `local.py update --yes`.")
    db.row_factory = sqlite3.Row
    return db


def created_of(db):
    r = db.execute("SELECT value FROM meta WHERE key='stock_date'").fetchone()
    return r[0] if r else None


def cmd_status(a):
    if not DB.exists():
        return {"db": str(DB), "exists": False, "usable": False}
    try:
        with contextlib.closing(sqlite3.connect(f"file:{DB}?mode=ro", uri=True)) as db:
            return status(db)
    except (sqlite3.Error, ValueError) as e:
        return {"db": str(DB), "exists": True, "usable": False, "error": f"{e}: run `local.py update --yes`"}


def status(db):
    meta = dict(db.execute("SELECT key, value FROM meta"))
    count = db.execute("SELECT COUNT(*) FROM components").fetchone()[0]
    try:
        made = datetime.date.fromisoformat((meta.get("stock_date") or "")[:10])
        age = (datetime.date.today() - made).days
    except (ValueError, TypeError):
        age = None
    return {"db": str(DB), "exists": True, "usable": db.execute("PRAGMA user_version").fetchone()[0] == VERSION,
            "components": count, "stock_date": meta.get("stock_date"), "stock_age_days": age,
            "marks": json.loads(meta.get("marks") or "[]"),
            "skipped_shards": meta.get("skipped_shards"), "size_mb": round(DB.stat().st_size / 1e6)}


def row(db, r, created):
    ids = json.loads(r["attrs"])
    params = {} if not ids else dict(db.execute(
        f"SELECT name, text FROM attrs WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall())
    for k in ("Manufacturer", "Package", "Basic/Extended", "Status"):
        params.pop(k, None)
    return {"lcsc": r["lcsc"], "mpn": r["mpn"], "manufacturer": r["manufacturer"], "package": r["package"],
            "type": r["type"], "jlc_stock": r["stock"], "prices": r["prices"],
            "category": r["category"], "params": params, "description": r["description"], "datasheet": r["datasheet"],
            "url": f"https://jlcpcb.com/partdetail/{r['lcsc']}", "stock_date": created}


def attribute_name(db, name):
    """The database's spelling of a parameter name; exit with similar names if there is none."""
    want = SAME.get(name.lower(), name)
    r = db.execute("SELECT name FROM attrs WHERE name = ? COLLATE NOCASE LIMIT 1", (want,)).fetchone()
    if r:
        return r[0]
    near = [x[0] for x in db.execute("SELECT DISTINCT name FROM attrs WHERE name LIKE ? ORDER BY length(name) LIMIT 8",
                                     (f"%{want.split()[0]}%",))]
    die(f"no parameter '{name}'" + (f"; similar: {', '.join(near)}" if near else "") + "; all: `values`")


def fits(op, wanted, text, vals):
    """Whether an attribute meets --attr (=), --min (>=) or --max (<=). Limits look at the largest magnitude of the
    values in the asked unit: 5 % for ±5 %, 125 ℃ for -55 ℃ ~ 125 ℃."""
    q = quantity(wanted.lstrip("±")) or (re.fullmatch(r"\d+(?:\.\d*)?|\.\d+", wanted) and (float(wanted), ""))
    nums = [v for v, unit in vals if q and unit == q[1]]
    if op == "=":
        return text.lower() == wanted.lower() or any(math.isclose(v, q[0], rel_tol=1e-3) for v in nums)
    if not q:
        die(f"'{wanted}': a limit needs a number with a unit, e.g. 25V, 100mW, 2A")
    big = max(map(abs, nums), default=None)
    return big is not None and (big >= q[0] * (1 - 1e-9) if op == ">" else big <= q[0] * (1 + 1e-9))


def conditions(db, a):
    """(SQL condition, arguments) of the options common to search and values."""
    where, args = [], []
    for column, v in (("package", a.package), ("type", "basic" if a.basic else None)):
        if v:
            where.append(f"{column} = ? COLLATE NOCASE")
            args.append(v)
    if a.in_stock:
        where.append("stock > 0")
    for word in (a.category or "").split():
        where.append("category LIKE ?")
        args.append(f"%{word}%")
    for op, pairs in (("=", a.attr), (">", a.min), ("<", a.max)):
        wanted_by_name = {}
        for name, wanted in parse_attrs(pairs).items():  # one parameter may come under two spellings
            wanted_by_name.setdefault(attribute_name(db, name), []).extend(wanted)
        for own, wanted in wanted_by_name.items():
            test = any if op == "=" else all  # repeated --attr: or; repeated limits: and
            ids = [r["id"] for r in db.execute("SELECT id, text, vals FROM attrs WHERE name = ?", (own,))
                   if test(fits(op, w, r["text"], json.loads(r["vals"])) for w in wanted)]
            where.append(f"id IN (SELECT part FROM has WHERE attr IN ({','.join(map(str, ids)) or 'NULL'}))")
    return " AND ".join(where) or "1", args


def cmd_search(a):
    with contextlib.closing(open_db()) as db:
        return search(db, a)


def search(db, a):
    cond, args = conditions(db, a)
    for word in (a.keyword or "").split():
        cond += " AND (mpn LIKE ? OR description LIKE ? OR manufacturer LIKE ? OR category LIKE ?)"
        args += [f"%{word}%"] * 4
    if cond == "1":
        die("need a keyword, --attr, --min/--max, --category or another filter")
    total = db.execute(f"SELECT COUNT(*) FROM components WHERE {cond}", args).fetchone()[0]
    found = db.execute(f"SELECT * FROM components WHERE {cond} ORDER BY type = 'basic' DESC, type = 'preferred' DESC, "
                       "stock DESC LIMIT ?", args + [a.limit]).fetchall()
    created = created_of(db)
    return {"total": total, "items": [row(db, r, created) for r in found]}


def cmd_values(a):
    """Parameter names of the matching parts, or the values of one, the most frequent first."""
    with contextlib.closing(open_db()) as db:
        values(db, a)


def values(db, a):
    cond, args = conditions(db, a)
    used = collections.Counter()
    for (ids,) in db.execute(f"SELECT attrs FROM components WHERE {cond}", args):
        used.update(json.loads(ids))
    own = attribute_name(db, a.name) if a.name else None
    count = collections.Counter()
    for i, name, text in db.execute("SELECT id, name, text FROM attrs" + (" WHERE name = ?" if own else ""), [own] if own else []):
        if i in used:
            count[text if own else name] += used[i]
    for text, n in count.most_common(a.limit):
        print(f"{text}  ({n})")


def by_code(code, db):
    """The part with this LCSC number, or None."""
    r = db.execute("SELECT * FROM components WHERE lcsc = ?", (lcsc_code(code),)).fetchone()
    return row(db, r, created_of(db)) if r else None


def by_mpn(mpn, db):
    """The part with exactly this MPN (punctuation ignored), or None. Several: Basic first, then the largest stock."""
    if not norm_mpn(mpn):  # "?", "-": would match parts without an MPN
        return None
    r = db.execute("SELECT * FROM components WHERE mpn_norm = ? ORDER BY type = 'basic' DESC, type = 'preferred' DESC, "
                   "stock DESC LIMIT 1", (norm_mpn(mpn),)).fetchone()
    return row(db, r, created_of(db)) if r else None


def cmd_detail(a):
    items, missing = [], []
    with contextlib.closing(open_db()) as db:
        for code in a.codes:
            r = by_code(code, db)
            items.append(r) if r else missing.append(code)
    return detail_result(items, missing)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="whether the database exists, catalog date, size").set_defaults(fn=cmd_status)
    u = sub.add_parser("update", help="download and build the database (~220 MB, ~0.5 GB on disk)")
    u.add_argument("--yes", action="store_true", help="confirm the download")
    u.set_defaults(fn=cmd_update)
    s = sub.add_parser("search", help="words (each in the number, description, maker or category) and parameters")
    s.add_argument("keyword", nargs="?")
    s.set_defaults(fn=cmd_search)
    v = sub.add_parser("values", help="parameter names of the matching parts; with a name: its values")
    v.add_argument("name", nargs="?")
    v.set_defaults(fn=cmd_values)
    for p_ in (s, v):
        p_.add_argument("--attr", action="append", default=[], help="Capacitance=100nF, equal; repeated name: or")
        p_.add_argument("--min", action="append", default=[], help='"Rated Voltage=25V": at least')
        p_.add_argument("--max", action="append", default=[], help='"DC Resistance=100mΩ": at most')
        p_.add_argument("--category", help="words of the category, e.g. \"chip resistor\"")
        filter_options(p_)
        limit_option(p_)
    d = sub.add_parser("detail", help="part details by LCSC number")
    d.add_argument("codes", nargs="+", help="one or more LCSC numbers")
    d.set_defaults(fn=cmd_detail)
    for p_ in (s, d):
        brief_option(p_)
    a = ap.parse_args()
    res = a.fn(a)
    if res is None:  # values prints itself
        return
    if "items" not in res:  # status, update
        print(json.dumps(res, ensure_ascii=False))
    else:
        show(res, a.brief, short_name)


if __name__ == "__main__":
    run(main)

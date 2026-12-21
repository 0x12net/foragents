#!/usr/bin/env python3
"""Offline JLCPCB parts search in a local copy of the jlcparts database.

Database: https://yaqwsx.github.io/jlcparts (updated daily, ~500k parts).
`update` downloads it and builds SQLite; the other commands work offline.
Output format matches jlcpcb.py. Python 3.8+ standard library only.

Database folder: $JLCPARTS_DIR, else <data>/jlcparts; <data> = --data=<dir>, else $CLAUDE_PLUGIN_DATA,
else ~/.claude/plugins/data/foragents-0x12net.

Examples:
  jlcparts.py status
  jlcparts.py update --yes          # downloads tens of MB: only with the user's permission
  jlcparts.py search "10k" --package 0402 --basic --brief
  jlcparts.py detail C25744 C15850 --brief
"""
import argparse
import concurrent.futures
import gzip
import hashlib
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://yaqwsx.github.io/jlcparts/data"
UA = "foragents-jlcparts/1.0"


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
DIR = Path(os.environ.get("JLCPARTS_DIR") or DATA / "jlcparts")
DB = DIR / "components.sqlite"

SCHEMA = """
CREATE TABLE components (
  lcsc TEXT PRIMARY KEY, mpn TEXT, manufacturer TEXT, package TEXT, type TEXT,
  stock INTEGER, prices TEXT, description TEXT, category TEXT, subcategory TEXT, datasheet TEXT);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""


def fetch(name, sha256=None):
    req = urllib.request.Request(f"{BASE}/{name}", headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            break
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 2:
                raise RuntimeError(f"{name}: {e}")
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError(f"{name}: sha256 mismatch")
    return data


def primary(attr):
    """Primary value of a jlcparts attribute: values[primary][0]."""
    if not isinstance(attr, dict):
        return None
    values = attr.get("values") or {}
    for key in [attr.get("primary"), "default", "identifier", *values]:
        v = values.get(key) if key else None
        if isinstance(v, list) and v and v[0] is not None:
            return str(v[0])
    return None


def norm_code(v):
    s = str(v).strip().upper()
    return s if s.startswith("C") else "C" + s


def cmd_update(a):
    if not a.yes:
        sys.exit("update downloads the whole jlcparts database (~500k parts, ~1300 files, "
                 "tens of MB). Run with --yes after the user allows it.")
    DIR.mkdir(parents=True, exist_ok=True)
    print("manifest...", file=sys.stderr)
    manifest = json.loads(fetch("manifest.json"))
    if manifest.get("version") != 4:
        print(f"warning: manifest version {manifest.get('version')}, expected 4", file=sys.stderr)
    files = manifest["files"]
    lut_name = manifest["attributesLut"]
    lut = json.loads(gzip.decompress(fetch(lut_name, files.get(lut_name, {}).get("sha256"))))

    jobs = [(name, c) for c in manifest["categories"] for name in c.get("shards", [])]
    tmp = DB.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA)

    def load(job):
        name, cat = job
        return cat, gzip.decompress(fetch(name, files.get(name, {}).get("sha256"))).decode()

    done = skipped = 0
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
            rows = []
            for line in lines[1:]:
                r = json.loads(line)
                g = lambda k: r[sch[k]] if k in sch and sch[k] < len(r) else None
                attrs = {}
                for i in g("attributes") or []:
                    if isinstance(i, int) and 0 <= i < len(lut) and isinstance(lut[i], list) and len(lut[i]) >= 2:
                        attrs[lut[i][0]] = lut[i][1]
                kind = (primary(attrs.get("Basic/Extended")) or "").lower()
                typ = kind if kind in ("basic", "preferred") else "extended"
                tiers = sorted((t for t in g("price") or [] if isinstance(t, dict)),
                               key=lambda t: t.get("qFrom") or 0)
                prices = ", ".join(f"{t.get('qFrom')}+: ${t.get('price')}" for t in tiers)
                rows.append((norm_code(g("lcsc")), g("mfr"), primary(attrs.get("Manufacturer")),
                             primary(attrs.get("Package")), typ, g("stock"), prices,
                             g("description"), cat.get("category"), cat.get("subcategory"),
                             g("datasheet")))
            db.executemany("INSERT OR REPLACE INTO components VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
            done += 1
            if done % 100 == 0:
                print(f"  {done}/{len(jobs)}", file=sys.stderr)
    db.execute("CREATE INDEX idx_mpn ON components(mpn)")
    db.executemany("INSERT INTO meta VALUES (?,?)",
                   [("created", manifest.get("created", "")), ("skipped_shards", str(skipped))])
    db.commit()
    db.close()
    tmp.replace(DB)
    return cmd_status(a)


def open_db():
    if not DB.exists():
        sys.exit(f"database not found: {DB}. Needs `update --yes` (with the user's permission).")
    return sqlite3.connect(f"file:{DB}?mode=ro", uri=True)


def cmd_status(a):
    if not DB.exists():
        return {"db": str(DB), "exists": False}
    db = open_db()
    meta = dict(db.execute("SELECT key, value FROM meta"))
    count = db.execute("SELECT COUNT(*) FROM components").fetchone()[0]
    return {"db": str(DB), "exists": True, "components": count,
            "catalog_created": meta.get("created"), "skipped_shards": meta.get("skipped_shards"),
            "size_mb": round(DB.stat().st_size / 1e6)}


COLS = "lcsc, mpn, manufacturer, package, type, stock, prices, description, datasheet"


def row(r, created):
    code = r[0]
    return {"lcsc": code, "mpn": r[1], "manufacturer": r[2], "package": r[3], "type": r[4],
            "jlc_stock": r[5], "prices": r[6], "description": r[7],
            "datasheet": r[8],
            "url": f"https://jlcpcb.com/partdetail/{code}", "catalog_created": created}


def created_of(db):
    r = db.execute("SELECT value FROM meta WHERE key='created'").fetchone()
    return r[0] if r else None


def cmd_search(a):
    db = open_db()
    where, args = [], []
    for word in a.keyword.split():
        where.append("(mpn LIKE ? OR description LIKE ? OR lcsc = ?)")
        args += [f"%{word}%", f"%{word}%", word.upper()]
    if a.package:
        where.append("package = ?")
        args.append(a.package)
    if a.basic:
        where.append("type = 'basic'")
    if a.in_stock:
        where.append("stock > 0")
    cond = " AND ".join(where) or "1"
    total = db.execute(f"SELECT COUNT(*) FROM components WHERE {cond}", args).fetchone()[0]
    sql = (f"SELECT {COLS} FROM components WHERE {cond} "
           "ORDER BY type = 'basic' DESC, type = 'preferred' DESC, stock DESC LIMIT ?")
    created = created_of(db)
    return {"total": total, "items": [row(r, created) for r in db.execute(sql, args + [a.limit])]}


def cmd_detail(a):
    db = open_db()
    created = created_of(db)
    items, missing = [], []
    for code in a.codes:
        r = db.execute(f"SELECT {COLS} FROM components WHERE lcsc = ?", (norm_code(code),)).fetchone()
        if r:
            items.append(row(r, created))
        else:
            missing.append(norm_code(code))
    if missing:
        print("not found: " + " ".join(missing), file=sys.stderr)
    if not items:
        sys.exit(1)
    return {"total": len(items), "items": items}


def brief(r):
    """As in jlcpcb.py; the name comes from the description (no attributes stored)."""
    first_price = (r["prices"] or "").split(",")[0].split(": ")[-1]
    name = " ".join(w for w in (r["description"] or "").split() if "℃" not in w)[:50]
    return " | ".join(str(x) for x in (
        r["lcsc"], name, r["package"], r["type"], r["jlc_stock"], first_price,
        f'{r["mpn"]} ({r["manufacturer"]})'))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="whether the database exists, catalog date, size").set_defaults(fn=cmd_status)
    u = sub.add_parser("update", help="download and build the database (tens of MB)")
    u.add_argument("--yes", action="store_true", help="confirm the download")
    u.set_defaults(fn=cmd_update)
    s = sub.add_parser("search", help="search: every word must occur in mpn/description")
    s.add_argument("keyword")
    s.add_argument("--package", help="exact package name, e.g. 0402")
    s.add_argument("--basic", action="store_true", help="Basic only")
    s.add_argument("--in-stock", action="store_true", help="in stock only")
    s.add_argument("--limit", type=int, default=20, help="number of results (up to 100)")
    s.set_defaults(fn=cmd_search)
    d = sub.add_parser("detail", help="part details by LCSC number")
    d.add_argument("codes", nargs="+", help="one or more LCSC numbers")
    d.set_defaults(fn=cmd_detail)
    for p_ in (s, d):
        p_.add_argument("--brief", action="store_true",
                        help="short: LCSC | description | package | type | stock | price per 1 pc | part number (manufacturer)")
    a = ap.parse_args()
    if a.cmd == "search":
        a.limit = max(1, min(a.limit, 100))
    res = a.fn(a)
    if "items" not in res:  # status, update
        print(json.dumps(res, ensure_ascii=False))
    elif a.brief:
        print(f'total: {res["total"]}')
        for it in res["items"]:
            print(brief(it))
    else:
        print(json.dumps({"total": res["total"]}, ensure_ascii=False))
        for it in res["items"]:
            print(json.dumps(it, ensure_ascii=False))


if __name__ == "__main__":
    main()

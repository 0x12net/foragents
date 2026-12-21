#!/usr/bin/env python3
"""Fallback JLCPCB parts search via the open jlcsearch.tscircuit.com API.

A catalog snapshot (not live stock). Output format matches jlcpcb.py.
Read-only, Python 3.8+ standard library only.

Examples:
  jlcsearch.py search "AMS1117-3.3" --in-stock --brief
  jlcsearch.py search "10k" --package 0402
  jlcsearch.py detail C25744 C15850 --brief
  jlcsearch.py list resistors resistance=10000 --package 0402 --basic --brief
  jlcsearch.py list capacitors capacitance=1e-7 --package 0402
"""
import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://jlcsearch.tscircuit.com"


def call(path, params):
    url = f"{BASE}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "foragents-jlcsearch/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code}: {url}")
    except urllib.error.URLError as e:
        sys.exit(f"network: {e.reason}")
    except json.JSONDecodeError:
        sys.exit(f"not JSON (unknown category?): {url}")


def row(p):
    code = f"C{p['lcsc']}"
    price = p.get("price", p.get("price1"))
    if p.get("is_basic"):
        typ = "basic"
    elif p.get("is_preferred"):
        typ = "preferred"
    else:
        typ = "extended"
    return {
        "lcsc": code,
        "mpn": p.get("mfr"),
        "manufacturer": None,  # jlcsearch has no manufacturer
        "package": p.get("package"),
        "type": typ,
        "jlc_stock": p.get("stock"),  # often null for Basic
        "prices": f"1+: ${price}" if price is not None else None,
        "description": p.get("description"),
        "datasheet": None,  # not in jlcsearch; `jlcpcb.py detail` has the link
        "url": f"https://jlcpcb.com/partdetail/{code}",
        "stock_checked_at": p.get("stock_checked_at"),
    }


def first_list(data):
    for v in data.values():
        if isinstance(v, list):
            return v
    return []


TYPE_ORDER = {"basic": 0, "preferred": 1, "extended": 2}


def select(rows, a):
    """Common --basic/--in-stock filters (the server ignores them) and sorting, as in jlcpcb.py."""
    if a.basic:
        rows = [r for r in rows if r["type"] == "basic"]
    if a.in_stock:
        rows = [r for r in rows if r["jlc_stock"] is None or r["jlc_stock"] > 0]  # Basic stock is null: unknown
    rows.sort(key=lambda r: (TYPE_ORDER.get(r["type"], 3), -(r["jlc_stock"] or 0)))
    return {"total": len(rows), "items": rows[: a.limit]}


def cmd_search(a):
    params = {"q": a.keyword, "limit": 100}
    if a.package:
        params["package"] = a.package
    return select([row(p) for p in first_list(call("api/search", params))], a)


def cmd_detail(a):
    items, missing = [], []
    for raw in a.codes:
        code = raw.strip().upper().lstrip("C")
        found = [p for p in first_list(call("api/search", {"q": "C" + code, "limit": 5}))
                 if code.isdigit() and str(p.get("lcsc")) == code]
        if found:
            items.append(row(found[0]))
        else:
            missing.append(raw)
    if missing:
        print("not found: " + " ".join(missing), file=sys.stderr)
    if not items:
        sys.exit(1)
    return {"total": len(items), "items": items}


def cmd_list(a):
    params = {"limit": 100}
    for kv in a.params:
        if "=" not in kv:
            sys.exit(f"parameter must be key=value: {kv}")
        k, v = kv.split("=", 1)
        params[k] = v
    if a.package:
        params["package"] = a.package
    return select([row(p) for p in first_list(call(f"{a.category}/list.json", params))], a)


def brief(r):
    """As in jlcpcb.py; the name comes from the description (jlcsearch has no attributes)."""
    first_price = (r["prices"] or "").split(",")[0].split(": ")[-1]
    name = " ".join(w for w in (r["description"] or "").split() if "℃" not in w)[:50]
    return " | ".join(str(x) for x in (
        r["lcsc"], name, r["package"], r["type"], r["jlc_stock"], first_price, r["mpn"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="text search (Basic parts are often missing)")
    s.add_argument("keyword")
    s.set_defaults(fn=cmd_search)
    l = sub.add_parser("list", help="list a category with key=value filters")
    l.add_argument("category", help="e.g. resistors, capacitors, ldos; full list at jlcsearch.tscircuit.com")
    l.add_argument("params", nargs="*", help="jlcsearch filters, numbers in base units: resistance=10000 capacitance=1e-7")
    l.set_defaults(fn=cmd_list)
    for p_ in (s, l):
        p_.add_argument("--package", help="exact package name, e.g. 0402")
        p_.add_argument("--basic", action="store_true", help="Basic only")
        p_.add_argument("--in-stock", action="store_true", help="in stock only")
        p_.add_argument("--limit", type=int, default=20, help="number of results (up to 100)")
    d = sub.add_parser("detail", help="part details by LCSC number")
    d.add_argument("codes", nargs="+", help="one or more LCSC numbers")
    d.set_defaults(fn=cmd_detail)
    for p_ in (s, l, d):
        p_.add_argument("--brief", action="store_true",
                        help="short: LCSC | description | package | type | stock | price per 1 pc | part number")
    # --data=<dir>: every script of the skill takes it (SKILL.md); this one stores nothing
    a = ap.parse_args([x for x in sys.argv[1:] if not x.startswith("--data=")])
    if a.cmd != "detail":
        a.limit = max(1, min(a.limit, 100))
    res = a.fn(a)
    if a.brief:
        print(f'total: {res["total"]}')
        for it in res["items"]:
            print(brief(it))
    else:
        print(json.dumps({"total": res["total"]}, ensure_ascii=False))
        for it in res["items"]:
            print(json.dumps(it, ensure_ascii=False))


if __name__ == "__main__":
    main()

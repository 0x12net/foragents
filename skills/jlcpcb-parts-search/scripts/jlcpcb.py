#!/usr/bin/env python3
"""Search the JLCPCB parts catalog via the web API of the jlcpcb.com/parts page.

The endpoints are undocumented (the ones the site calls) and may change.
Request format follows https://github.com/PatrickWalther/go-jlcpcb-parts.
Read-only, Python 3.8+ standard library only.

Examples:
  jlcpcb.py categories switch       # exact category names for --category
  jlcpcb.py values --category "Resistors / Chip Resistor - Surface Mount" --package 0603 --basic
  jlcpcb.py values Tolerance --category "Resistors / Chip Resistor - Surface Mount" --attr Resistance=10kΩ
  jlcpcb.py search --attr Resistance=24.9Ω --package 0603 --brief
  jlcpcb.py search --attr Capacitance=10uF --attr "Voltage Rating=25V" --package 0805 --basic
  jlcpcb.py search --attr Capacitance=10uF --min "Voltage Rating=25V" --package 0805 --brief
  jlcpcb.py search "AMS1117-3.3" --in-stock --brief
  jlcpcb.py search --category "Power Management (PMIC) / Voltage Regulators - Linear, Low Drop Out (LDO) Regulators" --attr "Output Voltage=3.3V" --package SOT-23-5 --in-stock --brief
  jlcpcb.py detail C25744 C15850 --brief
  jlcpcb.py datasheet C3235557      # PDF -> <data>/datasheets/
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://jlcpcb.com/api"
SEARCH = API + "/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList/v2"
DETAIL = API + "/overseas-pcb-order/v1/smtComponentShopCart/getComponentDetail"
FACETS = API + "/overseas-pcb-order/v1/componentSearch/filterComponentAttribute"
# Downloads (datasheets etc.): $CLAUDE_PLUGIN_DATA (persistent plugin data dir,
# survives plugin updates): --data=<dir>, see _data_dir().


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

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://jlcpcb.com",
    "Referer": "https://jlcpcb.com/parts",
}


def call(url, body=None):
    data = None
    headers = dict(HEADERS)
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code}: {url}")
    except urllib.error.URLError as e:
        sys.exit(f"network: {e.reason}")
    if resp.get("code") != 200:
        sys.exit(f"API error: code={resp.get('code')} message={resp.get('message')!r}")
    return resp.get("data")


def lib_type(p):
    raw = (p.get("componentLibraryType") or "").strip().lower()
    if raw == "base":
        return "basic"
    if raw == "expand":
        return "preferred" if p.get("preferredComponentFlag") else "extended"
    return raw or "unknown"


def prices(p):
    out = []
    for b in sorted(p.get("componentPrices") or p.get("prices") or [],
                    key=lambda b: b.get("startNumber") or 0):
        out.append(f'{b.get("startNumber")}+: ${b.get("productPrice")}')
    return ", ".join(out)


def params(p):
    """Part attributes: {"Resistance": "24.9Ω", "Tolerance": "±1%", ...}."""
    out = {}
    for a in p.get("attributes") or []:
        name, value = a.get("attribute_name_en"), a.get("attribute_value_name")
        if name and value and value != "-":
            out[name] = value
    return out


# Key attributes for the short name, in order.
NAME_KEYS = [
    "Resistance", "Tolerance", "Power(Watts)",
    "Capacitance", "Temperature Coefficient", "Voltage Rating",
    "Inductance", "Impedance @ Frequency", "Current Rating", "DC Resistance(DCR)",
    "Output Voltage", "Output Current",
]


def category(p):
    """"Parent / Leaf". Search rows and the detail card give the pair in different order."""
    a, b = p.get("firstSortName"), p.get("secondSortName")
    parent, leaf = (b, a) if p.get("componentTypeEn") else (a, b)
    return " / ".join(x for x in (parent, leaf) if x)


PASSIVE = ("Resistance", "Capacitance", "Inductance", "Impedance @ Frequency")


def short_name(r):
    """One-line name: 24.9Ω 1% 100mW, 10uF X5R 25V. Otherwise the part number."""
    prm = dict(r["params"])
    if not any(k in prm for k in PASSIVE) and "Regulator" not in (r["category"] or ""):
        return r["mpn"]  # ICs and the rest: part number
    if "Resistance" in prm:
        prm.pop("Temperature Coefficient", None)  # for a resistor this is TCR, not a dielectric
    else:
        prm.pop("Tolerance", None)
    vals = [prm[k].replace("±", "").replace("µ", "u") for k in NAME_KEYS if prm.get(k)]
    return " ".join(vals) if vals else r["mpn"]


def brief(r):
    first_price = (r["prices"] or "").split(",")[0].split(": ")[-1]
    return " | ".join(str(x) for x in (
        r["lcsc"], short_name(r), r["package"], r["type"], r["jlc_stock"], first_price,
        f'{r["mpn"]} ({r["manufacturer"]})'))


TYPE_ORDER = {"basic": 0, "preferred": 1, "extended": 2}


def sort_key(r):
    return TYPE_ORDER.get(r["type"], 3), -(r["jlc_stock"] or 0)


def english(url):
    """The JLCPCB catalog often links Chinese versions (ti.com/cn/...); use the English one."""
    return url.replace("://www.ti.com/cn/", "://www.ti.com/") if url else url


def row(p):
    code = p.get("componentCode")
    return {
        "lcsc": code,
        "mpn": p.get("componentModelEn"),
        "manufacturer": p.get("componentBrandEn"),
        "package": p.get("componentSpecificationEn"),
        "type": lib_type(p),
        "jlc_stock": p.get("stockCount"),
        "prices": prices(p),
        "category": category(p),
        "params": params(p),
        "description": p.get("describe"),
        "datasheet": english(p.get("dataManualOfficialLink") or p.get("dataManualUrl") or None),
        "url": f"https://jlcpcb.com/partdetail/{code}" if code else None,
    }


def split_category(text):
    if " / " not in text:
        sys.exit('--category must be "Parent / Leaf"; see the categories command')
    return [x.strip() for x in text.split(" / ", 1)]


def parse_attrs(pairs):
    """["Capacitance=100nF", "Capacitance=1uF"] -> {"Capacitance": ["100nF", "1uF"]}."""
    out = {}
    for kv in pairs:
        if "=" not in kv:
            sys.exit(f"--attr must be Name=Value: {kv}")
        k, v = (x.strip() for x in kv.split("=", 1))
        out.setdefault(k, []).append(v)
    return out


def search_body(a, **extra):
    parent, leaf = split_category(a.category) if a.category else (None, None)
    body = {
        "keyword": a.keyword or None,
        "currentPage": 1,
        "pageSize": 100,
        "presaleType": "stock" if a.in_stock else "",
        "searchType": 2,
        "componentLibraryType": "base" if a.basic else None,
        "componentAttributeList": [{k: v} for k, v in parse_attrs(a.attr).items()],
        "componentBrandList": [],
        "componentSpecificationList": [a.package] if a.package else [],
        "paramList": [],
        "firstSortName": parent,
        "secondSortName": leaf,
        "searchSource": "search",
        "stockFlag": a.in_stock,
        "sortMode": "STOCK_SORT",  # the server sorts all matches by stock, not just the page
        "sortASC": "DESC",
    }
    body.update(extra)
    return body


def cmd_search(a):
    if not (a.keyword or a.attr or a.min or a.max or a.category):
        sys.exit("need a keyword, --attr, --min/--max or --category")
    apply_bounds(a)
    page = (call(SEARCH, search_body(a)) or {}).get("componentPageInfo") or {}
    total, found = page.get("total") or 0, page.get("list") or []
    if not a.basic and total > len(found):
        # Basic and Preferred parts with low stock may miss the top 100 by stock: query them separately.
        extra = call(SEARCH, search_body(a, componentLibraryType="base", preferredComponentFlag=True)) or {}
        found += (extra.get("componentPageInfo") or {}).get("list") or []
    if a.attr and not total:
        print("nothing found: an --attr value must match the catalog spelling exactly "
              "(10kΩ, not 10k; 100nF, not 0.1uF); valid values: the values command",
              file=sys.stderr)
    items = {}
    for p in found:
        r = row(p)
        items.setdefault(r["lcsc"], r)
    items = sorted(items.values(), key=sort_key)
    if total > len(items):
        print(f"found {total}, looked at {len(items)} with the largest stock "
              "(plus Basic/Preferred from their first 100); narrow the filters for a full view",
              file=sys.stderr)
    return {"total": total, "items": items[: a.limit]}


def category_tree():
    body = {"keyword": None, "currentPage": 1, "pageSize": 1, "presaleType": "", "searchType": 3,
            "componentLibraryType": None, "componentAttributeList": [], "componentBrandList": [],
            "componentSpecificationList": [], "paramList": [], "firstSortName": None,
            "secondSortName": None, "searchSource": "search", "stockFlag": False}
    return (call(SEARCH, body) or {}).get("sortAndCountVoList") or []


def cmd_categories(a):
    """List "Parent / Leaf (parts)"; every filter word must occur in the name."""
    words = [w.lower() for w in a.words]
    for p in category_tree():
        for c in p.get("childSortList") or []:
            name = f'{p["sortName"]} / {c["sortName"]}'
            if all(w in name.lower() for w in words):
                print(f'{name} ({c.get("componentCount")})')


def category_ids(text):
    parent, leaf = split_category(text)
    for p in category_tree():
        if p["sortName"] == parent:
            for c in p.get("childSortList") or []:
                if c["sortName"] == leaf:
                    return p["componentSortKeyId"], c["componentSortKeyId"]
    sys.exit(f"category not found: {text}. Exact names: the categories command")


def facets(a, now=""):
    """Attribute and package values under the filters of a; now: attribute whose own filter is ignored."""
    base = {"componentBrandList": [], "componentSpecificationList": [a.package] if a.package else [],
            "componentTypeIdList": [], "orderLibraryTypeList": [], "packageTypeList": [],
            "productTypeIdList": []}
    level = 0
    if a.category:
        ids = category_ids(a.category)
        base["productTypeIdList"], base["componentTypeIdList"] = [ids[0]], [ids[1]]
        level = 2
    body = {"baseQueryDto": base, "nowCondition": now,
            "paramList": [{"paramName": k, "paramValueList": v} for k, v in parse_attrs(a.attr).items()]}
    if getattr(a, "keyword", None):
        base["keyword"], base["filterType"], body["queryString"] = a.keyword, 1, a.keyword
        level = level or 1
    body["catalogLevel"] = level
    if a.basic:
        base["orderLibraryTypeList"] = base["componentLibTypes"] = ["base"]
    if a.in_stock:
        base["presaleTypes"] = ["stock"]
    return call(FACETS, body) or {}


SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
QTY = re.compile(r"^([\d.]+)\s*([pnuµmkKMG]?)([A-Za-zΩ]+)$")


def quantity(text):
    """"25V" -> (25.0, "V"), "100mΩ" -> (0.1, "Ω"); ranges and the rest -> None."""
    m = QTY.match(text.strip())
    if not m:
        return None
    try:
        return float(m.group(1)) * SI[m.group(2)], m.group(3)
    except ValueError:
        return None


def apply_bounds(a):
    """--min/--max -> matching catalog values, added to --attr as OR."""
    for flag, pairs, ok in (("--min", a.min, lambda v, t: v >= t * (1 - 1e-9)),
                            ("--max", a.max, lambda v, t: v <= t * (1 + 1e-9))):
        for name, limits in parse_attrs(pairs).items():
            for limit in limits:
                bound = quantity(limit)
                if not bound:
                    sys.exit(f"{flag} {name}={limit}: need a number with a unit, e.g. 25V, 100mW, 2A")
                prm = next((x for x in facets(a, name).get("paramList") or [] if x.get("name") == name), None)
                if prm is None:
                    sys.exit(f"{flag}: matching parts have no attribute {name!r}; see names in values")
                vals = [s["name"] for s in prm.get("subAggs") or []
                        if (q := quantity(s["name"])) and q[1] == bound[1] and ok(q[0], bound[0])]
                if not vals:
                    sys.exit(f"{flag} {name}={limit}: no matching values")
                a.attr += [f"{name}={v}" for v in vals]


def cmd_values(a):
    """Valid attribute values in a category, for --attr, with part counts."""
    data = facets(a, a.name or "")
    print(f'total: {data.get("total")}')
    if not a.name:
        pk = sorted(data.get("componentSpecificationList") or [], key=lambda s: -s.get("docCount", 0))
        print("Package (--package): " + ", ".join(f'{s["name"]} ({s["docCount"]})' for s in pk[: a.top]))
    for prm in data.get("paramList") or []:
        if a.name and prm.get("name") != a.name:
            continue
        vals = sorted((s for s in prm.get("subAggs") or [] if s.get("name") != "-"),
                      key=lambda s: -s.get("docCount", 0))
        shown = vals if a.name else vals[: a.top]
        more = f", … {len(vals) - len(shown)} more" if len(vals) > len(shown) else ""
        print(f'{prm.get("name")}: ' + ", ".join(f'{s["name"]} ({s["docCount"]})' for s in shown) + more)


def cmd_detail(a):
    items, missing = [], []
    for code in a.codes:
        code = code.strip().upper()
        data = call(DETAIL + "?" + urllib.parse.urlencode({"componentCode": code}))
        if data and data.get("componentCode"):
            items.append(row(data))
        else:
            missing.append(code)
    if missing:
        print("not found: " + " ".join(missing), file=sys.stderr)
    if not items:
        sys.exit(1)
    return {"total": len(items), "items": items}


REDIRECT_RE = re.compile(r"""(?:window\.)?(?:top\.)?location(?:\.href)?\s*=\s*['"]([^'"]+)['"]""")


def html_redirect(html):
    """Target of a script redirect page (LCSC datasheet links answer with one), if it stays on
    https://*.lcsc.com; else None."""
    m = REDIRECT_RE.search(html)
    if not m:
        return None
    u = urllib.parse.urlparse(m.group(1))
    host = u.hostname or ""
    return m.group(1) if u.scheme == "https" and (host == "lcsc.com" or host.endswith(".lcsc.com")) else None


def fetch_pdf(url, max_mb, hops=2):
    """(bytes, None) or (None, error). Follows up to `hops` LCSC script redirects."""
    for _ in range(hops + 1):
        req = urllib.request.Request(url, headers={"User-Agent": HEADERS["User-Agent"]})
        with urllib.request.urlopen(req, timeout=60) as resp:
            ctype = resp.headers.get("Content-Type", "")
            size = int(resp.headers.get("Content-Length") or 0)
            if "html" in ctype:
                nxt = html_redirect(resp.read(200_000).decode("utf-8", "replace"))
                if nxt:
                    url = nxt
                    continue
            if "pdf" not in ctype:
                return None, f"link is not a PDF ({ctype.split(';')[0]}); open it in a browser"
            if size > max_mb * 1e6:
                return None, f"file {size / 1e6:.1f} MB exceeds --max-mb {max_mb}"
            data = resp.read(int(max_mb * 1e6) + 1)
            if len(data) > max_mb * 1e6:
                return None, f"file exceeds --max-mb {max_mb}"
            return data, None
    return None, "too many redirects; open the link in a browser"


def cmd_datasheet(a):
    """Download the PDF to DATA/datasheets, following LCSC script redirects."""
    out_dir = DATA / "datasheets"
    out_dir.mkdir(parents=True, exist_ok=True)
    items = []
    for code in a.codes:
        code = code.strip().upper()
        data = call(DETAIL + "?" + urllib.parse.urlencode({"componentCode": code}))
        if not data or not data.get("componentCode"):
            items.append({"lcsc": code, "error": "not found"})
            continue
        r = row(data)
        url = r["datasheet"]
        res = {"lcsc": code, "mpn": r["mpn"], "url": url}
        if not url:
            res["error"] = "no datasheet link"
            items.append(res)
            continue
        safe = re.sub(r"[^A-Za-z0-9._-]+", "-", r["mpn"] or "")
        path = out_dir / f"{code}_{safe}.pdf"
        if path.exists():
            res["file"] = str(path)
            items.append(res)
            continue
        try:
            data, err = fetch_pdf(url, a.max_mb)
        except (urllib.error.URLError, TimeoutError) as e:
            data, err = None, f"network: {e}"
        if err:
            res["error"] = err
        else:
            path.write_bytes(data)
            res["file"] = str(path)
            res["size_mb"] = round(len(data) / 1e6, 1)
        items.append(res)
    return {"total": len(items), "items": items}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="search by keywords and/or attributes")
    s.add_argument("keyword", nargs="?", help="keywords / part number (optional with --attr)")
    v = sub.add_parser("values", help="valid attribute and package values in a category (for --attr)")
    v.add_argument("name", nargs="?", help="one attribute: all its values, e.g. Resistance")
    v.add_argument("--top", type=int, default=12, help="values per attribute without name (default 12)")
    v.set_defaults(fn=cmd_values, brief=False)
    for p_ in (s, v):
        p_.add_argument("--attr", action="append", default=[],
                        help='attribute filter, exact value: Resistance=24.9Ω, "Voltage Rating=25V"; '
                             "repeating a name means OR")
        p_.add_argument("--category", required=p_ is v,
                        help='"Parent / Leaf": from the categories command or a part\'s category field')
        p_.add_argument("--basic", action="store_true", help="Basic only")
        p_.add_argument("--package", help="exact package name, e.g. 0402")
        p_.add_argument("--in-stock", action="store_true", help="in stock only")
    s.add_argument("--min", action="append", default=[],
                   help='at least: "Voltage Rating=25V" means all catalog values >= 25V, OR-ed')
    s.add_argument("--max", action="append", default=[],
                   help='at most: "DC Resistance(DCR)=100mΩ"')
    s.add_argument("--limit", type=int, default=20, help="number of results (up to 100)")
    s.set_defaults(fn=cmd_search)
    c = sub.add_parser("categories", help="list categories; words filter by name")
    c.add_argument("words", nargs="*", help='e.g. switch, or "voltage regulators"')
    c.set_defaults(fn=cmd_categories, brief=False)
    d = sub.add_parser("detail", help="part details by LCSC number")
    d.add_argument("codes", nargs="+", help="one or more LCSC numbers")
    d.set_defaults(fn=cmd_detail)
    for p_ in (s, d):
        p_.add_argument("--brief", action="store_true",
                        help="short: LCSC | name | package | type | stock | price per 1 pc | part number (manufacturer)")
    ds = sub.add_parser("datasheet", help="download the datasheet to <data>/datasheets (if the link is a PDF)")
    ds.add_argument("codes", nargs="+", help="one or more LCSC numbers")
    ds.add_argument("--max-mb", type=float, default=20, help="do not download files larger than this (MB)")
    ds.set_defaults(fn=cmd_datasheet, brief=False)
    a = ap.parse_args()
    if a.cmd == "search":
        a.limit = max(1, min(a.limit, 100))
    res = a.fn(a)
    if res is None:  # categories and values print themselves
        return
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

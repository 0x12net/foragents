#!/usr/bin/env python3
"""Search the JLCPCB parts catalog via the web API of the jlcpcb.com/parts page.

The endpoints are undocumented (the ones the site calls) and may change.
Request format follows https://github.com/PatrickWalther/go-jlcpcb-parts.
Read-only, standard library only. Exit codes: 0 done, 1 nothing found (detail), 2 error (network, API, wrong input).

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
import http.client
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3] / "shared")]
import datasheet  # noqa: E402
from catalog import brief_option, detail_result, filter_options, limit_option, parse_attrs, quantity, short_name, show, sort_key  # noqa: E402
from part_numbers import lcsc_code, norm_mpn  # noqa: E402
from script_runtime import die, run  # noqa: E402

API = "https://jlcpcb.com/api"
SEARCH = API + "/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList/v2"
DETAIL = API + "/overseas-pcb-order/v1/smtComponentShopCart/getComponentDetail"
FACETS = API + "/overseas-pcb-order/v1/componentSearch/filterComponentAttribute"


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
        die(f"HTTP {e.code}: {url}")
    except ValueError:
        die("jlcpcb.com answered with something other than JSON: blocked, or the API changed. Continue with local.py")
    except (OSError, http.client.HTTPException) as e:
        die(f"network: {getattr(e, 'reason', e)}")
    if not isinstance(resp, dict):
        die("unexpected answer of jlcpcb.com: the API changed? Continue with local.py")
    if resp.get("code") != 200:
        die(f"API error: code={resp.get('code')} message={resp.get('message')!r}")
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


def category(p):
    """"Parent / Leaf". Search rows and the detail card give the pair in different order."""
    a, b = p.get("firstSortName"), p.get("secondSortName")
    parent, leaf = (b, a) if p.get("componentTypeEn") else (a, b)
    return " / ".join(x for x in (parent, leaf) if x)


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
        die('--category must be "Parent / Leaf"; see the categories command')
    return [x.strip() for x in text.split(" / ", 1)]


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
        die("need a keyword, --attr, --min/--max or --category")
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
    die(f"category not found: {text}. Exact names: the categories command")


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


def common_category(a):
    """The most frequent category of the parts under the filters of a: the site gives attribute values only inside one."""
    page = (call(SEARCH, search_body(a)) or {}).get("componentPageInfo") or {}
    names = [c for c in map(category, page.get("list") or []) if " / " in c]
    return max(set(names), key=names.count) if names else None


def apply_bounds(a):
    """--min/--max -> matching catalog values, added to --attr as OR."""
    if (a.min or a.max) and not a.category:
        a.category = common_category(a)
        if a.category:
            print(f"--min/--max inside the category \"{a.category}\"; another one: --category", file=sys.stderr)
    for flag, pairs, ok in (("--min", a.min, lambda v, t: v >= t * (1 - 1e-9)),
                            ("--max", a.max, lambda v, t: v <= t * (1 + 1e-9))):
        for name, limits in parse_attrs(pairs).items():
            for limit in limits:
                bound = quantity(limit)
                if not bound:
                    die(f"{flag} {name}={limit}: need a number with a unit, e.g. 25V, 100mW, 2A")
                prm = next((x for x in facets(a, name).get("paramList") or [] if x.get("name") == name), None)
                if prm is None:
                    die(f"{flag}: matching parts have no attribute {name!r}; see names in values")
                vals = [s["name"] for s in prm.get("subAggs") or []
                        if (q := quantity(s["name"])) and q[1] == bound[1] and ok(q[0], bound[0])]
                if not vals:
                    die(f"{flag} {name}={limit}: no matching values")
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


def by_code(raw):
    """The part with this LCSC number, or None. The search first: only it tells Preferred from other Extended parts."""
    code = lcsc_code(raw)
    if not code:
        return None
    a = argparse.Namespace(keyword=code, attr=[], category=None, basic=False, package=None, in_stock=False)
    page = (call(SEARCH, search_body(a)) or {}).get("componentPageInfo") or {}
    data = next((p for p in page.get("list") or [] if p.get("componentCode") == code), None) \
        or call(DETAIL + "?" + urllib.parse.urlencode({"componentCode": code}))
    return row(data) if data and data.get("componentCode") else None


def by_mpn(mpn):
    """The part with exactly this MPN (punctuation ignored), or None. Several: Basic first, then the largest stock."""
    if not norm_mpn(mpn):  # "?", "-"
        return None
    a = argparse.Namespace(keyword=mpn, attr=[], category=None, basic=False, package=None, in_stock=False)
    page = (call(SEARCH, search_body(a)) or {}).get("componentPageInfo") or {}
    same = [r for r in map(row, page.get("list") or []) if norm_mpn(r["mpn"] or "") == norm_mpn(mpn)
            and not re.fullmatch(r"C99\d{8}", r["lcsc"] or "")]  # C99…: parts consigned by a customer, not for sale
    if not same and (page.get("total") or 0) > len(page.get("list") or []):
        print(f"NOTE: {mpn}: no exact match among the {len(page['list'])} best stocked of {page['total']} hits; "
              "look it up by its LCSC number", file=sys.stderr)
    return min(same, key=sort_key, default=None)


def cmd_detail(a):
    items, missing = [], []
    for raw in a.codes:
        r = by_code(raw)
        items.append(r) if r else missing.append(raw)
    return detail_result(items, missing)


def cmd_datasheet(a):
    """The catalog's link first, then LCSC's page of the part (datasheet.py)."""
    items = []
    for raw in a.codes:
        r = by_code(raw)
        if not r:
            items.append({"lcsc": raw, "error": "not found"})
            continue
        code = r["lcsc"]
        path, err = datasheet.from_lcsc(code, a.max_mb, url=r["datasheet"], mpn=r["mpn"])
        items.append({"lcsc": code, "mpn": r["mpn"], "url": r["datasheet"], **({"file": str(path)} if path else {"error": err})})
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
        filter_options(p_)
    s.add_argument("--min", action="append", default=[],
                   help='at least: "Voltage Rating=25V" means all catalog values >= 25V, OR-ed')
    s.add_argument("--max", action="append", default=[],
                   help='at most: "DC Resistance(DCR)=100mΩ"')
    limit_option(s)
    s.set_defaults(fn=cmd_search)
    c = sub.add_parser("categories", help="list categories; words filter by name")
    c.add_argument("words", nargs="*", help='e.g. switch, or "voltage regulators"')
    c.set_defaults(fn=cmd_categories, brief=False)
    d = sub.add_parser("detail", help="part details by LCSC number")
    d.add_argument("codes", nargs="+", help="one or more LCSC numbers")
    d.set_defaults(fn=cmd_detail)
    for p_ in (s, d):
        brief_option(p_)
    ds = sub.add_parser("datasheet", help="datasheet PDF -> <data>/datasheets/<MPN>/")
    ds.add_argument("codes", nargs="+", help="one or more LCSC numbers")
    ds.add_argument("--max-mb", type=int, default=datasheet.PDF_MAX_MB, help="do not download files larger than this (MB)")
    ds.set_defaults(fn=cmd_datasheet, brief=False)
    a = ap.parse_args()
    if a.cmd == "datasheet":
        datasheet.reexec_in_net_venv()
    res = a.fn(a)
    if res is None:  # categories and values print themselves
        return
    show(res, a.brief, short_name)


if __name__ == "__main__":
    run(main)

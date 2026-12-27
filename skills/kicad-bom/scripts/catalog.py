"""Common output, filters and options of the catalog scripts jlcpcb.py (online) and local.py.

A part is a dict: lcsc, mpn, manufacturer, package, type (basic, preferred, extended), jlc_stock, prices, description…
"""
import json
import re
import sys

from script_runtime import die

TYPE_ORDER = {"basic": 0, "preferred": 1, "extended": 2}


def sort_key(r):
    return TYPE_ORDER.get(r["type"], 3), -(r["jlc_stock"] or 0)


# Key attributes for the short name, in order.
NAME_KEYS = [
    "Resistance", "Tolerance", "Power(Watts)", "Power",
    "Capacitance", "Temperature Coefficient", "Voltage Rating", "Rated Voltage",
    "Inductance", "Impedance @ Frequency", "Current Rating", "Rated Current",
    "DC Resistance(DCR)", "DC Resistance",
    "Output Voltage", "Output Current",
]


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


def described(r):
    """Name from the description, for sources without attributes."""
    return " ".join(w for w in (r["description"] or "").split() if "℃" not in w)[:50]


def brief(r, name=described):
    first_price = (r["prices"] or "").split(",")[0].split(": ")[-1]
    maker = f' ({r["manufacturer"]})' if r["manufacturer"] else ""
    return " | ".join(str(x) for x in (
        r["lcsc"], name(r), r["package"], r["type"], r["jlc_stock"], first_price, f'{r["mpn"]}{maker}'))


def detail_result(items, missing):
    """Result of `detail`; missing numbers go to stderr, exit 1 when nothing was found."""
    if missing:
        print("not found: " + " ".join(missing), file=sys.stderr)
    if not items:
        sys.exit(1)
    return {"total": len(items), "items": items}


def show(res, short=False, name=described):
    print(f'total: {res["total"]}' if short else json.dumps({"total": res["total"]}, ensure_ascii=False))
    for r in res["items"]:
        print(brief(r, name) if short else json.dumps(r, ensure_ascii=False))


def filter_options(parser):
    parser.add_argument("--package", help="exact package name, e.g. 0402")
    parser.add_argument("--basic", action="store_true", help="Basic only")
    parser.add_argument("--in-stock", action="store_true", help="in stock only")


def limit_option(parser):
    parser.add_argument("--limit", type=lambda v: max(1, min(int(v), 100)), default=20,
                        help="number of results (up to 100)")


def brief_option(parser):
    parser.add_argument("--brief", action="store_true",
                        help="short: LCSC | name | package | type | stock | price per 1 pc | part number (manufacturer)")


# ---------- attribute options ----------

def parse_attrs(pairs):
    """["Capacitance=100nF", "Capacitance=1uF"] -> {"Capacitance": ["100nF", "1uF"]}."""
    out = {}
    for kv in pairs:
        if "=" not in kv:
            die(f"--attr must be Name=Value: {kv}")
        k, v = (x.strip() for x in kv.split("=", 1))
        out.setdefault(k, []).append(v)
    return out


SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
QTY = re.compile(r"^(\d+(?:\.\d*)?|\.\d+)\s*([pnuµmkKMG]?)([A-Za-zΩ%℃]+)$")


def quantity(text):
    """"25V" -> (25.0, "V"), "100mΩ" -> (0.1, "Ω"); ranges and the rest -> None."""
    m = QTY.match(text.strip())
    if not m:
        return None
    try:
        return float(m.group(1)) * SI[m.group(2)], m.group(3)
    except ValueError:
        return None

"""LCSC numbers and manufacturer part numbers (MPN): recognise, compare, use as a file name.
For the scripts that look parts up (datasheet, digikey, easyeda, github, kicad-bom). Stdlib only.
"""
import re


def lcsc_code(text):
    """C2040 from `C2040`, `c2040`, `2040`; None if it is not an LCSC number."""
    c = str(text).strip().upper()
    if not re.fullmatch(r"C?\d+", c):
        return None
    return c if c.startswith("C") else "C" + c


def norm_mpn(pn):
    """MPN for comparison: case, spaces and punctuation ignored (Molex 105017-0001 = 1050170001)."""
    return re.sub(r"[^0-9A-Z]", "", pn.upper())


def safe_name(text):
    return re.sub(r"[^0-9A-Za-z._+-]", "_", text).strip("._") or "part"

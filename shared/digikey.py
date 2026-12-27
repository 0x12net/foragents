#!/usr/bin/env python3
"""DigiKey part data: exact part, package, parameters, datasheet, manufacturer STEP, drawings, EDA links.

DigiKey Product Information API v4 (developer.digikey.com), 2-legged OAuth with the user's own API app:
DIGIKEY_CLIENT_ID and DIGIKEY_CLIENT_SECRET from the environment, else from <data>/secrets.env
(KEY=VALUE lines, outside any repository, readable by the owner only). DIGIKEY_CLIENT_SANDBOX=1
uses the sandbox host.

  digikey.py part LM358DR2G              # MPN or DigiKey number: part, package, parameters, links by kind
  digikey.py model 61300311121           # manufacturer STEP from "CAD Models" -> <data>/models/<MPN>.step
  digikey.py docs LM358DR2G              # datasheet + product and 3D drawings (PDF) -> <data>/datasheets/<MPN>/

  digikey.py setup --yes                 # curl_cffi in <data>/net-venv; the plugin's SessionStart hook runs `setup --auto`

EDA models (SnapEDA, Ultra Librarian, SamacSys) are links only: their sites need a login.
Files from manufacturer sites go through curl_cffi with a Chrome TLS fingerprint when it is set up
(Molex, Würth reject plain scripts); `model`/`docs` re-run in <data>/net-venv for that. Else urllib.
A JavaScript challenge, CAPTCHA or login is never solved: the user downloads that file.
Network: api.digikey.com (token, details, media: cached in <data>/digikey/<MPN>.json, --refresh
re-reads); `model`/`docs` one GET per file to the manufacturer's host, with a size limit.
Exit codes: 0 ok, 1 not found / several candidates / nothing to download (listed), 2 error
(no credentials, network, API).
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import http.client
import zipfile
import zlib
from io import BytesIO
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from part_numbers import norm_mpn as norm, safe_name  # noqa: E402
from script_runtime import DATA, SECRETS, UA, die, read_json, run, secret, write_atomic  # noqa: E402
from datasheet import (CFFI, NET_VENV, PDF_MAX_MB, cmd_setup, fetch, is_pdf,  # noqa: E402
                       reexec_in_net_venv)

PROD, SANDBOX = "https://api.digikey.com", "https://sandbox-api.digikey.com"
STEP_MAX_MB = 60
LOCALE = {"X-DIGIKEY-Locale-Site": "US", "X-DIGIKEY-Locale-Language": "en", "X-DIGIKEY-Locale-Currency": "USD"}
# Media kinds that matter for a symbol, footprint or model; the rest is only counted.
SHOWN = ["Datasheets", "Product Drawings", "3D Drawings", "Other Related Documents", "CAD Models", "EDA Models",
         "Product Photos", "360 Product Photos"]
NO_CREDS = ("DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET not set. They come from the user's own DigiKey API app "
            "(developer.digikey.com, Product Information v4). The user writes them into " + str(SECRETS) +
            " (chmod 600) or the environment; never into a repository, never through the agent. "
            "Without them: LCSC and the datasheet.")


def https(url):
    """Absolute https URL; a redirect page's target unwrapped (TI: suppproductinfo.tsp?gotoUrl=<twice encoded>)."""
    url = "https:" + url if url.startswith("//") else url
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    target = (q.get("gotoUrl") or [""])[0]
    for _ in range(3):
        if target.lower().startswith(("http://", "https://")):
            return re.sub(r"^http://", "https://", target)
        target = urllib.parse.unquote(target)
    return url


# ---------- API ----------

def host():
    sb = secret("DIGIKEY_CLIENT_SANDBOX").lower() in ("1", "true", "yes")
    return SANDBOX if sb else PROD


def request(url, data=None, headers=None, form=False):
    h = {"User-Agent": UA, "Accept": "application/json", **(headers or {})}
    body = None
    if data is not None:
        body = (urllib.parse.urlencode(data) if form else json.dumps(data)).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return 200, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 404, None
        detail = e.read()[:300].decode(errors="replace")
        hint = {401: "credentials rejected: check DIGIKEY_CLIENT_ID/SECRET and that the app is for production",
                403: "this API app has no access to Product Information v4",
                429: "rate limit reached: wait (Retry-After: " + str(e.headers.get("Retry-After", "?")) + " s)"}
        die(f"DigiKey HTTP {e.code}: {hint.get(e.code, detail)}")
    except (OSError, http.client.HTTPException) as e:
        die(f"DigiKey: {getattr(e, 'reason', e)}; no network? continue with LCSC and the datasheet")
    except ValueError:
        die("DigiKey answered with something other than JSON; the API changed?")


class Api:
    def __init__(self):
        self.cid = secret("DIGIKEY_CLIENT_ID")
        sec = secret("DIGIKEY_CLIENT_SECRET")
        if not self.cid or not sec:
            die(NO_CREDS)
        _, tok = request(f"{host()}/v1/oauth2/token", {"client_id": self.cid, "client_secret": sec,
                                                      "grant_type": "client_credentials"}, form=True)
        if not isinstance(tok, dict) or "access_token" not in tok:
            die("DigiKey gave no access token")
        self.h = {"Authorization": "Bearer " + tok["access_token"], "X-DIGIKEY-Client-Id": self.cid, **LOCALE}

    def details(self, pn):
        st, d = request(f"{host()}/products/v4/search/{urllib.parse.quote(pn, safe='')}/productdetails", headers=self.h)
        return d.get("Product") if st == 200 and isinstance(d, dict) else None

    def media(self, pn):
        st, d = request(f"{host()}/products/v4/search/{urllib.parse.quote(pn, safe='')}/media", headers=self.h)
        return (d.get("MediaLinks") or []) if st == 200 and isinstance(d, dict) else []

    def keyword(self, q, limit=10):
        _, d = request(f"{host()}/products/v4/search/keyword", {"Keywords": q, "Limit": limit}, headers=self.h)
        return d or {}


# ---------- choosing the part ----------

def candidates(query, search):
    """Keyword-search result -> products whose MPN equals the query (punctuation ignored), else all."""
    prods = search.get("Products") or []
    exact = {norm(p.get("ManufacturerProductNumber") or "") for p in search.get("ExactMatches") or []}
    same = [p for p in prods if norm(p.get("ManufacturerProductNumber") or "") in exact | {norm(query)}]
    return same or prods


def dk_numbers(prod):
    return [v["DigiKeyProductNumber"] for v in prod.get("ProductVariations") or [] if v.get("DigiKeyProductNumber")]


def clean(prod):
    """Product without prices and account data: the cache keeps what the skills use."""
    p = {k: v for k, v in prod.items() if k not in ("UnitPrice", "AccountIdUsed", "CustomerIdUsed")}
    p["ProductVariations"] = [{k: v[k] for k in ("DigiKeyProductNumber", "PackageType") if k in v}
                              for v in prod.get("ProductVariations") or []]
    return p


def has_key():
    return bool(secret("DIGIKEY_CLIENT_ID") and secret("DIGIKEY_CLIENT_SECRET"))


def cache_file(query):
    return DATA / "digikey" / f"{safe_name(norm(query))}.json"


def cached(query):
    """The saved record, or None (also when an interrupted run left half of it)."""
    rec = read_json(cache_file(query))
    return rec if rec and rec.get("product") else None


def find(query, refresh=False):
    """-> {"query", "product", "media"} for the one part the query names; exit 1 with a list if several."""
    cache = cache_file(query)
    if not refresh and (rec := cached(query)):
        return rec
    api = Api()
    prod = api.details(query.strip())
    if prod is None:
        cands = candidates(query, api.keyword(query.strip()))
        if not cands:
            die(f"{query}: DigiKey has no such part; check the MPN, or use LCSC and the datasheet", 1)
        if len(cands) > 1:
            print(f"{query}: {len(cands)} DigiKey parts, give the full MPN:")
            for p in cands:
                print(f"  {p.get('ManufacturerProductNumber')} | {p.get('Manufacturer', {}).get('Name', '')} | "
                      f"{p.get('Description', {}).get('ProductDescription', '')} | {p.get('ProductStatus', {}).get('Status', '')}")
            sys.exit(1)
        prod = api.details(cands[0]["ManufacturerProductNumber"]) or cands[0]
    dk = dk_numbers(prod)
    rec = {"query": query.strip(), "product": clean(prod),
           "media": api.media(dk[0] if dk else prod["ManufacturerProductNumber"])}
    cache.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(cache, json.dumps(rec, ensure_ascii=False, indent=1))
    return rec


# ---------- reading the record ----------

def param(prod, *names):
    for p in prod.get("Parameters") or []:
        if p.get("ParameterText") in names and p.get("ValueText") not in (None, "", "-"):
            return p["ValueText"]
    return ""


def media_groups(media):
    """{kind: [(title, url)]}, URLs absolute, duplicates dropped, in DigiKey's order."""
    out = {}
    for m in media:
        url = https(m.get("Url") or "")
        kind, entry = m.get("MediaType") or "?", (m.get("Title") or "", url)
        if url and entry not in out.get(kind, []):
            out.setdefault(kind, []).append(entry)
    return out


def is_step(title, url):
    """A STEP file, or a zip of one (Molex `…_stp.zip`, title `… STP`)."""
    path = urllib.parse.urlsplit(url).path
    if re.search(r"\.(stp|step)$", path, re.I) or re.search(r"\.(stp|step)$", title.strip(), re.I):
        return True
    return path.lower().endswith(".zip") and bool(re.search(r"(^|[^a-z])(stp|step)([^a-z]|$)", f"{title} {path}", re.I))


def step_links(media):
    """STEP downloads among "CAD Models": manufacturer files, plain or zipped; TraceParts etc. are pages."""
    return [(t, u) for t, u in media_groups(media).get("CAD Models", []) if is_step(t, u)]


def datasheets(rec):
    urls = [u for _, u in media_groups(rec["media"]).get("Datasheets", [])]
    main = https(rec["product"].get("DatasheetUrl") or "")
    return ([main] if main else []) + [u for u in urls if u != main]


def print_part(rec):
    p = rec["product"]
    mpn, man = p.get("ManufacturerProductNumber", ""), p.get("Manufacturer", {}).get("Name", "")
    status = p.get("ProductStatus", {}).get("Status", "")
    print(f"{mpn} | {man} | {p.get('Description', {}).get('ProductDescription', '')} | {status}")
    if norm(mpn) != norm(rec["query"]) and norm(rec["query"]) not in map(norm, dk_numbers(p)):
        print(f"NOTE: DigiKey matched '{rec['query']}' to {mpn}: check it is the orderable part meant")
    if p.get("Discontinued") or p.get("EndOfLife") or status not in ("Active", ""):
        print(f"WARNING: status {status}{', end of life' if p.get('EndOfLife') else ''}"
              f"{', discontinued' if p.get('Discontinued') else ''}: tell the user before drawing it")
    print(f"detail: {p.get('Description', {}).get('DetailedDescription', '')}")
    pkg = [param(p, "Package / Case"), param(p, "Supplier Device Package"), param(p, "Mounting Type")]
    print("package: " + " | ".join(v for v in pkg if v))
    c = p.get("Classifications") or {}
    print(f"MSL {' '.join((c.get('MoistureSensitivityLevel') or '-').split())} | "
          f"{c.get('RohsStatus', '-')} | series {p.get('Series', {}).get('Name', '-')} | "
          f"base {p.get('BaseProductNumber', {}).get('Name', '-')}")
    print(f"DigiKey: {', '.join(dk_numbers(p)) or '-'} | {p.get('ProductUrl', '')}")
    if p.get("OtherNames"):
        print(f"other names: {', '.join(p['OtherNames'])}")
    print("parameters:")
    for q in p.get("Parameters") or []:
        if q.get("ValueText") not in (None, "", "-"):
            print(f"  {q.get('ParameterText')}: {q['ValueText']}")
    groups = media_groups(rec["media"])
    ds = datasheets(rec)
    print("datasheet: " + (ds[0] if ds else "none") + "".join(f"\n  also: {u}" for u in ds[1:]))
    steps = step_links(rec["media"])
    labels = {"Product Drawings": "drawing", "3D Drawings": "3D drawing", "Other Related Documents": "document", "CAD Models": "CAD", "EDA Models": "EDA (link for the user; login on that site)",
              "Product Photos": "photo", "360 Product Photos": "360 photo"}
    for kind in SHOWN[1:]:
        for t, u in groups.get(kind, []):
            mark = " [STEP: `model` downloads it]" if (t, u) in steps else ""
            print(f"{labels[kind]}: {t} | {u}{mark}")
    if p.get("PhotoUrl") and not groups.get("Product Photos"):
        print(f"photo: {https(p['PhotoUrl'])}")
    rest = {k: len(v) for k, v in groups.items() if k not in SHOWN}
    if rest:
        print("also on DigiKey: " + ", ".join(f"{n} {k}" for k, n in rest.items()))
    if not steps:
        print("3D model: no manufacturer STEP on DigiKey")


# ---------- downloads ----------

def unzip_step(data, max_mb):
    """The STEP inside a zip -> (bytes, member name) or (None, reason)."""
    try:
        z = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile:
        return None, "not a STEP file or a zip"
    steps = [i for i in z.infolist() if re.search(r"\.(stp|step)$", i.filename, re.I) and not i.is_dir()]
    if not steps:
        return None, "zip without a STEP file"
    i = max(steps, key=lambda i: i.file_size)  # several: the full model, not a simplified one
    if i.file_size > max_mb * 2 ** 20:
        return None, f"STEP in the zip larger than {max_mb} MB (--max-mb)"
    try:
        return z.read(i), i.filename
    except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError, EOFError) as e:
        return None, f"damaged or encrypted zip ({e})"


def step_box_text(path):
    import easyeda
    b = easyeda.step_box(path.read_text(encoding="utf-8", errors="replace"))
    return f", {b[3] - b[0]:.2f} x {b[4] - b[1]:.2f} x {b[5] - b[2]:.2f} mm (model axes)" if b else ""


def cmd_part(a):
    print_part(find(a.pn, a.refresh))


def cmd_model(a):
    rec = find(a.pn, a.refresh)
    mpn = rec["product"]["ManufacturerProductNumber"]
    steps = step_links(rec["media"])
    if a.url:
        steps = [s for s in steps if s[1] == a.url]
        if not steps:
            die(f"{a.url} is not a STEP link of {mpn} (see `part {a.pn}`)")
    if not steps:
        print(f"{mpn}: no manufacturer STEP on DigiKey; other CAD links (pages, may need a login):")
        for t, u in media_groups(rec["media"]).get("CAD Models", []) + media_groups(rec["media"]).get("EDA Models", []):
            print(f"  {t} | {u}")
        sys.exit(1)
    if len(steps) > 1 and not a.url:
        print(f"{mpn}: {len(steps)} STEP links, taking the first (--url picks another):")
        for t, u in steps:
            print(f"  {t} | {u}")
    t, u = steps[0]
    out = DATA / "models" / f"{safe_name(mpn)}.step"
    source = out.with_name(out.name + ".url")  # where the saved file came from: --url may name another one
    saved = source.read_text(encoding="utf-8") if source.exists() else None
    if not out.exists() or a.refresh or (saved != u if saved or a.url else False):
        data, err = fetch(u, a.max_mb)
        if data is None:
            die(f"{u}: {err}. The user downloads it in a browser: give the link", 1)
        if data[:2] == b"PK":
            data, member = unzip_step(data, a.max_mb)
            if data is None:
                die(f"{u}: {member}: give the user the link", 1)
            print(f"from the zip: {member}")
        if not data.lstrip().startswith(b"ISO-10303-21"):
            die(f"{u}: not a STEP file (a page?): give the user the link", 1)
        out.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(out, data)
        write_atomic(source, u)
    print(f"{out} ({out.stat().st_size // 1024} KB) from {u}{step_box_text(out)}")
    print("manufacturer axes: expect an offset/rotation in the footprint (3d-model.md, Verify)")


def doc_files(want):
    """[(kind, url)] -> [(kind, url, file name)]: the URL's name; a name taken by another URL gets the
    kind in front (Molex: datasheet and drawing are both `<MPN>_sd.pdf` at different paths)."""
    out, used = [], set()
    for kind, u in want:
        label = safe_name(kind.replace(" ", "-"))
        name = safe_name(Path(urllib.parse.unquote(urllib.parse.urlsplit(u).path)).name or label)
        name = base = name if name.lower().endswith(".pdf") else name + ".pdf"
        n = 1
        while name in used:
            name = f"{label}{n if n > 1 else ''}_{base}"
            n += 1
        used.add(name)
        out.append((kind, u, name))
    return out


def download(want, rec, max_mb, refresh=False):
    """[(kind, url)] of one part -> [(kind, url, path or None, error)] in <data>/datasheets/<MPN>/."""
    folder, out = DATA / "datasheets" / safe_name(rec["product"]["ManufacturerProductNumber"]), []
    for kind, u, name in doc_files(want):
        path = folder / name
        if refresh or not path.exists():
            data, err = fetch(u, max_mb)
            if not is_pdf(data):
                out.append((kind, u, None, err or "not a PDF"))
                continue
            folder.mkdir(parents=True, exist_ok=True)
            write_atomic(path, data)
        out.append((kind, u, path, ""))
    return out


def cmd_docs(a):
    rec = find(a.pn, a.refresh)
    groups = media_groups(rec["media"])
    want = [("datasheet", u) for u in datasheets(rec)[:1 if not a.all else None]]
    for kind, label in (("Product Drawings", "drawing"), ("3D Drawings", "3D drawing")):
        want += [(label, u) for _, u in groups.get(kind, []) if u not in {w for _, w in want}]
    if not want:
        die(f"{rec['product']['ManufacturerProductNumber']}: no datasheet or drawing links on DigiKey", 1)
    failed = 0
    for kind, u, path, err in download(want, rec, a.max_mb, a.refresh):
        failed += bool(err)
        print(f"{kind}: {u}: {err}. LCSC may have a copy (`datasheet.py C<n>`); else the user downloads it in a "
              "browser: give the link" if err else f"{kind}: {path} ({path.stat().st_size // 1024} KB) from {u}")
    sys.exit(1 if failed else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("pn", help="manufacturer part number (MPN) or DigiKey number")
    common.add_argument("--refresh", action="store_true", help="ask DigiKey again instead of the cache")
    sub.add_parser("part", parents=[common], help="part, package, parameters, datasheet and links")
    m = sub.add_parser("model", parents=[common], help=f"manufacturer STEP -> {DATA / 'models'}")
    m.add_argument("--url", help="one of the STEP links `part` lists, when there are several")
    m.add_argument("--max-mb", type=int, default=STEP_MAX_MB)
    d = sub.add_parser("docs", parents=[common], help=f"datasheet and drawings (PDF) -> {DATA / 'datasheets'}")
    d.add_argument("--all", action="store_true", help="every datasheet link, not only the main one")
    d.add_argument("--max-mb", type=int, default=PDF_MAX_MB)
    s = sub.add_parser("setup", help=f"install {CFFI} into {NET_VENV} for sites that reject scripts")
    s.add_argument("--yes", action="store_true", help="confirm the download")
    s.add_argument("--auto", action="store_true", help="for the SessionStart hook: silent, in the background")
    s.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.cmd in ("model", "docs"):
        reexec_in_net_venv()
    {"part": cmd_part, "model": cmd_model, "docs": cmd_docs, "setup": cmd_setup}[a.cmd](a)


if __name__ == "__main__":
    run(main)

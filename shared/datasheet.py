#!/usr/bin/env python3
"""Datasheet of a part (PDF) -> <data>/datasheets/<MPN>/, by LCSC number or manufacturer part number.

  datasheet.py C2040                      # LCSC's copy
  datasheet.py LM358DR2G                  # the manufacturer's file, link from DigiKey (needs the user's API key)
  datasheet.py LM358DR2G --lcsc C7950     # the manufacturer's file, else LCSC's copy

Also the download functions of the other scripts: files from manufacturer sites go through curl_cffi with a
Chrome TLS fingerprint when `digikey.py setup` installed it (Molex, Würth reject plain scripts), else urllib.
LCSC datasheet pages are followed to the PDF. A JavaScript challenge, CAPTCHA or login is never solved: the
user downloads that file. Drawings and STEP: digikey.py.
Network: www.lcsc.com, datasheet.lcsc.com, api.digikey.com, the manufacturer's site; one part per call.
Exit codes: 0 path printed, 1 not downloadable (links printed), 2 wrong input.
"""
import argparse
import contextlib
import html as htmllib
import os
import re
import shutil
import subprocess
import sys
import time
import http.client
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from part_numbers import lcsc_code, safe_name  # noqa: E402
from script_runtime import DATA, UA, die, run, write_atomic  # noqa: E402

PDF_MAX_MB = 40
SHEETS = DATA / "datasheets"
LCSC_PAGE = "https://www.lcsc.com/datasheet/{code}.pdf"  # an HTML page with the link to the PDF
NET_VENV = DATA / "net-venv"
NET_OK = NET_VENV / ".installed"           # holds CFFI after a complete install
NET_FAILED = DATA / "net-venv.failed"      # automatic setup waits a day after a failure
NET_LOCK = DATA / "net-venv.lock"          # one install at a time (two sessions starting)
NET_LOG = DATA / "net-venv-setup.log"
CFFI = "curl_cffi==0.17.1"  # pinned: verified with Molex and Würth


# ---------- download ----------

def have_cffi():
    try:
        import curl_cffi  # noqa: F401
        return True
    except ImportError:
        return False


def web_url(url):
    """The link as a request needs it: https (http is upgraded), spaces and non-ASCII quoted; "" for anything else
    (file:, ftp:, a relative link): links come from catalog records."""
    url = re.sub(r"^http://", "https://", url.strip(), flags=re.I)
    if not re.match(r"https://[^/\s]", url, re.I):
        return ""
    return urllib.parse.quote(url, safe="%:/?#[]@!$&'()*+,;=~")


def fetch_urllib(url, max_mb):
    """-> (bytes or None, error, blocked): blocked = the site may only reject scripts."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            if int(r.headers.get("Content-Length") or 0) > max_mb * 2 ** 20:
                return None, f"larger than {max_mb} MB (--max-mb)", False
            data = r.read(int(max_mb * 2 ** 20) + 1)
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}", e.code in (401, 403, 429)
    except (OSError, http.client.HTTPException, ValueError) as e:  # also a connection lost while reading
        return None, str(getattr(e, "reason", e)) or type(e).__name__, True
    if len(data) > max_mb * 2 ** 20:
        return None, f"larger than {max_mb} MB (--max-mb)", False
    return data, "", False


def fetch_cffi(url, max_mb):
    """The same download as Chrome's TLS handshake; no JavaScript, cookies of this request only."""
    from curl_cffi import requests as cr
    try:
        r = cr.get(url, impersonate="chrome", timeout=40, stream=True)
        if r.status_code >= 400:
            return None, f"HTTP {r.status_code}" + (" (the link is stale?)" if r.status_code == 404 else "")
        if int(r.headers.get("Content-Length") or 0) > max_mb * 2 ** 20:
            return None, f"larger than {max_mb} MB (--max-mb)"
        data = bytearray()
        for chunk in r.iter_content():
            data.extend(chunk)
            if len(data) > max_mb * 2 ** 20:
                return None, f"larger than {max_mb} MB (--max-mb)"
        return bytes(data), ""
    except Exception as e:  # curl errors: refused, reset, timeout
        return None, str(e).split(". See")[0][:160]


def is_page(data):
    """HTML where a file was expected: Würth answers with a browser challenge, others with a login."""
    return data.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html"))


def lcsc_pdf_link(html):
    """The PDF behind an LCSC datasheet page (a script redirect or a link), only on https://*.lcsc.com; else None."""
    found = re.findall(r"""(?:window\.)?(?:top\.)?location(?:\.href)?\s*=\s*['"]([^'"]+)['"]""", html)
    found += re.findall(r"""https://datasheet\.lcsc\.com/[^\s"'<>\\]+\.pdf[^\s"'<>\\]*""", html)
    for link in map(htmllib.unescape, found):
        u = urllib.parse.urlparse(link)
        host = u.hostname or ""
        if u.scheme == "https" and (host == "lcsc.com" or host.endswith(".lcsc.com")):
            return link
    return None


def fetch_raw(url, max_mb):
    """One request -> (bytes, which may be a web page, or None; error; blocked). curl_cffi when set up: Molex
    and Würth reject urllib, Molex only after a 30 s timeout."""
    link = web_url(url)
    if not link:
        return None, "not an https link", False
    url = link
    if have_cffi():
        return *fetch_cffi(url, max_mb), False
    return fetch_urllib(url, max_mb)


def fetch(url, max_mb, hops=2):
    """A file -> (bytes or None, error). LCSC datasheet pages are followed to their PDF."""
    for _ in range(hops + 1):
        data, err, blocked = fetch_raw(url, max_mb)
        page = data is not None and is_page(data)
        link = lcsc_pdf_link(data.decode("utf-8", "replace")) if page else None
        if not link or link == url:
            break
        url = link
    else:
        return None, "too many redirects"
    if data is not None and not page:
        return data, ""
    if have_cffi():
        return None, err or "a web page instead of the file (JavaScript check or login)"
    if not page and not blocked:
        return None, err
    return None, (f"{err or 'a web page instead of the file'} (the site rejects scripts: "
                  "`digikey.py setup --yes` with the user's permission makes such downloads work)")


def is_pdf(data):
    return data is not None and data.lstrip()[:5] == b"%PDF-"


# ---------- datasheets ----------

def cached_lcsc(code):
    """An LCSC copy downloaded before; also from the older flat layout <data>/datasheets/C2040_<MPN>.pdf."""
    for pattern in (f"*/{code}_*.pdf", f"{code}_*.pdf", f"{code}.pdf"):
        for f in sorted(SHEETS.glob(pattern)):
            return f
    return None


def from_lcsc(code, max_mb=PDF_MAX_MB, refresh=False, url=None, mpn=None):
    """(path or None, error). url, mpn: from the JLCPCB catalog if known; else LCSC's page of the part gives both."""
    if not refresh and (f := cached_lcsc(code)):
        return f, ""
    data = err = None
    if url:
        data, err = fetch(url, max_mb)
    if not is_pdf(data):
        first = f"{url}: {err or 'not a PDF'}; " if url else ""
        page_url = LCSC_PAGE.format(code=code)
        page, err, _ = fetch_raw(page_url, 5)
        if page is None:
            return None, f"{first}{page_url}: {err}"
        text = page.decode("utf-8", "replace")
        link = lcsc_pdf_link(text)
        if not link:
            return None, f"{first}{page_url}: no PDF on the page (no such part, or LCSC has no datasheet)"
        title = re.search(r"<title>([^|<]+?)\s*\|\s*Datasheet", text)
        mpn = mpn or (htmllib.unescape(title[1]) if title else None)
        data, err = fetch(link, max_mb)
        if not is_pdf(data):
            return None, f"{first}{link}: {err or 'not a PDF'}"
    out = SHEETS / safe_name(mpn or code) / f"{code}_{safe_name(mpn or 'datasheet')}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(out, data)
    return out, ""


def from_digikey(mpn, max_mb=PDF_MAX_MB, refresh=False):
    """(path or None, error): the manufacturer's datasheet by DigiKey's link."""
    import digikey  # it imports this module too
    if not digikey.has_key() and (refresh or not digikey.cached(mpn)):
        return None, "DigiKey skipped: no API key"
    try:
        with contextlib.redirect_stdout(sys.stderr):  # stdout is for the path
            rec = digikey.find(mpn, refresh)
    except SystemExit:  # not found, several parts, network: said on stderr
        return None, "no DigiKey record"
    links = digikey.datasheets(rec)[:1]
    if not links:
        return None, "no datasheet link on DigiKey"
    (_, url, out, err), = digikey.download([("datasheet", links[0])], rec, max_mb, refresh)
    return (None, f"{url}: {err}") if err else (out, "")


# ---------- curl_cffi ----------

def venv_py():
    return NET_VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def net_ready():
    try:
        return NET_OK.read_text(encoding="utf-8").strip() == CFFI and venv_py().exists()
    except OSError:
        return False


def fresh(path, seconds):
    try:
        return time.time() - path.stat().st_mtime < seconds
    except OSError:
        return False


def install():
    """Create the venv anew (one made before a Python upgrade cannot be repaired) and install CFFI; marker on
    success, failure note otherwise. -> error or ""."""
    py = venv_py()
    try:
        if NET_VENV.exists():
            shutil.rmtree(NET_VENV)
        if shutil.which("uv"):
            subprocess.run(["uv", "venv", "-q", "--python", sys.executable, str(NET_VENV)], check=True)
        else:
            subprocess.run([sys.executable, "-m", "venv", str(NET_VENV)], check=True)
        pip = (["uv", "pip", "install", "-q", "--python", str(py)] if shutil.which("uv")
               else [str(py), "-m", "pip", "install", "-q"])
        subprocess.run(pip + [CFFI], check=True)
        subprocess.run([str(py), "-I", "-c", "import curl_cffi"], check=True)
    except (subprocess.CalledProcessError, OSError) as e:
        NET_FAILED.write_text(str(e), encoding="utf-8")
        return str(e)
    NET_OK.write_text(CFFI, encoding="utf-8")
    NET_FAILED.unlink(missing_ok=True)
    return ""


def take_lock():
    """True for one of several sessions that start together; a lock older than 15 minutes is a dead install."""
    if NET_LOCK.exists() and not fresh(NET_LOCK, 900):
        NET_LOCK.unlink(missing_ok=True)
    try:
        with open(NET_LOCK, "x", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        return True
    except FileExistsError:
        return False


def cmd_setup(a):
    """`digikey.py setup`. --yes: install now. --auto (the plugin's SessionStart hook): silent; installs in the
    background when missing or the pin changed, at most once a day after a failure."""
    if a.auto:  # silent whatever happens: the hook's output would go into the agent's context
        if net_ready() or fresh(NET_FAILED, 86400):
            return
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            if not take_lock():
                return
            with open(NET_LOG, "w", encoding="utf-8") as log:
                subprocess.Popen([sys.executable, "-I", str(Path(sys.argv[0]).resolve()), "setup", "--background"],
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        except OSError:
            pass
        return
    if a.background:
        try:
            err = install()
            print(f"setup failed: {err}" if err else f"{CFFI} in {NET_VENV}")
        finally:
            NET_LOCK.unlink(missing_ok=True)
        return
    if not a.yes:
        die(f"setup creates {NET_VENV} and installs {CFFI} (~10 MB from PyPI) for manufacturer sites that "
            "reject plain scripts. The plugin's SessionStart hook does it by itself; by hand: --yes.")
    try:
        DATA.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        die(f"cannot create the data dir {DATA}: {e.strerror}")
    err = install()
    if err:
        die(f"setup failed: {err}")
    print(f"{CFFI} in {NET_VENV}")


def reexec_in_net_venv():
    """A download command without curl_cffi here: run the script again with the net-venv Python, if set up."""
    py = venv_py()
    if os.environ.get("FORAGENTS_NET_VENV"):  # already there
        if not have_cffi():  # the venv belongs to an older Python: setup makes it again
            NET_OK.unlink(missing_ok=True)
        return
    if have_cffi() or not net_ready():
        return
    os.environ["FORAGENTS_NET_VENV"] = "1"
    sys.stdout.flush()
    os.execv(str(py), [str(py), "-I", str(Path(sys.argv[0]).resolve()), *sys.argv[1:]])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("part", help="LCSC number (C2040) or manufacturer part number")
    ap.add_argument("--lcsc", help="LCSC number of the same part: its copy when the manufacturer's file fails")
    ap.add_argument("--refresh", action="store_true", help="download again instead of the saved file")
    ap.add_argument("--max-mb", type=int, default=PDF_MAX_MB)
    a = ap.parse_args()
    reexec_in_net_venv()
    is_code = re.fullmatch(r"[Cc]\d+", a.part)
    code = lcsc_code(a.part if is_code else a.lcsc or "")
    if a.lcsc and not lcsc_code(a.lcsc):
        die(f"--lcsc '{a.lcsc}' is not an LCSC number (C2040)")
    errors, path = [], None
    if not is_code:
        path, err = from_digikey(a.part, a.max_mb, a.refresh)
        errors.append(err)
    if not path and code:
        path, err = from_lcsc(code, a.max_mb, a.refresh, mpn=None if is_code else a.part)
        errors.append(err)
    for e in filter(None, errors):
        print(e, file=sys.stderr)
    if not path:
        die(f"{a.part}: no datasheet downloaded; " + ("" if code else "with an LCSC number try --lcsc C<n>; ")
            + "else give the user the link", 1)
    print(path)


if __name__ == "__main__":
    run(main)

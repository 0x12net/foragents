#!/usr/bin/env python3
"""KiCad symbols, footprints and schematics on GitHub: search, download into the data dir, read a circuit fragment.

  github.py search TPS62130 --kind sch              # files that contain the text (needs the user's token)
  github.py repos "buck converter"                  # repositories; no token
  github.py files owner/repo [--match regex]        # KiCad files of a repository; no token
  github.py grep owner/repo TPS62130 [--kind sch]   # text inside the KiCad files of one repository; no token
  github.py get owner/repo path/to/file.kicad_sch   # or the file's github.com link -> <data>/github/…
  github.py circuit <file>.kicad_sch TPS62130 [--pdf]   # the part, its nets and the parts around it (kicad-cli)

GITHUB_TOKEN from the environment, else from <data>/secrets.env (written by the user, never printed). Without it GitHub
refuses the code search; the other commands work with a lower request limit.
Network: api.github.com, raw.githubusercontent.com. Writes only into <data>/github/.
Exit codes: 0 done, 1 nothing found, 2 error (no token, network, limit reached, wrong input).
"""
import argparse
import datetime
import functools
import http.client
import json
import posixpath
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kicad_cli import check_flatpak_paths, find_cli  # noqa: E402
from kicad_files import natural  # noqa: E402
from part_numbers import norm_mpn  # noqa: E402
from script_runtime import DATA, SECRETS, UA, die, run, secret, write_atomic  # noqa: E402

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
ROOT = DATA / "github"
KINDS = {"sym": "kicad_sym", "fp": "kicad_mod", "sch": "kicad_sch", "pcb": "kicad_pcb"}
FILE_MAX_MB = 40
GREP_FILES, GREP_MB = 60, 60  # one `grep` reads at most this much
PER_REPO = 3  # files shown of one repository: many hold copies of one design
RAIL = 8  # a net with more pins than this is a rail: counted, not listed
NO_TOKEN = ("GitHub searches file contents only for signed-in users: GITHUB_TOKEN is not set. The user makes a token at "
            "github.com/settings/personal-access-tokens (public repositories, no permissions) and writes GITHUB_TOKEN=… "
            f"into {SECRETS} (chmod 600); never through the agent. Without it: `repos`, then `grep`; or the user opens ")


# ---------- requests ----------

def request(url, accept="application/vnd.github+json", max_mb=FILE_MAX_MB):
    """-> bytes, or None for 404. The token goes to api.github.com only."""
    headers = {"User-Agent": UA, "Accept": accept}
    token = secret("GITHUB_TOKEN")
    req = urllib.request.Request(url, headers=headers)
    if token and url.startswith(API + "/"):
        req.add_unredirected_header("Authorization", f"Bearer {token}")  # not sent to another host by a redirect
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            data = r.read(max_mb * 2 ** 20 + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code in (403, 429):
            wait = e.headers.get("Retry-After") or ""
            reset = e.headers.get("X-RateLimit-Reset") or ""
            when = f"in {wait} s" if wait else f"after {datetime.datetime.fromtimestamp(int(reset)):%H:%M}" \
                if reset.isdigit() else "later"
            die(f"GitHub refuses (HTTP {e.code}): request limit reached? Try again {when}"
                + ("" if token else "; with GITHUB_TOKEN the limit is higher"))
        hint = {401: "GITHUB_TOKEN is wrong or expired: the user renews it", 422: "the query is not valid"}
        die(f"GitHub HTTP {e.code}: {hint.get(e.code, e.reason)}")
    except (OSError, http.client.HTTPException) as e:
        die(f"GitHub: {getattr(e, 'reason', e)}; no network?")
    if len(data) > max_mb * 2 ** 20:
        die(f"{url}: larger than {max_mb} MB")
    return data


def api(path, **query):
    data = request(API + path + ("?" + urllib.parse.urlencode(query) if query else ""))
    try:
        return None if data is None else json.loads(data)
    except ValueError:
        die("GitHub answered with something other than JSON")


@functools.cache
def repo_info(repo):
    d = api(f"/repos/{repo}")
    if d is None:
        die(f"no public repository {repo}")
    return d


def license_of(d):
    """SPDX id, or what its absence means for the user."""
    spdx = (d.get("license") or {}).get("spdx_id")
    return {None: "NO LICENSE", "NOASSERTION": "license not recognised, read it"}.get(spdx, spdx)


def about(d):
    return (f"{d['stargazers_count']} stars | {license_of(d)} | pushed {(d.get('pushed_at') or '')[:10]}"
            + (" | archived" if d.get("archived") else "") + (" | fork" if d.get("fork") else ""))


def repo_name(text):
    m = re.fullmatch(r"(?:https://github\.com/)?([\w.-]+/[\w.-]+?)(?:\.git)?/?", text)
    if not m or ".." in m[1]:
        die(f"'{text}': owner/repo or its github.com link")
    return m[1]


# ---------- search ----------

def web_link(query):
    return "https://github.com/search?type=code&q=" + urllib.parse.quote(query)


def cmd_search(a):
    text = " ".join(f'"{w}"' if re.search(r"[^\w]", w) else w for w in a.words)
    scope = f" repo:{repo_name(a.repo)}" if a.repo else ""
    if not secret("GITHUB_TOKEN"):
        die(NO_TOKEN + web_link(f"{text} path:*.{KINDS[a.kind]}"))
    d = api("/search/code", q=f"{text} extension:{KINDS[a.kind]}{scope}", per_page=100) or {}
    items = d.get("items") or []
    every = {}
    for x in items:
        every.setdefault(x["repository"]["full_name"], []).append(x["path"])
    repos = dict(list(every.items())[:a.limit])  # GitHub's order: best match first
    print(f"{d.get('total_count', 0)} files" + (", the search was cut short" if d.get("incomplete_results") else "")
          + f"; {len(repos)} of {len(every)} repositories in the first {len(items)} hits, by stars")
    with ThreadPoolExecutor(4) as pool:
        infos = dict(zip(repos, pool.map(repo_info, repos)))
    for name in sorted(repos, key=lambda n: -infos[n]["stargazers_count"]):
        print(f"{name} | {about(infos[name])}")
        most = 100 if a.repo else PER_REPO
        for p in repos[name][:most]:
            print(f"  {p}")
        if len(repos[name]) > most:
            print(f"  … {len(repos[name]) - most} more: --repo {name}")
    return 0 if items else 1


def cmd_repos(a):
    words = " ".join(a.words)
    d = api("/search/repositories", q=("" if "kicad" in words.lower() else "kicad ") + words + " in:name,description,topics,readme",
            per_page=a.limit) or {}
    print(f"{d.get('total_count', 0)} repositories; by name, description, topics and README, not by file content")
    for r in d.get("items") or []:
        print(f"{r['full_name']} | {about(r)} | {(r.get('description') or '')[:90]}")
    return 0 if d.get("items") else 1


def commit_of(repo, ref=None):
    data = request(f"{API}/repos/{repo}/commits/{urllib.parse.quote(ref or 'HEAD', safe='')}", "application/vnd.github.sha")
    if data is None:
        die(f"{repo}: no such commit, branch or tag: {ref}")
    return data.decode().strip()


def kicad_files(repo, sha, kinds):
    """[(path, bytes)] of the KiCad files at a commit."""
    d = api(f"/repos/{repo}/git/trees/{sha}", recursive=1) or {}
    if d.get("truncated"):
        print("NOTE: a very large repository: GitHub lists only a part of its files", file=sys.stderr)
    ends = tuple("." + KINDS[k] for k in kinds)
    return [(x["path"], x.get("size") or 0) for x in d.get("tree") or [] if x["type"] == "blob" and x["path"].endswith(ends)]


def cmd_files(a):
    repo = repo_name(a.repo)
    print(f"{repo} | {about(repo_info(repo))}")
    rx = re.compile(a.match or "", re.I)
    found = [f for f in kicad_files(repo, commit_of(repo), a.kind or KINDS) if rx.search(f[0])]
    for path, size in found[:a.limit]:
        print(f"  {path} ({size / 1024:.0f} KB)")
    if len(found) > a.limit:
        print(f"  … {len(found) - a.limit} more: --match, --kind, --limit")
    return 0 if found else 1


def raw(repo, sha, path):
    return request(f"{RAW}/{repo}/{sha}/{urllib.parse.quote(path)}")


def cmd_grep(a):
    repo = repo_name(a.repo)
    sha = commit_of(repo)
    files, total, todo = kicad_files(repo, sha, a.kind or ["sym", "sch", "fp"]), 0, []
    for path, size in sorted(files, key=lambda f: f[1]):  # small ones first: one big file does not eat the limit
        if len(todo) >= GREP_FILES or total + size > GREP_MB * 2 ** 20:
            break
        todo.append(path)
        total += size
    with ThreadPoolExecutor(6) as pool:
        texts = list(pool.map(lambda p: (raw(repo, sha, p) or b"").decode("utf-8", "replace"), todo))
    print(f"{repo} | {about(repo_info(repo))}")
    found = 0
    for path, text in zip(todo, texts):
        n = text.lower().count(a.text.lower())
        if n:
            found += 1
            print(f"  {path}: {n} times")
    print(f"{found} of {len(todo)} files read"
          + (f"; {len(files) - len(todo)} not read (limit): --kind, or `files`" if len(todo) < len(files) else ""))
    return 0 if found else 1


# ---------- download ----------

def inside(folder, path):
    """Where a repository path goes below folder; dies on a path that leaves it."""
    clean = posixpath.normpath(path)
    dest = (folder / clean).resolve()
    if clean.startswith(("/", "..")) or "\\" in clean or folder.resolve() not in dest.parents:
        die(f"'{path}': not a path inside the repository")
    return dest


def parse_link(link):
    """github.com/<owner>/<repo>/blob/<ref>/<path> -> (owner/repo, ref, path); None if it is another link."""
    m = re.match(r"https://github\.com/([\w.-]+/[\w.-]+)/(?:blob|raw)/([^/]+)/([^?#]+)", link)
    return (m[1], m[2], urllib.parse.unquote(m[3])) if m else None


def sheet_files(text):
    return re.findall(r'\(property "Sheet ?file" "([^"]+)"', text)


def fetch_file(repo, sha, path, folder, wanted=True):
    dest = inside(folder, path)
    if not dest.exists():
        data = raw(repo, sha, posixpath.normpath(path))
        if data is None:
            if wanted:
                die(f"{repo}: no file {path} at {sha[:10]} (`files` lists them)")
            return None
        if data.startswith(b"version https://git-lfs"):
            die(f"{path} is stored in Git LFS: the user downloads it from github.com")
        dest.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(dest, data)
    return dest


def kicad_cli(args):
    cli, flatpak = find_cli()
    if flatpak:
        check_flatpak_paths([a for a in args if a.startswith("/")])
    r = subprocess.run(cli + args, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def to_kicad10(f):
    """A copy of a symbol library or footprint in the format of the installed KiCad: the other skills read that one."""
    out = f.parent / "kicad10" if f.suffix == ".kicad_sym" else f.parent / "kicad10.pretty"
    out.mkdir(exist_ok=True)
    if f.suffix == ".kicad_sym":
        dest, args = out / f.name, ["sym", "upgrade", "--force", "-o", str(out / f.name), str(f)]
    else:
        dest = out / f.name
        write_atomic(dest, f.read_bytes())
        args = ["fp", "upgrade", "--force", str(out)]
    code, log = kicad_cli(args)
    if code or not dest.exists():
        print(f"WARNING: kicad-cli could not convert it: {log[-300:]}")
        return None
    return dest


def cmd_get(a):
    link = parse_link(a.repo)
    if link:
        repo, ref, path = link
    elif a.path:
        repo, ref, path = repo_name(a.repo), a.ref, a.path
    else:
        die("give owner/repo and the path of the file, or the file's github.com link")
    if not path.endswith(tuple("." + e for e in KINDS.values())):
        die(f"{path}: not a KiCad file ({', '.join('.' + e for e in KINDS.values())})")
    info, sha = repo_info(repo), commit_of(repo, ref)
    folder = ROOT / repo.replace("/", "_") / sha[:10]
    dest = fetch_file(repo, sha, path, folder)
    todo, seen = [path], {posixpath.normpath(path)}
    while todo and dest.suffix == ".kicad_sch":  # the sheets below it: the circuit is not complete without them
        p = todo.pop()
        text = inside(folder, p).read_text(encoding="utf-8", errors="replace")
        for name in sheet_files(text):
            sub = posixpath.normpath(posixpath.join(posixpath.dirname(p), name))
            if sub in seen or sub.startswith("..") or not sub.endswith(".kicad_sch"):
                continue
            seen.add(sub)
            if fetch_file(repo, sha, sub, folder, wanted=False):
                todo.append(sub)
            else:
                print(f"NOTE: the sheet {sub} is not in the repository")
    source = f"https://github.com/{repo}/blob/{sha}/{urllib.parse.quote(posixpath.normpath(path))}"
    write_atomic(dest.with_name(dest.name + ".source"), f"{source}\n{license_of(info)}\n{datetime.date.today()}\n")
    print(dest)
    print(f"source: {source}")
    print(f"license: {license_of(info)}" + (": look only, nothing of it goes into a project or library"
                                             if license_of(info) == "NO LICENSE" else ""))
    if len(seen) > 1:
        print(f"sheets: {', '.join(sorted(seen))}")
    if dest.suffix in (".kicad_sym", ".kicad_mod") and (new := to_kicad10(dest)):
        print(f"in the installed KiCad's format: {new}")
    return 0


# ---------- circuit fragment ----------

def read_netlist(xml):
    """({ref: {value, footprint, part, fields}}, {net: [(ref, pin, pin name)]})"""
    root, parts, nets = ET.fromstring(xml), {}, {}
    for c in root.iterfind("./components/comp"):
        lib = c.find("libsource")
        parts[c.get("ref")] = dict(value=c.findtext("value") or "", footprint=c.findtext("footprint") or "",
                                   part=lib.get("part") if lib is not None else "",
                                   fields=[f.text or "" for f in c.iterfind("./fields/field")])
    for n in root.iterfind("./nets/net"):
        nets[n.get("name")] = [(x.get("ref"), x.get("pin"), x.get("pinfunction") or "") for x in n.iterfind("node")]
    return parts, nets


def matching(parts, text):
    """References of the parts meant by a reference, value, symbol name or part number."""
    if text in parts:
        return [text]
    want = norm_mpn(text)
    return sorted((r for r, p in parts.items() if want and any(
        want in norm_mpn(v) for v in (p["value"], p["part"], *p["fields"]))), key=natural)


def fragment(parts, nets, ref):
    """Lines: the part, its pins with their nets, then every part on those nets (rails apart) with its own nets."""
    p = parts[ref]
    out = [f"{ref} {p['value']} ({p['part']}) {p['footprint']}"]
    around = set()
    pins = sorted(((pin, name, net) for net, nodes in nets.items() for r, pin, name in nodes if r == ref),
                  key=lambda x: natural(x[0]))
    for pin, name, net in pins:
        others = sorted({r for r, *_ in nets[net]} - {ref}, key=natural)
        if len(nets[net]) > RAIL:
            what = f"rail, {len(nets[net])} pins"
        else:
            what = ", ".join(f"{r} {parts[r]['value']}" for r in others if r in parts) or "not connected"
            around |= set(others)
        out.append(f"  {pin} {name} -> {net}: {what}")
    todo = list(around)
    while todo:  # a series chain (compensation R + C, a divider in two resistors): on through nets of two pins
        r = todo.pop()
        if sum(x == r for nodes in nets.values() for x, *_ in nodes) != 2:
            continue
        for nodes in nets.values():
            if len(nodes) == 2 and any(x == r for x, *_ in nodes):
                new = {x for x, *_ in nodes} - around - {ref}
                around |= new
                todo += new
    out.append("parts around:")
    for r in sorted(around & set(parts), key=natural):
        mine = sorted(((pin, net) for net, nodes in nets.items() for x, pin, _ in nodes if x == r), key=lambda x: natural(x[0]))
        text = ", ".join(f"{pin}: {net}" for pin, net in mine[:6]) + (f" … ({len(mine)} pins)" if len(mine) > 6 else "")
        out.append(f"  {r} {parts[r]['value']} {parts[r]['footprint'].split(':')[-1]} | {text}")
    return out


def cmd_circuit(a):
    sch = Path(a.file).resolve()
    if sch.suffix != ".kicad_sch" or not sch.is_file():
        die(f"{sch}: not a .kicad_sch file (`get` downloads one)")
    out = ROOT / "circuit"
    out.mkdir(parents=True, exist_ok=True)
    xml = out / "netlist.xml"
    xml.unlink(missing_ok=True)
    code, log = kicad_cli(["sch", "export", "netlist", "--format", "kicadxml", "-o", str(xml), str(sch)])
    if code or not xml.exists():
        die(f"kicad-cli cannot read {sch.name}: {log[-300:]}")
    parts, nets = read_netlist(xml.read_text(encoding="utf-8"))
    refs = matching(parts, a.part)
    if not refs:
        print(f"no part '{a.part}' in {sch.name} ({len(parts)} parts)")
        return 1
    for r in refs[:a.limit]:
        print("\n".join(fragment(parts, nets, r)))
    if len(refs) > a.limit:
        print(f"also {', '.join(refs[a.limit:][:20])}: name one, or --limit")
    if a.pdf:
        pdf = out / f"{sch.stem}.pdf"
        code, log = kicad_cli(["sch", "export", "pdf", "-o", str(pdf), str(sch)])
        print(pdf if not code and pdf.exists() else f"no PDF: {log[-300:]}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def limit(p, n, top=100):
        p.add_argument("--limit", type=lambda v: max(1, min(int(v), top)), default=n)

    def kind(p):
        p.add_argument("--kind", choices=KINDS, action="append", help="repeatable; default: all")
    s = sub.add_parser("search", help="files by content (needs GITHUB_TOKEN)")
    s.add_argument("words", nargs="+", help="part number, library or net name; all must be in the file")
    s.add_argument("--kind", choices=KINDS, required=True, help="symbol, footprint, schematic or board files")
    s.add_argument("--repo", help="only in this repository")
    limit(s, 10, 30)
    r = sub.add_parser("repos", help="KiCad repositories by name, description, topics and README")
    r.add_argument("words", nargs="+")
    limit(r, 15)
    f = sub.add_parser("files", help="KiCad files of a repository")
    f.add_argument("repo")
    f.add_argument("--match", help="regex on the path, case ignored")
    kind(f)
    limit(f, 60, 1000)
    g = sub.add_parser("grep", help="text in the KiCad files of one repository")
    g.add_argument("repo")
    g.add_argument("text")
    kind(g)
    d = sub.add_parser("get", help="download a file; a schematic with its sheets")
    d.add_argument("repo", help="owner/repo, or the github.com link of the file")
    d.add_argument("path", nargs="?")
    d.add_argument("--ref", help="branch, tag or commit (default: the default branch)")
    c = sub.add_parser("circuit", help="a part in a schematic: its nets and the parts around it")
    c.add_argument("file")
    c.add_argument("part", help="reference, value, symbol name or part number")
    c.add_argument("--pdf", action="store_true", help="also the schematic as PDF")
    limit(c, 2)
    a = ap.parse_args()
    return {"search": cmd_search, "repos": cmd_repos, "files": cmd_files, "grep": cmd_grep, "get": cmd_get,
            "circuit": cmd_circuit}[a.cmd](a)


if __name__ == "__main__":
    run(main)

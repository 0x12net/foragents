#!/usr/bin/env python3
"""kicad-cli helper: find the binary, run ERC/DRC, summarize JSON reports.

Read-only: never writes into the project; reports go to <data>/kicad/ (the plugin's data dir).
Exit codes: 0 clean or identical, 1 errors or differences, 2 wrong input or no kicad-cli, 3 kicad-cli failed.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path


sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3] / "shared")]
import script_runtime  # noqa: E402
from kicad_cli import check_flatpak_paths, find_cli  # noqa: E402
from script_runtime import die, run  # noqa: E402

DATA = script_runtime.DATA / "kicad"


def run_cli(args, quiet=False, capture_err=False):
    """Run kicad-cli; return exit code, or (exit code, stderr) with capture_err."""
    argv, flatpak = find_cli()
    if flatpak:
        check_flatpak_paths([a for a in args if os.sep in a or a.startswith(".")])
    sys.stdout.flush()
    env = dict(os.environ, LC_ALL="C.UTF-8")  # English violation descriptions
    r = subprocess.run(argv + args, env=env, text=True,
                       stdout=subprocess.DEVNULL if quiet else None,
                       stderr=subprocess.PIPE if capture_err else None)
    if capture_err:
        sys.stderr.write(r.stderr)
        return r.returncode, r.stderr
    return r.returncode


def resolve_project(path):
    """PATH: project dir, .kicad_pro, .kicad_sch or .kicad_pcb -> (sch, pcb), missing ones are None."""
    p = Path(path).resolve()
    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        if not pros:
            die(f"no .kicad_pro in {p}")
        main = [x for x in pros if x.stem == "main"]
        if len(pros) > 1 and not main:
            die(f"several projects in {p}: {', '.join(x.name for x in pros)}; pass one")
        p = (main or pros)[0]
    elif not p.exists():  # kicad-cli would leave an empty <name>.kicad_prl behind
        die(f"{p} does not exist")
    sch, pcb = p.with_suffix(".kicad_sch"), p.with_suffix(".kicad_pcb")
    return (sch if sch.exists() else None), (pcb if pcb.exists() else None)


def open_in_kicad(path):
    """KiCad lock files (~<file>.lck) in the project dir: those files are open in a KiCad editor."""
    d = Path(path).resolve()
    d = d if d.is_dir() else d.parent
    return sorted(p.name[1:-4] for p in d.glob("~*.lck"))


RULE_PROBES = {  # what the board must have -> a rule every such item violates
    "track": """
(rule "agent_rule_probe"
\t(severity error)
\t(constraint track_width (min 1000mm))
\t(condition "A.Type == 'Track'"))
""",
    "hole": """
(rule "agent_rule_probe"
\t(severity error)
\t(constraint hole_size (min 1000mm)))
""",
}


def probe_kind(board_text):
    """Which probe rule this board can violate: 'track', 'hole' (via or drilled pad) or None."""
    if "(segment" in board_text:
        return "track"
    if re.search(r"\((?:via|drill)\s", board_text):  # not (drillshape ...) of the plot settings
        return "hole"
    return None


def report_ignored(pro_text):
    """The project settings with the probe's violation types reported even where the project ignores them."""
    d = json.loads(pro_text)
    d.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rule_severities", {}).update(
        track_width="error", drill_out_of_range="error")
    return json.dumps(d)


def probe_rules(pcb, out):
    """True/False: <board>.kicad_dru is/is not used by DRC; None: no rule file, or no track or hole to test on;
    "failed": kicad-cli could not run the test.
    KiCad drops the WHOLE rule file on one bad rule (syntax, unknown property) without any message,
    so DRC runs with board setup only: a copy with an always-violated rule shows whether it loads."""
    dru = pcb.with_suffix(".kicad_dru")
    text = pcb.read_text(encoding="utf-8", errors="replace")
    kind = probe_kind(text)
    if not dru.exists() or not kind:
        return None
    work = out / "rule_probe"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        shutil.copy(pcb, work / pcb.name)
        if pcb.with_suffix(".kicad_pro").exists():
            pro = pcb.with_suffix(".kicad_pro").read_text(encoding="utf-8")
            (work / f"{pcb.stem}.kicad_pro").write_text(report_ignored(pro), encoding="utf-8")
        (work / dru.name).write_text(dru.read_text(encoding="utf-8") + RULE_PROBES[kind], encoding="utf-8")
        rpt = work / "drc.json"
        rc, _ = run_cli(["pcb", "drc", "--format", "json", "--severity-all", "-o", str(rpt), str(work / pcb.name)],
                        quiet=True, capture_err=True)
        if rc != 0 or not rpt.exists():
            return "failed"
        return "agent_rule_probe" in rpt.read_text(encoding="utf-8")
    finally:
        shutil.rmtree(work, ignore_errors=True)


TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)')


def netlist_nets(text):
    """KiCad netlist (.net) -> {net name: frozenset of 'REF.PIN'}."""
    i = text.find("(nets")
    if i < 0:
        die("no (nets ...) section: not a KiCad netlist")
    stack, nets = [[]], {}
    for m in TOKEN.finditer(text, i):
        if m.group(2) == "(":
            stack.append([])
        elif m.group(2) == ")":
            node = stack.pop()
            stack[-1].append(node)
            if len(stack) == 1:
                break  # end of (nets ...)
        else:
            stack[-1].append(m.group(1) if m.group(1) is not None else m.group(3))
    def field(node, key):
        return next((k[1] for k in node[1:] if isinstance(k, list) and len(k) > 1 and k[0] == key), None)
    for net in stack[0][0][1:]:
        if isinstance(net, list) and net and net[0] == "net":
            pins = frozenset(f"{field(n, 'ref')}.{field(n, 'pin')}" for n in net[1:]
                             if isinstance(n, list) and n and n[0] == "node")
            nets[field(net, "name") or field(net, "code")] = pins
    return nets


def compare_nets(a, b, renames=()):
    """Compare by connectivity, names ignored. renames: 'OLD=NEW' refs or 'OLD.PIN=NEW.PIN' pins, applied to a.
    Returns (only in a: [(name, pins)], only in b: [...], renamed: [(name a, name b)])."""
    if bad := [r for r in renames if "=" not in r]:
        die(f"rename {', '.join(bad)}: OLD=NEW or OLD.PIN=NEW.PIN")
    ren = dict(r.split("=", 1) for r in renames)
    def mapped(p):
        if p in ren:
            return ren[p]
        ref, pin = p.rsplit(".", 1) if "." in p else (p, "")
        return f"{ren.get(ref, ref)}.{pin}"
    a = {frozenset(mapped(p) for p in pins): name for name, pins in a.items()}
    b = {pins: name for name, pins in b.items()}
    only_a = sorted((a[k], sorted(k)) for k in set(a) - set(b))
    only_b = sorted((b[k], sorted(k)) for k in set(b) - set(a))
    renamed = sorted((a[k], b[k]) for k in set(a) & set(b) if a[k] != b[k])
    return only_a, only_b, renamed


def load(report):
    try:
        with open(report, encoding="utf-8") as f:
            d = json.load(f)
    except ValueError:
        d = None
    if not isinstance(d, dict) or not {"sheets", "violations"} & set(d):
        die(f"{report}: not an ERC or DRC report in JSON (`check` writes them)")
    kind = "ERC" if "sheets" in d else "DRC"
    groups = {}  # section -> list of (violation, sheet path)
    if kind == "ERC":
        groups["violations"] = [(v, s.get("path", "/")) for s in d["sheets"] for v in s["violations"]]
    else:
        for key in ("violations", "unconnected_items", "schematic_parity"):
            if key in d:
                groups[key] = [(v, "") for v in d[key]]
    return kind, d, groups


def fmt_item(it, units):
    pos = it.get("pos")
    at = f" @({pos['x']:g}, {pos['y']:g}){units}" if pos else ""
    return f"{it.get('description', '')}{at}"


def summarize(report, severity=None, vtype=None, limit=20):
    kind, d, groups = load(report)
    units = d.get("coordinate_units", "")
    print(f"{kind} {d.get('source')} (KiCad {d.get('kicad_version')}, {d.get('date')})")
    ignored = d.get("ignored_checks")
    if isinstance(ignored, list) and ignored:
        print(f"Ignored checks (severity 'ignore' in project): {', '.join(i['key'] for i in ignored)}")
    worst = 0
    for section, items in groups.items():
        for v, _ in items:  # excluded in the GUI: count apart, never as errors
            if v.get("excluded"):
                v["severity"] = "exclusion"
        sev = collections.Counter(v["severity"] for v, _ in items)
        worst = max(worst, 1 if sev.get("error") else 0)
        head = ", ".join(f"{n} {s}" for s, n in sev.most_common()) or "none"
        print(f"\n[{section}] {head}")
        sel = [(v, sh) for v, sh in items
               if (not severity or v["severity"] == severity) and (not vtype or v["type"] == vtype)]
        if vtype:  # full list of one type
            for v, sh in sel[:limit]:
                where = f" [{sh}]" if sh and sh != "/" else ""
                print(f"  {v['severity']}: {v['description']}{where}")
                for it in v.get("items", []):
                    print(f"      {fmt_item(it, units)}")
            if len(sel) > limit:
                print(f"  ... {len(sel) - limit} more (--limit)")
            continue
        by_type = collections.defaultdict(list)
        for v, sh in sel:
            by_type[(v["severity"], v["type"])].append(v)
        order = sorted(by_type.items(), key=lambda kv: (kv[0][0] != "error", -len(kv[1])))
        for (s, t), vs in order[:limit]:
            ex = vs[0]
            first = fmt_item(ex["items"][0], units) if ex.get("items") else ""
            print(f"  {s:8} {len(vs):5}  {t}: {ex['description']}" + (f" | e.g. {first}" if first else ""))
        if len(order) > limit:
            print(f"  ... {len(order) - limit} more types (--limit)")
    return worst


PROJECT_SUFFIXES = (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_sym", ".kicad_mod", ".kicad_dru",
                    ".kicad_prl", ".pretty")


def in_project(path):
    """The KiCad project folder that a path lies in, or None; copies in the data dir are ours."""
    p = Path(path).resolve()
    if script_runtime.DATA.resolve() in [p, *p.parents]:
        return None
    for d in [p, *p.parents]:
        if d == Path.home():
            return None
        if d.is_dir() and any(d.glob("*.kicad_pro")):
            return d
        if (d / ".git").exists():
            return None
    return None


def write_reason(args):
    """Why this kicad-cli call writes KiCad design files or into the project, or None."""
    words = [x for x in args if not x.startswith("-")]
    if "upgrade" in words[:2]:
        return f"'{' '.join(words[:2])}' rewrites files in place"
    if words[:2] == ["pcb", "import"]:
        return "'pcb import' writes a .kicad_pcb"
    if words[:1] == ["jobset"]:
        return "'jobset run' writes whatever the job file names"
    if "--save-board" in args:
        return "'--save-board' saves the board"
    for i, x in enumerate(args):
        val = x.split("=", 1)[1] if x.startswith("--output=") else (
            args[i + 1] if x in ("-o", "--output") and i + 1 < len(args) else None)
        if val and val.rstrip("/").endswith(PROJECT_SUFFIXES):
            return f"output {val} is a KiCad design file"
        if val and (d := in_project(val)):
            return f"output {val} lies in the project folder {d}: write to <data>/kicad/"
    return None


def cmd_cli(a):
    args = a.args[1:] if a.args[:1] == ["--"] else a.args
    reason = write_reason(args)
    if reason and not a.allow_write:
        print(f"REFUSED: {reason}. Only with the user's explicit permission: add --allow-write.")
        return 2
    return run_cli(args, quiet=a.quiet)


def report_dir(folder):
    """<data>/kicad/<repository>_<project dir>_<hash of the path>: every repository has a `hardware`."""
    return DATA / f"{folder.parent.name}_{folder.name}_{hashlib.sha1(str(folder).encode()).hexdigest()[:6]}"


def cmd_check(a):
    sch, pcb = resolve_project(a.path)
    if not sch and not pcb:
        die(f"{a.path}: a project without .kicad_sch and .kicad_pcb: nothing to check")
    do_erc = a.erc or not a.drc
    do_drc = a.drc or not a.erc
    out = Path(a.out).resolve() if a.out else report_dir((sch or pcb).parent)
    out.mkdir(parents=True, exist_ok=True)
    worst = 0
    runs = []
    locked = open_in_kicad((sch or pcb).parent)
    if locked:
        print(f"NOTE: open in KiCad now: {', '.join(locked)}. The check reads the files as saved; "
              "a text edit is lost on KiCad's next save (the user saves and closes first, or File > Revert after)")
    if do_erc:
        if not sch:
            print("WARN: no schematic, ERC skipped")
        else:
            runs.append(("erc", ["sch", "erc", str(sch)]))
    if do_drc:
        if not pcb:
            print("WARN: no board, DRC skipped")
        else:
            extra = ([] if a.no_parity or not sch else ["--schematic-parity"]) + (["--refill-zones"] if a.refill_zones else [])
            runs.append(("drc", ["pcb", "drc", *extra, str(pcb)]))
    for tag, base in runs:
        rpt = out / f"{tag}.json"
        cmd = base[:2] + ["--format", "json", "--severity-all", "--units", "mm", "-o", str(rpt)] + base[2:]
        rpt.unlink(missing_ok=True)  # a stale report must not pass for a fresh one
        rc, err = run_cli(cmd, quiet=True, capture_err=True)
        if rc != 0 or not rpt.exists():
            print(f"ERROR: kicad-cli {tag} failed (exit {rc}): {base[-1]}")
            return 3
        print(f"--- {rpt}")
        worst = max(worst, summarize(rpt, limit=a.limit))
        if "Failed to fetch schematic netlist" in err:
            print("ERROR: schematic parity was NOT checked (netlist failed): empty [schematic_parity] means nothing")
            worst = max(worst, 1)
        if tag == "drc":
            ok = probe_rules(pcb, out)
            if ok is False:
                print(f"ERROR: {pcb.with_suffix('.kicad_dru').name} is NOT used: one bad rule (syntax, unknown property "
                      "such as A.Parent.*) drops the whole file silently; DRC above ran with board setup only")
                worst = max(worst, 1)
            elif ok == "failed":
                print(f"ERROR: whether {pcb.with_suffix('.kicad_dru').name} is used could NOT be tested: kicad-cli failed "
                      "on the test copy (message above)")
                worst = max(worst, 1)
            elif ok:
                print(f"rules: {pcb.with_suffix('.kicad_dru').name} loaded")
            elif pcb.with_suffix(".kicad_dru").exists():
                print(f"rules: {pcb.with_suffix('.kicad_dru').name} NOT tested (no track or hole on the board yet)")
        print()
    return worst


def cmd_netdiff(a):
    out = Path(a.out).resolve() if a.out else DATA / "netdiff"
    nets = []
    for tag, src in (("a", a.a), ("b", a.b)):
        p = Path(src)
        if p.suffix != ".net":
            sch, _ = resolve_project(p)
            if not sch:
                die(f"no schematic for {src}")
            out.mkdir(parents=True, exist_ok=True)
            p = out / f"{tag}.net"
            p.unlink(missing_ok=True)
            if run_cli(["sch", "export", "netlist", "-o", str(p), str(sch)], quiet=True) or not p.exists():
                print(f"ERROR: netlist export failed: {sch}")
                return 3
        elif not p.is_file():
            die(f"{p}: no such netlist")
        nets.append(netlist_nets(p.read_text(encoding="utf-8")))
    only_a, only_b, renamed = compare_nets(*nets, a.rename)
    same = not only_a and not only_b
    print(f"nets: {len(nets[0])} vs {len(nets[1])}: {'connectivity identical' if same else 'connectivity DIFFERS'}")
    both = {n for n, _ in only_a} & {n for n, _ in only_b}
    was, now = dict(only_a), dict(only_b)
    for name in sorted(both):  # a net that kept its name: only its pins that changed
        gone, new = sorted(set(was[name]) - set(now[name])), sorted(set(now[name]) - set(was[name]))
        print(f" ~ {name}:" + (f" - {' '.join(gone)}" if gone else "") + (f" + {' '.join(new)}" if new else ""))
    only_a, only_b = ([(n, p) for n, p in rows if n not in both] for rows in (only_a, only_b))
    for sign, rows in (("-", only_a), ("+", only_b)):
        for name, pins in rows[:a.limit]:
            print(f" {sign} {name}: {' '.join(pins[:12])}{' ...' if len(pins) > 12 else ''}")
        if len(rows) > a.limit:
            print(f" {sign} ... {len(rows) - a.limit} more")
    if renamed:
        print(f"renamed nets ({len(renamed)}): " + ", ".join(f"{x} -> {y}" for x, y in renamed[:a.limit]))
    return 0 if same else 1


def cmd_summary(a):
    return summarize(a.report, a.severity, a.type, a.limit)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("cli", help="run kicad-cli (native or flatpak) with the given arguments")
    p.add_argument("--quiet", action="store_true", help="drop stdout (pcb render prints hundreds of lines)")
    p.add_argument("--allow-write", action="store_true",
                   help="allow upgrade, import, jobset, --save-board, output to KiCad design files or into the project "
                        "(user permission only)")
    p.add_argument("args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_cli)

    p = sub.add_parser("which", help="print the kicad-cli command and version")
    p.set_defaults(func=lambda a: print(shlex.join(find_cli()[0])) or run_cli(["version"]))

    p = sub.add_parser("check", help="ERC + DRC (with schematic parity) to JSON, print a summary")
    p.add_argument("path", help="project dir, .kicad_pro, .kicad_sch or .kicad_pcb")
    p.add_argument("--erc", action="store_true", help="ERC only")
    p.add_argument("--drc", action="store_true", help="DRC only")
    p.add_argument("--no-parity", action="store_true", help="DRC without schematic parity")
    p.add_argument("--refill-zones", action="store_true", help="refill zones in memory before DRC (file untouched)")
    p.add_argument("--out", help=f"report dir (default {DATA}/<repository>_<project dir>_<hash>)")
    p.add_argument("--limit", type=int, default=20, help="max violation types per section")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("netdiff", help="compare two schematics' connectivity (sets of REF.PIN), net names ignored")
    p.add_argument("a", help="before: .net file or project path")
    p.add_argument("b", help="after: .net file or project path")
    p.add_argument("rename", nargs="*", help="OLD=NEW reference or OLD.PIN=NEW.PIN pin renames, applied to A")
    p.add_argument("--out", help=f"exported netlists (default {DATA}/netdiff)")
    p.add_argument("--limit", type=int, default=15)
    p.set_defaults(func=cmd_netdiff)

    p = sub.add_parser("summary", help="summarize an ERC/DRC JSON report")
    p.add_argument("report")
    p.add_argument("--severity", choices=["error", "warning", "exclusion"])
    p.add_argument("--type", help="list every violation of this type with items and positions")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_summary)

    a = ap.parse_args()
    sys.exit(a.func(a) or 0)


if __name__ == "__main__":
    run(main)

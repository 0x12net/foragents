"""Run a layout file: read the board, apply the steps, save a new copy."""

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path

import klt
from kicad_cli import check_flatpak_paths, find_cli, find_python
from kicad_files import natural
from script_runtime import DATA, write_atomic

from . import cells, needs
from .check import check, compare, listed, shown
from .drc import TABLES, final_check
from .engine import Layout, fmt3
from .picture import picture
from .sheets import project_sheets
from .steps import LayoutError, Missing, link, parse

HERE = Path(__file__).resolve().parent
SHOWN = ("n", "kind", "refs", "at", "text", "why", "inherited", "accepted")
KEPT = (".kicad_pro", ".kicad_dru")


def digest(*items):
    total = hashlib.sha256()
    for item in items:
        data = item.read_bytes() if isinstance(item, Path) else str(item).encode()
        total.update(hashlib.sha256(data).digest())
    return total.hexdigest()


class OpenInKicad(ValueError):
    """KiCad holds a file of the project and would overwrite a change."""


def run(*args):
    """Output of a KiCad program. Its message becomes the error."""
    for wait in (0.5, 2, None):
        result = subprocess.run(args, check=False, capture_output=True, text=True, timeout=900)
        # Flatpak can lose its shared folder when one sandbox ends while another starts.
        # The program itself has not run then, so a retry is safe.
        lost = result.returncode and result.stderr.startswith("bwrap: Can't find source path")
        if not lost or wait is None:
            break
        time.sleep(wait)
    if result.returncode:
        raise ValueError((result.stderr or result.stdout or f"exit code {result.returncode}")[-3000:].strip())
    return result.stdout


def native(python, folder, request):
    """One call of the KiCad side with a request and an answer file."""
    with tempfile.TemporaryDirectory(prefix="native-", dir=folder) as name:
        temp = Path(name)
        (temp / "request.json").write_text(json.dumps(request))
        if "netlist" in request:
            shutil.copyfile(request["netlist"], temp / "netlist.xml")
        run(*python, HERE / "board_io.py", temp)
        return json.loads((temp / "answer.json").read_text())


def printed(value, depth=2, indent=""):
    """JSON with one row per item instead of one row per number."""
    inner = indent + " "
    if isinstance(value, dict) and value and depth:
        rows = [f"{json.dumps(k)}: {printed(v, depth - 1, inner)}" for k, v in value.items()]
        return f"{{\n{inner}" + f",\n{inner}".join(rows) + f"\n{indent}}}"
    if isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value):
        rows = [json.dumps(v, ensure_ascii=False) for v in value]
        return f"[\n{inner}" + f",\n{inner}".join(rows) + f"\n{indent}]"
    return json.dumps(value, ensure_ascii=False)


class Job:
    """Shared paths and KiCad calls of the layout commands."""

    def __init__(self, source):
        """Work files of a project lie in the data dir, so the project stays clean."""
        self.source = source
        place = source.parent
        key = f"{place.parent.name}_{place.name}_{hashlib.sha1(str(place).encode()).hexdigest()[:6]}"
        self.work = DATA / "kicad" / "place" / key
        self.cache = DATA / "kicad" / "place" / "cache"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.work.mkdir(parents=True, exist_ok=True)
        self.cli, _ = find_cli()
        self.python, flatpak = find_python()
        if flatpak:
            check_flatpak_paths([source, self.work, HERE])
        elif official := klt.official_dir("footprints"):
            os.environ.setdefault("KICAD10_FOOTPRINT_DIR", str(official))  # for board_io.py

    def text_file(self, name):
        """A layout file, given from the current folder or by its name in the work folder."""
        found = [p for p in (Path(name), self.work / name) if p.is_file()]
        if not found:
            raise ValueError(f"{name} is neither in {Path.cwd()} nor in the work folder {self.work}")
        return found[0].resolve()

    def tables(self):
        """Footprint libraries of the user and the project. KiCad's own ones are found by board_io.py."""
        official = klt.official_dir("footprints")
        rows = klt.libraries("footprints", self.source.parent)
        return {name: str(path) for name, path in rows if not official or path.parent != official}

    def runs_of(self, file):
        """Folder with the numbered runs of one layout file."""
        own = file.parent == self.work.resolve()
        name = file.stem if own else f"{file.stem}-{digest(str(file))[:6]}"
        return self.work / "runs" / name

    def finished(self, file, number=None):
        """A finished run of a file, the last one without a number."""
        found = sorted(int(p.parent.name) for p in self.runs_of(file).glob("[0-9]*/layout.json"))
        if not found or number is not None and number not in found:
            known = f", there are {', '.join(map(str, found))}" if found else ". Use the command run first"
            raise ValueError(f"No finished run {number or ''} of {file.name}{known}".replace("  ", " "))
        return self.runs_of(file) / f"{number or found[-1]:03d}"

    def copied(self, folder):
        """The project files in a private folder. KiCad leaves a .kicad_prl beside every file that it opens."""
        project, source = folder / "project", self.source
        files = {source: source.name}
        if source.suffix == ".kicad_sch":
            files = project_sheets(source)
        files |= {p: p.name for x in (".kicad_pcb", *KEPT) if (p := source.with_suffix(x)).is_file()}
        for path, relative in files.items():
            target = project / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        return project / source.name

    def netlist(self, folder):
        """Parts and nets of the schematic as KiCad exports them."""
        xml = folder / "netlist.xml"
        run(*self.cli, "sch", "export", "netlist", "--format", "kicadxml", "-o", xml, self.copied(folder))
        return xml

    def start_board(self, source, outline=None, libraries=None, footprints=None, update=False):
        """A copy of the board with every part of the schematic."""
        if source.suffix == ".kicad_pcb":
            key = digest(source, HERE / "board_io.py", json.dumps(outline)) if outline else digest(source)
            folder = self.cache / f"start-{key[:16]}"
            if not (folder / source.name).is_file():
                folder.mkdir(exist_ok=True)
                settings(source, folder / source.name)
                if outline:
                    request = {"action": "resize", "board": str(source), "outline": outline}
                    answer = native(self.python, folder, request | {"out": str(folder / f"new-{source.name}")})
                    (folder / "added.json").write_text(json.dumps(answer))
                    (folder / f"new-{source.name}").rename(folder / source.name)
                else:
                    shutil.copyfile(source, folder / source.name)
            return folder / source.name
        board = source.with_suffix(".kicad_pcb")
        board = board if board.is_file() else None
        if not board and not outline:
            raise ValueError(f"{source.stem} has no board yet. Add a step: outline W H [radius R]")
        inputs = [
            HERE / "board_io.py",
            *project_sheets(source),
            *([board] if board else []),
            json.dumps([outline, update]),
            json.dumps([libraries or {}, footprints or {}], sort_keys=True),
            json.dumps(
                [
                    (str(file), file.stat().st_mtime_ns, file.stat().st_size)
                    for path in sorted((libraries or {}).values())
                    for file in sorted(Path(path).glob("*.kicad_mod"))
                ]
            ),
        ]
        folder = self.cache / f"start-{digest(*inputs)[:16]}"
        target = folder / f"{source.stem}.kicad_pcb"
        if target.is_file():
            return target
        # Work in a private folder, since another run may need the same board.
        temp = Path(tempfile.mkdtemp(prefix="new-", dir=self.cache))
        try:
            xml = self.netlist(temp)
            request = {
                "action": "create",
                "board": str(temp / "project" / board.name) if board else None,
                "outline": outline,
                "update": update,
                "libraries": libraries or {},
                "footprints": footprints or {},
                "netlist": str(xml),
                "out": str(temp / target.name),
            }
            answer = native(self.python, temp, request)
            (temp / "added.json").write_text(json.dumps(answer))
            shutil.rmtree(temp / "project")
            try:
                temp.rename(folder)
            except OSError:
                if not target.is_file():
                    raise
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        return target

    def inputs(self, source):
        """Files that decide what the source board is."""
        board = source.with_suffix(".kicad_pcb")
        sheet = source.with_suffix(".kicad_sch")
        files = [*(project_sheets(sheet) if sheet.is_file() else ()), board]
        return {str(p): digest(p) if p.is_file() else None for p in files}

    @staticmethod
    def added(board):
        """What start_board added and changed, and parts whose footprint differs from the schematic."""
        path = board.parent / "added.json"
        return json.loads(path.read_text()) if path.is_file() else {"added": [], "other_footprints": {}}

    def geometry(self, board):
        key = digest(board, HERE / "board_io.py")[:16]
        path = self.cache / f"board-{key}.json"
        if not path.is_file():
            request = {"action": "read", "board": str(board)}
            data = native(self.python, self.cache, request)
            with tempfile.NamedTemporaryFile("w", dir=self.cache, suffix=".tmp", delete=False) as temp:
                json.dump(data, temp)
            Path(temp.name).rename(path)
        return json.loads(path.read_text())

    def load(self, file=None):
        """Parse a file and prepare the empty layout of its board."""
        source = self.source
        steps, problems = parse(file, source.parent) if file else ([], [])
        sizes = [s for s in steps if s.verb == "outline"]
        outline = [*sizes[-1].args, sizes[-1].opts.get("radius", 0)] if sizes else None
        there = source.with_suffix(".kicad_pcb").is_file()
        update = any(s.verb == "update" for s in steps) or not file
        if not file and not there:
            # A question about a part does not depend on the outline.
            outline = [100, 100, 0]
        libraries = self.tables()
        for step in steps:
            if step.verb == "library":
                places = [(p / step.args[1]).resolve() for p in (file.parent, source.parent)]
                path = next((p for p in places if p.is_dir() and p.suffix == ".pretty"), None)
                if path:
                    libraries[step.args[0]] = str(path)
                else:
                    error = f"No .pretty folder {step.args[1]} in {file.parent} or {source.parent}"
                    problems.append({"at": step.where, "step": step.text, "error": error})
        chosen = {s.args[0]: s.args[1] for s in steps if s.verb == "footprint"}
        try:
            board = self.start_board(source, outline, libraries, chosen, update)
        except ValueError as exc:
            told = [f"{p['at']}: {p['error']}" for p in problems]
            raise ValueError("\n".join([str(exc).strip(), *told])) from None
        layout = Layout(self.geometry(board))
        layout.resized = bool(sizes and there)
        layout.edge = edge_rule(source)
        return board, steps, problems, layout

    def folder(self, file):
        """Numbered runs of one layout file, so that a run finds its predecessor."""
        home = self.runs_of(file)
        home.mkdir(parents=True, exist_ok=True)
        while True:
            numbers = sorted(int(p.name) for p in home.iterdir() if p.name.isdigit())
            folder = home / f"{numbers[-1] + 1 if numbers else 1:03d}"
            try:
                folder.mkdir()
            except FileExistsError:
                continue
            done = [home / f"{n:03d}" for n in reversed(numbers)]
            return folder, next((p for p in done if (p / "layout.json").is_file()), None)

    def save(self, board, layout, folder, source):
        """Write the poses to a copy. Parts without a place wait below the board."""
        target = folder / board.name
        settings(source, target)
        poses = moved(layout)
        request = {
            "action": "write",
            "board": str(board),
            "poses": poses,
            "out": str(target),
        }
        answer = native(self.python, folder, request)
        settings(source, target)
        return target, answer


def edge_rule(source):
    """Smallest distance of copper to the edge in the board setup, 0 without one."""
    project = source.with_suffix(".kicad_pro")
    if not project.is_file():
        return 0.0
    design = json.loads(project.read_text()).get("board", {}).get("design_settings", {})
    return float(design.get("rules", {}).get("min_copper_edge_clearance", 0) or 0)


def settings(source, board):
    """Copy project settings and rules. KiCad rewrites them when it saves a board."""
    for suffix in KEPT:
        if source.with_suffix(suffix).is_file():
            shutil.copyfile(source.with_suffix(suffix), board.with_suffix(suffix))


def moved(layout):
    """Exact poses of the parts that the run moved, on the page of the board."""
    poses = {ref: list(pose) for ref, pose in layout.poses.items() if tuple(layout.parts[ref]["pose"]) != tuple(pose)}
    return poses | parked(layout)


def parked(layout):
    """Move unplaced parts that still lie on the source board area."""
    left, _, right, bottom = layout.frame
    for ref, part in layout.parts.items():
        if ref not in layout.poses and not layout.on_board(ref, part["pose"]):
            bottom = max(bottom, layout.shapes.placed(ref, part["pose"])["box"][3])
    x, y, low = left, bottom + 10, 0
    out = {}
    for ref, part in layout.parts.items():
        if ref in layout.poses or not layout.on_board(ref, part["pose"]):
            continue
        angle, face = part["pose"][2:]
        box = layout.shapes.local(ref, angle % 360, face)["box"]
        if x > left and x + box[2] - box[0] > right:
            x, y, low = left, y + low + 1, 0
        out[ref] = [round(x - box[0], 4), round(y - box[1], 4), angle, face]
        x += box[2] - box[0] + 1
        low = max(low, box[3] - box[1])
    return out


def render(layout, steps, report, folder, name, crop=None, face=None, former=None):
    """Save one picture, as PNG when a renderer is installed."""
    svg = folder / f"{name}.svg"
    svg.write_text(picture(layout, steps, report, crop, face=face, former=former))
    renderer = shutil.which("rsvg-convert")
    if not renderer:
        return str(svg)
    png = svg.with_suffix(".png")
    done = subprocess.run([renderer, svg, "-o", png], check=False, capture_output=True, timeout=60)
    return str(svg if done.returncode else png)


def earlier(folder):
    """The record of the run before, when it finished."""
    record = folder / "layout.json" if folder else None
    if not record or not record.is_file():
        return None
    return json.loads(record.read_text())


def coordinates(layout):
    """Every pose as a step, to hold parts that should not move any more."""
    rows = []
    for ref, pose in sorted(layout.poses.items()):
        rows.append(posed("place", ref, layout.relative(pose)))
    return "".join(rows)


def posed(verb, ref, pose):
    x, y, angle, face = pose
    back = " back" if face == "back" else ""
    return f"{verb} {ref} at {fmt3(x)} {fmt3(y)} rot {fmt3(angle)}{back}\n"


def told_drc(drc):
    """Errors in full, warnings as numbers by type."""
    if "failed" in drc:
        return [f"drc failed: {drc['failed']}"]
    warnings = drc["violations"].get("warning", {})
    parity = drc["parity"]
    rows = [
        f"drc: {drc['errors']} errors, {drc['unconnected']} unconnected, "
        f"warnings {json.dumps(warnings)}, parity "
        + (parity if isinstance(parity, str) else json.dumps(parity["counts"]))
    ]
    worst = [*drc["worst"], *([] if isinstance(parity, str) else parity["worst"])]
    rows += [
        f"drc error {row['type']}: {row['text']} at {row['at']}: {'; '.join(row['items'])}"
        for row in worst
        if row["severity"] == "error"
    ]
    return rows


def told_changes(result):
    """What the steps outline and update changed on the board itself."""
    rows = []
    if row := result.get("outline"):
        old, new = (" x ".join(map(fmt3, row[k])) for k in ("from", "to"))
        rows.append(f"outline: {old} -> {new} mm, {row['zones']} zones follow")
        if row["outside"]:
            rows.append(f"outside the new outline, to be moved in KiCad: {', '.join(row['outside'])}")
    if row := result.get("update"):
        names = {"removed": "removed", "locked": "gone but locked, stay", "nets": "nets", "values": "values and fields"}
        done = [f"{text}: {' '.join(row[k])}" for k, text in names.items() if row[k]]
        rows.append(f"update from the schematic: {'; '.join(done) or 'nothing changed'}")
    return rows


def told(result):
    """The result of a run as short text, one line per fact."""
    check, unplaced = result["check"], result["unplaced"]
    done = [f for f in check["findings"] if f.get("inherited") or f.get("accepted")]
    head = (
        f"{result['status']}: {result['placed']} placed, {len(unplaced)} not placed, "
        f"{len(result['problems'])} step problems, {check['total'] - check.get('settled', len(done))} open findings"
    )
    rows = [head]
    rows += [
        f"footprint of {ref}: {board} on the board, {sheet} in the schematic, which needs the same change"
        for ref, (sheet, board) in result.get("other_footprints", {}).items()
    ]
    rows += told_changes(result)
    if kept := result.get("kept"):
        rows.append(f"{kept} held by keep steps")
    rows += [f"! {p['at']}: {p['step']}: {p['error']}" for p in result["problems"]]
    rows += [
        f"{f['n']}. {f['kind']}: {f['text']} [{f['at']}]" + (f". {f['why']}" if f.get("why") else "")
        for f in check["findings"]
        if not f.get("inherited") and not f.get("accepted")
    ]
    if old := [f for f in check["findings"] if f.get("inherited")]:
        names = ", ".join(f"{f['kind']} {'/'.join(f['refs'])}" for f in old)
        rows.append(f"{len(old)} faults of the source board: {names}")
    rows += [
        f"accepted {f['kind']}: {f['text']}. Reason: {f['accepted']}" for f in check["findings"] if f.get("accepted")
    ]
    rows += [f"nothing to accept: {text}" for text in check.get("accept_unused", ())]
    compared = check["compared"] or {}
    if compared:
        moved = [r if isinstance(r, str) else f"{r[0]} {r[1]}" for r in compared.get("moved", ())]
        rows.append(f"moved since {compared['with']}, mm: {', '.join(moved) or 'none'}")
    for name in ("solved", "new", "worse", "better", "not_checked"):
        rows += [f"{name}: {text}" for text in compared.get(name, [])]
    for name, (old, new) in compared.get("summary", {}).items():
        rows.append(f"{name}: {old} -> {new}")
    if not compared:
        rows += [f"{name}: {value}" for name, value in check["summary"].items()]
    if waiting := check.get("unmeasured"):
        rows.append(f"unmeasured: {check['unmeasured_total']} rules, {waiting[0]['rule']}")
    for name in (
        "crossed",
        "tightest",
        "different_nets",
        "isolation",
        "paths",
        "loops",
        "undeclared_pairs",
    ):
        rows += [f"{name}: {json.dumps(row)}" for row in check.get(name, [])]
    rows += needs.told(check.get("undeclared", {}))
    if unplaced:
        rows.append("not placed: " + " ".join(unplaced))
    rows += [f"gap {one} {two}: {gap} mm, at most {limit}" for one, two, gap, limit in result.get("pairs", ())]
    if "drc" in result:
        rows += told_drc(result["drc"])
    for name in ("picture", "faces", "crops", "board", "folder"):
        found = result.get(name, [])
        rows += [f"{name}: {path}" for path in (found if isinstance(found, list) else [found])]
    return "\n".join(rows)


def brief(report):
    """The part of a check that is worth printing."""

    def short(rows, limit=10):
        more = len(rows) - limit
        return rows[:limit] + ([f"and {more} more"] if more > 0 else [])

    kinds = Counter(row["kind"] for row in report["findings"])
    result = {
        "total": len(report["findings"]),
        "settled": sum(bool(r.get("inherited") or r.get("accepted")) for r in report["findings"]),
        "kinds": dict(kinds),
        "findings": [{k: row[k] for k in SHOWN if row.get(k)} for row in shown(report["findings"])],
        "summary": report["summary"],
        "crossed": report["crossed"],
        "unmeasured_total": len(report["unmeasured"]),
        "compared": report.get("compared"),
    }
    if report["wanted"]:
        result["tightest"] = [[*row["pads"], row["gap"], row["max"]] for row in report["wanted"][:8]]
        if mixed := [[*r["pads"], *r["nets"]] for r in report["wanted"] if "nets" in r]:
            result["different_nets"] = short(mixed)
    result |= {k: short(report[k]) for k in ("unmeasured", "gaps", "isolation", "nets_without_domain") if report.get(k)}
    for name, size in (("paths", "gaps_mm"), ("loops", "area_mm2")):
        if rows := [[*r["pins"], {size: r[size]}] for r in report[name]]:
            if name == "paths":
                rows = [[*r["pins"], {size: r[size], "lane_mm": r["lane_mm"]}] for r in report[name]]
            result[name] = short(rows)
    if report["accept_unused"]:
        result["accept_unused"] = report["accept_unused"]
    if report["undeclared"]:
        result["undeclared"] = report["undeclared"]
    if report["undeclared_pairs"]:
        result["undeclared_pairs"] = short(report["undeclared_pairs"])
    if result["compared"]:
        result["compared"] = {
            k: short(v, 20 if k == "moved" else 10) if isinstance(v, list) else v for k, v in result["compared"].items()
        }
    return result


def run_layout(job, file, crops=(), drc=False):
    """Apply a layout file, check the result and draw it."""
    source = job.source
    board, steps, problems, layout = job.load(file)
    problems += layout.run(steps)
    steps += layout.derived
    folder, previous = job.folder(file)
    shutil.copyfile(file, folder / "steps.txt")
    target, saved = job.save(board, layout, folder, source)
    report = check(layout, steps)
    before = earlier(previous)
    report["compared"] = None
    if before:
        now = {ref: layout.relative(pose) for ref, pose in layout.poses.items()}
        far = [[r["ref"], r["mm"]] for r in shifted(before["poses"], now)]
        report["compared"] = (
            {"with": previous.name} | ({"moved": far} if far else {}) | compare(before["check"], report)
        )
    result = {
        "status": "problems"
        if problems or not all(row.get("inherited") or row.get("accepted") for row in report["findings"])
        else "ok",
        "board": str(target),
        "problems": problems,
        "placed": len(layout.poses),
        "unplaced": report["unplaced"],
        "kept": len(layout.kept),
        **{k: v for k, v in job.added(board).items() if k != "added"},
        "picture": render(layout, steps, report, folder, "picture"),
    }
    faces = {pose[3] for pose in layout.poses.values()}
    if len(faces) == 2:
        # Two layers of parts in one picture are hard to read.
        for face in ("front", "back"):
            view = render(layout, steps, report, folder, face, face=face)
            result.setdefault("faces", []).append(view)
    for ref in crops:
        try:
            face = layout.pose(ref)[3] if len(faces) == 2 else None
            name = f"around-{safe(ref)}"
            view = render(layout, steps, report, folder, name, ref, face)
            result.setdefault("crops", []).append(view)
        except LayoutError as exc:
            problems.append({"at": "--crop", "step": ref, "error": str(exc)})
            result["status"] = "problems"
    if drc:
        schematic = source.with_suffix(".kicad_sch")
        schematic = schematic if schematic.is_file() else None
        try:
            result["drc"] = final_check(run, job.cli, target, schematic, layout.origin)
        except ValueError as exc:
            result["drc"] = {"errors": None, "failed": str(exc)}
        if result["drc"]["errors"] != 0:
            result["status"] = "problems"
    if crops:
        result["pairs"] = [
            [*row["pads"], row["gap"], row["max"]]
            for row in report["wanted"]
            if {key.split(".")[0] for key in row["pads"]} & set(crops)
        ]
    result |= saved
    record = result | {
        "check": report,
        "source": str(source),
        "inputs": job.inputs(source),
        "start": str(board),
        "start_sha256": digest(board),
        "origin": layout.origin,
        "added": job.added(board)["added"],
        "moved": moved(layout),
        "poses": {ref: layout.relative(pose) for ref, pose in layout.poses.items()},
        "lines": layout.placed_by,
        "shifts": layout.shifts,
    }
    (folder / "layout.json").write_text(json.dumps(record, indent=1))
    (folder / "coordinates.txt").write_text(coordinates(layout))
    return result | {"check": brief(report), "folder": str(folder)}


def safe(name):
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name)


def save_cell(job, file, name):
    """Text of one cell of a layout file for use on another board."""
    _, steps, _, layout = job.load(file)
    layout.run(steps)
    try:
        return cells.saved(layout, name, job.source.name)
    except LayoutError as exc:
        raise ValueError(str(exc)) from None


def shifted(first, second):
    """Parts whose pose differs between two runs, the farthest first."""
    rows = []
    for ref in first.keys() & second.keys():
        (x, y, a, face), (u, v, b, other) = first[ref], second[ref]
        far, turn = math.hypot(u - x, v - y), (b - a) % 360
        if far > 0.002 or min(turn, 360 - turn) > 0.01 or face != other:
            row = {"ref": ref, "mm": round(far, 2), "from": [x, y], "to": [u, v]}
            if min(turn, 360 - turn) > 0.01:
                row["turned"] = round(turn, 1)
            if face != other:
                row["face"] = other
            rows.append(row)
    return sorted(rows, key=lambda r: (-r["mm"], natural(r["ref"])))


def compare_runs(job, first, second):
    """What changed from one run to another, also of different layout files."""
    records = []
    for folder in (first, second):
        if not (folder / "layout.json").is_file():
            raise ValueError(f"No finished run in {folder}")
        records.append(json.loads((folder / "layout.json").read_text()))
    old, new = records
    for record in records:
        # Runs of an earlier version know no paths.
        for name in ("paths", "loops"):
            record["check"].setdefault(name, [])
    start = Path(new["start"])
    if not start.is_file() or digest(start) != new["start_sha256"]:
        raise ValueError("The start board of the second run is gone. Use the command run again")
    layout = Layout(job.geometry(start))
    known = {p: layout.parts[p]["footprint"] for p in layout.parts}
    if not old["poses"].keys() <= known.keys():
        strange = listed(sorted(old["poses"].keys() - known.keys())[:5])
        raise ValueError(f"The runs have different parts, such as {strange}")
    x0, y0 = layout.origin

    def absolute(pose):
        return (x0 + pose[0], y0 + pose[1], *pose[2:])

    layout.poses = {ref: absolute(p) for ref, p in new["poses"].items()}
    layout.placed_by = dict(new["lines"])
    moved = shifted(old["poses"], new["poses"])
    left = sorted(old["poses"].keys() - new["poses"].keys())
    former = {ref: absolute(old["poses"][ref]) for ref in [r["ref"] for r in moved]}
    former |= {ref: absolute(old["poses"][ref]) for ref in left}
    # Names of pairs and domains color the picture. Includes may be gone by now.
    try:
        steps, _ = parse(second / "steps.txt", job.work)
    except Missing:
        steps = []
    name = f"since-{first.parent.name}-{first.name}"
    faces = {pose[3] for pose in [*layout.poses.values(), *former.values()]}
    views = [
        render(
            layout,
            steps,
            new["check"],
            second,
            f"{name}-{face}" if face else name,
            face=face,
            former=former,
        )
        for face in (sorted(faces, reverse=True) if len(faces) == 2 else [None])
    ]
    return {
        "first": str(first),
        "second": str(second),
        "moved": moved,
        "added": sorted(new["poses"].keys() - old["poses"].keys()),
        "removed": left,
        "findings": [len(r["check"]["findings"]) for r in records],
        "changes": compare(old["check"], new["check"]),
        "pictures": views,
    }


def told_device(row):
    """Pins and neighbours of one part as short text."""
    place, box = row["placed"], " ".join(map(fmt3, row["courtyard"]))
    at = "not placed, positions from its origin"
    if place:
        at = f"at {' '.join(map(fmt3, place[:2]))} rot {fmt3(place[2])} {place[3]}"
    lines = [f"{row['ref']}: {row['value']} | {row['footprint']} | {at}"]
    lines.append(f"  courtyard {box}, size {' x '.join(map(fmt3, row['size']))}")
    if row["open_side"]:
        lines.append(f"  open side {row['open_side']}")
    if not row["courtyard_drawn"]:
        lines.append("  the footprint has no courtyard, its drawing counts")
    for pin in row["pins"]:
        spots = " / ".join(" ".join(map(fmt3, xy)) for xy in pin["at"][:2])
        if len(pin["at"]) > 2:
            spots += f" and {len(pin['at']) - 2} more"
        name = "" if pin["name"] in ("", pin["pin"]) else f" {pin['name']}"
        near = row["nets"].get(pin["net"], [])
        if len(near) > 8:
            count = 12 + int(near[-1].split()[1]) if near[-1].startswith("and ") else len(near)
            near = [f"{count} other pins"]
        lines.append(f"  {pin['pin']}{name} | {pin['net'] or 'no net'} | {pin['side']} | {spots} | {' '.join(near)}")
    return "\n".join(lines)


def told_runs(result):
    """The comparison of two runs as short text."""
    one, two = result["findings"]
    rows = [f"{len(result['moved'])} parts moved, findings {one} -> {two}"]
    for name in ("added", "removed"):
        if result[name]:
            rows.append(f"{name}: {' '.join(result[name])}")
    rows += [
        f"moved {r['ref']}: {r['mm']} mm to {r['to'][0]} {r['to'][1]}"
        + (f", turned {r['turned']}" if "turned" in r else "")
        + (f", now on the {r['face']}" if "face" in r else "")
        for r in result["moved"]
    ]
    changes = result["changes"]
    for name in ("solved", "new", "worse", "better", "not_checked"):
        rows += [f"{name}: {text}" for text in changes.get(name, [])]
    for name, (old, new) in changes.get("summary", {}).items():
        rows.append(f"{name}: {old} -> {new}")
    return "\n".join([*rows, *(f"picture: {p}" for p in result["pictures"])])


def keep(job, file, refs=(), number=None, but=()):
    """Places of parts in a run of a layout file, as steps that hold them."""
    folder = job.finished(file, number)
    record = json.loads((folder / "layout.json").read_text())
    poses, lines = record["poses"], record["lines"]
    if absent := [r for r in (*refs, *but) if r not in poses]:
        raise ValueError(f"Not placed in run {folder.name}: {listed(absent)}")
    rows = [f"# From run {folder.name} of {file.name}\n"]
    for ref in dict.fromkeys(refs or sorted(poses, key=natural)):
        if ref in but:
            continue
        if lines.get(ref, "board") == "board":
            if refs:
                raise ValueError(f"{ref} stands on the source board and stays there")
            continue
        row = posed("keep", ref, poses[ref])
        if steps := record.get("shifts", {}).get(ref):
            row = f"{row.rstrip()} after {' '.join(map(json.dumps, steps))}\n"
        rows.append(row)
    return "".join(rows)


def device(job, refs, file=None, rot=None, face=None):
    """Describe parts, at their poses after the layout file when one is given."""
    _, steps, _, layout = job.load(file)
    layout.run(steps)
    try:
        found = [layout.device(ref, rot, face) for ref in refs]
    except LayoutError as exc:
        raise ValueError(str(exc)) from None
    return found[0] if len(found) == 1 else {"devices": dict(zip(refs, found))}


def loaded(job, file):
    """The layout after a file. Its problems do not stop a query."""
    board, steps, problems, layout = job.load(file)
    return board, layout, problems + layout.run(steps)


def sites(job, file, ref, pads, options):
    """Legal places of one part near given pins."""
    _, layout, _ = loaded(job, file)
    try:
        links = [link(ref, text) for text in pads]
        return layout.query(ref, links, **options)
    except LayoutError as exc:
        raise ValueError(str(exc)) from None


def fill(job, file, refs, back=False):
    """Steps for named parts, with all other parts left in place."""
    from .fill import fill as search

    _, layout, problems = loaded(job, file)
    others = [p for p in problems if not set(p["step"].split()) & set(refs)]
    try:
        found = search(layout, refs, "back" if back else None)
    except LayoutError as exc:
        raise ValueError(str(exc)) from None
    return found | {
        "status": "problems" if found["failed"] else "ok",
        "problems": others,
    }


def version(board):
    """File format of a board, as KiCad writes it in the head of the file."""
    with board.open(encoding="utf-8") as file:
        found = re.search(r"\(version (\d+)\)", file.read(2000))
    return found[1] if found else None


def unchanged(record, source):
    """Refuse a run whose project has changed or is open in KiCad."""
    if locks := sorted(p.name[1:-4] for p in source.parent.glob("~*.lck")):
        raise OpenInKicad(f"{', '.join(locks)} open in KiCad. Save and close it first")
    changed = [
        Path(name).name
        for name, value in record["inputs"].items()
        if (digest(Path(name)) if Path(name).is_file() else None) != value
    ]
    if changed:
        raise ValueError(f"Changed since the run: {', '.join(changed)}. Use the command run again")
    start = Path(record["start"])
    if not start.is_file() or digest(start) != record["start_sha256"]:
        raise ValueError("The start board of the run is gone. Use the command run again")


def apply(job, folder, write=False, drop_tracks=False):
    """Copy the project of a run and move only its footprints, on request in the project itself."""
    record, source = json.loads((folder / "layout.json").read_text()), job.source
    unchanged(record, source)
    target = folder / "applied"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir()
    sheet = source.with_suffix(".kicad_sch")
    sheets = project_sheets(sheet) if sheet.is_file() else {}
    for path, relative in sheets.items():
        copy = target / relative
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, copy)
    for name in TABLES:
        if (source.parent / name).is_file():
            shutil.copyfile(source.parent / name, target / name)
    placed = target / f"{source.stem}.kicad_pcb"
    settings(source, placed)
    request = {"action": "write", "board": record["start"], "poses": record["moved"], "out": str(placed)}
    answer = native(job.python, target, request)
    settings(source, placed)
    result = {
        "status": "ok",
        "board": str(placed),
        "added_parts": record["added"],
        **{k: record[k] for k in ("outline", "update") if k in record},
        "unplaced": record["unplaced"],
        **answer,
    }
    if sheets:
        report = target / "parity.json"
        run(*job.cli, "pcb", "drc", "--schematic-parity", "--format", "json", "-o", report, placed)
        rows = json.loads(report.read_text())["schematic_parity"]
        result["parity"] = {
            "differences": len(rows),
            "first": [": ".join([r["description"], *(i["description"] for i in r["items"])]) for r in rows[:5]],
        }
    if write:
        result |= written(source.with_suffix(".kicad_pcb"), placed, folder, answer["removed_tracks"], drop_tracks)
    return result


def written(board, placed, folder, tracks, drop_tracks):
    """Put the placed board into the project and keep the old one in the run folder."""
    if tracks and not drop_tracks:
        raise ValueError(
            f"{board.name} has {tracks} tracks and vias, which do not fit moved parts and would be deleted. "
            "Nothing written. With the user's consent add --drop-tracks"
        )
    if not board.is_file():
        write_atomic(board, placed.read_bytes())
        return {"written": str(board), "before": None}
    if version(board) != version(placed):
        raise ValueError(
            f"{board.name} has file format {version(board)}, this KiCad writes {version(placed)}. "
            "Nothing written: the user opens and saves the board in this KiCad first"
        )
    before = folder / f"before.{board.name}"
    if not before.exists():
        shutil.copyfile(board, before)
    write_atomic(board, placed.read_bytes())
    return {"written": str(board), "before": str(before)}

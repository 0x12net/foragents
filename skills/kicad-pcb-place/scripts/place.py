#!/usr/bin/env python3
"""Place the parts of a KiCad 10 board from a text file of steps: run the steps on a copy, check the result against the
declared needs, draw it. No tracks are made.

  place.py inspect hardware                          # parts, nets, framed groups; the work folder for the text files
  place.py device hardware U1 [--file layout.txt]    # pins with nets, sides and positions, size, neighbours
  place.py run hardware layout.txt [--crop U1] [--drc]   # apply the steps -> numbered run with check and pictures
  place.py sites hardware layout.txt C5 1:U1.4       # free places for one part, and what is in the way
  place.py fill hardware layout.txt R5 R6            # steps for small parts, all others stay
  place.py keep hardware layout.txt [U1 C1]          # places of the last run as steps that hold them
  place.py size hardware [layout.txt]                # areas, and the rows of parts that hold width and height
  place.py compare hardware layout.txt 1 [7]         # moved parts and changed findings between two runs, with a picture
  place.py cell hardware layout.txt buck             # one cell with its part data, for another board
  place.py apply hardware layout.txt [--write]       # project copy with only the footprints moved; --write: the board itself

The project is a folder, .kicad_pro, .kicad_sch or .kicad_pcb. Text files are looked up in the current folder, then in the
work folder <data>/kicad/place/<repository>_<project dir>_<hash>/. `run --help` lists the steps.
Exit codes: 0 done, 1 problems or findings are left, 2 wrong input or a tool missing, 4 open in KiCad.
"""

import argparse
import json
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3] / "shared")]
from placing import runs, size  # noqa: E402
from placing.frames import sections  # noqa: E402
from placing.netlist import parse  # noqa: E402
from placing.steps import GRAMMAR, SIDES  # noqa: E402
from script_runtime import die, run  # noqa: E402


def project(path):
    """The schematic of a project, or its board when there is none."""
    p = Path(path).resolve()
    if p.is_dir():
        found = sorted(p.glob("*.kicad_pro"))
        main = [x for x in found if x.stem == "main"] or found
        if not main or len(main) > 1:
            names = ", ".join(x.name for x in main)
            die(f"{p}: several projects: {names}. Name one" if main else f"no .kicad_pro in {p}")
        p = main[0]
    if p.suffix not in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        die(f"{path}: expected a project folder, .kicad_pro, .kicad_sch or .kicad_pcb")
    if p.suffix == ".kicad_pro":
        p = next((q for q in (p.with_suffix(".kicad_sch"), p.with_suffix(".kicad_pcb")) if q.is_file()), p)
    if p.suffix == ".kicad_pro" or not p.is_file():
        die(f"{p}: no such schematic or board")
    return p


def cmd_inspect(job, a):
    if job.source.suffix != ".kicad_sch":
        die(f"{job.source.name}: inspect needs a schematic. For a board alone ask device about each part")
    with tempfile.TemporaryDirectory(prefix="inspect-", dir=job.work) as folder:
        parts, nets = parse(ET.parse(job.netlist(Path(folder))))
    groups = sections(job.source.read_text(encoding="utf-8"), parts, nets)
    if a.json:
        print(json.dumps({"components": parts, "nets": nets, "drawn_blocks": groups}, indent=2))
        return 0
    print(f"work folder: {job.work}")
    board = job.source.with_suffix(".kicad_pcb")
    print(f"board: {board.name if board.is_file() else 'none yet, layout.txt needs an outline step'}")
    print("parts:")
    for ref, part in parts.items():
        sheet = part["datasheet"] if part["datasheet"] not in ("", "~") else ""
        print(f"  {ref}: {part['value']} | {part['footprint']}{' | DNP' * part['dnp']}{f' | {sheet}' * bool(sheet)}")
    print("nets:")
    for net, pins in nets.items():
        print(f"  {net}: {' '.join('.'.join(pin) for pin in pins)}")
    for name, refs in groups.items():
        print(f"framed on the sheet, {name}: {' '.join(refs)}")
    return 0


def shown(result, depth=2):
    print(runs.printed(result, depth))
    return 0 if result.get("status", "ok") == "ok" else 1


def cmd_device(job, a):
    file = job.text_file(a.file) if a.file else None
    found = runs.device(job, a.refs, file, a.rot, a.face)
    if a.json:
        return shown(found, 4 if "devices" in found else 2)
    print("\n".join(map(runs.told_device, found.get("devices", {a.refs[0]: found}).values())))
    return 0


def cmd_run(job, a):
    result = runs.run_layout(job, job.text_file(a.file), a.crop or (), a.drc)
    if a.json:
        return shown(result)
    print(runs.told(result))
    return 0 if result["status"] == "ok" else 1


def cmd_sites(job, a):
    options = {"side": a.side, "gap": a.gap, "rot": a.rot, "count": a.count, "without": a.without}
    options["face"] = "back" if a.back else None
    return shown(runs.sites(job, job.text_file(a.file), a.ref, a.pads, options))


def cmd_fill(job, a):
    return shown(runs.fill(job, job.text_file(a.file), a.refs, a.back))


def cmd_keep(job, a):
    print(runs.keep(job, job.text_file(a.file), a.refs, a.run, a.but), end="")
    return 0


def cmd_size(job, a):
    _, layout, problems = runs.loaded(job, job.text_file(a.file) if a.file else None)
    if a.json:
        return shown(size.measured(layout), 3)
    failed = [f"! {p['at']}: {p['step']}: {p['error']}" for p in problems]
    print("\n".join([*failed, size.told(size.measured(layout))]))
    return 1 if problems else 0


def cmd_compare(job, a):
    file = job.text_file(a.file)
    other = job.text_file(a.other) if a.other else file
    try:
        first = job.finished(file, a.first)
    except ValueError as e:
        raise ValueError(f"{e}. FILE and the first number name the old run, --with the file of the new one") from None
    result = runs.compare_runs(job, first, job.finished(other, a.second))
    if a.json:
        return shown(result)
    print(runs.told_runs(result))
    return 0


def cmd_cell(job, a):
    print(runs.save_cell(job, job.text_file(a.file), a.name), end="")
    return 0


def cmd_apply(job, a):
    folder = job.finished(job.text_file(a.file), a.run)
    return shown(runs.apply(job, folder, a.write, a.drop_tracks))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def command(name, func, text, file=True, **more):
        p = sub.add_parser(name, help=text, description=text, **more)
        p.add_argument("project", help="project folder, .kicad_pro, .kicad_sch or .kicad_pcb")
        if file:
            p.add_argument("file", help="text file of steps")
        p.set_defaults(func=func)
        return p

    p = command("inspect", cmd_inspect, "Parts, nets and framed groups of the schematic", file=False)
    p.add_argument("--json", action="store_true", help="all fields and pin functions")

    p = command("device", cmd_device, "Pins, nets, positions and connected parts of one or more parts", file=False)
    p.add_argument("refs", nargs="+")
    p.add_argument("--file", help="show the parts as placed by this file")
    p.add_argument("--rot", type=float, help="show the pins at this rotation")
    p.add_argument("--face", choices=("front", "back"))
    p.add_argument("--json", action="store_true", help="JSON instead of short text")

    p = command(
        "run",
        cmd_run,
        "Apply the steps, check and draw the new board copy",
        epilog=GRAMMAR,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--crop", nargs="+", metavar="REF", help="also draw around these parts and print their gaps")
    p.add_argument("--drc", action="store_true", help="add the full KiCad DRC")
    p.add_argument("--json", action="store_true", help="JSON instead of short text")

    p = command("sites", cmd_sites, "Free places of one part near given pins, closest first")
    p.add_argument("ref")
    p.add_argument("pads", nargs="+", help="PAD:REF.PIN as in a place step")
    p.add_argument("--without", nargs="+", default=(), metavar="REF", help="as if these parts were not there")
    p.add_argument("--side", choices=SIDES)
    p.add_argument("--gap", type=float)
    p.add_argument("--rot", type=float)
    p.add_argument("--count", type=int, default=5)
    p.add_argument("--back", action="store_true")

    p = command("fill", cmd_fill, "Search places only for the named parts, returned as steps")
    p.add_argument("refs", nargs="+")
    p.add_argument("--back", action="store_true")

    p = command("keep", cmd_keep, "Places of parts in the last run as steps that hold them")
    p.add_argument("refs", nargs="*", help="parts to hold, by default all")
    p.add_argument("--except", dest="but", nargs="+", default=(), metavar="REF", help="leave out")
    p.add_argument("--run", type=int, help="number of an earlier run")

    p = command("size", cmd_size, "Areas, and the rows of parts that hold the board at its width and height", file=False)
    p.add_argument("file", nargs="?", help="text file of steps, else the board as it is")
    p.add_argument("--json", action="store_true", help="JSON instead of short text")

    p = command("compare", cmd_compare, "Moved parts and changed findings between two runs, with a picture")
    p.add_argument("first", type=int, help="number of a run")
    p.add_argument("second", type=int, nargs="?", help="number of the later run, by default the last")
    p.add_argument("--with", dest="other", metavar="FILE", help="the second, newer run is of this layout file")
    p.add_argument("--json", action="store_true", help="JSON instead of short text")

    p = command("cell", cmd_cell, "One cell of a file with its part data, for use on another board")
    p.add_argument("name")

    p = command("apply", cmd_apply, "Project copy of a run in which only the footprints moved")
    p.add_argument("--run", type=int, help="number of a run, by default the last")
    p.add_argument("--write", action="store_true", help="write the board of the project, only when the user asked")
    p.add_argument("--drop-tracks", action="store_true", help="with --write: delete the tracks of the board")

    a = ap.parse_args()
    try:
        return a.func(runs.Job(project(a.project)), a)
    except runs.OpenInKicad as e:
        die(str(e), 4)


if __name__ == "__main__":
    run(main)

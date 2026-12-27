#!/usr/bin/env python3
"""Board pictures for a README: 3D render, top and bottom, with the tracks visible under the solder mask.

`kicad-cli pcb render` draws the solder mask opaque, so the copper under it does not show. This script lays the
real F.Cu/B.Cu over the green mask areas of the render: lighter where there is copper, darker where there is none.
The project is only read: the work is done on a copy in <data>/kicad/boardpic/.
"""
import argparse
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3] / "shared")]
from script_runtime import run as run_main  # noqa: E402
from kicad import DATA, check_flatpak_paths, find_cli, resolve_project  # noqa: E402

FOOTPRINT = re.compile(r'\n\t\(footprint "([^"]*)".*?\n\t\)(?=\n)', re.S)
MODEL = re.compile(r'\n\t\t\(model ".*?\n\t\t\)(?=\n)', re.S)
SIDES = {"top": ("F.Cu", "boardTop.png"), "bottom": ("B.Cu", "boardBottom.png")}


def hide_footprints(text, patterns):
    """Board text without the footprints whose LIB:NAME contains one of the patterns -> (text, hidden names)."""
    hidden = []

    def drop(m):
        if any(p in m.group(1) for p in patterns):
            hidden.append(m.group(1))
            return ""
        return m.group(0)
    return FOOTPRINT.sub(drop, text), hidden


def strip_models(text):
    return MODEL.sub("", text)


def fail(code, msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def run(argv):
    r = subprocess.run([str(a) for a in argv], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{' '.join(map(str, argv[:6]))} ... (exit {r.returncode}):\n{(r.stdout + r.stderr)[-1500:]}")
    return r.stdout


def aspect(svg):
    """Width / height of the board from the page of its SVG."""
    m = re.search(r'viewBox="[\d.-]+ [\d.-]+ ([\d.]+) ([\d.]+)"', svg)
    if not m or not float(m[1]) or not float(m[2]):
        raise RuntimeError("the SVG of the board has no size: has the board an outline on Edge.Cuts?")
    return float(m[1]) / float(m[2])


def frame_size(ratio, longest=2200, shortest=500):
    """Render size, px, in the shape of the board."""
    return (longest, max(shortest, round(longest / ratio))) if ratio > 1 else (max(shortest, round(longest * ratio)), longest)


def make(side, a, cli, magick, work, out):
    layer, name = SIDES[side]
    defs = [x for d in a.define_var for x in ("-D", d)]

    def f(n):
        return work / f"{side}_{n}"
    run([*cli, "pcb", "export", "svg", "--mode-single", "--page-size-mode", "2", "--exclude-drawing-sheet", "--black-and-white",
         "-l", layer, *(["--mirror"] if side == "bottom" else []), "-o", f("cu.svg"), work / "board.kicad_pcb"])
    ratio = aspect(f("cu.svg").read_text(encoding="utf-8"))
    size = frame_size(ratio)

    def render(board, quality, zoom, dest):
        run([*cli, "pcb", "render", "--side", side, "--background", "transparent", "--quality", quality, "-w", size[0], "-h", size[1],
             "--zoom", zoom, *defs, "-o", dest, board])
        if not dest.exists():
            raise RuntimeError(f"kicad-cli wrote no {dest.name}")
    for zoom in (1, 0.8, 0.6, 0.4):
        # without models: parts that overhang the edge must not move the board outline
        render(work / "bare.kicad_pcb", "basic", zoom, f("bare.png"))
        box = run([*magick, f("bare.png"), "-alpha", "extract", "-threshold", "50%", "-format", "%@ %w %h", "info:"]).split()
        frame = re.fullmatch(r"(\d+)x(\d+)\+(\d+)\+(\d+)", box[0]) if len(box) == 3 else None
        if not frame or frame[1] == "0":
            raise RuntimeError(f"no board in the render ({' '.join(box) or 'empty'}): has the board an outline on Edge.Cuts?")
        w, h, x, y = map(int, frame.groups())
        if x and y and x + w < size[0] and y + h < size[1]:
            break
    else:
        raise RuntimeError("the board does not fit into the render")
    if abs(w / h / ratio - 1) > 0.02:  # else the copper lies beside its pads
        raise RuntimeError(f"board outline in the render {w}x{h} px does not have the shape of the board ({ratio:.3f})")
    render(work / "board.kicad_pcb", a.quality, zoom, f("full.png"))
    run(["rsvg-convert", "-w", w, "-h", h, f("cu.svg"), "-o", f("cu.png")])
    full = f("full.png")
    run([*magick, "-size", f"{box[1]}x{box[2]}", "xc:black", "(", f("cu.png"), "-background", "white", "-alpha", "remove",
         "-colorspace", "gray", "-negate", ")", "-geometry", f"+{x}+{y}", "-composite", f("copper.png")])
    # solder mask = green above red: pads, parts and silkscreen are not
    run([*magick, full, "-alpha", "off", "(", "-clone", "0", "-channel", "G", "-separate", ")",
         "(", "-clone", "0", "-channel", "R", "-separate", ")", "-delete", "0", "-compose", "MinusSrc", "-composite",
         "-level", "3%,8%", f("mask.png")])
    run([*magick, full, "-alpha", "off", "-modulate", "78,100", f("gap.png")])
    run([*magick, full, "-alpha", "off", "-evaluate", "multiply", "1.45", f("light.png")])
    run([*magick, f("gap.png"), f("light.png"), f("copper.png"), "-composite", f("shade.png")])
    run([*magick, full, "-alpha", "off", f("shade.png"), f("mask.png"), "-composite",
         # quality high draws a half-transparent shadow around the board, and bare laminate is not quite opaque
         "(", full, "-alpha", "extract", "-level", "45%,55%", ")", "-compose", "CopyOpacity", "-composite",
         # -border composites too: with CopyOpacity still set the board turns black
         "-compose", "Over", "-trim", "+repage", "-bordercolor", "none", "-border", "20", "-resize", f"{a.width}x",
         out / name])
    # on some boards KiCad itself shows the copper through the mask, olive: then only the gaps are green, and that is enough
    if float(run([*magick, f("mask.png"), "-format", "%[fx:mean]", "info:"])) < 0.005:
        raise RuntimeError(f"{name} has no green solder mask: the overlay failed, do not use the picture")
    return out / name


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project", help="project dir, .kicad_pro or .kicad_pcb (main.* preferred)")
    ap.add_argument("-o", "--out", default=str(DATA / "pictures"), help="output dir (default: %(default)s)")
    ap.add_argument("--side", choices=[*SIDES, "both"], default="both")
    ap.add_argument("--hide", action="append", default=[], metavar="TEXT",
                    help="leave out footprints whose LIB:NAME contains TEXT (a carrier board drawn as a footprint)")
    ap.add_argument("-D", "--define-var", action="append", default=[], metavar="KEY=VALUE",
                    help="path variable of 3D models")
    ap.add_argument("--quality", choices=["basic", "high"], default="high", help="basic: a quick preview")
    ap.add_argument("--width", type=int, default=1000, help="picture width, px (default: %(default)s)")
    a = ap.parse_args()

    magick = shutil.which("magick") or shutil.which("convert")
    if not magick or not shutil.which("rsvg-convert"):
        fail(2, "needs ImageMagick (magick) and rsvg-convert (librsvg): ask the user to install them")
    pcb = resolve_project(a.project)[1]
    if not pcb:
        fail(2, f"no .kicad_pcb for {a.project}")
    cli, flatpak = find_cli()
    out, work = Path(a.out).resolve(), DATA / "boardpic"
    if flatpak:
        check_flatpak_paths([pcb, work])
    # a copy in another dir: ${KIPRJMOD} would point there
    text, hidden = hide_footprints(pcb.read_text(encoding="utf-8").replace("${KIPRJMOD}", str(pcb.parent)), a.hide)
    if a.hide:
        print(f"hidden: {', '.join(hidden) or 'NOTHING matches --hide'}")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    out.mkdir(parents=True, exist_ok=True)
    (work / "board.kicad_pcb").write_text(text, encoding="utf-8")
    (work / "bare.kicad_pcb").write_text(strip_models(text), encoding="utf-8")
    try:
        with ThreadPoolExecutor(2) as pool:
            for p in pool.map(lambda s: make(s, a, cli, [magick], work, out), SIDES if a.side == "both" else [a.side]):
                print(p)
    except (RuntimeError, ValueError) as e:  # ValueError: a number ImageMagick did not print
        fail(3, e)


if __name__ == "__main__":
    run_main(main)

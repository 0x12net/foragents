"""Read the text file of placement steps and requirements."""

import math
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

SIDES = ("left", "right", "top", "bottom")
LAYERS = ("front", "back", "inner")
VALUED = ("max", "via", "width")

GRAMMAR = """\
# Lengths in mm from the top left corner of the outline, y down. rot is KiCad's angle.
start empty                      every part not locked begins unplaced (default: start board)
outline W H [radius R]           board size. A board that the project has already becomes this
                                 rectangle: its top left corner stays, zones that reached the old
                                 edge follow, texts left outside are named
update                           take changes of the schematic over: nets, values, parts that
                                 are gone. New parts come without it. Locked parts stay
library NAME PATH                footprint library (.pretty folder) that KiCad does not ship
footprint REF LIBRARY:NAME       other footprint for a part that the board does not have yet
include FILE                     read steps or requirements from another file
gap G                            spacing of courtyards in later steps (default 0.01)
place REF at X Y [center]        footprint origin, or center of the courtyard, at coordinates
place REF edge SIDE at T         courtyard centered at T along a board edge. gap G is the
                                 distance to the edge, overhang D reaches over it. Without
                                 rot the open side of a connector faces the edge
  X, Y or T can be PAD:REF.PIN   aligns the own pad with that pin, as in place U5 at 37 12:D6.1
place REF pads PAD:REF.PIN ...   pads next to pins of placed parts, first pair closest
row REF ... beside REF SIDE      parts in a line along one side of another part
grid REF ... columns N at X Y    equal parts in lines from left to right, the origin of the
                                 first at X Y. pitch DX DY sets the step, by default the
                                 courtyards keep the gap. Options rot A, back, front
align REF ... x|y [to REF]       bring placed parts to one line: x gives them the same x, y the
                                 same y, by the middle of their courtyards. A part that has
                                 no room there or would miss a limit stays and is named
move REF ... by DX DY [rot A]    shift placed parts together, turned around the origin of the
                                 first one. Later steps see the new places
move REF ... by DX DY fit         the same, but only as far as nothing gets worse on the way
keep REF at X Y [rot A] [back]   hold a part where an earlier run put it. Its own step stays
                                 in the file. Printed by the command keep. Later move and
                                 align steps shift it from there. after "STEP" names those
                                 that the place includes already
cell NAME ... end                steps around one device, starting with place REF at 0 0.
                                 want, path and loop lines inside are repeated with it
put NAME at X Y [rot A] [back]   place a cell on the board and turn it as a whole. back or front:
                                 the mirrored cell on that face, also for repeat ... at X Y
repeat NAME for REF at X Y [rot A] [mirror x|y]   same arrangement for an equal device
repeat NAME for REF              cell whose device was placed before it
repeat NAME mirror x|y about REF    same arrangement on the opposite pins of a device
  options of repeat: swap OLD:NEW ... names counterparts that nets leave open
  options of place and row: rot A, back, front, side SIDE, gap G, spacing G,
                                 align start|center|end, overhang D
    align pins               each part of a row level with the pin that it shares with the
                             device, in the order of the pins. On the other face than the
                             device a negative gap puts the row under it
    inward                       turns each part of a row so that its pad on a net of the
                                 other part faces that part
    rot PIN:SIDE                 turns a part until that pin lies on a side, as in rot 9:bottom
    back, front                  mounting face. Without it a part goes to the face of the part
                                 it is placed next to
want REF.PIN REF.PIN MAX "source"      largest pad edge gap of a pair. Q2.1* means the
                                       nearest pad of Q2 on the net of pad 1
domain NAME NET ...                    nets of one galvanic domain
apart NAME NAME MIN [except REF ...]   copper distance between two domains
pair NET NET [through REF ...]         differential pair and the parts along it
path REF.PIN REF.PIN ... "source"      way of a high current or fast signal, pin by pin and
                                       through parts. The straight way between two parts
                                       has to be free of other copper
    via front|back|inner     the way runs on that layer, reached by vias. Inside only holes
                             are in the way
    width W                  room that the track needs, instead of half the narrower pad
loop REF.PIN REF.PIN ... max MM2 "source"   closed current path of a converter, as in
                                       loop C1.1 Q1.5 Q1.3 Q2.5 Q2.1 C1.2 max 60
equal REF PIN PIN "source"             pins that may be swapped in the schematic
away MIN REF ... from REF ...          courtyard distance between parts, on any face. A quoted source may end this line,
                                       apart and pair
plug W REF ... "source"                width of the plugs that mate with these connectors: plugs
                                       must not meet, nor a part stand before the opening
accept KIND NAME ... "reason"          a path, pair_path, pair_order or holes finding that is fine as
                                       it is, named by its pins, nets or parts, as in
                                       accept path R20.1 Q2.4 "track goes around the tab"
margin M                               courtyard distance to the outline
"""


class LayoutError(ValueError):
    """A step that cannot be applied, with its cause."""


@dataclass
class Step:
    verb: str
    line: int
    file: str
    text: str
    args: list = field(default_factory=list)
    opts: dict = field(default_factory=dict)
    body: list = field(default_factory=list)
    within: str = ""

    @property
    def where(self):
        own = f"{self.file}:{self.line}"
        return f"{self.within} ({own})" if self.within else own


PIN = re.compile(r"[^\s.]+\.[^\s.]+")
NUMBER, WORD, SIDE, FLAG, WORDS = "number", "word", "side", "flag", "words"
PLACE = {"rot": "turn", "back": FLAG, "front": FLAG, "overhang": NUMBER, "gap": NUMBER}
FORMS = {
    "start": ((WORD,), {}),
    "outline": ((NUMBER, NUMBER), {"radius": NUMBER}),
    "update": ((), {}),
    "include": ((WORD,), {}),
    "library": ((WORD, WORD), {}),
    "footprint": ((WORD, WORD), {}),
    "gap": ((NUMBER,), {}),
    "margin": ((NUMBER,), {}),
    "place": (
        (WORD,),
        PLACE | {"at": "spot", "center": FLAG, "edge": SIDE, "pads": WORDS, "side": SIDE},
    ),
    "row": (
        (WORDS,),
        PLACE | {"beside": "beside", "spacing": NUMBER, "align": WORD, "inward": FLAG},
    ),
    "grid": (
        (WORDS,),
        {
            "columns": NUMBER,
            "at": "spot",
            "pitch": "spot",
            "rot": NUMBER,
            "back": FLAG,
            "front": FLAG,
        },
    ),
    "align": ((WORDS,), {"x": FLAG, "y": FLAG, "to": WORD}),
    "move": ((WORDS,), {"by": "spot", "rot": NUMBER, "fit": FLAG}),
    "keep": (
        (WORD,),
        {"at": "spot", "rot": NUMBER, "back": FLAG, "front": FLAG, "after": WORDS},
    ),
    "cell": ((WORD,), {}),
    "end": ((), {}),
    "part": ((WORD, WORD, WORD), {}),
    "net": ((WORDS,), {}),
    "pins": ((WORD, SIDE, WORDS), {}),
    "put": ((WORD,), {"at": "spot", "rot": NUMBER, "back": FLAG, "front": FLAG}),
    "repeat": (
        (WORD,),
        {
            "for": WORD,
            "at": "spot",
            "rot": NUMBER,
            "mirror": WORD,
            "about": WORD,
            "swap": WORDS,
            "back": FLAG,
            "front": FLAG,
        },
    ),
    "want": ((WORD, WORD, NUMBER), {"source": "rest"}),
    "domain": ((WORD, WORDS), {}),
    "apart": ((WORD, WORD, NUMBER), {"except": WORDS, "source": "rest"}),
    "away": ((NUMBER, WORDS), {"from": WORDS, "source": "rest"}),
    "equal": ((WORD, WORD, WORD), {"source": "rest"}),
    "path": ((WORDS,), {"via": WORD, "width": NUMBER, "source": "rest"}),
    "plug": ((NUMBER, WORDS), {"source": "rest"}),
    "loop": ((WORDS,), {"max": NUMBER, "source": "rest"}),
    "pair": ((WORD, WORD), {"through": WORDS, "source": "rest"}),
    "accept": ((WORD, WORDS), {"source": "rest"}),
}


def number(text):
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise LayoutError(f"Expected a number instead of {text!r}")
    return value


def coordinate(text):
    """A number, or PAD:REF.PIN to line up with a pin."""
    return text if ":" in text else number(text)


def side(text):
    if text not in SIDES:
        raise LayoutError(f"Expected {', '.join(SIDES)} instead of {text!r}")
    return text


class Reader:
    def __init__(self, words, options):
        self.words = words
        self.options = options

    def next(self, what):
        if not self.words:
            raise LayoutError(f"Missing {what}")
        return self.words.pop(0)

    def many(self, what):
        found = []
        while self.words and self.words[0] not in self.options:
            found.append(self.words.pop(0))
        if not found:
            raise LayoutError(f"Missing {what}")
        return found

    def value(self, kind, what):
        if kind == WORDS:
            return self.many(what)
        if kind == FLAG:
            return True
        if kind == "rest":
            rest, self.words[:] = " ".join(self.words), []
            return rest
        if kind == "turn":
            word = self.next(what)
            pin, colon, where = word.rpartition(":")
            return (pin, side(where)) if colon and pin else number(word)
        if kind == "spot":
            first = coordinate(self.next("a coordinate"))
            more = self.words and self.words[0] not in self.options
            return [first, coordinate(self.next("y"))] if more else [first]
        if kind == "beside":
            return [self.next("a part after beside"), side(self.next("a side"))]
        word = self.next(what)
        return {NUMBER: number, SIDE: side, WORD: str}[kind](word)


def uncommented(text):
    """Cut a comment. A # inside a word, as in the net CS#, is no comment."""
    quote = ""
    for index, char in enumerate(text):
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == "#" and (index == 0 or text[index - 1].isspace()):
            return text[:index]
    return text


def parse_line(text, line, file):
    try:
        words = shlex.split(uncommented(text))
    except ValueError as exc:
        raise LayoutError(str(exc)) from None
    if not words:
        return None
    verb = words.pop(0)
    if verb not in FORMS:
        raise LayoutError(f"Unknown step {verb!r}. Known: {', '.join(FORMS)}")
    positional, options = FORMS[verb]
    if verb in ("want", "equal") and len(words) > 3 and words[3] != "source":
        words.insert(3, "source")
    if verb in ("path", "loop") and "source" not in words:
        ahead = 0
        while ahead < len(words) and (words[ahead] in VALUED or PIN.fullmatch(words[ahead])):
            ahead += 2 if words[ahead] in VALUED else 1
        if ahead < len(words):
            words.insert(ahead, "source")
    if verb == "accept" and "source" not in words and len(words) > 2:
        # The reason is the last, quoted word.
        words.insert(-1, "source")
    if verb in ("away", "apart", "pair", "plug") and "source" not in words and words and " " in words[-1]:
        words.insert(-1, "source")
    reader = Reader(words, options)
    step = Step(verb, line, file, " ".join(text.split()))
    for kind in positional:
        step.args.append(reader.value(kind, f"argument of {verb}"))
    while reader.words:
        name = reader.words.pop(0)
        if name not in options:
            raise LayoutError(f"Unknown option {name!r} of {verb}")
        if name in step.opts:
            raise LayoutError(f"Repeated option {name!r}")
        step.opts[name] = reader.value(options[name], f"value of {name}")
    check(step)
    return step


def check(step):
    if step.verb == "place":
        modes = [m for m in ("edge", "pads") if m in step.opts]
        spot = step.opts.get("at")
        if len(modes) > 1 or not modes and not spot:
            raise LayoutError("Use one of: at X Y, edge SIDE at T, pads PAD:REF.PIN")
        if modes == ["edge"] and (not spot or len(spot) != 1):
            raise LayoutError("edge needs one position along the edge: at T")
        if modes == ["pads"] and spot:
            raise LayoutError("pads replaces at")
        if not modes and len(spot) != 2:
            raise LayoutError("at needs X and Y")
        if "center" in step.opts and (modes or any(":" in str(v) for v in spot)):
            raise LayoutError("center belongs to at X Y")
        if "side" in step.opts and modes != ["pads"]:
            raise LayoutError("side belongs to pads")
        step.opts["links"] = [link(step.args[0], p) for p in step.opts.get("pads", [])]
    if step.verb in ("put", "repeat", "move"):
        for value in step.opts.get("at", step.opts.get("by", [])):
            number(value)
    if step.verb == "move" and len(step.opts.get("by", [])) != 2:
        raise LayoutError("move needs by DX DY")
    if step.verb == "grid":
        for name in ("at", "pitch"):
            for value in step.opts.get(name, []):
                number(value)
        if len(step.opts.get("at", [])) != 2:
            raise LayoutError("grid needs at X Y")
        columns = step.opts.get("columns", 0)
        if columns < 1 or columns % 1:
            raise LayoutError("grid needs columns N, a whole number")
        dx, dy = (step.opts.get("pitch", [1]) * 2)[:2]
        lines = len(step.args[0]) > columns
        if dx < 0 or dy < 0 or (not dx and columns > 1) or (not dy and lines):
            raise LayoutError("pitch needs distances above 0")
    if step.verb == "align" and ("x" in step.opts) == ("y" in step.opts):
        raise LayoutError("align needs x or y")
    if step.verb == "move" and {"rot", "fit"} <= step.opts.keys():
        raise LayoutError("fit belongs to a move without rot")
    if step.verb == "row":
        if "beside" not in step.opts:
            raise LayoutError("row needs beside REF SIDE")
        if step.opts.get("align", "center") not in ("start", "center", "end", "pins"):
            raise LayoutError("align takes start, center, end or pins")
        if {"rot", "inward"} <= step.opts.keys():
            raise LayoutError("Choose rot or inward")
    if step.verb == "keep":
        if len(step.opts.get("at", [])) != 2:
            raise LayoutError("keep needs at X Y")
        for value in step.opts["at"]:
            number(value)
    if step.verb == "put" and len(step.opts.get("at", [])) != 2:
        raise LayoutError("put needs at X Y")
    if step.verb == "repeat":
        if ("for" in step.opts) == ("about" in step.opts):
            raise LayoutError("repeat needs for REF, or mirror x|y about REF")
        if step.opts.get("mirror", "x") not in ("x", "y"):
            raise LayoutError("mirror takes x (left and right) or y (top and bottom)")
        if "about" in step.opts and ("mirror" not in step.opts or "at" in step.opts):
            raise LayoutError("about needs mirror x|y and no position")
        if len(step.opts.get("at", [0, 0])) != 2:
            raise LayoutError("at needs X and Y")
        step.opts["swap"] = [t.partition(":")[::2] for t in step.opts.get("swap", [])]
        if not all(a and b for a, b in step.opts["swap"]):
            raise LayoutError("swap takes OLD:NEW")
    if {"back", "front"} <= step.opts.keys():
        raise LayoutError("Choose back or front")
    if step.verb == "away" and "from" not in step.opts:
        raise LayoutError("away needs from REF")
    if step.verb == "want":
        for key in step.args[:2]:
            split(key)
    if step.verb in ("path", "loop"):
        for key in step.args[0]:
            split(key)
        if len(step.args[0]) < 2:
            raise LayoutError(f"{step.verb} needs at least two pins")
    if step.verb == "path":
        if step.opts.get("via", "front") not in LAYERS:
            raise LayoutError(f"via takes {', '.join(LAYERS)}")
        if step.opts.get("width", 1) <= 0:
            raise LayoutError("width needs a number above 0")
    if step.verb == "plug" and step.args[0] <= 0:
        raise LayoutError("plug needs a width above 0")
    if step.verb == "outline" and (min(step.args) <= 0 or not 0 <= step.opts.get("radius", 0) <= min(step.args) / 2):
        raise LayoutError("outline needs sizes above 0 and a radius up to half the shorter side")
    if step.verb == "accept":
        if step.args[0] not in ACCEPTED:
            raise LayoutError(f"accept takes {', '.join(ACCEPTED)}. Other kinds have a limit to change")
        if " " not in step.opts.get("source", ""):
            raise LayoutError("accept needs a reason in quotes at the end")
    if step.verb == "start" and step.args[0] not in ("empty", "board"):
        raise LayoutError("start takes empty or board")


def split(key):
    ref, dot, pin = key.partition(".")
    if not (ref and dot and pin):
        raise LayoutError(f"Expected REF.PIN instead of {key!r}")
    return ref, pin


def link(ref, text):
    own, colon, other = text.partition(":")
    if not (own and colon and other):
        raise LayoutError(f"Expected PAD:REF.PIN instead of {text!r}")
    if own.startswith(ref + "."):
        own = own[len(ref) + 1 :]
    return own, *split(other)


DATA = ("part", "net", "pins")
DECLARED = ("want", "path", "loop")
ACCEPTED = ("path", "pair_path", "pair_order", "holes")
INNER = ("place", "row", "gap", *DECLARED, *DATA)


def nest(steps):
    """Move the steps between cell and end into the body of the cell."""
    out, problems, open_cell = [], [], None
    for step in steps:
        error = None
        if step.verb == "cell":
            if open_cell:
                error = f"Cell {open_cell.args[0]} at {open_cell.where} has no end"
            open_cell = step
            out.append(step)
        elif step.verb == "end":
            if not open_cell:
                error = "end without cell"
            open_cell = None
        elif open_cell:
            if step.verb in INNER and "edge" not in step.opts:
                open_cell.body.append(step)
            else:
                error = "Not possible inside a cell"
        elif step.verb in DATA:
            error = f"{step.verb} belongs into a saved cell"
        else:
            out.append(step)
        if error:
            problems.append(problem(step.where, step.text, error))
    if open_cell:
        problems.append(problem(open_cell.where, open_cell.text, "The cell has no end"))
    return out, problems


def problem(where, text, error):
    return {"at": where, "step": text.strip(), "error": str(error)}


class Missing(ValueError):
    """An included file that is not there. Without it a result would mislead."""


def parse(path, root=None):
    """All steps of a file, with one problem record for each bad line.

    Included files are searched beside the file, then in root.
    """
    steps, problems = read(Path(path).resolve(), root)
    steps, more = nest(steps)
    return steps, problems + more


def read(path, root=None, seen=()):
    steps, problems = [], []
    for line, text in enumerate(path.read_text().splitlines(), 1):
        try:
            step = parse_line(text, line, path.name)
            if not step:
                continue
            if step.verb == "include":
                places = [path.parent, *([Path(root)] if root else [])]
                found = [(p / step.args[0]).resolve() for p in places]
                other = next((f for f in found if f.is_file()), found[0])
                if other in (*seen, path):
                    raise LayoutError("A file cannot include itself")
                if not other.is_file():
                    raise Missing(
                        f"{path.name}:{line}: {step.args[0]} not found in "
                        + " or ".join(dict.fromkeys(map(str, places)))
                    )
                try:
                    more, bad = read(other, root, (*seen, path))
                except UnicodeDecodeError:
                    raise LayoutError(f"{step.args[0]} is not a text file") from None
                steps += more
                problems += bad
            else:
                steps.append(step)
        except LayoutError as exc:
            problems.append(problem(f"{path.name}:{line}", text, exc))
    return steps, problems

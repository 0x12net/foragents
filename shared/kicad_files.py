"""Text of KiCad files (.kicad_sch, .kicad_pcb, .kicad_mod, .kicad_sym): parse it, find a block to edit in place, order of
pins and references, open-file locks. For the scripts that read or change such files. Stdlib only.
"""
import re
from pathlib import Path


def natural(s):
    """Sort key: A2 before A10."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


def sexpr(text):
    """A KiCad file as nested lists of strings."""
    stack, cur = [], []
    for m in TOKEN.finditer(text):
        if m.group(1):
            stack.append(cur)
            cur = []
        elif m.group(2):
            done, cur = cur, stack.pop()
            cur.append(done)
        elif m.group(3) is not None:
            cur.append(m.group(3))
        elif m.group(4):
            cur.append(m.group(4))
    return cur[0] if cur else []


def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def kid(node, name):
    return next(iter(kids(node, name)), None)


MARKS = re.compile(r'"(?:[^"\\]|\\.)*"|[()]')


def block(text, head, start=0):
    """(start, end) of the first balanced `(head …)` from `start`, or None: for edits that leave the rest untouched."""
    m = re.compile(r"\(" + re.escape(head) + r"(?=[\s()])").search(text, start)
    if not m:
        return None
    depth = 0
    for t in MARKS.finditer(text, m.start()):
        depth += {"(": 1, ")": -1}.get(t[0], 0)
        if not depth:
            return m.start(), t.end()
    raise ValueError(f"unbalanced ({head} …) in a KiCad file")


def open_locks(folder, stem):
    """Lock files of <stem>.kicad_*: KiCad has the file open and would overwrite an edit."""
    return [x.name for x in Path(folder).glob("~*.lck") if x.name.startswith(f"~{stem}.")]

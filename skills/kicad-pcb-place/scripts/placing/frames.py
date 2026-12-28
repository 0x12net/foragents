"""Groups of parts inside the drawn frames of the root sheet."""

import re
from bisect import bisect_right
from collections import defaultdict
from itertools import pairwise

from kicad_files import kids, sexpr


def section_cells(points, cuts):
    """Flood fill cells separated by drawing strokes, including joined segments."""
    axes = [sorted({pos for axis, pos, _, _ in cuts if axis == i}) for i in (0, 1)]
    # Limit work on sheets with very detailed artwork.
    if (1 + len(axes[0])) * (1 + len(axes[1])) > 50000:
        return
    walls = defaultdict(list)
    for axis, pos, lo, hi in cuts:
        walls[axis, pos].append((lo, hi))
    occupied = defaultdict(list)
    for p in points:
        occupied[bisect_right(axes[0], p[0]), bisect_right(axes[1], p[1])].append(p)
    seen = set()
    for start in occupied:
        if start in seen:
            continue
        stack = [start]
        seen.add(start)
        area = []
        while stack:
            cell = stack.pop()
            area.extend(occupied.get(cell, []))
            for axis in (0, 1):
                i, j = cell[axis], cell[1 - axis]
                other = axes[1 - axis]
                low = other[j - 1] if j else -float("inf")
                high = other[j] if j < len(other) else float("inf")
                for delta in (-1, 1):
                    if not 0 <= i + delta <= len(axes[axis]):
                        continue
                    pos = axes[axis][min(i, i + delta)]
                    if any(lo < high and hi > low for lo, hi in walls[axis, pos]):
                        continue
                    neighbor = (i + delta, j) if axis == 0 else (j, i + delta)
                    if neighbor not in seen:
                        stack.append(neighbor)
                        seen.add(neighbor)
        yield area


def infer_name(refs, components, nets):
    chips = [r for r in refs if re.fullmatch(r"U\d+", r)]
    if len(chips) != 1 or not isinstance(components, dict):
        return None
    chip = chips[0]
    signals = [n.upper() for n, pins in nets.items() if any(r == chip for r, _ in pins)]
    prefix = ""
    if any(re.search(r"422_?(RX|TX)", n) for n in signals):
        prefix = "RS-422"
    elif any(re.search(r"CAN\d*_(N|P|H|L)$", n) for n in signals):
        prefix = "CAN"
    elif any(re.fullmatch(r"L\d+", r) for r in refs):
        for n in signals:
            if "/SW_" in n:
                prefix = "Power " + n.split("/SW_")[-1]
                break
    return " · ".join(s for s in (prefix, chip, components[chip]["value"]) if s)


def numbers(node):
    """The numbers of a parsed node such as (at 10 20 0)."""
    return [float(v) for v in node[1:]]


def strokes(root):
    """Horizontal and vertical lines of the artwork that can separate sections."""
    cuts = []
    for line in kids(root, "polyline"):
        for path in kids(line, "pts"):
            for a, b in pairwise(map(numbers, kids(path, "xy"))):
                for i in (0, 1):
                    if a[i] == b[i] and a[1 - i] != b[1 - i]:
                        cuts.append((i, a[i], *sorted((a[1 - i], b[1 - i]))))
    for rect in kids(root, "rectangle"):
        ends = [numbers(node) for name in ("start", "end") for node in kids(rect, name)]
        if len(ends) == 2:
            for axis in (0, 1):
                low, high = sorted(end[1 - axis] for end in ends)
                cuts += [(axis, end[axis], low, high) for end in ends]
    return cuts


def sections(text, refs, nets=None):
    root = sexpr(text)
    points = []
    for symbol in kids(root, "symbol"):
        at = kids(symbol, "at")
        for field in kids(symbol, "property"):
            if at and field[1] == "Reference" and field[2] in refs:
                points.append((*numbers(at[0])[:2], field[2], False))
    for label in kids(root, "text"):
        at = kids(label, "at")
        if at and isinstance(label[1], str) and label[1].strip():
            points.append((*numbers(at[0])[:2], label[1].strip(), True))
    cuts = strokes(root)
    if not cuts:
        return {}
    names = {}
    for region in section_cells(points, cuts):
        titles = [p[2] for p in region if p[3]]
        members = {p[2] for p in region if not p[3]}
        name = None
        if len(titles) == 1 and not re.match(r"^(?:addr\s*:|[0-9.]+\s*[vV]$)", titles[0], re.IGNORECASE):
            name = titles[0]
        elif len(titles) <= 1 and len(members) > 1:
            name = infer_name(members, refs, nets or {})
        if name:
            for r in members:
                names.setdefault(r, set()).add(name)
    groups = {}
    for r, labels in sorted(names.items()):
        if len(labels) == 1:
            groups.setdefault(next(iter(labels)), []).append(r)
    return groups

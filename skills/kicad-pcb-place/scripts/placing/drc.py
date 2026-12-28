"""Run the full KiCad DRC on a finished layout and shorten its report."""

import json
import shutil
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from .sheets import project_sheets

TABLES = ("fp-lib-table", "sym-lib-table")


def comparable(source):
    """Files that KiCad needs to compare a board with its schematic."""
    if source is None:
        return [], "The source is not a schematic"
    try:
        return project_sheets(source), None
    except ValueError as exc:
        return [], str(exc)


def rows(found, origin, limit=10, each=3):
    """A few violations of every type, errors and rare types first."""
    count = Counter(v["type"] for v in found)
    found = sorted(found, key=lambda v: (v["severity"] != "error", count[v["type"]]))
    out, used = [], Counter()
    for v in found:
        used[v["type"]] += 1
        if used[v["type"]] > each or len(out) == limit:
            continue
        # The start of a board edge says little about the place of a fault.
        items = sorted(v["items"], key=lambda item: "Edge.Cuts" in item["description"])
        spots = [item["pos"] for item in items if "pos" in item]
        out.append(
            {
                "type": v["type"],
                "severity": v["severity"],
                "text": v["description"],
                "items": [item["description"] for item in v["items"]],
                "at": [round(spots[0][axis] - low, 2) for axis, low in zip("xy", origin)] if spots else None,
            }
        )
    return out


def counted(found):
    kinds = defaultdict(Counter)
    for v in found:
        kinds[v["severity"]][v["type"]] += 1
    return {severity: dict(types.most_common()) for severity, types in kinds.items()}


def final_check(run, cli, board, source, origin):
    """DRC in a copy of the project, with parity when a schematic is known."""
    sheets, reason = comparable(source)
    output = board.with_name("drc.json")
    with tempfile.TemporaryDirectory(prefix="drc-", dir=board.parent) as name:
        folder = Path(name)
        for path in board.parent.glob("*.kicad_*"):
            shutil.copyfile(path, folder / path.name)
        for path in sheets:
            target = folder / path.relative_to(source.parent.resolve())
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        if source:
            for table in TABLES:
                if (source.parent / table).is_file():
                    shutil.copyfile(source.parent / table, folder / table)
        options = ["--schematic-parity"] if sheets else []
        run(
            *cli,
            "pcb",
            "drc",
            *options,
            "--format",
            "json",
            "-o",
            output,
            folder / board.name,
        )
    data = json.loads(output.read_text())
    violations, parity = data["violations"], data.get("schematic_parity", [])
    return {
        "report": str(output),
        "errors": sum(v["severity"] == "error" for v in [*violations, *parity]),
        "violations": counted(violations),
        "worst": rows(violations, origin),
        "unconnected": len(data["unconnected_items"]),
        "parity": {"counts": counted(parity), "worst": rows(parity, origin, 5)} if sheets else reason,
    }

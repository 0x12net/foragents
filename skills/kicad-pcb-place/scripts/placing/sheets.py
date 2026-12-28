"""Local sheets of a KiCad project."""

import os
from pathlib import Path

from kicad_files import kids, sexpr


def project_sheets(schematic):
    """Validate and enumerate each distinct local sheet without changing its path."""
    base = schematic.parent.resolve()
    active = set()
    files = {}

    def visit(source):
        path = source.resolve()
        if not path.is_relative_to(base) or Path(os.path.abspath(source)) != path:
            raise ValueError(f"Sheet must be a local project file without symlinks: {source}")
        if path.suffix != ".kicad_sch" or not path.is_file():
            raise ValueError(f"Missing local KiCad sheet: {path}")
        if path in active:
            raise ValueError(f"Cyclic sheet reference at {path}")
        if path in files:
            return
        active.add(path)
        files[path] = path.relative_to(base).as_posix()
        data = sexpr(path.read_text(encoding="utf-8"))
        if not data or data[0] != "kicad_sch":
            raise ValueError(f"Invalid KiCad sheet {path}")
        for sheet in kids(data, "sheet"):
            fields = [p[2] for p in kids(sheet, "property") if str(p[1]).replace(" ", "").casefold() == "sheetfile"]
            if len(fields) != 1 or not isinstance(fields[0], str):
                raise ValueError(f"Expected a single sheet file reference in {path}")
            link = fields[0]
            filename = Path(link)
            if filename.is_absolute() or "\\" in link or "$" in link or ":" in link:
                raise ValueError(f"Use relative sheet filenames in {path}: {link}")
            visit(path.parent / filename)
        active.remove(path)

    visit(schematic)
    return files

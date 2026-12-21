#!/usr/bin/env python3
"""Copy shared files into the skills that use them; --check reports copies that differ.

A skill is self-contained (it may be installed alone), so shared code is copied, not imported.
Edit the source in shared/, then run this script.

  python3 tools/sync_shared.py           # write the copies
  python3 tools/sync_shared.py --check   # exit 1 if a copy differs from its source (CI)
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = {  # source in shared/ -> copies, relative to the repository root
    "digikey.py": ["skills/kicad-footprint-create/scripts/digikey.py",
                   "skills/kicad-symbol-create/scripts/digikey.py"],
    "lcsc.py": ["skills/kicad-footprint-create/scripts/lcsc.py",
                "skills/kicad-symbol-create/scripts/lcsc.py"],
    "klt.py": ["skills/kicad-footprint-create/scripts/klt.py",
               "skills/kicad-symbol-create/scripts/klt.py"],
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only compare, write nothing")
    a = ap.parse_args()
    stale = []
    for src, copies in SHARED.items():
        data = (ROOT / "shared" / src).read_bytes()
        for c in copies:
            dst = ROOT / c
            if dst.exists() and dst.read_bytes() == data:
                continue
            if a.check:
                stale.append(c)
            else:
                dst.write_bytes(data)
                print(f"wrote {c}")
    if stale:
        print("differs from shared/: " + ", ".join(stale)
              + "\nedit shared/ and run: python3 tools/sync_shared.py", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

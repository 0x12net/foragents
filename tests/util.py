"""Load skill scripts as modules (they are not a package)."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load(skill, script):
    path = ROOT / "skills" / skill / "scripts" / f"{script}.py"
    sys.path.insert(0, str(path.parent))  # scripts import their neighbours (klt)
    spec = importlib.util.spec_from_file_location(f"{skill}_{script}".replace("-", "_"), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def require_klt(ready):
    """skipUnless, except in CI (FORAGENTS_REQUIRE_KLT=1), where missing tools are a failure."""
    import os
    import unittest
    if not ready and os.environ.get("FORAGENTS_REQUIRE_KLT"):
        raise RuntimeError("kicad-library-tools not set up, but FORAGENTS_REQUIRE_KLT is set")
    return unittest.skipUnless(ready, "kicad-library-tools not set up (klt.py setup --yes)")

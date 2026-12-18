"""Offline modules can also start via python -m outside the API venv."""

import sys


def _admit_module():
    if not sys.argv:
        return
    from pathlib import Path
    if sys.argv[0] == "-m":
        name = sys.orig_argv[-len(sys.argv)]
        if not name.startswith(("scripts.research.", "research.")):
            return
    elif Path(sys.argv[0]).resolve().parent != Path(__file__).resolve().parent:
        return
    import runpy

    runpy.run_path(str(Path(__file__).resolve().parents[1] / "run_research.py"))["admit_direct"]()


_admit_module()

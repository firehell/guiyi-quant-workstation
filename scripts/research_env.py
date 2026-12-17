"""Opt in this checkout's development API venv to direct offline-study admission."""

import argparse
import os
from pathlib import Path
import sys
import sysconfig
import tempfile


ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / "services/quant-api/.venv"
NAME = "guiyi_offline_research.pth"


def contents():
    # CPython executes .pth imports before the target script (including -m).
    # Avoid importing project code for API, test, interpreter and service starts.
    research = str(ROOT / "scripts/research")
    # The error handler lives in the venv, so even switching to a checkout
    # without the launcher cannot cause site to ignore an import error.
    launcher = ROOT / "scripts/run_research.py"
    guarded = f"""try:
    import runpy
    runpy.run_path({str(launcher)!r})['admit_direct']()
except (Exception, KeyboardInterrupt) as error:
    message = 'RESEARCH_ADMISSION_FAILED'
    if isinstance(error, ValueError) and str(error).startswith('RESEARCH_'):
        message = str(error)
    print(message, file=sys.stderr, flush=True)
    os._exit(2)
"""
    return (
        f"import sys, os; _gq_dir = {research!r}; "
        "_gq_arg = sys.argv[0] if sys.argv else ''; "
        "_gq_mod = sys.orig_argv[-len(sys.argv)] if _gq_arg == '-m' else ''; "
        f"sys.prefix == {str(VENV)!r} and ("
        "(_gq_arg.endswith('.py') and os.path.dirname(os.path.realpath(_gq_arg)) == _gq_dir) or "
        "(_gq_mod.startswith(('scripts.research.', 'research.')) or (_gq_mod.isidentifier() and "
        "os.path.isfile(os.path.join(_gq_dir, _gq_mod + '.py'))))) and "
        f"exec({guarded!r})\n"
    ).encode()


def configure(action):
    directory = Path(sysconfig.get_path("purelib"))
    if (Path(sys.prefix) != VENV or sys.prefix == sys.base_prefix or not (VENV / "pyvenv.cfg").is_file()
            or not directory.is_relative_to(VENV) or directory.resolve() != directory
            or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o022):
        raise ValueError("RESEARCH_DEV_VENV_REQUIRED")
    if action == "install" and (os.environ.get("GUIYI_RUNTIME_COMMIT")
                                or any(part.startswith("release-") for part in ROOT.parts)):
        raise ValueError("RESEARCH_DEV_VENV_REQUIRED")
    target = directory / NAME
    raw = contents()
    if target.is_symlink():
        raise ValueError("RESEARCH_GUARD_CONFLICT")
    if action != "remove" and not (ROOT / "scripts/run_research.py").is_file():
        raise ValueError("RESEARCH_LAUNCHER_MISSING")
    if target.exists():
        if not target.is_file() or target.read_bytes() != raw:
            raise ValueError("RESEARCH_GUARD_CONFLICT")
        if action == "remove":
            target.unlink()
            return "removed"
        return "installed"
    if action != "install":
        return "absent"
    with tempfile.NamedTemporaryFile(dir=directory) as tmp:
        tmp.write(raw)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, target)
    return "installed"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "status", "remove"))
    args = parser.parse_args()
    try:
        print(configure(args.action))
    except (OSError, ValueError) as exc:
        sys.exit(str(exc) if isinstance(exc, ValueError) else "RESEARCH_GUARD_CONFIG_FAILED")

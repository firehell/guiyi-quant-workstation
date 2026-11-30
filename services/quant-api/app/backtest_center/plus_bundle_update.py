"""Stage, verify and publish the daily Plus bundle increment on macOS."""

from collections.abc import Callable
import ctypes
from datetime import date, datetime
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
from tempfile import mkdtemp
from time import monotonic, sleep

from .errors import BacktestError
from .plus_bundle_access import bundle_access
from .store import RunStore
from .worker import Settings, _ENV, _stop

_READBACK = Path(__file__).with_name("plus_bundle_readback.py")
_BACKUP = ".guiyi-plus-previous"
_SDK_TIMEOUT = 900
_DRAIN_TIMEOUT = 900
_LOG = logging.getLogger(__name__)


def _directory(path: Path) -> os.stat_result:
    info = path.lstat()
    if path.resolve() != path or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise BacktestError("PLUS_BUNDLE_PATH_INVALID")
    return info


def _validate_tree(root: Path) -> None:
    """A staged SDK writer must never reach a file outside its clone."""
    _directory(root)

    def raise_walk_error(exc):
        raise exc

    for directory, dirs, files in os.walk(root, onerror=raise_walk_error):
        for name in dirs + files:
            info = (Path(directory) / name).lstat()
            if info.st_uid != os.getuid() or not (
                stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            ):
                raise BacktestError("PLUS_BUNDLE_TREE_INVALID")


def _exchange(left: Path, right: Path) -> None:
    if sys.platform != "darwin":
        raise BacktestError("PLUS_BUNDLE_ATOMIC_SWAP_UNAVAILABLE")
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(os.fsencode(left), os.fsencode(right), 0x00000002) != 0:  # RENAME_SWAP
        raise BacktestError("PLUS_BUNDLE_ATOMIC_SWAP_FAILED")


def _clone(bundle: Path, stage: Path) -> None:
    _validate_tree(bundle)
    subprocess.run(
        ["/bin/cp", "-cR", str(bundle), str(stage)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        check=True, timeout=180,
    )
    _validate_tree(stage)


def _sdk(sdk: Path, stage: Path, contracts: tuple[str, ...], env: dict[str, str]) -> None:
    argv = [str(sdk), "update-data", "-d", str(stage), "--base", "-c", "1"]
    for contract in contracts:
        argv.extend(("--minbar", contract))
    process = subprocess.Popen(
        argv, env=env, cwd=stage, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        if process.wait(timeout=_SDK_TIMEOUT) != 0:
            raise BacktestError("PLUS_BUNDLE_DOWNLOAD_FAILED")
    except subprocess.TimeoutExpired:
        raise BacktestError("PLUS_BUNDLE_DOWNLOAD_TIMEOUT") from None
    finally:
        _stop(process)


def _readback(python: Path, bundle: Path, day: date, targets: dict[str, tuple[datetime, ...]]) -> dict:
    request = {
        "day": day.isoformat(),
        "targets": {contract: [end.isoformat() for end in ends] for contract, ends in targets.items()},
    }
    run = subprocess.run(
        [str(python), "-I", "-B", str(_READBACK), str(bundle)],
        input=json.dumps(request), text=True, capture_output=True, check=True, timeout=60,
    )
    result = json.loads(run.stdout)
    expected = {contract: len(ends) for contract, ends in targets.items()}
    if result == expected:
        return result
    code = result.get("error") if isinstance(result, dict) else None
    if (isinstance(code, str) and code.startswith("PLUS_") and code.isascii()
            and code.replace("_", "").isalnum() and len(code) <= 80):
        raise BacktestError(code)
    raise BacktestError("PLUS_BUNDLE_READBACK_FAILED")


def _active_runs(store: Path) -> bool:
    try:
        return RunStore.open_reader(store).has_active_runs()
    except FileNotFoundError:
        return False


def _publish(settings: Settings, bundle: Path, staged: Path, source_inode: int,
             recheck_targets: Callable[[], None]) -> None:
    deadline = monotonic() + _DRAIN_TIMEOUT
    while True:
        try:
            with bundle_access(bundle, exclusive=True):
                if not _active_runs(settings.path):
                    recheck_targets()
                    if _directory(bundle).st_ino != source_inode:
                        raise BacktestError("PLUS_BUNDLE_CHANGED_BEFORE_PUBLICATION")
                    _exchange(bundle, staged)
                    return
        except BacktestError as exc:
            if exc.code != "PLUS_BUNDLE_BUSY":
                raise
        if monotonic() >= deadline:
            raise BacktestError("PLUS_BUNDLE_BUSY")
        sleep(0.25)


def update_bundle(settings: Settings, day: date, targets: dict[str, tuple[datetime, ...]], *,
                  license_value: str, recheck_targets: Callable[[], None]) -> dict:
    """A failed download/readback leaves the live bundle untouched."""
    bundle, python = settings.bundle_path(), settings.python
    if (bundle is None or bundle.name != "bundle" or not bundle.is_absolute()
            or not bundle.is_dir() or not targets):
        raise BacktestError("PLUS_LOCAL_BUNDLE_MISSING")
    if python is None or not python.is_absolute() or not os.access(python, os.X_OK):
        raise BacktestError("PLUS_PYTHON_UNAVAILABLE")
    sdk = python.with_name("rqsdk")
    if not sdk.is_file() or not os.access(sdk, os.X_OK) or not license_value:
        raise BacktestError("PLUS_UPDATE_ENVIRONMENT_UNAVAILABLE")
    if sys.platform != "darwin" or not shutil.rmtree.avoids_symlink_attacks:
        raise BacktestError("PLUS_BUNDLE_ATOMIC_SWAP_UNAVAILABLE")
    env = {name: os.environ[name] for name in _ENV if name in os.environ}
    env.update(PATH=f"{python.parent}:{os.defpath}", RQSDK_LICENSE=license_value, RQDATAC_CONF=license_value)
    backup = bundle.with_name(_BACKUP)
    with bundle_access(bundle, exclusive=True, maintenance=True):
        current = _directory(bundle)
        try:
            counts = _readback(python, bundle, day, targets)
        except BacktestError as exc:
            if exc.code not in {
                "PLUS_EXECUTION_MINUTES_MISSING", "PLUS_PHYSICAL_DAILY_FACTS_MISSING",
                "PLUS_EXECUTION_MINUTE_COVERAGE_MISSING", "PLUS_TRADING_CALENDAR_COVERAGE_MISSING",
            }:
                raise
        else:
            return {"minute_counts": counts, "changed": False}
        if os.path.lexists(backup):
            _directory(backup)
        stage = Path(mkdtemp(prefix=".guiyi-plus-stage-", dir=bundle.parent))
        staged = stage / "bundle"
        retained = False
        try:
            _clone(bundle, staged)
            _sdk(sdk, stage, tuple(sorted(targets)), env)
            _validate_tree(staged)
            counts = _readback(python, staged, day, targets)
            _publish(settings, bundle, staged, current.st_ino, recheck_targets)
            # Until this succeeds the staged location holds the previous live bundle.
            try:
                if os.path.lexists(backup):
                    _exchange(staged, backup)
                else:
                    staged.rename(backup)
                retained = True
            except (OSError, BacktestError):
                pass
            return {"minute_counts": counts, "changed": True, "rollback_at_expected_path": retained,
                    **({} if retained else {"rollback_directory": stage.name})}
        finally:
            # Exchange is atomic but a signal can arrive before its caller returns.
            # The previous live inode is the rollback copy wherever it now resides.
            try:
                staged_inode = staged.lstat().st_ino
            except FileNotFoundError:
                staged_inode = None
            if staged_inode != current.st_ino:
                try:
                    shutil.rmtree(stage)
                except OSError:
                    _LOG.warning("PLUS_BUNDLE_STAGE_CLEANUP_FAILED")


def update_failure(exc: Exception) -> str:
    if isinstance(exc, BacktestError):
        return exc.code
    if isinstance(exc, (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError)):
        return "PLUS_BUNDLE_UPDATE_UNAVAILABLE"
    return "PLUS_BUNDLE_UPDATE_FAILED"

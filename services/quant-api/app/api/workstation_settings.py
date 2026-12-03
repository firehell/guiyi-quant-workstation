"""Private configuration of the supervised workstation API and its Plus child."""
from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
import hashlib
import json
import os
from pathlib import Path
import re

from app.core.env import PROJECT_ROOT
from app.runtime_bindings import _pairs, resolve_service_binding
from app.runtime_handover import _write, deployment_lock, runtime_directory
from app.runtime_identity import file_snapshot


PLUS_PATHS = frozenset({
    "GUIYI_BACKTEST_PLUS_PYTHON", "GUIYI_BACKTEST_PLUS_BUNDLE", "GUIYI_BACKTEST_PLUS_COST_PROFILE",
})
PLUS = PLUS_PATHS | {"RQSDK_LICENSE"}
RANK1_DIRECTORY = "GUIYI_BACKTEST_RANK1_REPLAY_DIR"
RANK1_DIGEST = "GUIYI_BACKTEST_RANK1_REPLAY_SHA256"
RANK1_REPLAY = {RANK1_DIRECTORY, RANK1_DIGEST}
READER = "GUIYI_SIMULATION_READER_DSN"
ARCHIVE_READER = "GUIYI_NEWOW_BACKTEST_READ_DSN"
READERS = {READER, ARCHIVE_READER}
API_PROFILE_KEYS = PLUS | {READER} | RANK1_REPLAY
PROFILE = "workstation-api.json"
ARCHIVE_PROFILE = "workstation-newow-archive.json"
RESEARCH_PROFILE = "workstation-research.json"
RESEARCH_WORKER_PATHS = {"GUIYI_RESEARCH_WORKER_ROOT", "GUIYI_RESEARCH_WORKER_PYTHON"}
RESEARCH_MODEL_PATHS = {"GUIYI_RESEARCH_LLAMA", "GUIYI_RESEARCH_GGUF"}
RESEARCH_MODEL_DIGESTS = {name + "_SHA256" for name in RESEARCH_MODEL_PATHS}
RESEARCH_MODEL = RESEARCH_MODEL_PATHS | RESEARCH_MODEL_DIGESTS


def profile(path, *, allowed=API_PROFILE_KEYS | {ARCHIVE_READER}, research=False):
    """Only a current-user 0600 file under a real private directory is accepted."""
    try:
        raw = file_snapshot(path, private=True, limit=65536)[0]
        values = json.loads(raw, object_pairs_hook=_pairs)
        allowed = RESEARCH_WORKER_PATHS | RESEARCH_MODEL if research else allowed
        paths = RESEARCH_WORKER_PATHS | RESEARCH_MODEL_PATHS if research else PLUS_PATHS | {RANK1_DIRECTORY}
        groups = (RESEARCH_WORKER_PATHS, RESEARCH_MODEL) if research else (PLUS, RANK1_REPLAY)
        digests = RESEARCH_MODEL_DIGESTS if research else {RANK1_DIGEST}
        if (not isinstance(values, dict) or not values or values.keys() - allowed
                or any(values.keys() & group and not group <= values.keys() for group in groups)
                or any(not isinstance(v, str) or not v.strip() or any(ord(c) < 32 for c in v)
                       for v in values.values())
                or any(not Path(values[k]).is_absolute() or ".." in Path(values[k]).parts
                       for k in values.keys() & paths)
                or any(not re.fullmatch(r"[a-f0-9]{64}", values[k]) for k in values.keys() & digests)):
            raise ValueError
        return values, hashlib.sha256(raw).hexdigest()
    except (ValueError, OSError, RecursionError):
        raise ValueError("WORKSTATION_API_PROFILE_INVALID") from None


def api_profile(directory, *, include_archive=True):
    values, checksum = profile(directory / PROFILE, allowed=API_PROFILE_KEYS)
    archive = directory / ARCHIVE_PROFILE
    if include_archive and os.path.lexists(archive):
        reader, archive_checksum = profile(archive, allowed={ARCHIVE_READER})
        return values | reader, hashlib.sha256(f"{checksum}:{archive_checksum}".encode()).hexdigest()
    return values, checksum


def configured_environment():
    if os.environ.get("GUIYI_RUNTIME_HANDOVER_ENABLED") != "1":
        return {}
    directory = runtime_directory()
    research = directory / RESEARCH_PROFILE
    if not any(os.path.lexists(directory / name) for name in (PROFILE, ARCHIVE_PROFILE, RESEARCH_PROFILE)):
        if ARCHIVE_READER in os.environ:
            raise ValueError("WORKSTATION_API_PROFILE_ENV_CONFLICT")
        return {}
    binding = resolve_service_binding("api")
    if (not binding or not binding.enabled or binding.root != str(PROJECT_ROOT)
            or any(os.environ.get(k) != v for k, v in {
                "GUIYI_PROJECT_ROOT": binding.root, "GUIYI_RUNTIME_COMMIT": binding.commit,
                "GUIYI_RUNTIME_TAG": binding.tag, "GUIYI_RUNTIME_GENERATION": str(binding.generation),
            }.items())):
        raise ValueError("WORKSTATION_API_PROFILE_OWNER_MISMATCH")
    has_api_profile = any(os.path.lexists(directory / name) for name in (PROFILE, ARCHIVE_PROFILE))
    values = api_profile(directory)[0] if has_api_profile else {}
    if os.path.lexists(research):
        values.update(profile(research, research=True)[0])
    if ((ARCHIVE_READER in os.environ and ARCHIVE_READER not in values)
            or any(k in os.environ and os.environ[k] != v for k, v in values.items())):
        raise ValueError("WORKSTATION_API_PROFILE_ENV_CONFLICT")
    return values


@asynccontextmanager
async def api_lifespan(app):
    from app.api.backtest_center import workstation_lifespan

    values = configured_environment()
    added = values.keys() - os.environ.keys()
    try:
        os.environ.update(values)
        async with workstation_lifespan(app):
            yield
    finally:
        for name in added:
            os.environ.pop(name, None)


def install(source, directory, *, research=False):
    incoming, _ = profile(source, research=research)
    archive = ARCHIVE_READER in incoming
    allowed = {ARCHIVE_READER} if archive else API_PROFILE_KEYS
    if not research and incoming.keys() - allowed:
        raise ValueError("WORKSTATION_API_PROFILE_INVALID")
    name = RESEARCH_PROFILE if research else ARCHIVE_PROFILE if archive else PROFILE
    target = directory / name
    with deployment_lock(runtime_dir=directory):
        if archive:
            api_profile(directory, include_archive=False)
        existing = profile(target, allowed=allowed, research=research)[0] if os.path.lexists(target) else {}
        if any(existing[k] != incoming[k] for k in existing.keys() & incoming.keys()):
            raise ValueError("WORKSTATION_API_PROFILE_CONFLICT")
        desired = {**existing, **incoming}
        if research:
            if RESEARCH_WORKER_PATHS <= desired.keys():
                worker_root = Path(desired["GUIYI_RESEARCH_WORKER_ROOT"])
                worker_python = Path(desired["GUIYI_RESEARCH_WORKER_PYTHON"])
                if not (worker_root / "calculate_job.py").is_file() or not worker_python.is_file() or not os.access(worker_python, os.X_OK):
                    raise ValueError("WORKSTATION_RESEARCH_WORKER_UNAVAILABLE")
            for key in desired.keys() & RESEARCH_MODEL_PATHS:
                with Path(desired[key]).open("rb") as handle:
                    if hashlib.file_digest(handle, "sha256").hexdigest() != desired[key + "_SHA256"]:
                        raise ValueError("WORKSTATION_RESEARCH_ASSET_MISMATCH")
            if "GUIYI_RESEARCH_LLAMA" in desired and not os.access(desired["GUIYI_RESEARCH_LLAMA"], os.X_OK):
                raise ValueError("WORKSTATION_RESEARCH_RUNNER_UNAVAILABLE")
        encoded = json.dumps(desired, sort_keys=True, separators=(",", ":")).encode()
        if len(encoded) > 65536:
            raise ValueError("WORKSTATION_API_PROFILE_INVALID")
        if desired != existing:
            _write(target, desired)
        installed, checksum = profile(target, allowed=allowed, research=research)
        if installed != desired:
            raise ValueError("WORKSTATION_API_PROFILE_DRIFT")
        return checksum


def main(argv=None):
    parser = argparse.ArgumentParser()
    modes = parser.add_subparsers(dest="operation", required=True)
    modes.add_parser("install").add_argument("--source", type=Path, required=True)
    modes.add_parser("install-research").add_argument("--source", type=Path, required=True)
    modes.add_parser("read")
    args = parser.parse_args(argv)
    try:
        directory = runtime_directory()
        if args.operation == "install-research":
            checksum = install(args.source, directory, research=True)
            print(json.dumps({"sha256": checksum, "research_profile": True}))
            return 0
        if args.operation == "install":
            install(args.source, directory)
        values, checksum = api_profile(directory)
        print(json.dumps({"sha256": checksum, "backtest": PLUS <= values.keys(),
                          "simulation_reader": READER in values, "newow_archive_reader": ARCHIVE_READER in values}))
    except (ValueError, OSError, RuntimeError):
        print('{"status":"blocked","code":"WORKSTATION_API_PROFILE_UNAVAILABLE_OR_CONFLICT"}')
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Validate a Market Foundation candidate without starting a service."""

import hashlib
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib


ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "services/market-foundation"
API_SOURCE = ROOT / "services/quant-api"
ENVIRONMENT = PROJECT / ".venv"


def git(*arguments: str) -> str:
    return subprocess.run(
        ["/usr/bin/git", "-c", "core.fsmonitor=false", "-C", str(ROOT), *arguments],
        capture_output=True, check=True, text=True,
    ).stdout.strip()


def verify_source(commit: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or git("rev-parse", "HEAD") != commit:
        raise ValueError("MARKET_BUILD_COMMIT_MISMATCH")
    if git("status", "--porcelain", "--untracked-files=all"):
        raise ValueError("MARKET_BUILD_WORKTREE_DIRTY")
    for path in (PROJECT, API_SOURCE, API_SOURCE / "app", PROJECT / "uv.lock"):
        if path.resolve(strict=True) != path:
            raise ValueError("MARKET_BUILD_PATH_INVALID")


def prepare(commit: str) -> None:
    verify_source(commit)
    sys.path.insert(0, str(API_SOURCE))
    from app.runtime_bindings import read_bindings

    registry = read_bindings()
    if registry is not None:
        for binding in registry.services.values():
            active = Path(binding.root)
            if ROOT.is_relative_to(active) or active.is_relative_to(ROOT):
                raise ValueError("MARKET_BUILD_ACTIVE_RELEASE")
    if os.path.lexists(ENVIRONMENT):
        raise ValueError("MARKET_BUILD_ENVIRONMENT_EXISTS")


def refuse_connections(event: str, _arguments: tuple) -> None:
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise RuntimeError("MARKET_BUILD_NETWORK_FORBIDDEN")


def smoke(commit: str) -> None:
    verify_source(commit)
    if (not sys.flags.isolated or Path(sys.prefix).resolve() != ENVIRONMENT
            or ENVIRONMENT.resolve(strict=True) != ENVIRONMENT):
        raise ValueError("MARKET_BUILD_INTERPRETER_INVALID")
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    sys.addaudithook(refuse_connections)
    sys.path.insert(0, str(API_SOURCE))

    from app.core.env import PROJECT_ROOT
    from app.market_release_identity import MARKET_SERVICES
    from app.runtime_entry import _COMMANDS
    from vnpy.event import Event, EventEngine

    # Include imports deferred by the entrypoint until the first work cycle.
    for name in (
        "app.market_data.tick_runtime",
        "app.market_data.tick_rqdata_client",
        "app.market_data.contract_preparation_runtime",
        "app.market_data.late_provider_recovery",
        "app.market_data.weekly_audit",
        "app.backtest_center.plus_bundle_daily",
        "app.api.workstation_settings",
        "guiyi_quant",
        "rqdatac",
        "vnpy.event",
    ):
        module = importlib.import_module(name)
        expected_root = API_SOURCE if name.startswith("app.") else ENVIRONMENT
        if not Path(module.__file__).resolve().is_relative_to(expected_root):
            raise ValueError("MARKET_BUILD_IMPORT_ORIGIN_INVALID")
    commands = MARKET_SERVICES | {"weekly-audit-scheduled"}
    if PROJECT_ROOT != ROOT or not commands <= _COMMANDS.keys():
        raise ValueError("MARKET_BUILD_ENTRY_INVALID")
    EventEngine().put(Event("guiyi-market-build-smoke"))

    lock = (PROJECT / "uv.lock").read_bytes()
    dependencies = {
        package["name"]: package["version"]
        for package in tomllib.loads(lock.decode())["package"]
        if "version" in package and package["name"] != "guiyi-market-runtime"
    }
    if sys.platform not in {"win32", "emscripten"}:
        dependencies.pop("tzdata", None)
    for name in ("win-inet-pton", "colorama"):
        if sys.platform != "win32":
            dependencies.pop(name, None)
    dependencies["vnpy"] = "4.4.0"
    installed = {
        re.sub(r"[-_.]+", "-", item.metadata["Name"]).lower(): item.version
        for item in importlib.metadata.distributions()
    }
    if installed != dependencies:
        raise ValueError("MARKET_BUILD_DEPENDENCY_UNPROVEN")
    print(json.dumps({
        "commit": commit,
        "lock_sha256": hashlib.sha256(lock).hexdigest(),
        "headless_requirements_sha256": hashlib.sha256((PROJECT / "headless-requirements.txt").read_bytes()).hexdigest(),
        "services": sorted(commands),
    }, sort_keys=True))


if __name__ == "__main__":
    try:
        operation, commit = sys.argv[1:]
        {"prepare": prepare, "smoke": smoke}[operation](commit)
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        code = str(exc)
        sys.exit(code if re.fullmatch(r"[A-Z][A-Z0-9_]+", code) else "MARKET_BUILD_VALIDATION_FAILED")

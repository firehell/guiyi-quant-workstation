"""Validate a Market Foundation candidate without starting a service."""

import hashlib
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import tomllib
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "services/market-foundation"
API_SOURCE = ROOT / "services/quant-api"
ENVIRONMENT = PROJECT / ".venv"
BUILD_RECEIPT = ENVIRONMENT / "market-artifacts/build.json"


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


def prepare(commit: str, cache: str) -> None:
    verify_source(commit)
    sys.path.insert(0, str(API_SOURCE))
    from app.runtime_bindings import read_bindings

    authority_home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(strict=True)
    cache_root = (Path(cache) if cache else authority_home / ".cache/uv").resolve()
    registry = read_bindings(home=authority_home)
    if registry is not None:
        for binding in registry.services.values():
            active = Path(binding.root)
            if ROOT.is_relative_to(active) or active.is_relative_to(ROOT):
                raise ValueError("MARKET_BUILD_ACTIVE_RELEASE")
            if cache_root.is_relative_to(active) or active.is_relative_to(cache_root):
                raise ValueError("MARKET_BUILD_ACTIVE_CACHE")
    if cache_root.is_relative_to(ROOT) or ROOT.is_relative_to(cache_root):
        raise ValueError("MARKET_BUILD_CACHE_OVERLAP")
    if os.path.lexists(ENVIRONMENT):
        raise ValueError("MARKET_BUILD_ENVIRONMENT_EXISTS")
    print(cache_root)


def core_identity() -> tuple[str, str, Path]:
    expected, name = (PROJECT / "core-wheel.sha256").read_text().split()
    match = re.fullmatch(r"guiyi_quant_core-([0-9]+\.[0-9]+\.[0-9]+)-py3-none-any\.whl", name)
    if match is None or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("MARKET_BUILD_CORE_LOCK_INVALID")
    wheel = ENVIRONMENT / "market-artifacts" / name
    if wheel.resolve(strict=True) != wheel or hashlib.sha256(wheel.read_bytes()).hexdigest() != expected:
        raise ValueError("MARKET_BUILD_CORE_HASH_MISMATCH")
    return match[1], expected, wheel


def core(commit: str) -> None:
    verify_source(commit)
    _, digest, path = core_identity()
    print(f"guiyi-quant-core @ {path.as_uri()} --hash=sha256:{digest}")


def artifact_identity(commit: str) -> dict:
    _, core_digest, _ = core_identity()
    return {
        "commit": commit,
        "core_wheel_sha256": core_digest,
        "headless_requirements_sha256": hashlib.sha256((PROJECT / "headless-requirements.txt").read_bytes()).hexdigest(),
        "lock_sha256": hashlib.sha256((PROJECT / "uv.lock").read_bytes()).hexdigest(),
    }


def verify_interpreter() -> None:
    if (not sys.flags.isolated or Path(sys.prefix).resolve() != ENVIRONMENT
            or ENVIRONMENT.resolve(strict=True) != ENVIRONMENT):
        raise ValueError("MARKET_BUILD_INTERPRETER_INVALID")


def verify_installed_packages() -> None:
    lock = (PROJECT / "uv.lock").read_bytes()
    dependencies = {
        package["name"]: package["version"]
        for package in tomllib.loads(lock.decode())["package"]
        if "version" in package and package["name"] != "guiyi-market-runtime"
    }
    core_version, _, wheel = core_identity()
    dependencies["guiyi-quant-core"] = core_version
    dependencies["vnpy"] = "4.4.0"
    installed = {
        re.sub(r"[-_.]+", "-", item.metadata["Name"]).lower(): item.version
        for item in importlib.metadata.distributions()
        if Path(item.locate_file("")).resolve().is_relative_to(ENVIRONMENT)
    }
    project = tomllib.loads((PROJECT / "pyproject.toml").read_text())["project"]
    required = {re.split(r"[\[=]", entry, maxsplit=1)[0] for entry in project["dependencies"]}
    if not required | {"vnpy", "guiyi-quant-core"} <= installed.keys() or any(
        dependencies.get(name) != version for name, version in installed.items()
    ):
        raise ValueError("MARKET_BUILD_DEPENDENCY_UNPROVEN")
    distribution = importlib.metadata.distribution("guiyi-quant-core")
    with ZipFile(wheel) as artifact:
        for entry in artifact.infolist():
            if entry.is_dir() or not entry.filename.startswith("guiyi_quant/"):
                continue
            installed_path = Path(distribution.locate_file(entry.filename))
            if (not installed_path.resolve(strict=True).is_relative_to(ENVIRONMENT)
                    or installed_path.read_bytes() != artifact.read(entry)):
                raise ValueError("MARKET_BUILD_CORE_INSTALL_MISMATCH")


def refuse_connections(event: str, _arguments: tuple) -> None:
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise RuntimeError("MARKET_BUILD_NETWORK_FORBIDDEN")


def smoke(commit: str) -> None:
    verify_source(commit)
    verify_interpreter()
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

    verify_installed_packages()
    print(json.dumps({**artifact_identity(commit), "services": sorted(commands)}, sort_keys=True))


if __name__ == "__main__":
    try:
        operation, *args = sys.argv[1:]
        {"prepare": prepare, "core": core, "smoke": smoke}[operation](*args)
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        code = str(exc)
        sys.exit(code if re.fullmatch(r"[A-Z][A-Z0-9_]+", code) else "MARKET_BUILD_VALIDATION_FAILED")

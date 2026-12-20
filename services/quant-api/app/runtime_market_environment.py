"""Resolve Market process commands for current and pre-isolation release roots."""

from collections.abc import Iterable
from pathlib import Path
import subprocess

from app.market_release_identity import MARKET_SERVICES


MARKET_PROJECT = Path("services/market-foundation")
MARKET_LAUNCHER = MARKET_PROJECT / "launch.py"
MARKET_CORE_PACKAGE = MARKET_PROJECT / ".venv/lib/python3.13/site-packages/guiyi_quant"
_MARKET_PROCESS_NAMES = MARKET_SERVICES | {"weekly-audit-scheduled", "market-source-staged"}


def uses_market_environment(root: Path, service: str) -> bool:
    return service in _MARKET_PROCESS_NAMES and (root / MARKET_PROJECT / "uv.lock").is_file()


def service_python_command(root: Path, service: str, module: str, *arguments: str) -> list[str]:
    if uses_market_environment(root, service):
        return [str(root / MARKET_PROJECT / ".venv/bin/python"), "-IB",
                str(root / MARKET_LAUNCHER), module, *arguments]
    return [str(root / "services/quant-api/.venv/bin/python"), "-m", module, *arguments]


def verify_market_environments(bindings: Iterable) -> None:
    verified: set[tuple[Path, str]] = set()
    for binding in bindings:
        root = Path(binding.root)
        key = root, binding.commit
        if not binding.enabled or key in verified or not uses_market_environment(root, binding.service):
            continue
        try:
            subprocess.run(service_python_command(root, binding.service, "verify"), cwd=root,
                           env={"GUIYI_RUNTIME_COMMIT": binding.commit}, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=30, check=True)
        except (OSError, subprocess.SubprocessError):
            raise ValueError("MARKET_RELEASE_ENVIRONMENT_UNPROVEN") from None
        verified.add(key)


def inherited_market_source(root: Path, tag: str, commit: str) -> bool:
    """An unchanged component keeps its original tag. Processes use the exact new app tag."""
    from app.runtime_bindings import _git, _market_release_changes, _tracked
    from app.market_release_identity import MARKET_VERSION_PATH, declared_market_release_tag

    ref = f"refs/tags/{tag}"
    if (_git(root, "cat-file", "-t", ref) != "tag"
            or _git(root, "rev-parse", ref + "^{commit}") != commit
            or _git(root, "merge-base", commit, "HEAD") != commit
            or declared_market_release_tag(_git(root, "show", f"{commit}:{MARKET_VERSION_PATH}")) != tag
            or declared_market_release_tag(_git(root, "show", f"HEAD:{MARKET_VERSION_PATH}")) != tag):
        return False
    previous, current = _tracked(root, commit), _tracked(root)
    if any(previous.get(p) != current.get(p) for p in previous.keys() | current.keys()
           if p.startswith("packages/quant-core/")):
        return False
    return all(not any(_market_release_changes(name, previous, current)) for name in MARKET_SERVICES)

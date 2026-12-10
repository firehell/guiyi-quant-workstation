"""Exact per-service Runtime authority. No credentials or configuration are read."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import InitVar, asdict, dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from typing import Any

from app.market_release_identity import (
    MARKET_SERVICES, MARKET_VERSION_PATH, declared_market_release_tag, market_release_version, valid_release_tag,
)
from app.runtime_contracts import PLUS_BUNDLE_PEER_FILES, SERVICES

CONTRACTS = frozenset({"db", "live", "input", "formula", "reference", "launcher"})
_HISTORY_CAPABILITY = object()
_ALERT_PREDECESSOR_CAPABILITY = object()
RETIRED_ALERT_SERVICE = "alert"
ALERT_PREDECESSOR = ("v2.0.0", "980fcb1fe2e80fda5154f0140c04b005339133df")
_INVENTORY_GIT_READS = ContextVar("inventory_git_reads", default=None)


class RuntimeBindingError(ValueError):
    """Bounded error codes; never attach sensitive command output."""


class ServiceBindingRootUnavailable(RuntimeBindingError):
    """The selected declaration is well formed, but its absolute release root is absent."""


@dataclass(frozen=True)
class ServiceBinding:
    service: str
    root: str
    tag: str
    commit: str
    generation: int
    enabled: bool
    contracts: dict[str, str]
    launchd_label: str | None = None
    _history: InitVar[object | None] = None

    @property
    def label(self) -> str:
        return self.launchd_label or f"com.guiyi.quant-{self.service}"

    def __post_init__(self, _history=None) -> None:
        try:
            historical = _history is _HISTORY_CAPABILITY
            predecessor = (
                _history is _ALERT_PREDECESSOR_CAPABILITY
                and self.service == RETIRED_ALERT_SERVICE
                and (self.tag, self.commit) == ALERT_PREDECESSOR
                and self.enabled is True
            )
            if _history is not None and not (historical or predecessor):
                raise ValueError
            path = Path(self.root)
            if (self.service not in SERVICES and not (
                    self.service == RETIRED_ALERT_SERVICE and (historical or predecessor)
                ) or not path.is_absolute()
                    or (self.launchd_label is not None and (not isinstance(self.launchd_label, str)
                        or re.fullmatch(rf"com\.guiyi\.quant-{re.escape(self.service)}-candidate-[0-9a-f]{{32}}", self.launchd_label) is None))
                    or path != path.resolve(strict=not historical)
                    or (not historical and not path.is_dir())
                    or not valid_release_tag(self.tag)
                    or (market_release_version(self.tag) is not None and self.service not in MARKET_SERVICES)
                    or re.fullmatch(r"[0-9a-f]{40}", self.commit) is None
                    or type(self.generation) is not int or self.generation < 1
                    or type(self.enabled) is not bool or self.contracts.keys() != CONTRACTS
                    or any(re.fullmatch(r"[0-9a-f]{64}", value) is None for value in self.contracts.values())):
                raise ValueError
        except (OSError, TypeError, ValueError):
            raise RuntimeBindingError("INVALID_SERVICE_BINDING") from None


def _verify_archived_binding(root, tag, commit, directory=None):
    from app.core.env import PROJECT_ROOT
    from app.runtime_retirement import verify_historical_release

    directory = directory or Path.home() / "Library/Application Support/GuiyiQuant"
    verify_historical_release(directory, PROJECT_ROOT, Path(root), tag, commit)


def historical_binding(value, *, directory=None, verifier=None):
    """Only explicit history readers may obtain a retired identity.

    The InitVar never persists. write_bindings revalidates without it and thus
    cannot install a retired identity, even if handed this audited object.
    """
    try:
        if Path(value["root"]).is_dir():
            capability = _HISTORY_CAPABILITY if value["service"] == RETIRED_ALERT_SERVICE else None
            result = ServiceBinding(**value, _history=capability)
            if verifier is not None:
                verifier(result.root, result.tag, result.commit, directory)
            return result
        result = ServiceBinding(**value, _history=_HISTORY_CAPABILITY)
        (verifier or _verify_archived_binding)(result.root, result.tag, result.commit, directory)
        return result
    except (OSError, TypeError, ValueError):
        raise RuntimeBindingError("INVALID_SERVICE_BINDING") from None


@dataclass(frozen=True)
class BindingRegistry:
    schema_version: int
    services: dict[str, ServiceBinding]
    _history: InitVar[object | None] = None

    def __post_init__(self, _history=None) -> None:
        allowed = SERVICES
        if _history in (_HISTORY_CAPABILITY, _ALERT_PREDECESSOR_CAPABILITY):
            allowed = allowed | {RETIRED_ALERT_SERVICE}
        if (type(self.schema_version) is not int or self.schema_version != 1
                or not self.services or self.services.keys() - allowed
                or any(key != value.service for key, value in self.services.items())):
            raise RuntimeBindingError("INVALID_BINDING_REGISTRY")


def registry_path(home: Path | None = None) -> Path:
    return (Path.home() if home is None else home) / "Library/Application Support/GuiyiQuant/service-bindings.json"



def authorized_program_arguments(binding: ServiceBinding, home: Path) -> tuple[str, ...]:
    launcher = str(home / "Library/Application Support/GuiyiQuant/run-local-service.sh")
    if binding.launchd_label is not None:
        request = binding.launchd_label.rsplit("-candidate-", 1)[1]
        return ("/bin/bash", launcher, "handover-candidate", binding.service, request, str(binding.generation))
    service_argument = "weekly-audit-scheduled" if binding.service == "weekly-audit" else binding.service
    return ("/bin/bash", launcher, service_argument)

def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _read(path: Path) -> bytes | None:
    try:
        if path.parent.exists():
            parent_info = path.parent.lstat()
            if (path.parent != path.parent.resolve(strict=True)
                    or not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != os.getuid()
                    or parent_info.st_mode & 0o022):
                raise RuntimeBindingError("INVALID_REGISTRY_DIRECTORY")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        # A dangling symlink is present and invalid, not a first installation.
        if os.path.lexists(path):
            raise RuntimeBindingError("INVALID_BINDING_REGISTRY") from None
        return None
    except OSError:
        raise RuntimeBindingError("INVALID_BINDING_REGISTRY") from None
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or stat.S_IMODE(before.st_mode) != 0o600
                or before.st_uid != os.getuid() or before.st_nlink != 1 or before.st_size > 1024 * 1024):
            raise ValueError
        content = os.read(fd, 1024 * 1024 + 1)
        after = os.stat(path, follow_symlinks=False)
        def identity(item):
            return (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if (identity(before) != identity(os.fstat(fd)) or identity(before) != identity(after) or len(content) != before.st_size):
            raise ValueError
        return content
    except (OSError, ValueError):
        raise RuntimeBindingError("INVALID_BINDING_REGISTRY") from None
    finally:
        os.close(fd)


def _parse_bindings(content: bytes | None, *, inventory=False, alert_predecessor=False) -> BindingRegistry | None:
    if content is None:
        return None
    try:
        payload = json.loads(content, object_pairs_hook=_pairs)
        if payload.keys() != {"schema_version", "services"}:
            raise ValueError
        if any("_history" in row for row in payload["services"].values()):
            raise ValueError
        capability = _HISTORY_CAPABILITY if inventory else (
            _ALERT_PREDECESSOR_CAPABILITY if alert_predecessor else None
        )
        return BindingRegistry(payload["schema_version"], {
            key: ServiceBinding(
                **value, _history=capability if inventory or key == RETIRED_ALERT_SERVICE else None
            )
            for key, value in payload["services"].items()
        }, _history=capability)
    except (KeyError, AttributeError, TypeError, ValueError):
        raise RuntimeBindingError("INVALID_BINDING_REGISTRY") from None


def read_bindings(*, home: Path | None = None, services=None) -> BindingRegistry | None:
    content = _read(registry_path(home))
    if services is None:
        return _parse_bindings(content)
    inventory = _parse_bindings(content, inventory=True)
    if inventory is None:
        return None
    wanted = frozenset(services)
    if not wanted or not wanted <= inventory.services.keys():
        raise RuntimeBindingError("SERVICE_BINDING_MISSING")
    return BindingRegistry(1, {name: ServiceBinding(**asdict(inventory.services[name])) for name in wanted})


def market_start_preimage(*, home: Path | None = None) -> tuple[BindingRegistry | None, str | None, bytes | None]:
    """Inventory superseded declarations for a fresh Market start, without activating their roots."""
    raw = _read(registry_path(home))
    return _parse_bindings(raw, inventory=True), hashlib.sha256(raw).hexdigest() if raw is not None else None, raw


def alert_retirement_preimage(*, home: Path | None = None):
    """Read existing declarations without granting a retired service launch authority."""
    raw = _read(registry_path(home))
    inventory = _parse_bindings(raw, alert_predecessor=True)
    return inventory, hashlib.sha256(raw).hexdigest() if raw is not None else None, raw


def write_alert_retirement_bindings(registry, *, home=None, expected_sha256, before_write=None, cold_cutover=False):
    """Drop the retired identity through the ordinary compare-and-swap lock."""
    def previous_digest(*, home):
        old, digest, _ = alert_retirement_preimage(home=home)
        from app.runtime_cohort import cold_retirement_predecessor, retirement_predecessor

        predecessor = cold_retirement_predecessor if cold_cutover else retirement_predecessor
        if (old is None or not predecessor(old.services)
                or old.services.keys() - {RETIRED_ALERT_SERVICE} != registry.services.keys()):
            raise RuntimeBindingError("ALERT_RETIREMENT_TOPOLOGY_DRIFT")
        if before_write is not None:
            before_write()
        return digest

    return _write_bindings(registry, home, expected_sha256, previous_digest)


def bindings_sha256(*, home: Path | None = None) -> str | None:
    read_bindings(home=home)  # A malformed registry never becomes an accepted CAS preimage.
    content = _read(registry_path(home))
    return hashlib.sha256(content).hexdigest() if content is not None else None


def write_bindings(registry: BindingRegistry, *, home: Path | None = None,
                   expected_sha256: str | None) -> str:
    """Atomically replace one validated authority, serialized under a stable flock."""
    return _write_bindings(registry, home, expected_sha256, bindings_sha256)


def write_market_start_bindings(registry: BindingRegistry, *, home: Path | None = None,
                                expected_sha256: str | None) -> str:
    """Accept a superseded inventory only as the CAS preimage of a live, validated replacement."""
    def current_digest(*, home):
        inventory, digest, _raw = market_start_preimage(home=home)
        retired = inventory.services.get(RETIRED_ALERT_SERVICE) if inventory else None
        if retired is not None and retired.enabled:
            raise RuntimeBindingError("ALERT_RETIREMENT_COHORT_REQUIRED")
        return digest

    return _write_bindings(registry, home, expected_sha256, current_digest)


def write_workstation_pair(bindings: dict[str, ServiceBinding], *, expected_sha256: str, home=None) -> str:
    """CAS two strictly live identities while preserving each other inventory row."""
    if set(bindings) != {"api", "web"}:
        raise RuntimeBindingError("WORKSTATION_PAIR_INVALID")
    return _write_selected_services(bindings, expected_sha256, home)


MARKET_RECOVERY_SERVICES = frozenset({
    "api", "web", "live", "market-feed", "after-market", "late-provider-recovery", "reference-worker"
})


def write_recovered_market(bindings, *, expected_sha256, home=None):
    if bindings.keys() != MARKET_RECOVERY_SERVICES:
        raise RuntimeBindingError("MARKET_RECOVERY_SCOPE_INVALID")
    return _write_selected_services(bindings, expected_sha256, home)


def _write_selected_services(bindings, expected_sha256, home):
    def checked_preimage(*, home):
        previous, digest, _ = market_start_preimage(home=home)
        if previous is None or digest != expected_sha256:
            raise RuntimeBindingError("REGISTRY_DRIFT")
        return previous
    old = checked_preimage(home=home)
    target = BindingRegistry(1, {**old.services, **bindings})
    def validate_locked(*, home):
        current = checked_preimage(home=home)
        if not all(name in current.services and current.services[name] == item
                   and not os.path.lexists(item.root) for name, item in target.services.items() if name not in bindings):
            raise RuntimeBindingError("WORKSTATION_PEER_BINDING_DRIFT")
        for name, item in bindings.items():
            item.__post_init__()
            if item.service != name or not item.enabled or item.generation != max(v.generation for v in current.services.values()) + 1:
                raise RuntimeBindingError("WORKSTATION_PAIR_INVALID")
        return expected_sha256
    if len({(v.root, v.commit, v.tag, v.generation) for v in bindings.values()}) != 1:
        raise RuntimeBindingError("WORKSTATION_PAIR_INVALID")
    return _write_bindings(target, home, expected_sha256, validate_locked, live_services=bindings)


def _write_bindings(registry, home, expected_sha256, current_digest, *, live_services=None):
    registry.__post_init__()
    for binding in (registry.services if live_services is None else live_services).values():
        binding.__post_init__()
    path = registry_path(home)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent_info = path.parent.lstat()
    if (path.parent != path.parent.resolve(strict=True) or not stat.S_ISDIR(parent_info.st_mode)
            or parent_info.st_uid != os.getuid() or parent_info.st_mode & 0o022):
        raise RuntimeBindingError("INVALID_REGISTRY_DIRECTORY")
    lock = os.open(path.parent / "service-bindings.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    temporary = None
    try:
        info = os.fstat(lock)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeBindingError("INVALID_REGISTRY_LOCK")
        fcntl.flock(lock, fcntl.LOCK_EX)
        if current_digest(home=home) != expected_sha256:
            raise RuntimeBindingError("REGISTRY_DRIFT")
        content = json.dumps(asdict(registry), sort_keys=True, separators=(",", ":")).encode()
        fd, temporary = tempfile.mkstemp(prefix=".service-bindings-", dir=path.parent)
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return hashlib.sha256(content).hexdigest()
    finally:
        if temporary is not None:
            os.unlink(temporary)
        os.close(lock)


def resolve_service_binding(service: str, *, home: Path | None = None) -> ServiceBinding | None:
    if service not in SERVICES:
        raise RuntimeBindingError("INVALID_SERVICE")
    registry, _, _ = market_start_preimage(home=home)
    if registry is None:
        return None
    try:
        binding = registry.services[service]
        try:
            Path(binding.root).lstat()
        except FileNotFoundError:
            raise ServiceBindingRootUnavailable("SERVICE_BINDING_ROOT_UNAVAILABLE") from None
        except OSError:
            raise RuntimeBindingError("INVALID_SERVICE_BINDING") from None
        return ServiceBinding(**asdict(binding))
    except KeyError:
        raise RuntimeBindingError("SERVICE_BINDING_MISSING") from None


def pinned_release_roots(*, home: Path | None = None) -> frozenset[Path]:
    registry = read_bindings(home=home)
    return frozenset() if registry is None else frozenset(Path(item.root) for item in registry.services.values())


@contextmanager
def inventory_git_reads():
    """Repeat each distinct historical Git check before an inventory is accepted."""
    results = {}
    token = _INVENTORY_GIT_READS.set(results)
    try:
        yield
        for (root, arguments), expected in results.items():
            if _git_uncached(root, *arguments) != expected:
                raise RuntimeBindingError("RELEASE_IDENTITY_INVALID")
    finally:
        _INVENTORY_GIT_READS.reset(token)


def _git(root: Path, *arguments: str) -> str:
    results = _INVENTORY_GIT_READS.get()
    read_only = arguments[:1] in {
        ("rev-parse",), ("cat-file",), ("status",),
    } or arguments[:2] == ("config", "--get")
    if results is None or not read_only:
        return _git_uncached(root, *arguments)
    key = (root, arguments)
    if key not in results:
        results[key] = _git_uncached(root, *arguments)
    return results[key]


def _git_uncached(root: Path, *arguments: str) -> str:
    try:
        result = subprocess.run(["/usr/bin/git", "-c", "core.fsmonitor=false", *arguments],
                                cwd=root, capture_output=True, text=True, timeout=15, check=True)
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise RuntimeBindingError("RELEASE_IDENTITY_INVALID") from None


def verify_release(root: Path, tag: str, commit: str) -> None:
    if (not root.is_absolute() or root != root.resolve(strict=True)
            or not valid_release_tag(tag)
            or re.fullmatch(r"[0-9a-f]{40}", commit) is None
            or _git(root, "rev-parse", "--show-toplevel") != str(root)
            or _git(root, "rev-parse", "--abbrev-ref", "HEAD") != "HEAD"
            or _git(root, "rev-parse", "HEAD") != commit
            or _git(root, "cat-file", "-t", f"refs/tags/{tag}") != "tag"
            or _git(root, "rev-parse", f"refs/tags/{tag}^{{commit}}") != commit
            or _git(root, "status", "--porcelain=v1", "--untracked-files=all")):
        raise RuntimeBindingError("RELEASE_IDENTITY_INVALID")

    if market_release_version(tag) is not None:
        identity = _git(root, "show", f"HEAD:{MARKET_VERSION_PATH}")
        if declared_market_release_tag(identity) != tag:
            raise RuntimeBindingError("MARKET_RELEASE_VERSION_MISMATCH")


# Conservative file classification is frozen in this version. Unknown changes affect all services.
ALL = SERVICES
BUSINESS = frozenset({"api", "live", "market-feed", "reference-worker", "after-market", "weekly-audit", "late-provider-recovery", "home-projection"})
MARKET_ENVIRONMENT_INPUTS = frozenset({
    "services/market-foundation/pyproject.toml",
    "services/market-foundation/uv.lock",
    "services/market-foundation/core-wheel.sha256",
})
OFFLINE_RESEARCH = frozenset({
    "scripts/research/subing-replay.sh",
    "scripts/research/subing_exit_comparison.py",
    "scripts/research/subing_portfolio_replay.py",
    "scripts/research/subing_research_diagnostics.py",
    "scripts/research/subing_three_exit_validation.py",
    "scripts/research/subing_three_nested.py",
    "scripts/research/subing_three_timing.py",
    "scripts/research/subing_three_timing_evidence.py",
    "scripts/research/subing_three_trade_attribution.py",
    "scripts/research/subing_trade_report.py",
})


def _owners(path: str) -> frozenset[str]:
    if path == MARKET_VERSION_PATH:
        return frozenset()
    if path in MARKET_PRIVATE_OWNERS:
        return frozenset({MARKET_PRIVATE_OWNERS[path]})
    if path in MARKET_ENVIRONMENT_INPUTS:
        return MARKET_SERVICES
    if path.startswith("apps/") or path == "services/quant-api/app/version.py":
        return frozenset({"api", "web"})
    if path.startswith(("packages/quant-core/", "services/quant-api/app/reference_trading/", "services/quant-api/app/strategies/")):
        return frozenset({"api", "reference-worker", "home-projection"})
    if path.startswith(("services/quant-api/app/api/", "services/quant-api/app/routers/", "services/quant-api/app/services/")):
        return frozenset({"api"})
    if path.startswith("services/quant-api/app/market_data/"):
        return BUSINESS
    if path in OFFLINE_RESEARCH or path.startswith(("services/quant-api/tests/", "tests/", "docs/", "openspec/")) or path.endswith(".md"):
        return frozenset()
    return ALL


def _tracked(root: Path, revision: str = "HEAD") -> dict[str, str]:
    return {line.split("\t", 1)[1]: line.split()[2] for line in _git(root, "ls-tree", "-r", revision).splitlines()}


def _digest(files: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def contract_fingerprints(root: Path, *, revision: str = "HEAD") -> dict[str, str]:
    files = _tracked(root) if revision == "HEAD" else _tracked(root, revision)
    prefixes = {"db": ("services/quant-api/alembic/", "services/quant-api/app/db/", "services/quant-api/app/models/"),
        "live": ("services/quant-api/app/market_data/live",),
        "input": ("services/quant-api/app/market_data/rqdata_adapter",
                  "services/quant-api/app/market_data/newow/capability_contracts",
                  "services/quant-api/app/market_data/newow/product_release.py",
                  "services/quant-api/app/market_data/market_feed.py",
                  "services/quant-api/app/market_data/observation_stream.py", "services/quant-api/app/runtime_identity.py", "services/quant-api/app/private_settings.py", "data/universe/"),
        "formula": ("packages/quant-core/", "services/quant-api/app/strategies/"),
        "reference": ("services/quant-api/app/reference_trading/",),
        "launcher": ("services/quant-api/app/runtime_identity.py", "services/quant-api/app/private_settings.py", "scripts/ops/macos/run-local-service.sh", "scripts/ops/macos/runtime-service-dispatch.sh", "services/quant-api/app/runtime_bindings.py", "services/quant-api/app/runtime_contracts.py", "services/quant-api/app/runtime_entry", "services/quant-api/app/runtime_handover.py", "services/quant-api/app/runtime_deployment.py", "services/quant-api/app/runtime_optional_service.py", "services/quant-api/app/runtime_bootstrap.py", "services/quant-api/app/runtime_scheduled.py")}
    result = {}
    prefixes["launcher"] += (
        "services/quant-api/app/runtime_market_environment.py",
        "services/market-foundation/launch.py",
        "services/market-foundation/verify.py",
    )
    for name, paths in prefixes.items():
        selected = {key: value for key, value in files.items() if key.startswith(paths)}
        if not selected:
            raise RuntimeBindingError("CONTRACT_UNPROVEN")
        result[name] = _digest(selected)
    return result


def bootstrap_registry(bindings: list[ServiceBinding]) -> BindingRegistry:
    """Pure assembly of independently verified installed identities; never infer roots."""
    if len({binding.service for binding in bindings}) != len(bindings):
        raise RuntimeBindingError("DUPLICATE_SERVICE_BINDING")
    for binding in bindings:
        verify_release(Path(binding.root), binding.tag, binding.commit)
        if binding.contracts != contract_fingerprints(Path(binding.root)):
            raise RuntimeBindingError("CONTRACT_IDENTITY_DRIFT")
    return BindingRegistry(1, {binding.service: binding for binding in bindings})


MARKET_IDENTITY_PATH = "services/quant-api/app/market_release_identity.py"
# These files run behind the existing writer and published wire contracts.
# Unknown runtime changes require a coordinated application release.
MARKET_PRIVATE_OWNERS = {
    "services/quant-api/app/market_data/feed_buffer.py": "market-feed",
    "services/quant-api/app/market_data/minute_rqdata_client.py": "market-feed",
    "services/quant-api/app/market_data/completed_worker_policy.py": "live",
    "services/quant-api/app/market_data/archive_worker_policy.py": "after-market",
    "services/quant-api/app/market_data/late_worker_policy.py": "late-provider-recovery",
    "services/quant-api/app/market_data/weekly_worker_policy.py": "weekly-audit",
}


def _market_release_changes(name, old_files, new_files):
    changed = {path for path in old_files.keys() | new_files.keys()
               if old_files.get(path) != new_files.get(path)}
    environment = changed & MARKET_ENVIRONMENT_INPUTS & old_files.keys() & new_files.keys()
    private = {path for path in changed if MARKET_PRIVATE_OWNERS.get(path) == name}
    if name in MARKET_SERVICES:
        private |= environment
    incompatible = sorted(path for path in changed if
                          (path in MARKET_PRIVATE_OWNERS and path not in new_files)
                          or (path not in MARKET_PRIVATE_OWNERS and path != MARKET_VERSION_PATH
                               and path not in environment and _owners(path) & MARKET_SERVICES))
    return private, incompatible


def _plus_peer_mismatch(api_files, archive_files):
    root = "services/quant-api/app/"
    if root + "backtest_center/plus_bundle_daily.py" not in archive_files:
        return []
    return [root + name for name in PLUS_BUNDLE_PEER_FILES
            if root + name not in archive_files or archive_files[root + name] != api_files.get(root + name)]



def build_release_plan(registry: BindingRegistry, *, candidate_root: Path, tag: str,
                       commit: str, registry_sha256: str | None = None) -> dict[str, Any]:
    """Read-only plan. Equality of contract fingerprints is the only v1 compatibility proof."""
    verify_release(candidate_root, tag, commit)
    market_version = market_release_version(tag)
    candidate_files = _tracked(candidate_root)
    candidate_contracts = contract_fingerprints(candidate_root)
    affected = set()
    fingerprints = {}
    reasons = []
    candidates = {}
    for name, old in registry.services.items():
        verify_release(Path(old.root), old.tag, old.commit)
        if old.contracts != contract_fingerprints(Path(old.root)):
            raise RuntimeBindingError("CONTRACT_IDENTITY_DRIFT")
        previous = _tracked(Path(old.root))
        old_market_version = market_release_version(old.tag)
        if market_version is not None:
            if old.enabled and MARKET_IDENTITY_PATH not in previous:
                reasons.append({"service": name, "code": "MARKET_RELEASE_BINDING_UPGRADE_REQUIRED"})
            if name not in MARKET_SERVICES or not old.enabled:
                continue
            private, incompatible = _market_release_changes(name, previous, candidate_files)
            if incompatible:
                reasons.append({"service": name, "code": "MARKET_RELEASE_SHARED_CHANGE", "paths": incompatible})
            if not private:
                continue
            if old_market_version is not None and market_version <= old_market_version:
                reasons.append({"service": name, "code": "MARKET_RELEASE_FORWARD_VERSION_REQUIRED"})
            affected.add(name)
            owned = {path for path, service in MARKET_PRIVATE_OWNERS.items() if service == name} | MARKET_ENVIRONMENT_INPUTS
        else:
            if old_market_version is not None:
                continue
            changed = {key for key in previous.keys() | candidate_files.keys()
                       if previous.get(key) != candidate_files.get(key)}
            if any(name in _owners(key) for key in changed):
                affected.add(name)
            owned = {path for path in previous.keys() | candidate_files.keys() if name in _owners(path)}
        fingerprints[name] = {"previous": _digest({key: value for key, value in previous.items() if key in owned}),
                              "candidate": _digest({key: value for key, value in candidate_files.items() if key in owned})}
        candidates[name] = asdict(ServiceBinding(name, str(candidate_root), tag, commit,
                                old.generation + 1, old.enabled, candidate_contracts))
    ports = {"api", "web"} & registry.services.keys()
    exact_target = {
        name for name, binding in registry.services.items()
        if (binding.root, binding.tag, binding.commit) == (str(candidate_root), tag, commit)
    }
    completed_ports = {name for name in ports & exact_target if registry.services[name].enabled}
    if market_version is None and (affected & ports or completed_ports):
        if ports != {"api", "web"} or any(not registry.services[name].enabled for name in ports):
            reasons.append({"code": "WORKSTATION_PORT_SCOPE_INVALID"})
        unfinished = ports - completed_ports
        affected.update(unfinished)
        affected.difference_update(completed_ports)
        generations = {registry.services[name].generation for name in completed_ports}
        predecessors = [binding for name, binding in registry.services.items() if name not in exact_target]
        generation_floor = max((binding.generation for binding in predecessors), default=0)
        next_generation = max(generations, default=1 + max(
            binding.generation for binding in registry.services.values()
        ))
        if len(generations) > 1 or unfinished and generations and next_generation <= generation_floor:
            reasons.append({"code": "WORKSTATION_PORT_GENERATION_DRIFT"})
        version = tuple(map(int, tag[1:].split(".")))
        if unfinished and any(
            version <= tuple(map(int, binding.tag[1:].split(".")))
            for binding in predecessors if market_release_version(binding.tag) is None
        ):
            reasons.append({"code": "WORKSTATION_PORT_FORWARD_RELEASE_REQUIRED"})
        for name in unfinished:
            candidates[name]["generation"] = next_generation
    # Optional home publishers move under the stopped-world cohort, which
    # carries their activation marker and Disabled lifecycle to the new root.
    if "home-projection" in affected and registry.services["home-projection"].enabled:
        reasons.append({"service": "home-projection", "code": "COHORT_REQUIRED"})
    # Each sequential handover temporarily mixes old and new services, including
    # services scheduled later in this same plan. v1 requires proven equal contracts.
    for name, old in registry.services.items():
        if old.enabled:
            incompatible = sorted(key for key in CONTRACTS if old.contracts[key] != candidate_contracts[key])
            if incompatible:
                reasons.append({"service": name, "code": "MIXED_CONTRACT_INCOMPATIBLE", "contracts": incompatible})
    if market_version is not None and not affected:
        reasons.append({"code": "MARKET_RELEASE_NO_AFFECTED_SERVICE"})
    if {"api", "after-market"} & affected and all(
        name in registry.services and registry.services[name].enabled for name in ("api", "after-market")
    ):
        api_files = _tracked(Path(registry.services["api"].root))
        archive_files = (candidate_files if "after-market" in affected
                         else _tracked(Path(registry.services["after-market"].root)))
        proposed_api = candidate_files if "api" in affected else api_files
        mismatches = set(_plus_peer_mismatch(proposed_api, archive_files))
        if {"api", "after-market"} <= affected:
            # The archive calendar can run before the API binding switches.
            mismatches.update(_plus_peer_mismatch(api_files, archive_files))
        if mismatches:
            reasons.append({"code": "PLUS_BUNDLE_COORDINATED_RELEASE_REQUIRED", "paths": sorted(mismatches)})
    payload = {"schema_version": 1, "readonly": True, "registry_sha256": registry_sha256,
               "candidate": {"root": str(candidate_root), "tag": tag, "commit": commit},
               "previous_bindings": asdict(registry)["services"], "candidate_bindings": candidates,
               "affected_services": sorted(affected), "completed_ports": sorted(completed_ports),
               "fingerprints": fingerprints,
               "blocked": reasons, "status": "blocked" if reasons else "ready"}
    verify_release(candidate_root, tag, commit)
    for previous_binding in registry.services.values():
        verify_release(Path(previous_binding.root), previous_binding.tag, previous_binding.commit)
    payload["plan_sha256"] = _digest(payload)
    return payload

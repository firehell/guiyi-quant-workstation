"""Shared read-only Market runtime identity checks."""

from __future__ import annotations

from datetime import datetime, timedelta
import os
from pathlib import Path
import plistlib
import re
import stat
from typing import NoReturn

from app import runtime_identity
from app.runtime_bindings import authorized_program_arguments, resolve_service_binding


class CapturedRecoveryRuntimeError(ValueError):
    """Only a bounded public code crosses the preflight boundary."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _reject(suffix: str) -> NoReturn:
    raise CapturedRecoveryRuntimeError(f"CAPTURED_RECOVERY_RUNTIME_{suffix}") from None


MARKET_CLOSEOUT_SERVICES = ("api", "web", "live", "after-market")


def _read_command(arguments: list[str], *, root: Path) -> str:
    try:
        return runtime_identity.read_command(arguments, root=root)
    except runtime_identity.RuntimeIdentityError as exc:
        _reject(exc.code)


def _read_launchd_service(label: str, *, root: Path) -> str | None:
    try:
        return runtime_identity.read_launchd_service(label, root=root)
    except runtime_identity.RuntimeIdentityError as exc:
        _reject(exc.code)


def _verify_markers(root: Path) -> None:
    try:
        directory = os.open(root / ".run", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(directory)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o022:
                _reject("MARKER_INVALID")
            descriptor = os.open("market-runtime-enabled", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 dir_fd=directory)
            try:
                info = os.fstat(descriptor)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or stat.S_IMODE(info.st_mode) != 0o600
                        or info.st_nlink != 1 or info.st_size != 8
                        or os.read(descriptor, 9) != b"enabled\n"):
                    _reject("MARKER_INVALID")
            finally:
                os.close(descriptor)
        finally:
            os.close(directory)
    except OSError:
        _reject("MARKER_INVALID")


def _verify_loaded_service(
    output: str, *, root: Path, commit: str, allow_idle: bool = False, require_idle: bool = False,
    require_guard: bool = False, working_directory: Path | None = None,
) -> dict[str, str]:
    try:
        return runtime_identity.verify_loaded_service(
            output, root=root, commit=commit, allow_idle=allow_idle, require_idle=require_idle,
            require_guard=require_guard, working_directory=working_directory,
        )
    except runtime_identity.RuntimeIdentityError as exc:
        _reject(exc.code)


def _verify_after_market_plist(
    *,
    root: Path,
    commit: str,
    label: str = "com.guiyi.quant-after-market",
    home: Path | None = None,
) -> None:
    """Require the installed schedule to retain the same guarded after-market code root."""
    base_label = re.sub(r"-candidate-[0-9a-f]{32}$", "", label)
    if base_label not in {f"com.guiyi.quant-{name}" for name in (*MARKET_CLOSEOUT_SERVICES, "market-feed", "late-provider-recovery")}:
        _reject("SERVICE_CONFIGURATION_INVALID")
    account_home = home if home is not None else Path.home()
    path = account_home / "Library" / "LaunchAgents" / f"{label}.plist"
    try:
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(parent)
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                _reject("SERVICE_CONFIGURATION_INVALID")
            descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(descriptor)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_mode & 0o022 or not 0 < info.st_size <= 65536):
                    _reject("SERVICE_CONFIGURATION_INVALID")
                payload = plistlib.loads(os.read(descriptor, 65537))
            finally:
                os.close(descriptor)
        finally:
            os.close(parent)
    except (OSError, ValueError, plistlib.InvalidFileException):
        _reject("SERVICE_CONFIGURATION_INVALID")
    if not isinstance(payload, dict):
        _reject("SERVICE_CONFIGURATION_INVALID")
    environment = payload.get("EnvironmentVariables")
    binding = resolve_service_binding(base_label.removeprefix("com.guiyi.quant-"), home=account_home)
    if binding is not None and (binding.label != label or binding.root != str(root) or binding.commit != commit
            or tuple(payload.get("ProgramArguments", ())) != authorized_program_arguments(binding, account_home)
            or not isinstance(environment, dict) or environment.get("GUIYI_RUNTIME_GENERATION") != str(binding.generation)
            or environment.get("GUIYI_RUNTIME_TAG") != binding.tag):
        _reject("SERVICE_CONFIGURATION_INVALID")
    if (payload.get("Label") != label
            or payload.get("WorkingDirectory") != str(account_home if base_label in {"com.guiyi.quant-api", "com.guiyi.quant-web"} else root)
            or not isinstance(environment, dict)
            or environment.get("GUIYI_PROJECT_ROOT") != str(root)
            or environment.get("GUIYI_RUNTIME_COMMIT") != commit):
        _reject("SERVICE_CONFIGURATION_INVALID")


def _verify_heartbeat(payload: dict | None, *, now: datetime, root: Path, commit: str) -> None:
    if (not isinstance(payload, dict) or payload.get("recovery_guard_enabled") is not True
            or payload.get("runtime_root") != str(root)
            or payload.get("runtime_commit") != commit):
        _reject("HEARTBEAT_INVALID")
    try:
        generated = datetime.fromisoformat(payload["generated_at"])
        if generated.tzinfo is None or generated.utcoffset() is None:
            _reject("HEARTBEAT_INVALID")
        if not timedelta(0) <= now - generated <= timedelta(seconds=30):
            _reject("HEARTBEAT_INVALID")
    except (KeyError, TypeError, ValueError, OverflowError):
        _reject("HEARTBEAT_INVALID")

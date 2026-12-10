"""Bounded Runtime diagnostics that survive removal/rotation of their log file."""

from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Iterator
from datetime import UTC, datetime
import json
import logging
from logging.handlers import WatchedFileHandler
import os
from pathlib import Path
import re
import stat
import sys

from app.runtime_identity import safe_directory

_INDEPENDENT_LAUNCHD_STREAMS = frozenset({
    "market-feed", "live", "after-market", "late-provider-recovery", "weekly-audit", "log-rotate",
})


def bind_launchd_log_paths(payload: dict, service: str, home: Path) -> None:
    if service in _INDEPENDENT_LAUNCHD_STREAMS:
        # launchd opens these files before Python can recreate its diagnostics directory.
        path = str(home / "Library/Logs" / f"guiyi-{service}.launchd.log")
        payload.update(StandardOutPath=path, StandardErrorPath=path)


def ensure_runtime_log_directory(home: Path) -> None:
    """Restore the managed diagnostics directory for service starts and legacy streams."""
    root = home / "Library/Logs/GuiyiQuant"
    with _log_directory(root, create=True):
        pass


@contextmanager
def _log_directory(path: Path, *, create: bool = False) -> Iterator[int]:
    try:
        if create:
            with safe_directory(path.parent) as directory:
                try:
                    os.mkdir(path.name, 0o700, dir_fd=directory)
                except FileExistsError:
                    pass
        with safe_directory(path) as directory:
            yield directory
    except (OSError, ValueError):
        raise ValueError("RUNTIME_LOG_UNSAFE") from None


def _progress_diagnostic(value: object) -> dict | None:
    """Keep logs constant-sized; full run evidence belongs to the status file."""
    from collections.abc import Mapping
    from app.market_data.after_market import _public_current_run

    if not isinstance(value, Mapping):
        return None
    bounded = {key: item for key, item in value.items()
               if key not in {"historical_publications", "live_evidence"}}
    return _public_current_run(bounded, schema_version=3)


class _SafeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        code = getattr(record, "diagnostic_code", record.msg)
        code = code if isinstance(code, str) else ""
        if record.args or re.fullmatch(r"[A-Z][A-Z0-9_]{0,95}", code) is None:
            code = "RUNTIME_DIAGNOSTIC_REDACTED"
        payload: dict[str, object] = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "code": code,
        }
        fields = getattr(record, "diagnostic_fields", {})
        if isinstance(fields, dict):
            if code.startswith("MINUTE_"):
                for key in ("client_id",):
                    value = fields.get(key)
                    if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{32}", value):
                        payload[key] = value
                for key in ("connection_generation", "count", "channels", "close_code"):
                    value = fields.get(key)
                    maximum = 70 if key in ("count", "channels") else 100000
                    if type(value) is int and 0 <= value <= maximum:
                        payload[key] = value
                for key in ("reconnect",):
                    value = fields.get(key)
                    if type(value) is bool:
                        payload[key] = value
                for key in ("error_type",):
                    value = fields.get(key)
                    if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", value):
                        payload[key] = value
                if code == "MINUTE_PREOPEN_LISTENING":
                    start = fields.get("session_start")
                    if isinstance(start, str) and re.fullmatch(r"[0-9T:+.Z\-]{10,40}", start):
                        payload["session_start"] = start
                if code == "MINUTE_SUBSCRIPTION_CONFIRMED":
                    contracts = fields.get("contracts")
                    if isinstance(contracts, list) and len(contracts) <= 70 and all(
                        isinstance(item, str) and re.fullmatch(r"[A-Z]{1,3}[0-9]{3,4}", item) for item in contracts
                    ):
                        payload["contracts"] = contracts
            if code == "AFTER_MARKET_PROGRESS":
                try:
                    progress = _progress_diagnostic(fields.get("progress"))
                    if progress is not None and len(json.dumps(progress, ensure_ascii=True)) <= 8192:
                        payload["progress"] = progress
                except (ValueError, TypeError, OverflowError):
                    pass
            for key in ("symbol", "contract", "frequency", "bar_end", "trading_day", "missing_count", "attempt", "stage", "detail_code", "exception_type", "year", "month", "failure_count", "reason_code", "exchange_code", "calendar_day"):
                value = fields.get(key)
                if key == "frequency":
                    from app.market_data.domain import BarFrequency

                    allowed_frequencies = {frequency.value for frequency in BarFrequency}
                    if isinstance(value, str) and value in allowed_frequencies:
                        payload[key] = value
                    continue
                if key in {"stage", "detail_code"}:
                    from app.market_data.after_market import _AFTER_MARKET_STAGES, _PUBLIC_ERROR_CODES
                    allowed = (_AFTER_MARKET_STAGES | {"metadata_readiness", "canonical_update", "canonical_update_result", "publication_evidence"}
                               if key == "stage" else _PUBLIC_ERROR_CODES | {
                                   "RQDATA_READY_RESPONSE_INVALID", "UNEXPECTED_PROVIDER_EXCEPTION",
                                   "UNEXPECTED_UPDATE_EXCEPTION", "UNEXPECTED_LIVE_EXCEPTION"})
                    if isinstance(value, str) and value in allowed:
                        payload[key] = value
                    continue
                if key == "exception_type":
                    if value is None:
                        continue
                    allowed_types = {"InfrastructureError", "RuntimeError", "ValueError", "TypeError", "OSError", "StorageError"}
                    payload[key] = value if isinstance(value, str) and value in allowed_types else "REDACTED"
                    continue
                if key == "reason_code":
                    from app.market_data.after_market import _MAINTENANCE_DIAGNOSTIC_REASON_CODES
                    from app.market_data.metadata import CalendarNightAuthorityError

                    if isinstance(value, str) and value in (
                        _MAINTENANCE_DIAGNOSTIC_REASON_CODES | CalendarNightAuthorityError.reasons
                    ):
                        payload[key] = value
                    continue
                if key == "exchange_code":
                    if isinstance(value, str) and value in {
                        "CFFEX", "CZCE", "DCE", "GFEX", "INE", "SHFE"
                    }:
                        payload[key] = value
                    continue
                if key == "calendar_day":
                    from app.market_data.after_market import _public_trading_day

                    day = _public_trading_day(value)
                    if day is not None:
                        payload[key] = day
                    continue
                if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100000:
                    payload[key] = value
                elif isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9:+.\-]{1,40}", value):
                    # Fields have semantic grammars; arbitrary credential-shaped text is rejected.
                    pattern = {"symbol": r"[a-z]{1,2}", "contract": r"[A-Z]{1,2}[0-9]{3,4}",
                               "bar_end": r"[0-9T:+.Z\-]{10,40}", "trading_day": r"[0-9\-]{10}"}.get(key)
                    if pattern and re.fullmatch(pattern, value):
                        payload[key] = value
        return json.dumps(payload, ensure_ascii=True, sort_keys=True)


class _SafeWatchedHandler(WatchedFileHandler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            super().emit(record)
        except Exception:
            self.handleError(record)

    def handleError(self, record: logging.LogRecord) -> None:
        # logging's default handler prints the original message/args and traceback.
        try:
            print("RUNTIME_LOG_UNAVAILABLE", file=sys.stderr)
        except Exception:
            pass

    def _open(self):
        path = Path(self.baseFilename)
        managed_root = Path.home() / "Library/Logs/GuiyiQuant"
        with _log_directory(path.parent, create=path.parent == managed_root) as directory:
            flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(path.name, flags, 0o600, dir_fd=directory)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_nlink != 1 or info.st_mode & 0o022):
                    raise ValueError("RUNTIME_LOG_UNSAFE")
                return os.fdopen(fd, "a", encoding="utf-8")
            except BaseException:
                os.close(fd)
                raise


def runtime_diagnostic_handler(path: Path) -> logging.Handler:
    handler = _SafeWatchedHandler(path, encoding="utf-8")
    handler.setFormatter(_SafeFormatter())
    return handler


def install_runtime_diagnostics(service: str) -> logging.Handler:
    filename = {"market-feed": "market-feed.log", "live": "live-market.log",
                "after-market": "after-market.log", "reference-worker": "reference-worker.log",
                "home-projection": "home-projection.log",
                "late-provider-recovery": "late-provider-recovery.log", "weekly-audit": "weekly-audit.log",
                "weekly-audit-scheduled": "weekly-audit.log"}[service]
    root = Path(os.environ.get("GUIYI_LOG_DIR", str(Path.home() / "Library/Logs/GuiyiQuant")))
    handler = runtime_diagnostic_handler(root / filename)
    logger = logging.getLogger("app")
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.propagate = False
    return handler

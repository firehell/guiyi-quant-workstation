"""One optional full-history operational audit; status is observation, never repair authority."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

from app.db.readonly import readonly_transaction
from app.market_data.after_market_limits import MAX_HISTORY_BYTES, MAX_STATUS_BYTES
from app.market_data.after_market_history import publish_history
from app.runtime_identity import file_snapshot, safe_directory
from app.market_data.weekly_worker_policy import safe_error_type
from app.market_data.after_market import _atomic_write_status, _local_timestamp, _public_timestamp
from app.market_data.domain import DatasetKey
from app.market_data.historical_data_manager import (
    AuditProgressEvent, AuditRequest, HistoricalDataManager, _AUDIT_METADATA_CATEGORIES,
)


_FINDING_CODES = frozenset(_AUDIT_METADATA_CATEGORIES) | {
    "MAIN_CONTRACT_MAP_MISSING", "CONTRACT_PARTITION_OUTSIDE_LIFECYCLE", "EXPECTED_PARTITION_MISSING",
    "PARTITION_CATALOG_MISMATCH", "PARTITION_CONTENT_HASH_MISMATCH", "PARTITION_COVERAGE_MISMATCH",
    "PARTITION_EMPTY", "PARTITION_MONTH_MISMATCH", "PARTITION_ROW_COUNT_MISMATCH", "PARTITION_UNREADABLE",
    "BAR_END_NOT_STRICTLY_INCREASING", "PHYSICAL_CONSISTENCY_INVALID", "SESSION_BOUNDARY_INVALID",
    "CANONICAL_ROOT_ESCAPE", "EMPTY_PARTITION", "EXPECTED_BAR_END_INVALID", "TARGET_WINDOW_INCOMPLETE",
}
_CATEGORIES = {"partition", "physical", "main_contract_map", "metadata_session", "metadata_calendar", "metadata_window"}


@contextmanager
def _status_writer_guard(path: Path) -> Iterator[bool]:
    """Own this status path until all writes and maintenance lease cleanup finish.

    The sidecar inode is stable: never unlink it or lock the replaced JSON inode.
    Only flock contention is busy; setup errors reject startup before any write.
    """
    descriptor = None
    try:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(path.with_name(path.name + ".lock"),
                                 os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or info.st_mode & 0o022):
                raise ValueError
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except BlockingIOError:
                acquired = False
        except (OSError, ValueError):
            raise RuntimeError("WEEKLY_AUDIT_FAILED") from None
        yield acquired
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _identity_valid(identity: Mapping[str, object]) -> bool:
    root, commit = identity.get("runtime_root"), identity.get("runtime_commit")
    return (isinstance(root, str) and root.startswith("/") and ".." not in Path(root).parts
            and not any(ord(c) < 32 for c in root)
            and isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit) is not None)


def _findings(value: object, products: tuple[str, ...]) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise ValueError
    result = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ValueError
        code, category, dataset = item.get("code"), item.get("category"), item.get("dataset")
        if (not isinstance(code, str) or code not in _FINDING_CODES
                or not isinstance(category, str) or category not in _CATEGORIES
                or not isinstance(dataset, (list, tuple)) or len(dataset) != 4
                or not all(isinstance(part, str) for part in dataset) or dataset[1] not in products):
            raise ValueError
        if dataset[0] == "metadata":
            if dataset[2] not in {"rank1", "session", "calendar", "window", "exchange"} or dataset[3] != "1d":
                raise ValueError
        else:
            DatasetKey(*dataset)
        year, month = item.get("year"), item.get("month")
        if (year is None) != (month is None) or (year is not None and (
            type(year) is not int or not 1990 <= year <= 2200 or type(month) is not int or not 1 <= month <= 12
        )):
            raise ValueError
        result.append({"code": code, "category": category, "dataset": list(dataset), "year": year, "month": month})
    return result


def run_weekly_audit(
    manager: HistoricalDataManager, *, status_path: Path, products: tuple[str, ...],
    identity: Mapping[str, object], now: Callable[[], datetime],
) -> dict[str, Any]:
    """Own status writes, then acquire the shared lease before a fresh read-only transaction."""
    if not _identity_valid(identity) or not products or len(set(products)) != len(products) or any(
        re.fullmatch(r"[a-z]{1,4}", symbol) is None for symbol in products
    ):
        raise ValueError("WEEKLY_AUDIT_IDENTITY_INVALID")
    payload = _new_payload(
        products=products, identity=identity, started=_local_timestamp(now()),
        trigger="manual", scheduled_for=None,
    )
    with _status_writer_guard(status_path) as owned:
        if not owned:
            # This invocation is observable only to its caller, not in the owner's file.
            payload.update(status="skipped_busy", finished_at=payload["started_at"])
            return payload
        return _run_owned_audit(manager, status_path=status_path, products=products, now=now, payload=payload)


def run_scheduled_weekly_audit(
    manager: HistoricalDataManager, *, status_path: Path, products: tuple[str, ...],
    identity: Mapping[str, object], now: Callable[[], datetime],
) -> dict[str, Any]:
    """Run at most one read-only audit attempt in the current Saturday window."""
    if not _identity_valid(identity) or not products or len(set(products)) != len(products) or any(
        re.fullmatch(r"[a-z]{1,4}", symbol) is None for symbol in products
    ):
        raise ValueError("WEEKLY_AUDIT_IDENTITY_INVALID")
    started = _local_timestamp(now())
    scheduled_for = _current_week_schedule(started)
    if started < scheduled_for or started.date() != scheduled_for.date():
        return _schedule_noop("not_due", scheduled_for)
    with _status_writer_guard(status_path) as owned:
        if not owned:
            return _schedule_noop("skipped_busy", scheduled_for)
        try:
            if _has_scheduled_attempt(
                status_path, identity=identity, products=products, scheduled_for=scheduled_for,
            ) or _retained_attempt(status_path, identity, products, started) is not None:
                return _schedule_noop("already_attempted", scheduled_for)
        except (OSError, ValueError, TypeError, KeyError):
            raise RuntimeError("WEEKLY_AUDIT_FAILED") from None
        payload = _new_payload(
            products=products, identity=identity, started=started,
            trigger="scheduled", scheduled_for=scheduled_for,
        )
        return _run_owned_audit(
            manager, status_path=status_path, products=products, now=now, payload=payload,
        )


def _new_payload(
    *, products: tuple[str, ...], identity: Mapping[str, object], started: datetime,
    trigger: str, scheduled_for: datetime | None,
) -> dict[str, Any]:
    started_at = started.isoformat()
    return {
        "schema_version": 2, "command": "data.weekly-audit", "readonly": True,
        "runtime_root": identity["runtime_root"], "runtime_commit": identity["runtime_commit"],
        "products": list(products), "scope": "operational_full_history", "status": "running",
        "trigger": trigger,
        "scheduled_for": scheduled_for.isoformat() if scheduled_for is not None else None,
        "started_at": started_at, "updated_at": started_at, "finished_at": None,
        "current_symbol": None, "completed": 0, "total": len(products),
        "through": None, "finding_count": 0, "findings": [], "error_code": None,
        "provider_requests": 0, "data_writes": 0,
        "findings_complete": False, "partial_finding_count": 0,
        "failed_symbol": None, "error_stage": None, "error_type": None,
    }


def _current_week_schedule(now: datetime) -> datetime:
    local = _local_timestamp(now)
    monday = local.date() - timedelta(days=local.weekday())
    return datetime.combine(monday + timedelta(days=5), time(9), tzinfo=local.tzinfo)


def _schedule_noop(status: str, scheduled_for: datetime) -> dict[str, object]:
    return {
        "schema_version": 1,
        "command": "data.weekly-audit-scheduled",
        "status": status,
        "readonly": True,
        "scheduled_for": scheduled_for.isoformat(),
        "provider_requests": 0,
        "data_writes": 0,
    }


def _has_scheduled_attempt(
    path: Path, *, identity: Mapping[str, object], products: tuple[str, ...],
    scheduled_for: datetime,
) -> bool:
    if not path.exists() or path.is_symlink():
        return False
    try:
        with path.open("rb") as source:
            content = source.read(MAX_STATUS_BYTES + 1)
        if len(content) > MAX_STATUS_BYTES:
            raise ValueError
        raw = json.loads(content)
        if (
            not isinstance(raw, Mapping)
            or raw.get("command") != "data.weekly-audit"
            or raw.get("readonly") is not True
            or raw.get("products") != list(products)
            or any(raw.get(key) != identity[key] for key in ("runtime_root", "runtime_commit"))
            or raw.get("provider_requests") != 0
            or raw.get("data_writes") != 0
        ):
            raise ValueError
        started = _public_timestamp(raw.get("started_at"))
        return (
            raw.get("scheduled_for") == scheduled_for.isoformat()
            or started is not None and datetime.fromisoformat(started) >= scheduled_for
        )
    except (OSError, ValueError, TypeError, KeyError):
        raise RuntimeError("WEEKLY_AUDIT_FAILED") from None


def _run_owned_audit(
    manager: HistoricalDataManager, *, status_path: Path, products: tuple[str, ...],
    now: Callable[[], datetime], payload: dict[str, Any],
) -> dict[str, Any]:
    # Status is a local diagnostic output; no Catalog, DB, provider, or data lake write.
    _atomic_write_status(status_path, payload)
    try:
        lease = manager.catalog.acquire_maintenance_lock()
    except Exception as exc:
        payload.update(status="failed", error_code="WEEKLY_AUDIT_FAILED",
                       error_stage="maintenance_lock", error_type=safe_error_type(exc),
                       finished_at=_local_timestamp(now()).isoformat(), updated_at=_local_timestamp(now()).isoformat())
        _atomic_write_status(status_path, payload)
        return payload
    if lease is None:
        payload.update(status="skipped_busy", finished_at=payload["started_at"])
        _atomic_write_status(status_path, payload)
        return payload
    try:
        stage = "audit"
        def observe(event: AuditProgressEvent) -> None:
            if event.state == "completed" and type(event.finding_count) is int:
                payload["partial_finding_count"] += event.finding_count
            payload.update(current_symbol=event.symbol, completed=event.completed,
                           updated_at=_local_timestamp(now()).isoformat())
            _atomic_write_status(status_path, payload)
        try:
            with readonly_transaction(manager.catalog.session):
                result = manager.audit(AuditRequest(products), observer=observe)
            stage = "result_validation"
            if result.provider_requests or result.applied or result.action != "audit":
                raise ValueError
            findings = _findings(result.as_payload()["findings"], products)
            if result.status not in {"passed", "failed"} or (result.status == "passed") != (not findings):
                raise ValueError
            payload.update(status="findings" if findings else "passed", findings=findings,
                           finding_count=len(findings), through=result.through.isoformat() if result.through else None,
                           completed=len(products), current_symbol=None,
                           findings_complete=True, partial_finding_count=len(findings))
        except Exception as exc:
            payload.update(status="failed", error_code="WEEKLY_AUDIT_FAILED",
                           failed_symbol=payload["current_symbol"], current_symbol=None,
                           error_stage=stage, error_type=safe_error_type(exc))
        payload.update(finished_at=_local_timestamp(now()).isoformat(), updated_at=_local_timestamp(now()).isoformat())
        _atomic_write_status(status_path, payload)
        return payload
    finally:
        lease.release()


def weekly_audit_health(
    path: Path | None, *, identity: Mapping[str, object], products: tuple[str, ...], now: datetime,
    configured_enabled: bool = True,
) -> dict[str, object]:
    """Independent optional summary; never promotes service or historical readiness."""
    local_now = _local_timestamp(now)
    scheduled_for = _current_week_schedule(local_now)
    pending_status = "missed" if local_now >= scheduled_for else "not_run"
    empty = {"status": pending_status, "configured_enabled": configured_enabled,
             "scheduled_for": scheduled_for.isoformat(),
             "readonly": True, "finding_count": None,
             "started_at": None, "updated_at": None, "finished_at": None,
             "completed": None, "total": None, "current_symbol": None,
             "through": None, "scope": "operational_full_history"}
    if not configured_enabled:
        return {**empty, "status": "disabled"}
    if path is None:
        return empty
    try:
        if not os.path.lexists(path):
            prior = _retained_attempt(path, identity, products, local_now)
            if prior is not None:
                # The attempt belongs to an earlier release. Do not project its
                # findings or success as a natural run of the current service.
                return {**empty, "status": "not_run", "error_type": "WEEKLY_AUDIT_PREDECESSOR_ATTEMPT",
                        "predecessor": _predecessor_summary(prior)}
            return empty
        if path.is_symlink():
            raise ValueError
        with path.open("rb") as source:
            content = source.read(MAX_STATUS_BYTES + 1)
        if len(content) > MAX_STATUS_BYTES:
            raise ValueError
        return _project_status(json.loads(content), identity, products, local_now, empty)
    except (OSError, ValueError, TypeError, KeyError):
        return {**empty, "status": "invalid"}


def _project_status(raw, identity, products, now, empty):
    local_now = _local_timestamp(now)
    scheduled_for = _current_week_schedule(local_now)
    try:
        if (not isinstance(raw, Mapping) or not _identity_valid(identity)
                or type(raw.get("schema_version")) is not int or raw["schema_version"] not in {1, 2}
                or raw.get("command") != "data.weekly-audit" or raw.get("readonly") is not True
                or raw.get("scope") != "operational_full_history" or raw.get("products") != list(products)
                or any(raw.get(key) != identity[key] for key in ("runtime_root", "runtime_commit"))
                or type(raw.get("provider_requests")) is not int or raw["provider_requests"] != 0
                or type(raw.get("data_writes")) is not int or raw["data_writes"] != 0):
            raise ValueError
        if raw["schema_version"] == 2:
            trigger = raw.get("trigger")
            scheduled = raw.get("scheduled_for")
            if trigger not in {"manual", "scheduled"} or (
                trigger == "manual" and scheduled is not None
            ) or (
                trigger == "scheduled"
                and (
                    not isinstance(scheduled, str)
                    or _public_timestamp(scheduled) is None
                    or _current_week_schedule(datetime.fromisoformat(scheduled))
                    != datetime.fromisoformat(scheduled)
                )
            ):
                raise ValueError
        status = raw.get("status")
        if status not in {"passed", "findings", "failed", "running", "skipped_busy"}:
            raise ValueError
        started, updated, finished = (_public_timestamp(raw.get(key)) for key in ("started_at", "updated_at", "finished_at"))
        if started is None or updated is None or not datetime.fromisoformat(started) <= datetime.fromisoformat(updated) <= now:
            raise ValueError
        if status == "running":
            if raw.get("finished_at") is not None:
                raise ValueError
        elif finished is None or not datetime.fromisoformat(started) <= datetime.fromisoformat(finished) <= datetime.fromisoformat(updated):
            raise ValueError
        findings = _findings(raw.get("findings"), products)
        through = raw.get("through")
        if through is not None and (not isinstance(through, str) or date.fromisoformat(through) > now.date()):
            raise ValueError
        if status == "passed" and through is None:
            raise ValueError
        completed, total, count = (raw.get(key) for key in ("completed", "total", "finding_count"))
        if (type(completed) is not int or type(total) is not int or total != len(products)
                or not 0 <= completed <= total or type(count) is not int or count != len(findings)
                or raw.get("current_symbol") not in (None, *products)
                or (status in {"passed", "findings"} and completed != total)
                or (status == "passed" and count != 0) or (status == "findings" and count == 0)
                or (raw.get("error_code") != ("WEEKLY_AUDIT_FAILED" if status == "failed" else None))):
            raise ValueError
        diagnostic_keys = {"findings_complete", "partial_finding_count", "failed_symbol", "error_stage", "error_type"}
        diagnostics = {}
        if diagnostic_keys.intersection(raw):
            if not diagnostic_keys.issubset(raw):
                raise ValueError
            complete, partial = raw["findings_complete"], raw["partial_finding_count"]
            symbol, stage, kind = raw["failed_symbol"], raw["error_stage"], raw["error_type"]
            if (type(complete) is not bool or type(partial) is not int or partial < 0
                    or symbol not in (None, *products)
                    or (complete != (status in {"passed", "findings"}))
                    or (complete and partial != count)
                    or (status != "failed" and any(v is not None for v in (symbol, stage, kind)))
                    or (status == "failed" and (stage not in {"maintenance_lock", "audit", "result_validation"}
                        or kind not in {"TIMEOUT", "IO_ERROR", "DATABASE_ERROR", "VALIDATION_ERROR", "AUDIT_ERROR"}))
                    or (stage == "maintenance_lock" and symbol is not None)):
                raise ValueError
            diagnostics = {key: raw[key] for key in diagnostic_keys}
        if now - datetime.fromisoformat(updated) > (timedelta(hours=2) if status == "running" else timedelta(days=8)):
            status = "stuck" if status == "running" else "stale"
        started_value = datetime.fromisoformat(started)
        scheduled_value = raw.get("scheduled_for")
        current_attempt = (
            scheduled_value == scheduled_for.isoformat()
            or started_value >= scheduled_for
        )
        if local_now >= scheduled_for and not current_attempt:
            return empty
        return {**empty, "status": status, "finding_count": count, "started_at": started,
                "updated_at": updated, "finished_at": finished, "completed": completed,
                "total": total, "current_symbol": raw.get("current_symbol"), "through": through, **diagnostics}
    except (OSError, ValueError, TypeError, KeyError):
        return {**empty, "status": "invalid"}


_HISTORY = "weekly-audit-history.json"


def _terminal_attempt(content, identity, products, now):
    raw = json.loads(content)
    if not isinstance(raw, dict):
        raise ValueError
    projected = _project_status(raw, identity, products, now, {"status": "missed"})
    if projected["status"] in {"missed", "stale"}:
        return None
    if projected["status"] not in {"passed", "findings", "failed", "skipped_busy"}:
        raise ValueError
    slot = _current_week_schedule(now)
    if (datetime.fromisoformat(projected["started_at"]) < slot
            or raw.get("trigger") == "scheduled" and raw["scheduled_for"] != slot.isoformat()):
        raise ValueError
    return content


def _retained_attempt(path, identity, products, now):
    history = path.with_name(_HISTORY)
    if now < _current_week_schedule(now) or not os.path.lexists(history):
        return None
    if not _identity_valid(identity):
        raise ValueError
    value = json.loads(file_snapshot(history, limit=MAX_HISTORY_BYTES)[0])
    target = {k: identity[k] for k in ("runtime_root", "runtime_commit")}
    if (not isinstance(value, dict) or value.get("target") != target
            or not isinstance(value.get("original"), str)):
        raise ValueError
    content = value["original"].encode()
    if len(content) > MAX_STATUS_BYTES or sha256(content).hexdigest() != value.get("sha256"):
        raise ValueError
    raw = json.loads(content)
    if not isinstance(raw, dict) or not _identity_valid(raw) or raw["runtime_root"] == target["runtime_root"]:
        raise ValueError
    return _terminal_attempt(content, raw, products, now)


def _predecessor_summary(content: bytes) -> dict[str, object]:
    """Keep handover bytes intact and expose only the previous service's validated result."""
    raw = json.loads(content)
    return {
        "runtime_commit": raw["runtime_commit"],
        "status": raw["status"], "finished_at": raw["finished_at"],
        "through": raw.get("through"), "completed": raw["completed"], "total": raw["total"],
        "finding_count": raw["finding_count"] if raw["status"] in {"passed", "findings"} else None,
    }


def preserve_weekly_attempt(previous, candidate, products, now, *, check_only):
    """Under the deployment and maintenance guards, carry only the consumed Saturday slot."""
    now = _local_timestamp(now)
    if now < _current_week_schedule(now):
        return
    source = Path(previous.root) / ".run/weekly-audit-status.json"
    target = Path(candidate.root) / ".run/weekly-audit-status.json"
    owner = {"runtime_root": previous.root, "runtime_commit": previous.commit}
    successor = {"runtime_root": candidate.root, "runtime_commit": candidate.commit}
    if (not _identity_valid(owner) or not _identity_valid(successor) or source == target
            or target.parent.resolve() != target.parent or os.path.lexists(target)):
        raise ValueError
    if os.path.lexists(target.parent):
        with safe_directory(target.parent):
            pass
    with safe_directory(source.parent):
        if os.path.lexists(source):
            raw = file_snapshot(source, limit=MAX_STATUS_BYTES)[0]
            content = _terminal_attempt(raw, owner, products, now)
        else:
            content = _retained_attempt(source, owner, products, now)
    history = target.with_name(_HISTORY)
    if os.path.lexists(history):
        if content is None or _retained_attempt(target, successor, products, now) != content:
            raise ValueError
        return
    if check_only or content is None:
        return
    publish_history(history, {"original": content.decode(), "sha256": sha256(content).hexdigest(),
                              "target": successor}, compact=True)
    if _retained_attempt(target, successor, products, now) != content:
        raise ValueError

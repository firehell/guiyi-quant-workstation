from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.market_data.historical_data_manager import AuditProgressEvent, MaintenanceResult
from tests.data_foundation.test_daily_maintenance import daily_manager  # noqa: F401
from tests.data_foundation.test_historical_data_manager import session as seeded_session


NOW = datetime.fromisoformat("2026-09-12T09:00:00+08:00")
IDENTITY = {"runtime_root": "/fixture/runtime", "runtime_commit": "a" * 40}


@pytest.fixture
def session():
    with Session(create_engine("sqlite://")) as value:
        yield value


def test_weekly_acquires_before_readonly_and_retains_crash_visibility(tmp_path, session):
    from app.market_data.weekly_audit import run_weekly_audit
    events = []
    path = tmp_path / "weekly-audit-status.json"
    def acquire():
        assert not session.in_transaction()
        events.append("lease")
        return SimpleNamespace(release=lambda: events.append("released"))
    def audit(request, *, observer):
        assert session.scalar(text("PRAGMA query_only")) == 1
        assert request.products == ("au",) and request.through is None
        payload = json.loads(path.read_text())
        assert payload["status"] == "running"
        observer(AuditProgressEvent("started", 0, 1, "au", None))
        raise KeyboardInterrupt()
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session, acquire_maintenance_lock=acquire), audit=audit)
    with pytest.raises(KeyboardInterrupt):
        run_weekly_audit(manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW)
    assert events == ["lease", "released"]
    assert not session.in_transaction()
    assert json.loads(path.read_text())["status"] == "running"


def test_busy_weekly_does_not_open_transaction_or_audit(tmp_path, session):
    from app.market_data.weekly_audit import run_weekly_audit
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session, acquire_maintenance_lock=lambda: None))
    payload = run_weekly_audit(manager, status_path=tmp_path / "status.json", products=("au",),
                               identity=IDENTITY, now=lambda: NOW)
    assert payload["status"] == "skipped_busy"
    assert not session.in_transaction()
    assert payload["provider_requests"] == 0 and payload["data_writes"] == 0


def test_weekly_result_and_health_identity_age_and_progress(tmp_path, session):
    from app.market_data.weekly_audit import run_weekly_audit, weekly_audit_health
    path = tmp_path / "status.json"
    assert weekly_audit_health(
        path, identity=IDENTITY, products=("au",),
        now=NOW - timedelta(minutes=1), configured_enabled=True,
    )["status"] == "not_run"
    assert weekly_audit_health(
        path, identity=IDENTITY, products=("au",),
        now=NOW, configured_enabled=True,
    )["status"] == "missed"
    assert weekly_audit_health(
        path, identity=IDENTITY, products=("au",),
        now=NOW, configured_enabled=False,
    )["status"] == "disabled"
    def audit(request, *, observer):
        assert session.scalar(text("PRAGMA query_only")) == 1
        observer(AuditProgressEvent("completed", 1, 1, "au", 0))
        return MaintenanceResult("audit", "passed", NOW.date(), 0, 0, 0, 0, 0)
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session,
        acquire_maintenance_lock=lambda: SimpleNamespace(release=lambda: None)), audit=audit)
    result = run_weekly_audit(manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW)
    assert result["status"] == "passed" and result["completed"] == 1
    assert result["findings_complete"] is True and result["partial_finding_count"] == 0
    assert result["findings"] == [] and result["readonly"] is True
    assert weekly_audit_health(path, identity=IDENTITY, products=("au",), now=NOW)["status"] == "passed"
    assert weekly_audit_health(path, identity={**IDENTITY, "runtime_commit": "b" * 40}, products=("au",), now=NOW)["status"] == "invalid"
    assert weekly_audit_health(path, identity=IDENTITY, products=("au",), now=NOW + timedelta(days=9))["status"] == "stale"


def test_scheduled_weekly_runs_once_per_due_week_without_retry(tmp_path, session):
    from app.market_data.weekly_audit import run_scheduled_weekly_audit
    path = tmp_path / "status.json"
    calls = []
    def audit(request, *, observer):
        calls.append(request.products)
        return MaintenanceResult("audit", "passed", NOW.date(), 0, 0, 0, 0, 0)
    manager = SimpleNamespace(catalog=SimpleNamespace(
        session=session,
        acquire_maintenance_lock=lambda: SimpleNamespace(release=lambda: None),
    ), audit=audit)

    first = run_scheduled_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW,
    )
    before = path.read_bytes()
    second = run_scheduled_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY,
        now=lambda: NOW + timedelta(hours=1),
    )

    assert first["status"] == "passed"
    assert first["trigger"] == "scheduled"
    assert first["scheduled_for"] == NOW.isoformat()
    assert second["status"] == "already_attempted"
    assert calls == [("au",)]
    assert path.read_bytes() == before


def test_scheduled_weekly_is_noop_before_due_and_busy_attempt_is_terminal(tmp_path, session):
    from app.market_data.weekly_audit import run_scheduled_weekly_audit
    path = tmp_path / "status.json"
    manager = SimpleNamespace(catalog=SimpleNamespace(
        session=session, acquire_maintenance_lock=lambda: None,
    ), audit=lambda *args, **kwargs: pytest.fail("busy audit must not run"))

    early = run_scheduled_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY,
        now=lambda: NOW - timedelta(minutes=1),
    )
    first = run_scheduled_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW,
    )
    second = run_scheduled_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY,
        now=lambda: NOW + timedelta(hours=1),
    )

    assert early["status"] == "not_due"
    assert first["status"] == "skipped_busy"
    assert second["status"] == "already_attempted"


def test_scheduled_weekly_failed_attempt_is_not_retried(tmp_path, session):
    from app.market_data.weekly_audit import run_scheduled_weekly_audit
    path = tmp_path / "status.json"
    calls = []
    def acquire():
        calls.append("acquire")
        raise OSError("private failure")
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session, acquire_maintenance_lock=acquire))

    first = run_scheduled_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW,
    )
    second = run_scheduled_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY,
        now=lambda: NOW + timedelta(hours=1),
    )

    assert first["status"] == "failed"
    assert second["status"] == "already_attempted"
    assert calls == ["acquire"]


def test_scheduled_weekly_does_not_repeat_current_schema_v1_attempt(tmp_path, session):
    from app.market_data.weekly_audit import run_scheduled_weekly_audit, run_weekly_audit
    path = tmp_path / "status.json"
    calls = []
    manager = SimpleNamespace(catalog=SimpleNamespace(
        session=session,
        acquire_maintenance_lock=lambda: SimpleNamespace(release=lambda: None),
    ), audit=lambda *args, **kwargs: (
        calls.append("audit")
        or MaintenanceResult("audit", "passed", NOW.date(), 0, 0, 0, 0, 0)
    ))
    run_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW,
    )
    payload = json.loads(path.read_text())
    payload.pop("trigger")
    payload.pop("scheduled_for")
    payload["schema_version"] = 1
    path.write_text(json.dumps(payload))

    result = run_scheduled_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY,
        now=lambda: NOW + timedelta(hours=1),
    )

    assert result["status"] == "already_attempted"
    assert calls == ["audit"]


def test_scheduled_weekly_writer_contention_is_observable_but_not_persisted(
    tmp_path, session, monkeypatch,
):
    from contextlib import nullcontext
    from app.market_data import weekly_audit
    path = tmp_path / "status.json"
    monkeypatch.setattr(
        weekly_audit, "_status_writer_guard", lambda _: nullcontext(False),
    )
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session))

    result = weekly_audit.run_scheduled_weekly_audit(
        manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW,
    )

    assert result["status"] == "skipped_busy"
    assert not path.exists()


def test_real_audit_composition_never_initializes_provider(tmp_path, session, monkeypatch):
    from app.db.base import Base
    from app.market_data import composition, rqdata_adapter
    from app.market_data.weekly_audit import run_weekly_audit
    from app.models import Exchange, Instrument
    Base.metadata.create_all(session.get_bind())
    session.add(Exchange(code="SHFE", name="SHFE"))
    session.add(Instrument(symbol="au", name="gold", exchange_code="SHFE", is_active=True))
    session.commit()
    monkeypatch.setattr(composition, "canonical_root", lambda: tmp_path / "canonical")
    monkeypatch.setattr(rqdata_adapter, "RQDataClient", lambda: pytest.fail("provider must stay uninitialized"))
    manager = composition.build_historical_data_manager(session)
    result = run_weekly_audit(manager, status_path=tmp_path / "status.json", products=("au",),
                               identity=IDENTITY, now=lambda: NOW)
    assert result["status"] == "findings"
    assert result["finding_count"] > 0
    assert result["provider_requests"] == 0 and result["data_writes"] == 0
    assert not (tmp_path / "canonical").exists()


def test_weekly_lock_error_replaces_previous_passed_with_latest_failed(tmp_path, session):
    from app.market_data.weekly_audit import run_weekly_audit, weekly_audit_health
    path = tmp_path / "status.json"
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session,
        acquire_maintenance_lock=lambda: SimpleNamespace(release=lambda: None)),
        audit=lambda *args, **kwargs: MaintenanceResult("audit", "passed", NOW.date(), 0, 0, 0, 0, 0))
    run_weekly_audit(manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW)
    assert weekly_audit_health(path, identity=IDENTITY, products=("au",), now=NOW)["status"] == "passed"
    def acquire():
        assert not session.in_transaction()
        assert json.loads(path.read_text())["status"] == "running"
        raise OSError("private database detail")
    manager.catalog.acquire_maintenance_lock = acquire
    manager.audit = lambda *args, **kwargs: pytest.fail("lock failure must not audit")
    result = run_weekly_audit(manager, status_path=path, products=("au",), identity=IDENTITY,
                              now=lambda: NOW + timedelta(minutes=1))
    assert result["status"] == "failed" and result["error_code"] == "WEEKLY_AUDIT_FAILED"
    assert result["completed"] == 0 and result["through"] is None
    assert weekly_audit_health(path, identity=IDENTITY, products=("au",), now=NOW + timedelta(minutes=1))["status"] == "failed"
    assert "private" not in path.read_text()
    assert not session.in_transaction()


def test_public_audit_operational_selection_and_readonly(tmp_path, session):
    import io
    from contextlib import nullcontext
    from app.guiyi_cli.main import main
    from app.market_data.operational_universe import load_operational_products
    from app.market_data.catalog import MarketCatalog
    output = io.StringIO()
    def audit(request, **kwargs):
        assert request.products == load_operational_products()
        assert session.scalar(text("PRAGMA query_only")) == 1
        return MaintenanceResult("audit", "passed", NOW.date(), 0, 0, 0, 0, 0)
    manager = SimpleNamespace(catalog=MarketCatalog(session, tmp_path), audit=audit)
    result = main(["data", "audit", "--universe", "operational"],
                  session_factory=lambda: nullcontext(session), manager_factory=lambda _: manager,
                  stdout=output, stderr=io.StringIO())
    assert result == 0
    assert json.loads(output.getvalue())["status"] == "passed"


def _assert_full_audit_preserves_facts(manager, path):
    import hashlib
    from sqlalchemy import delete
    from app.market_data.domain import DatasetKey
    from app.market_data.weekly_audit import run_weekly_audit
    from app.models import MainContractMap
    db = manager.catalog.session
    key = DatasetKey("continuous", "jm", "MAIN", "1m")
    old = manager.catalog.all_partitions(key)[0]
    old.file_path.write_bytes(b"old January corruption")
    db.execute(delete(MainContractMap).where(MainContractMap.trade_date == datetime(2025, 1, 10).date()))
    db.commit()
    def fingerprint():
        from app.models import (Exchange, Instrument, Contract, TradingCalendar, TradingSession,
                                MainContractMap, MarketDataset, MarketPartition)
        rows = {table.name: tuple(sorted(repr(tuple(row)) for row in db.execute(table.select()).all()))
                for table in (model.__table__ for model in (Exchange, Instrument, Contract, TradingCalendar,
                              TradingSession, MainContractMap, MarketDataset, MarketPartition))}
        files = {str(file.relative_to(manager.store.root)): hashlib.sha256(file.read_bytes()).hexdigest()
                 for file in manager.store.root.rglob("*") if file.is_file()}
        db.rollback()
        return rows, files
    before = fingerprint()
    manager.provider.calls.clear()
    manager.metadata.calls.clear()
    result = run_weekly_audit(manager, status_path=path, products=("jm",), identity=IDENTITY,
                              now=lambda: NOW)
    assert result["status"] == "findings"
    assert any(item["code"] == "MAIN_CONTRACT_MAP_MISSING" for item in result["findings"])
    assert any(item["dataset"] == ["continuous", "jm", "MAIN", "1m"]
               and item["month"] == 1 and item["category"] == "physical" for item in result["findings"])
    assert not manager.provider.calls and not manager.metadata.calls
    assert fingerprint() == before


def test_weekly_full_history_detects_old_corruption_and_map_hole_without_writes(tmp_path):
    # Reuse the authoritative Calendar/Session/physical-history fixture in a fresh session.
    generator = seeded_session.__wrapped__()
    db = next(generator)
    try:
        manager = daily_manager.__wrapped__(db, tmp_path)
        _assert_full_audit_preserves_facts(manager, tmp_path / "weekly.json")
    finally:
        generator.close()


@pytest.mark.parametrize("gap", ["calendar", "session"])
def test_weekly_detects_interior_metadata_hole_without_rank1(tmp_path, gap):
    from sqlalchemy import delete
    from app.models import MainContractMap, TradingCalendar, TradingSession
    from app.market_data.weekly_audit import run_weekly_audit
    generator = seeded_session.__wrapped__()
    db = next(generator)
    try:
        manager = daily_manager.__wrapped__(db, tmp_path)
        day = datetime(2025, 1, 10).date()
        db.execute(delete(MainContractMap).where(MainContractMap.trade_date == day))
        if gap == "calendar":
            db.execute(delete(TradingCalendar).where(TradingCalendar.trade_date == day))
        else:
            db.execute(delete(TradingSession).where(TradingSession.effective_from == day))
        db.commit()
        result = run_weekly_audit(manager, status_path=tmp_path / "weekly.json", products=("jm",),
                                  identity=IDENTITY, now=lambda: NOW)
        assert result["status"] == "findings"
        assert any(item["code"] == "HISTORICAL_SESSION_FACT_MISSING"
                   for item in result["findings"])
    finally:
        generator.close()


def test_failed_audit_preserves_location_and_partial_count_without_exception_text(tmp_path, session):
    from app.market_data.weekly_audit import run_weekly_audit
    released = []
    def audit(request, *, observer):
        observer(AuditProgressEvent("completed", 1, 2, "au", 3))
        observer(AuditProgressEvent("started", 1, 2, "i", None))
        raise ValueError("secret-credential SQL private-address")
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session,
        acquire_maintenance_lock=lambda: SimpleNamespace(release=lambda: released.append(True))), audit=audit)
    path = tmp_path / "status.json"
    result = run_weekly_audit(manager, status_path=path, products=("au", "i"),
                              identity=IDENTITY, now=lambda: NOW)
    assert result["status"] == "failed"
    assert result["failed_symbol"] == "i"
    assert result["error_stage"] == "audit"
    assert result["error_type"] == "VALIDATION_ERROR"
    assert result["partial_finding_count"] == 3
    assert result["findings_complete"] is False
    assert result["finding_count"] == 0 and result["findings"] == []
    assert "secret-credential" not in path.read_text()
    assert released == [True] and not session.in_transaction()


def test_failed_audit_lock_is_sanitized_and_incomplete(tmp_path, session):
    from app.market_data.weekly_audit import run_weekly_audit
    def acquire():
        raise OSError("secret-credential")
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session, acquire_maintenance_lock=acquire))
    result = run_weekly_audit(manager, status_path=tmp_path / "status.json", products=("au",),
                              identity=IDENTITY, now=lambda: NOW)
    assert result["error_stage"] == "maintenance_lock"
    assert result["error_type"] == "IO_ERROR"
    assert result["failed_symbol"] is None
    assert result["findings_complete"] is False


@pytest.mark.parametrize("field,value", [("error_type", "secret-text"), ("partial_finding_count", -1),
    ("findings_complete", False), ("failed_symbol", "bad"), ("error_stage", "arbitrary")])
def test_health_rejects_invalid_diagnostics(tmp_path, session, field, value):
    from app.market_data.weekly_audit import run_weekly_audit, weekly_audit_health
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session,
        acquire_maintenance_lock=lambda: SimpleNamespace(release=lambda: None)),
        audit=lambda *args, **kwargs: MaintenanceResult("audit", "passed", NOW.date(), 0, 0, 0, 0, 0))
    path = tmp_path / "status.json"
    result = run_weekly_audit(manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW)
    result[field] = value
    path.write_text(json.dumps(result))
    assert weekly_audit_health(path, identity=IDENTITY, products=("au",), now=NOW)["status"] == "invalid"


def test_failed_health_exposes_safe_diagnostics(tmp_path, session):
    from app.market_data.weekly_audit import run_weekly_audit, weekly_audit_health
    def audit(*args, **kwargs):
        raise TimeoutError("private")
    manager = SimpleNamespace(catalog=SimpleNamespace(session=session,
        acquire_maintenance_lock=lambda: SimpleNamespace(release=lambda: None)), audit=audit)
    path = tmp_path / "status.json"
    run_weekly_audit(manager, status_path=path, products=("au",), identity=IDENTITY, now=lambda: NOW)
    health = weekly_audit_health(path, identity=IDENTITY, products=("au",), now=NOW)
    assert health["status"] == "failed" and health["error_type"] == "TIMEOUT"
    assert health["findings_complete"] is False and health["partial_finding_count"] == 0


def _handover(path, **changes):
    from hashlib import sha256
    from app.market_data.weekly_audit import _new_payload
    original = _new_payload(products=("au",), identity={"runtime_root": "/previous", "runtime_commit": "b" * 40},
                            started=NOW, trigger="scheduled", scheduled_for=NOW)
    original.update(status="passed", through="2026-09-11", completed=1, findings_complete=True,
                    finished_at=NOW.isoformat())
    original.update(changes)
    content = json.dumps(original)
    history = path.with_name("weekly-audit-history.json")
    history.write_text(json.dumps({"target": IDENTITY, "original": content, "sha256": sha256(content.encode()).hexdigest()}))
    return history


def test_weekly_handover_is_separate_and_only_consumes_this_week(tmp_path):
    from app.market_data.weekly_audit import run_scheduled_weekly_audit, weekly_audit_health
    from app.schemas.runtime import RuntimeWeeklyAuditHealth
    path = tmp_path.resolve() / "weekly-audit-status.json"
    history = _handover(path)
    before = history.read_bytes()
    args = dict(products=("au",), identity=IDENTITY)
    result = RuntimeWeeklyAuditHealth(**weekly_audit_health(path, now=NOW, **args))
    assert result.status == "not_run" and result.error_type == "WEEKLY_AUDIT_PREDECESSOR_ATTEMPT"
    assert result.completed is result.through is result.finding_count is None
    assert result.predecessor.model_dump() == dict(runtime_commit="b" * 40, status="passed", finished_at=NOW.isoformat(),
        through="2026-09-11", completed=1, total=1, finding_count=0)
    assert run_scheduled_weekly_audit(None, status_path=path, now=lambda: NOW, **args)["status"] == "already_attempted"
    assert not path.exists() and before == history.read_bytes()
    assert weekly_audit_health(path, now=NOW + timedelta(days=2), **args).get("predecessor") is None
    assert weekly_audit_health(path, now=NOW + timedelta(days=7), **args)["status"] == "missed"
    manager = SimpleNamespace(catalog=SimpleNamespace(acquire_maintenance_lock=lambda: None))
    next_week = run_scheduled_weekly_audit(manager, status_path=path, now=lambda: NOW + timedelta(days=7), **args)
    assert next_week["status"] == "skipped_busy"


def test_weekly_handover_keeps_incomplete_result_and_prefers_current_status(tmp_path):
    from app.market_data.weekly_audit import weekly_audit_health
    path = tmp_path.resolve() / "weekly-audit-status.json"
    _handover(path, status="skipped_busy", completed=0, findings_complete=False, through=None)
    args = dict(products=("au",), identity=IDENTITY, now=NOW)
    result = weekly_audit_health(path, **args)
    assert result["predecessor"]["status"] == "skipped_busy"
    assert result["predecessor"]["finding_count"] is None
    path.write_text("{}")
    assert weekly_audit_health(path, **args)["status"] == "invalid"


@pytest.mark.parametrize("fault", ["digest", "target", "products", "running", "writes", "symlink"])
def test_invalid_handover_neither_clears_alert_nor_rearms_schedule(tmp_path, fault):
    from app.market_data.weekly_audit import run_scheduled_weekly_audit, weekly_audit_health
    path = tmp_path.resolve() / "weekly-audit-status.json"
    changes = {"products": {"products": ["ag"]}, "running": {"status": "running", "finished_at": None,
               "findings_complete": False}, "writes": {"data_writes": 1}}
    history = _handover(path, **changes.get(fault, {}))
    if fault in {"digest", "target"}:
        record = json.loads(history.read_text())
        record["sha256" if fault == "digest" else "target"] = "invalid"
        history.write_text(json.dumps(record))
    elif fault == "symlink":
        history.symlink_to(history.rename(history.with_suffix(".other")))
    args = dict(products=("au",), identity=IDENTITY)
    assert weekly_audit_health(path, now=NOW, **args)["status"] == "invalid"
    with pytest.raises(RuntimeError, match="WEEKLY_AUDIT_FAILED"):
        run_scheduled_weekly_audit(None, status_path=path, now=lambda: NOW, **args)
    assert not path.exists()

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.services import runtime_health as health


def _build(monkeypatch, *, reference=None, live=None):
    monkeypatch.delenv('GUIYI_RUNTIME_COMMIT', raising=False)
    monkeypatch.setattr(health, 'resolve_service_binding', lambda _: None)
    monkeypatch.setattr(health, '_collect_db_health', lambda _: {'status': 'ok'})
    monkeypatch.setattr(health, '_collect_redis_health', lambda _: (None, {'status': 'ok'}))
    monkeypatch.setattr(health, '_collect_live_market_health', lambda *a, **k: live or {'status': 'ok'})
    monkeypatch.setattr(health, '_collect_after_market_health', lambda *a, **k: {'status': 'ok'})
    monkeypatch.setattr(health, '_collect_reference_owner_health', lambda *a: reference or {'status': 'disabled'})
    monkeypatch.setattr(health, 'weekly_audit_health', lambda *a, **k: {'status': 'disabled'})
    monkeypatch.setattr(health, 'load_operational_products', lambda: ())
    return health.build_runtime_health(None, now=datetime(2026, 10, 30, 13, 6, tzinfo=UTC),
        live_runtime_enabled=True, after_market_automation_enabled=True,
        weekly_audit_enabled=False)


def test_partial_archive_is_an_operational_failure(monkeypatch):
    result = _build(monkeypatch, reference={"status": "degraded", "error_type": "newow_indicator_archive_partial",
                                             "indicator_archive_unavailable": 2})
    assert result["status"] == "degraded"
    assert result["components"]["indicator_archive"]["indicator_archive_unavailable"] == 2


@pytest.mark.parametrize('status,expected', [('unknown', 'degraded'), ('disabled', 'ok'),
                                            ('invalid', 'degraded')])
def test_reference_unknown_identity_is_not_disabled(monkeypatch, status, expected):
    result = _build(monkeypatch, reference={'status': status})
    assert result['status'] == expected


def test_live_data_lag_remains_operational_failure(monkeypatch):
    result = _build(monkeypatch, live={'status': 'degraded', 'coverage_state': 'lagging'})
    assert result['status'] == 'degraded'


@pytest.mark.parametrize("stage,count", [("current", None), ("partial", 0), ("partial", True),
                                        ("current", 1), ("current", -1), ("unknown", 0)])
def test_invalid_archive_proof_fails_closed(monkeypatch, stage, count):
    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_minute")
    now = datetime(2026, 10, 30, 13, 6, tzinfo=UTC)
    state = {"generation": 43, "pid": 17, "phase": "active", "at": now.isoformat(),
             "proof": {"reference_retired": True, "indicator_archive": stage,
                       "indicator_archive_unavailable": count}}
    result = health._reference_owner_health(SimpleNamespace(generation=43),
        {"status": "matched", "loaded_pid": 17}, state, now)
    assert result["error_type"] == "newow_indicator_archive_proof_unavailable"
    assert health._service_health_status("indicator_archive", result) == "degraded"


def test_reference_owner_clock_is_sampled_after_read_without_relaxing_future(
    monkeypatch,
):
    from datetime import datetime, UTC, timedelta
    from types import SimpleNamespace
    from app.services import runtime_health as health
    from app import runtime_handover

    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_minute")
    start = datetime(2026, 11, 4, 7, tzinfo=UTC)

    class Clock(datetime):
        current = start

        @classmethod
        def now(cls, tz=None):
            return cls.current

    state = {
        "pid": 1,
        "phase": "active",
        "generation": 57,
        "ready": True,
        "at": (start + timedelta(seconds=2)).isoformat(),
        "proof": {
            "reference_retired": True, "indicator_archive": "current", "indicator_archive_unavailable": 0,
        },
    }

    def read(_):
        Clock.current = start + timedelta(seconds=3)
        return state

    monkeypatch.setattr(health, "datetime", Clock)
    monkeypatch.setattr(
        health,
        "resolve_service_binding",
        lambda _: SimpleNamespace(enabled=True, generation=57),
    )
    monkeypatch.setattr(runtime_handover, "read_service_state", read)
    identity = {
        "services": {"indicator_archive": {"status": "matched", "loaded_pid": 1}}
    }
    assert health._collect_reference_owner_health(None, identity)["status"] == "ok"
    # Explicit historical clocks and genuinely future heartbeats remain strict.
    assert (
        health._collect_reference_owner_health(start, identity)["error_type"]
        == "newow_indicator_archive_proof_stale"
    )

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Exchange, Instrument, TradingCalendar
from app.services.runtime_health import (
    _collect_live_market_health, _collect_market_feed_health, build_runtime_health,
)


@pytest.fixture(autouse=True)
def isolate_runtime_health_from_installed_host(monkeypatch, tmp_path):
    # Explicit tests may override these seams, without reading host service state.
    monkeypatch.setattr("app.services.runtime_health.resolve_service_binding", lambda _service: None)
    monkeypatch.setattr("app.services.runtime_health.PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("GUIYI_RUNTIME_COMMIT", raising=False)


def test_runtime_api_preserves_v3_progress_and_weekly_audit_fields(monkeypatch):
    from fastapi import FastAPI
    from app.api.runtime import router
    api = FastAPI()
    api.include_router(router)
    api.dependency_overrides[get_db] = lambda: None
    progress = {"scheduled_date": "2026-09-09", "started_at": "2026-09-09T18:05:00+08:00",
        "products": ["au"], "stage": "reading", "attempt": 1,
        "updated_at": "2026-09-09T18:06:00+08:00", "stage_started_at": "2026-09-09T18:05:20+08:00",
        "elapsed_seconds": 60.0, "current_symbol": "au", "current_partition": None,
        "counters": {"reading": {"completed": 7}}, "stage_durations": {"reading": 1.0}, "retry_at": None}
    weekly = {"status": "not_run", "readonly": True, "scope": "operational_full_history", "through": None}
    monkeypatch.setattr("app.api.runtime.build_runtime_health", lambda _: {
        "status": "ok", "generated_at": "2026-09-09T18:06:00+08:00", "components": {
            "db": {"status": "ok"}, "redis": {"status": "ok"}, "live_market": {"status": "ok"},
            "after_market": {"status": "pending", "current_run": progress}, "weekly_audit": weekly}})
    payload = TestClient(api).get("/api/runtime/health").json()
    assert payload["components"]["after_market"]["current_run"] == progress
    assert payload["components"]["weekly_audit"]["status"] == "not_run"
    assert payload["components"]["weekly_audit"]["scope"] == "operational_full_history"
    assert payload["runtime_identity"] is None


def test_runtime_api_exposes_verified_service_identity_and_health_summaries(monkeypatch):
    from fastapi import FastAPI
    from app.api.runtime import router

    api = FastAPI()
    api.include_router(router)
    api.dependency_overrides[get_db] = lambda: None
    at = "2026-11-29T12:00:00+00:00"
    release_fields = {"runtime_commit": "a" * 40, "runtime_tag": "v1.16.166", "runtime_generation": 107}
    services = {
        "api": {"status": "matched", "loaded_pid": 42, "process_state": "running", **release_fields},
        "after_market": {"status": "matched", "process_state": "idle", **release_fields},
        "live_market": {"status": "mismatch", "error_type": "runtime_identity_mismatch"},
        "market-feed": {"status": "unknown", "error_type": "runtime_binding_registry_drift"},
    }
    summaries = {
        "indicator_archive": {"status": "degraded", "last_heartbeat_at": at,
                             "error_type": "reference_owner_proof_stale"},
        "late_provider_recovery": {"status": "degraded", "error_type": "LATE_RECOVERY_STATE_INVALID",
                                   "last_heartbeat_at": None},
        "market_feed": {"status": "unknown", "error_type": "runtime_identity_unavailable",
                        "last_heartbeat_at": None},
    }
    monkeypatch.setattr("app.api.runtime.build_runtime_health", lambda _: {
        "status": "degraded", "generated_at": at, "runtime_identity": {"status": "mismatch", "services": services},
        "components": {
            "db": {"status": "ok"}, "redis": {"status": "ok"}, "live_market": {"status": "unknown"},
            "after_market": {"status": "ok"},
            **summaries,
        },
    })
    response = TestClient(api).get("/api/runtime/health")
    assert response.status_code == 200
    result = response.json()
    for key, service in services.items():
        actual = result["runtime_identity"]["services"][key]
        assert {field: actual[field] for field in service} == service
    assert result["runtime_identity"]["services"]["after_market"]["loaded_pid"] is None
    assert result["runtime_identity"]["services"]["market-feed"]["runtime_generation"] is None
    assert {key: result["components"][key] for key in summaries} == summaries
    assert result["components"]["db"]["status"] == result["components"]["redis"]["status"] == "ok"


@pytest.mark.parametrize(("override", "status", "error_type"), [
    ({}, "ok", None),
    ({"runtime_generation": 6}, "unknown", "market_feed_heartbeat_identity_mismatch"),
    ({"generated_at": "2026-11-29T11:59:20+00:00"}, "degraded", "market_feed_heartbeat_stale"),
    ({"input_failure": "private provider details"}, "degraded", "market_feed_input_unavailable"),
])
def test_market_feed_heartbeat_observation_is_bound_to_service_identity(override, status, error_type):
    now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    base = {"runtime_root": "/verified-root", "runtime_commit": "a" * 40,
            "runtime_tag": "v1.2.3", "runtime_generation": 7}
    heartbeat = {**base, "generated_at": now.isoformat(), "available": True, **override}

    class FeedRedis:
        def get(self, key):
            assert key == "live:feed:heartbeat"
            return json.dumps(heartbeat)

    observed = _collect_market_feed_health(FeedRedis(), {"status": "matched", **base}, now)
    assert observed["status"] == status
    assert observed["error_type"] == error_type
    assert "private provider details" not in str(observed)
    assert (observed.get("last_heartbeat_at") is None) == (status == "unknown")


def test_runtime_health_endpoint_exposes_market_runtime_components(
    monkeypatch, tmp_path
) -> None:
    TestingSessionLocal = _session_factory()

    def override_get_db():
        with TestingSessionLocal() as session:
            yield session

    monkeypatch.setattr(
        "app.services.runtime_health.get_redis_connection", lambda: FakeRedis()
    )
    monkeypatch.setattr(
        "app.services.runtime_health._market_runtime_activation_enabled", lambda: False
    )

    monkeypatch.setattr(
        "app.api.runtime.build_runtime_health",
        lambda session: build_runtime_health(session, after_market_status_path=None),
    )
    app.dependency_overrides[get_db] = override_get_db
    try:
        response = TestClient(app).get("/api/runtime/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["readonly"] is True
    assert payload["would_start_services"] is False
    assert payload["would_enqueue_jobs"] is False
    assert "would_send_notifications" not in payload
    assert set(payload["components"]) == {
        "db",
        "redis",
        "live_market",
        "after_market",
        "weekly_audit",
        "indicator_archive",
        "late_provider_recovery",
        "market_feed",
    }
    assert payload["components"]["live_market"] == {
        "status": "disabled",
        "configured_enabled": False,
        "operational_count": 0,
        "subscribed_count": 0,
        "last_heartbeat_at": None,
        "last_bar_at": None,
        "phase_counts": {},
        "coverage": {},
        "coverage_state": "unverified",
        "error_type": None,
        "error_message": None,
    }
    assert payload["components"]["after_market"] == {
        "status": "disabled",
        "configured_enabled": False,
        "run_state": "disabled",
        "expected_trading_day": None,
        "current_run": None,
        "last_run": None,
        "last_successful_trading_day": None,
        "last_failure": None,
        "error_type": None,
        "error_message": None,
    }


def test_runtime_health_marks_fresh_live_heartbeat_ok() -> None:
    now = datetime(2026, 8, 10, 1, 2, tzinfo=UTC)
    redis = FakeRedis(
        values={
            "live:heartbeat": json.dumps(
                {
                    "generated_at": now.isoformat(),
                    "operational_count": 4,
                    "subscribed_count": 4,
                    "last_bar_at": (now - timedelta(minutes=1)).isoformat(),
                    "phase_counts": {"trading": 4},
                    "coverage_schema_version": 1,
                    "coverage": {
                        symbol: {"state": "ok", "trading_day": "2026-08-10", "contract": symbol.upper(), "expected_bar_end": now.isoformat(), "last_observed_bar_end": now.isoformat(), "first_missing_bar_end": None}
                        for symbol in ("a", "ag", "cu", "rb")
                    },
                    "available": True,
                }
            )
        }
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        payload = build_runtime_health(
            session,
            redis_factory=lambda: redis,
            now=now,
            live_runtime_enabled=True,
            after_market_status_path=None,
        )

    live = payload["components"]["live_market"]
    assert payload["status"] == "ok"
    assert live["status"] == "ok"
    assert live["configured_enabled"] is True
    assert live["operational_count"] == 4
    assert live["subscribed_count"] == 4
    assert live["last_heartbeat_at"] == now.isoformat()
    assert live["last_bar_at"] == (now - timedelta(minutes=1)).isoformat()
    assert live["phase_counts"] == {"trading": 4}
    assert live["coverage_state"] == "ok"


def test_unknown_phase_cannot_reuse_old_ok_coverage_and_mixed_phase_keeps_known_product() -> None:

    now = datetime(2026, 9, 22, 13, 2, tzinfo=UTC)
    heartbeat = {
        "generated_at": now.isoformat(), "operational_count": 2,
        "subscribed_count": 1, "last_bar_at": now.isoformat(),
        "phase_counts": {"UNKNOWN": 1, "TRADING": 1},
        "phase_by_product": {"a": "UNKNOWN", "ag": "TRADING"},
        "available": True, "coverage_schema_version": 1,
        "coverage": {symbol: {"state": "ok", "sessions": [{"start": now.isoformat(), "end": now.isoformat()}]}
                     for symbol in ("a", "ag")},
    }
    live = _collect_live_market_health(
        FakeRedis(values={"live:heartbeat": json.dumps(heartbeat)}), now=now,
        configured_enabled=True, freshness_seconds=300,
    )
    assert live["status"] == "degraded"
    assert live["coverage_state"] == "unverified"
    assert live["coverage"]["a"]["state"] == "unverified"
    assert live["coverage"]["a"]["sessions"] == []
    assert live["coverage"]["ag"]["state"] == "ok"
    del heartbeat["phase_by_product"]
    old = _collect_live_market_health(
        FakeRedis(values={"live:heartbeat": json.dumps(heartbeat)}), now=now,
        configured_enabled=True, freshness_seconds=300,
    )
    assert old["coverage"]["ag"]["state"] == "unverified"


@pytest.mark.parametrize(
    "phases,available,age,coverage_state,expected",
    [
        ({"CLOSED": 2}, True, 0, "unverified", "ok"),
        ({"CLOSED": 1, "TRADING": 1}, True, 0, "unverified", "degraded"),
        ({"UNKNOWN": 2}, True, 0, "unverified", "degraded"),
        ({"CLOSED": 1}, True, 0, "unverified", "degraded"),
        ({"CLOSED": 2, "UNKNOWN": 1}, True, 0, "unverified", "degraded"),
        ({"CLOSED": 2}, False, 0, "unverified", "degraded"),
        ({"CLOSED": 2}, True, 301, "unverified", "degraded"),
        ({"CLOSED": 2}, True, -1, "unverified", "degraded"),
        ({"CLOSED": 2}, True, 0, "lagging", "degraded"),
    ],
)
def test_closed_live_health_preserves_coverage_and_real_failures(
    phases, available, age, coverage_state, expected,
) -> None:

    now = datetime(2026, 9, 18, 11, 46, tzinfo=UTC)
    heartbeat = {
        "generated_at": (now - timedelta(seconds=age)).isoformat(),
        "operational_count": 2, "subscribed_count": 0, "last_bar_at": None,
        "phase_counts": phases, "available": available, "coverage_schema_version": 1,
        "coverage": {s: {"state": coverage_state, "contract": None, "sessions": []}
                     for s in ("a", "ag")},
    }
    live = _collect_live_market_health(
        FakeRedis(values={"live:heartbeat": json.dumps(heartbeat)}), now=now,
        configured_enabled=True, freshness_seconds=300,
    )
    assert live["status"] == expected
    assert live["coverage_state"] == coverage_state
    assert live["coverage"]["a"]["contract"] is None


@pytest.mark.parametrize("trading_count,closed_count", [(1, 1), (45, 15)])
@pytest.mark.parametrize("fault", [
    None, "trading_unverified", "closed_lagging", "missing_phases",
    "mismatched_phases", "unknown_phase", "incomplete_counts",
    "legacy_coverage", "list_phase", "dict_phase", "break_unverified",
    "stale", "future", "unavailable",
])
def test_mixed_live_health_exempts_only_verified_closed_products(
    trading_count, closed_count, fault,
) -> None:

    now = datetime(2026, 9, 28, 13, 2, tzinfo=UTC)
    trading = [f"trading{index}" for index in range(trading_count)]
    closed = [f"closed{index}" for index in range(closed_count)]
    heartbeat = {
        "generated_at": now.isoformat(), "available": True,
        "operational_count": trading_count + closed_count,
        "subscribed_count": trading_count, "last_bar_at": now.isoformat(),
        "phase_counts": {"TRADING": trading_count, "CLOSED": closed_count},
        "phase_by_product": {
            **dict.fromkeys(trading, "TRADING"), **dict.fromkeys(closed, "CLOSED"),
        },
        "coverage_schema_version": 1,
        "coverage": {
            **{s: {"state": "ok", "sessions": []} for s in trading},
            **{s: {"state": "unverified", "sessions": []} for s in closed},
        },
    }
    if fault == "trading_unverified":
        heartbeat["coverage"][trading[0]]["state"] = "unverified"
    elif fault == "closed_lagging":
        heartbeat["coverage"][closed[0]]["state"] = "lagging"
    elif fault == "missing_phases":
        heartbeat.pop("phase_by_product")
    elif fault == "mismatched_phases":
        heartbeat["phase_by_product"][closed[0]] = "TRADING"
    elif fault == "unknown_phase":
        heartbeat["phase_by_product"][closed[0]] = "UNKNOWN"
        heartbeat["phase_counts"]["CLOSED"] -= 1
        heartbeat["phase_counts"]["UNKNOWN"] = 1
    elif fault == "incomplete_counts":
        heartbeat["phase_counts"]["CLOSED"] -= 1
    elif fault == "legacy_coverage":
        heartbeat.pop("coverage_schema_version")
    elif fault in {"list_phase", "dict_phase"}:
        heartbeat["phase_by_product"][closed[0]] = [] if fault == "list_phase" else {}
    elif fault == "break_unverified":
        heartbeat["phase_by_product"][closed[0]] = "BREAK"
        heartbeat["phase_counts"]["CLOSED"] -= 1
        heartbeat["phase_counts"]["BREAK"] = 1
    elif fault in {"stale", "future"}:
        age = 301 if fault == "stale" else -1
        heartbeat["generated_at"] = (now - timedelta(seconds=age)).isoformat()
    elif fault == "unavailable":
        heartbeat["available"] = False

    live = _collect_live_market_health(
        FakeRedis(values={"live:heartbeat": json.dumps(heartbeat)}), now=now,
        configured_enabled=True, freshness_seconds=300,
    )
    assert live["status"] == ("ok" if fault is None else "degraded")
    if fault is None:
        assert live["coverage_state"] == "unverified"
        assert all(live["coverage"][s]["state"] == "unverified" for s in closed)
        assert all(live["coverage"][s]["state"] == "ok" for s in trading)


def test_runtime_health_exposes_one_stalled_live_product() -> None:
    now = datetime(2026, 8, 10, 1, 2, tzinfo=UTC)
    heartbeat = {
        "generated_at": now.isoformat(),
        "operational_count": 2,
        "subscribed_count": 2,
        "last_bar_at": now.isoformat(),
        "phase_counts": {"trading": 2},
        "available": True,
        "coverage_schema_version": 1,
        "coverage": {
            "a": {"state": "ok"},
            "ag": {"state": "lagging", "first_missing_bar_end": (now - timedelta(minutes=6)).isoformat()},
        },
    }
    with _session_factory()() as session:
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(values={"live:heartbeat": json.dumps(heartbeat)}),
            now=now,
            live_runtime_enabled=True,
            after_market_status_path=None,
        )
    live = payload["components"]["live_market"]
    assert live["status"] == "degraded"
    assert live["coverage_state"] == "lagging"
    assert live["coverage"]["ag"]["first_missing_bar_end"] == (now - timedelta(minutes=6)).isoformat()


def test_archived_live_gap_does_not_mask_a_new_gap_or_lose_the_old_endpoint() -> None:
    now = datetime(2026, 12, 8, 13, 15, tzinfo=UTC)
    old_gap = "2026-12-07T13:08:00+00:00"
    new_gap = "2026-12-08T13:10:00+00:00"
    expected = "2026-12-08T13:14:00+00:00"
    heartbeat = {
        "generated_at": now.isoformat(), "operational_count": 3, "subscribed_count": 3,
        "phase_counts": {"TRADING": 3}, "available": True, "coverage_schema_version": 1,
        "coverage": {
            symbol: {"state": "lagging", "first_missing_bar_end": first, "previous_unresolved": old_gap,
                     "expected_bar_end": expected, "last_observed_bar_end": expected}
            for symbol, first in (("a", old_gap), ("ag", new_gap), ("c", old_gap))
        },
    }

    def find_archive(symbol, endpoint):
        assert endpoint.isoformat() == old_gap
        return date(2026, 12, 8) if symbol in {"a", "ag"} else None

    live = _collect_live_market_health(
        FakeRedis(values={"live:heartbeat": json.dumps(heartbeat)}), now=now,
        configured_enabled=True, freshness_seconds=300, archived_gap_day=find_archive,
    )
    ready, current, unknown = (live["coverage"][symbol] for symbol in ("a", "ag", "c"))
    assert ready["state"] == "ok"
    assert ready["first_missing_bar_end"] is None
    assert ready["archived_first_missing_bar_end"] == old_gap
    assert ready["archived_gap_trading_day"] == "2026-12-08"
    assert current["first_missing_bar_end"] == new_gap
    assert current["archived_first_missing_bar_end"] == old_gap
    assert unknown["first_missing_bar_end"] == old_gap
    assert live["status"] == "degraded"


def test_runtime_health_missing_or_stale_live_heartbeat_only_degrades_when_enabled() -> (
    None
):
    now = datetime(2026, 8, 10, 1, 10, tzinfo=UTC)
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        disabled = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=now,
            live_runtime_enabled=False,
            after_market_status_path=None,
        )
        stale = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(
                values={
                    "live:heartbeat": json.dumps(
                        {
                            "generated_at": (now - timedelta(minutes=6)).isoformat(),
                            "operational_count": 4,
                            "subscribed_count": 4,
                            "last_bar_at": None,
                            "phase_counts": {"trading": 4},
                            "available": True,
                        }
                    )
                }
            ),
            now=now,
            live_runtime_enabled=True,
            live_freshness_seconds=300,
            after_market_status_path=None,
        )

    assert disabled["status"] == "ok"
    assert disabled["components"]["db"]["status"] == "ok"
    assert disabled["components"]["live_market"]["status"] == "disabled"
    assert stale["status"] == "degraded"
    assert stale["components"]["db"]["status"] == "ok"
    assert stale["components"]["live_market"]["status"] == "degraded"
    assert stale["components"]["live_market"]["error_type"] == "live_heartbeat_stale"


def test_runtime_health_is_disabled_before_local_market_runtime_activation(
    monkeypatch, tmp_path
) -> None:
    """The API must remain fail-closed without the fixed local activation marker."""
    monkeypatch.setattr("app.services.runtime_health.PROJECT_ROOT", tmp_path)
    monkeypatch.setattr("app.services.runtime_health.resolve_service_binding", lambda _service: None)
    # An env var in the API process cannot stand in for the explicit local activation.
    monkeypatch.setenv("GUIYI_MARKET_RUNTIME_ENABLED", "1")
    TestingSessionLocal = _session_factory()

    with TestingSessionLocal() as session:
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            after_market_status_path=None,
        )

    live = payload["components"]["live_market"]
    assert live["configured_enabled"] is False
    assert live["status"] == "disabled"


def test_runtime_health_uses_local_activation_marker_not_process_environment(
    monkeypatch, tmp_path
) -> None:
    """A marker enables missing-heartbeat degradation; another launchd job's env cannot."""
    monkeypatch.setattr("app.services.runtime_health.PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("GUIYI_MARKET_RUNTIME_ENABLED", "0")
    marker = tmp_path / ".run" / "market-runtime-enabled"
    marker.parent.mkdir()
    marker.write_text("enabled\n", encoding="utf-8")
    TestingSessionLocal = _session_factory()

    with TestingSessionLocal() as session:
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            after_market_status_path=None,
        )

    live = payload["components"]["live_market"]
    assert live["configured_enabled"] is True
    assert live["status"] == "degraded"
    assert live["error_type"] == "live_heartbeat_missing"


def test_weekly_audit_marker_distinguishes_disabled_and_missed(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("app.services.runtime_health.PROJECT_ROOT", tmp_path)
    monkeypatch.setattr("app.services.runtime_health.resolve_service_binding", lambda _service: None)
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    TestingSessionLocal = _session_factory()
    now = datetime.fromisoformat("2026-09-19T09:00:00+08:00")
    status_path = tmp_path / ".run" / "weekly-audit-status.json"

    with TestingSessionLocal() as session:
        disabled = build_runtime_health(
            session, redis_factory=lambda: FakeRedis(), now=now,
            after_market_status_path=None, weekly_audit_status_path=status_path,
        )
        marker = tmp_path / ".run" / "weekly-audit-enabled"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("enabled\n", encoding="utf-8")
        missed = build_runtime_health(
            session, redis_factory=lambda: FakeRedis(), now=now,
            after_market_status_path=None, weekly_audit_status_path=status_path,
        )

    assert disabled["components"]["weekly_audit"]["status"] == "disabled"
    assert missed["components"]["weekly_audit"]["status"] == "missed"
    assert missed["status"] == disabled["status"]


def test_enabled_after_market_is_pending_before_its_first_runtime_run(
    monkeypatch, tmp_path
) -> None:
    """新 detached Runtime 不迁移旧状态时应显示待首跑，而不是误报未启用。"""
    missing_status = tmp_path / "after-market-status.json"
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    TestingSessionLocal = _session_factory()

    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 21), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 10, 19, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=missing_status,
        )

    after_market = payload["components"]["after_market"]
    assert payload["status"] == "ok"
    assert after_market == {
        "status": "pending",
        "configured_enabled": True,
        "run_state": "pending",
        "expected_trading_day": "2026-08-21",
        "current_run": None,
        "last_run": None,
        "last_successful_trading_day": None,
        "last_failure": None,
        "error_type": None,
        "error_message": None,
    }


def test_enabled_after_market_preserves_activation_state_after_completed_run(
    monkeypatch, tmp_path
) -> None:
    """已完成的盘后状态不能覆盖 Runtime activation 的真实值。"""
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(
        json.dumps(
            {
                "last_run": {
                    "trading_day": "2026-08-10",
                    "status": "passed",
                    "attempts": 1,
                    "started_at": "2026-08-10T17:00:00+08:00",
                    "finished_at": "2026-08-10T17:30:00+08:00",
                    "products": ["jm"],
                    "error_code": None,
                },
                "last_successful_trading_day": "2026-08-10",
                "last_failure": None,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    TestingSessionLocal = _session_factory()

    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 10), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 11, 8, 0, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "ok"
    assert after_market["configured_enabled"] is True


def test_after_market_health_exposes_weekly_consumer_check_without_promoting_it(
    monkeypatch, tmp_path
) -> None:
    status_path = tmp_path / "after-market-status.json"
    check = {
        "status": "incomplete", "frequency": "1w",
        "trading_day": "2026-08-10", "checked_at": "2026-08-10T17:31:00+08:00",
        "case_count": 3, "main_ready_count": 0, "reference_ready_count": 0,
        "auxiliary_ready_count": 0, "budget_exhausted": False,
        "failures": [], "warmup_proposals": [],
    }
    status_path.write_text(json.dumps({
        "schema_version": 3,
        "current_run": None,
        "last_run": {
            "trading_day": "2026-08-10", "status": "passed", "attempts": 1,
            "started_at": "2026-08-10T17:00:00+08:00",
            "finished_at": "2026-08-10T17:30:00+08:00",
            "products": ["jm"], "error_code": None,
        },
        "last_successful_trading_day": "2026-08-10",
        "last_failure": None,
        "consumer_checks": {"newow_w1": check},
    }), encoding="utf-8")
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session, exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 10), True),)},
        )
        payload = build_runtime_health(
            session, redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 11, 8, 0, tzinfo=UTC),
            live_runtime_enabled=False, after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )
    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "ok"
    assert after_market["consumer_checks"]["newow_w1"]["status"] == "incomplete"
    assert after_market["consumer_checks"]["newow_w1"]["freshness"] == "unverified"
    assert after_market["consumer_checks"]["newow_w1"]["freshness_reason"] == "INPUT_REVISION_NOT_RECHECKED"
    assert "freshness" not in json.loads(status_path.read_text())["consumer_checks"]["newow_w1"]


def test_after_market_health_preserves_consumer_check_on_failed_run(
    monkeypatch, tmp_path,
) -> None:
    status_path = tmp_path / "after-market-status.json"
    check = {
        "status": "incomplete", "frequency": "1w",
        "trading_day": "2026-08-10", "checked_at": "2026-08-10T18:01:00+08:00",
        "case_count": 123, "main_ready_count": 120, "reference_ready_count": 120,
        "auxiliary_ready_count": 600, "budget_exhausted": False,
        "failures": [], "warmup_proposals": [],
    }
    status_path.write_text(json.dumps({
        "schema_version": 3,
        "current_run": None,
        "last_run": {
            "trading_day": "2026-08-10", "status": "failed", "attempts": 1,
            "started_at": "2026-08-10T17:00:00+08:00",
            "finished_at": "2026-08-10T18:00:00+08:00",
            "products": ["jm"], "error_code": "UPDATE_FAILED",
        },
        "last_successful_trading_day": "2026-08-09",
        "last_failure": {
            "trading_day": "2026-08-10", "error_code": "UPDATE_FAILED",
        },
        "consumer_checks": {"newow_w1": check},
    }), encoding="utf-8")
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session, exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 10), True),)},
        )
        payload = build_runtime_health(
            session, redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 10, 10, 30, tzinfo=UTC),
            live_runtime_enabled=False, after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "failed"
    assert after_market["consumer_checks"]["newow_w1"]["status"] == "incomplete"


@pytest.mark.parametrize(
    "legacy_payload",
    (
        pytest.param(
            json.dumps(
                {
                    "last_run": {
                        "trading_day": "2026-08-10",
                        "status": "passed",
                        "attempts": 1,
                        "started_at": "2026-08-10T18:05:00+08:00",
                        "finished_at": "2026-08-10T18:10:00+08:00",
                        "products": ["jm"],
                        "error_code": None,
                    },
                    "last_successful_trading_day": "2026-08-10",
                    "last_failure": None,
                }
            ),
            id="valid-legacy-status",
        ),
        pytest.param("{invalid-json", id="invalid-legacy-status"),
    ),
)
def test_disabled_after_market_ignores_legacy_status_file(
    tmp_path,
    legacy_payload: str,
) -> None:
    """Activation state is authoritative even when an old status file remains."""
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(legacy_payload, encoding="utf-8")
    TestingSessionLocal = _session_factory()

    with TestingSessionLocal() as session:
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 10, 10, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=False,
            after_market_status_path=status_path,
        )

    assert payload["components"]["after_market"] == {
        "status": "disabled",
        "configured_enabled": False,
        "run_state": "disabled",
        "expected_trading_day": None,
        "current_run": None,
        "last_run": None,
        "last_successful_trading_day": None,
        "last_failure": None,
        "error_type": None,
        "error_message": None,
    }


def test_after_market_before_cutoff_is_pending_and_excludes_today(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products",
        lambda: ("jm",),
        raising=False,
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={
                "DCE": (
                    (date(2026, 8, 21), True),
                    (date(2026, 8, 24), True),
                )
            },
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 10, 19, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=tmp_path / "missing.json",
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "pending"
    assert after_market["run_state"] == "pending"
    assert after_market["expected_trading_day"] == "2026-08-21"


def test_after_market_completed_today_before_cutoff_is_healthy(
    monkeypatch, tmp_path
) -> None:
    """Expected day controls due/missed only; local today bounds recorded chronology."""
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(
        json.dumps(_completed_after_market_status()),
        encoding="utf-8",
    )
    TestingSessionLocal = _session_factory()

    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={
                "DCE": (
                    (date(2026, 8, 21), True),
                    (date(2026, 8, 24), True),
                )
            },
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 10, 10, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "ok"
    assert after_market["run_state"] == "completed"
    assert after_market["expected_trading_day"] == "2026-08-21"
    assert after_market["last_successful_trading_day"] == "2026-08-24"


def test_after_market_missing_at_cutoff_is_degraded_missed(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products",
        lambda: ("jm",),
        raising=False,
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 24), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 10, 20, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=tmp_path / "missing.json",
        )

    after_market = payload["components"]["after_market"]
    assert payload["status"] == "degraded"
    assert after_market["status"] == "degraded"
    assert after_market["run_state"] == "missed"
    assert after_market["expected_trading_day"] == "2026-08-24"
    assert after_market["error_type"] == "after_market_run_missed"


def test_after_market_weekend_missing_status_remains_pending(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products",
        lambda: ("jm",),
        raising=False,
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={
                "DCE": (
                    (date(2026, 8, 21), True),
                    (date(2026, 8, 22), False),
                )
            },
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 22, 11, 0, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=tmp_path / "missing.json",
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "pending"
    assert after_market["run_state"] == "pending"
    assert after_market["expected_trading_day"] == "2026-08-21"


@pytest.mark.parametrize(
    ("day_offset", "last_status", "scope_matches", "expected_state"),
    [
        (4, "skipped", True, "retained"),
        (4, "skipped", False, "degraded"),
        (0, None, False, "degraded"),
        (4, "failed", True, "failed"),
    ],
)
def test_after_market_reads_formal_archive_across_scope_change(
    monkeypatch, tmp_path, day_offset, last_status, scope_matches, expected_state,
):
    from types import SimpleNamespace

    from app.market_data.market_archive import retain_archive_status
    from app.schemas.runtime import RuntimeAfterMarketHealth
    from app.services import runtime_health
    from tests.data_foundation.test_market_archive import DAY, FINISHED, _status

    products = ("jm",) if scope_matches else ("jm", "im")
    status_path = tmp_path / "after-market-status.json"
    archive_root = tmp_path / "formal-archive"
    retain_archive_status(_status(), now=FINISHED, archive_root=archive_root, formal=True)
    monkeypatch.setattr(runtime_health, "DEFAULT_AFTER_MARKET_STATUS_PATH", status_path)
    monkeypatch.setattr(
        runtime_health, "resolve_service_binding",
        lambda service: SimpleNamespace(root=str(tmp_path), enabled=True) if service == "after-market" else None,
    )
    monkeypatch.setattr(runtime_health, "load_operational_products", lambda: products)
    monkeypatch.setattr("app.market_data.market_archive.formal_archive_root", lambda: archive_root)
    now = FINISHED + timedelta(days=day_offset)
    monkeypatch.setattr(runtime_health, "_expected_after_market_day", lambda *args, **kwargs: (DAY, day_offset == 0))
    if last_status is not None:
        run_day = DAY if last_status == "failed" else DAY + timedelta(days=2)
        started = FINISHED + (run_day - DAY)
        status_path = tmp_path / ".run" / status_path.name
        status_path.parent.mkdir()
        status_path.write_text(json.dumps({
            "schema_version": 3, "current_run": None, "last_successful_trading_day": None,
            "last_run": {
                "status": last_status, "trading_day": DAY.isoformat(), "products": list(products),
                "started_at": started.isoformat(), "finished_at": started.isoformat(),
                "attempts": 0 if last_status == "skipped" else 1,
                "error_code": "NON_TRADING_DAY" if last_status == "skipped" else "RQDATA_NOT_READY",
            },
        }))
    with _session_factory()() as session:
        payload = build_runtime_health(
            session, redis_factory=FakeRedis, now=now, live_runtime_enabled=False,
            after_market_automation_enabled=True, after_market_status_path=tmp_path / "after-market-status.json",
        )
    health = RuntimeAfterMarketHealth.model_validate(payload["components"]["after_market"])
    assert health.run_state == expected_state
    if expected_state == "retained":
        assert health.last_run.status == "skipped"
        assert health.last_successful_trading_day == DAY.isoformat()
        assert health.retained_archive.model_dump() == {
            "trading_day": DAY.isoformat(), "finished_at": FINISHED.isoformat(), "product_count": 1,
        }
    else:
        assert health.retained_archive is None


def test_after_market_current_scope_awaits_own_archive_when_predecessor_closed(monkeypatch):
    from types import SimpleNamespace

    from app.market_data import market_archive
    from app.market_data.operational_universe import load_operational_products
    from app.market_data.product_retirement import retained_predecessor_market_scopes
    from app.schemas.runtime import RuntimeAfterMarketHealth
    from app.services import runtime_health

    products = load_operational_products()
    monkeypatch.setattr(market_archive, "formal_archive_root", lambda: None)
    previous_scope = retained_predecessor_market_scopes(products)[0]
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    today = now.date()
    monkeypatch.setattr(market_archive, "current_retained_receipt", lambda *_args, **_kwargs:
                        SimpleNamespace(trading_day=today, revisions=dict.fromkeys(previous_scope)))
    snapshot = {
        "status": "degraded", "run_state": "missed", "configured_enabled": True,
        "expected_trading_day": today.isoformat(), "error_type": "after_market_run_missed",
        "last_successful_trading_day": None,
    }
    result = RuntimeAfterMarketHealth.model_validate(runtime_health._with_retained_archive(snapshot, now=now))
    assert (result.status, result.run_state) == ("degraded", "degraded")
    assert result.error_type == "after_market_predecessor_scope_archived"
    assert result.last_successful_trading_day is None
    assert result.retained_archive is None


def test_after_market_stale_success_is_degraded_missed(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products",
        lambda: ("jm",),
        raising=False,
    )
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(
        json.dumps(
            {
                "last_run": {
                    "trading_day": "2026-08-20",
                    "status": "passed",
                    "attempts": 1,
                    "started_at": "2026-08-20T18:05:00+08:00",
                    "finished_at": "2026-08-20T18:15:00+08:00",
                    "products": ["jm"],
                    "error_code": None,
                },
                "last_successful_trading_day": "2026-08-20",
                "last_failure": None,
            }
        ),
        encoding="utf-8",
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 21), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 8, 0, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "degraded"
    assert after_market["run_state"] == "missed"
    assert after_market["expected_trading_day"] == "2026-08-21"


@pytest.mark.parametrize(
    ("started_at", "now", "run_state", "status", "error_type"),
    (
        (
            "2026-08-24T18:05:00+08:00",
            datetime(2026, 8, 24, 11, 0, tzinfo=UTC),
            "running",
            "degraded",
            None,
        ),
        (
            "2026-08-24T18:05:00+08:00",
            datetime(2026, 8, 24, 12, 6, tzinfo=UTC),
            "stuck",
            "degraded",
            "after_market_run_stuck",
        ),
        (
            "2026-08-24T22:05:00+08:00",
            datetime(2026, 8, 24, 11, 0, tzinfo=UTC),
            "degraded",
            "degraded",
            "after_market_current_run_invalid",
        ),
        (
            "invalid",
            datetime(2026, 8, 24, 11, 0, tzinfo=UTC),
            "degraded",
            "degraded",
            "after_market_current_run_invalid",
        ),
    ),
)
def test_after_market_current_run_age_is_fail_closed(
    monkeypatch,
    tmp_path,
    started_at: str,
    now: datetime,
    run_state: str,
    status: str,
    error_type: str | None,
) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products",
        lambda: ("jm",),
        raising=False,
    )
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "current_run": {
                    "scheduled_date": "2026-08-24",
                    "started_at": started_at,
                    "products": ["jm"],
                },
                "last_run": None,
                "last_successful_trading_day": None,
                "last_failure": None,
            }
        ),
        encoding="utf-8",
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 24), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=now,
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == status
    assert after_market["run_state"] == run_state
    assert after_market["error_type"] == error_type
    assert payload["status"] != "ok"
    assert after_market["current_run"] == (
        None
        if started_at == "invalid"
        else {
            "scheduled_date": "2026-08-24",
            "started_at": started_at,
            "products": ["jm"],
        }
    )


def test_current_archive_progress_is_visible_with_predecessor_status(monkeypatch, tmp_path):
    from app.market_data.operational_universe import load_operational_products
    from app.market_data.product_retirement import predecessor_59_market_scope
    from app.services import runtime_health

    products = load_operational_products()
    predecessor = predecessor_59_market_scope(products)
    now = datetime(2026, 8, 24, 11, 0, tzinfo=UTC)
    monkeypatch.setattr(runtime_health, "_expected_after_market_day", lambda *args, **kwargs: (now.date(), True))
    path = tmp_path / "after-market-status.json"
    path.write_text(json.dumps({
        "schema_version": 3,
        "current_run": {"scheduled_date": "2026-08-24", "started_at": "2026-08-24T10:05:00+00:00",
                        "stage": "provider", "attempt": 1, "elapsed_seconds": 15,
                        "updated_at": "2026-08-24T10:05:15+00:00",
                        "stage_started_at": "2026-08-24T10:05:10+00:00", "counters": {},
                        "stage_durations": {}, "products": list(products)},
        "last_run": {"status": "passed", "trading_day": "2026-08-21", "attempts": 1,
                     "products": list(predecessor), "started_at": "2026-08-21T10:05:00+00:00",
                     "finished_at": "2026-08-21T10:09:00+00:00"},
        "last_successful_trading_day": "2026-08-21",
    }))
    with _session_factory()() as session:
        health = runtime_health._collect_current_after_market_health(
            session, path, now=now, configured_enabled=True,
        )
    assert health["run_state"] == "running"
    assert health["current_run"]["products"] == list(products)
    assert health["last_successful_trading_day"] is None


@pytest.mark.parametrize(("due", "expected_state"), [(False, "pending"), (True, "missed")])
def test_predecessor_archive_status_does_not_hide_current_deadline(monkeypatch, tmp_path, due, expected_state):
    from app.market_data.operational_universe import load_operational_products
    from app.market_data.product_retirement import predecessor_51_market_scope
    from app.services import runtime_health

    now = datetime(2026, 8, 24, 11, 0, tzinfo=UTC)
    monkeypatch.setattr(runtime_health, "_expected_after_market_day", lambda *args, **kwargs: (now.date(), due))
    path = tmp_path / "after-market-status.json"
    path.write_text(json.dumps({
        "schema_version": 3,
        "current_run": None,
        "last_run": {"status": "passed", "trading_day": "2026-08-21", "attempts": 1,
                     "products": list(predecessor_51_market_scope(load_operational_products())),
                     "started_at": "2026-08-21T10:05:00+00:00",
                     "finished_at": "2026-08-21T10:09:00+00:00"},
        "last_successful_trading_day": "2026-08-21",
    }))
    with _session_factory()() as session:
        health = runtime_health._collect_current_after_market_health(session, path, now=now, configured_enabled=True)
    assert health["run_state"] == expected_state
    assert health["error_type"] == ("after_market_run_missed" if due else None)
    assert health["last_successful_trading_day"] is None


def test_after_market_valid_current_run_does_not_mask_invalid_last_run(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "current_run": {
                    "scheduled_date": "2026-08-24",
                    "started_at": "2026-08-24T18:05:00+08:00",
                    "products": ["jm"],
                },
                "last_run": {"status": "passed"},
                "last_successful_trading_day": "2026-08-21",
                "last_failure": None,
            }
        ),
        encoding="utf-8",
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 24), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 11, 0, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert payload["status"] == "degraded"
    assert after_market["status"] == "degraded"
    assert after_market["run_state"] == "degraded"
    assert after_market["error_type"] == "after_market_status_invalid"


@pytest.mark.parametrize("missing_product", (False, True))
def test_after_market_expected_day_unavailable_or_non_unique_fails_closed(
    monkeypatch, tmp_path, missing_product: bool
) -> None:
    products = ("jm", "rb") if not missing_product else ("jm", "missing")
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products",
        lambda: products,
        raising=False,
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",), "SHFE": ("rb",)},
            days={
                "DCE": ((date(2026, 8, 21), True),),
                "SHFE": ((date(2026, 8, 20), True),),
            },
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 8, 0, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=tmp_path / "missing.json",
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "degraded"
    assert after_market["run_state"] == "degraded"
    assert after_market["expected_trading_day"] is None
    assert after_market["error_type"] == "after_market_expected_day_invalid"


def test_after_market_cutoff_requires_explicit_today_calendar_fact(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 21), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 10, 20, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=tmp_path / "missing.json",
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "degraded"
    assert after_market["run_state"] == "degraded"
    assert after_market["expected_trading_day"] is None
    assert after_market["error_type"] == "after_market_expected_day_invalid"


def test_after_market_present_invalid_last_run_with_valid_success_fails_closed(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(
        json.dumps(
            {
                "last_run": {"status": "passed"},
                "last_successful_trading_day": "2026-08-24",
                "last_failure": None,
            }
        ),
        encoding="utf-8",
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 24), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 11, 0, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert payload["status"] == "degraded"
    assert after_market["status"] == "degraded"
    assert after_market["run_state"] == "degraded"
    assert after_market["error_type"] == "after_market_status_invalid"


def test_after_market_future_finalized_success_fails_closed(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(
        json.dumps(
            _completed_after_market_status(
                trading_day="2099-01-01",
                started_at="2099-01-01T18:05:00+08:00",
                finished_at="2099-01-01T18:10:00+08:00",
                last_successful_trading_day="2099-01-01",
            )
        ),
        encoding="utf-8",
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 24), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 11, 0, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert payload["status"] == "degraded"
    assert after_market["status"] == "degraded"
    assert after_market["run_state"] == "degraded"
    assert after_market["error_type"] == "after_market_status_invalid"


@pytest.mark.parametrize(
    "overrides",
    (
        {"finished_at": "2026-08-24T18:04:00+08:00"},
        {"last_successful_trading_day": "2099-01-01"},
        {
            "last_failure": {
                "trading_day": "2099-01-01",
                "error_code": "UPDATE_FAILED",
            }
        },
        {"trading_day": "2026-08-25"},
    ),
)
def test_after_market_finalized_chronology_fails_closed(
    monkeypatch, tmp_path, overrides: dict[str, object]
) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products", lambda: ("jm",)
    )
    raw = _completed_after_market_status()
    last_run_keys = {"trading_day", "started_at", "finished_at"}
    for key, value in overrides.items():
        if key in last_run_keys:
            raw["last_run"][key] = value
        else:
            raw[key] = value
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(json.dumps(raw), encoding="utf-8")
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("jm",)},
            days={"DCE": ((date(2026, 8, 24), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 24, 11, 0, tzinfo=UTC),
            live_runtime_enabled=False,
            after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert after_market["status"] == "degraded"
    assert after_market["run_state"] == "degraded"
    assert after_market["error_type"] == "after_market_status_invalid"


def test_runtime_health_rejects_invalid_utf8_live_heartbeat_without_leaking_bytes() -> (
    None
):
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(
                values={"live:heartbeat": b"\xff\xfetoken=must-not-leak"}
            ),
            live_runtime_enabled=True,
            after_market_status_path=None,
        )

    live = payload["components"]["live_market"]
    assert payload["status"] == "degraded"
    assert live["status"] == "degraded"
    assert live["error_type"] == "live_heartbeat_invalid"
    assert live["error_message"] is None
    assert _contains_no_secret_words(payload)


def test_runtime_health_surfaces_live_dominant_mismatch(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        "app.services.runtime_health.load_operational_products",
        lambda: ("j", "jm", "ap", "ag"),
    )
    status_path = tmp_path / "after-market-status.json"
    status_path.write_text(
        json.dumps(
            {
                "last_run": {
                    "trading_day": "2026-08-10",
                    "status": "failed",
                    "attempts": 2,
                    "started_at": "2026-08-10T17:00:00+08:00",
                    "finished_at": "2026-08-10T18:00:00+08:00",
                    "products": ["j", "jm", "ap", "ag"],
                    "error_code": "LIVE_DOMINANT_MISMATCH",
                    "provider_token": "must-not-leak",
                },
                "last_successful_trading_day": "2026-08-09",
                "last_failure": {
                    "trading_day": "2026-08-10",
                    "error_code": "LIVE_DOMINANT_MISMATCH",
                },
            }
        ),
        encoding="utf-8",
    )
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        _seed_calendar(
            session,
            exchanges={"DCE": ("j", "jm", "ap", "ag")},
            days={"DCE": ((date(2026, 8, 10), True),)},
        )
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(),
            now=datetime(2026, 8, 10, 10, 30, tzinfo=UTC),
            after_market_automation_enabled=True,
            after_market_status_path=status_path,
        )

    after_market = payload["components"]["after_market"]
    assert payload["status"] == "failed"
    assert after_market["status"] == "failed"
    assert after_market["last_run"] == {
        "trading_day": "2026-08-10",
        "status": "failed",
        "attempts": 2,
        "started_at": "2026-08-10T17:00:00+08:00",
        "finished_at": "2026-08-10T18:00:00+08:00",
        "products": ["j", "jm", "ap", "ag"],
        "error_code": "LIVE_DOMINANT_MISMATCH",
    }
    assert after_market["last_successful_trading_day"] == "2026-08-09"
    assert after_market["last_failure"] == {
        "trading_day": "2026-08-10",
        "error_code": "LIVE_DOMINANT_MISMATCH",
    }
    assert _contains_no_secret_words(payload)


def test_runtime_health_returns_failed_payload_when_redis_unavailable() -> None:
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(
                exc=ConnectionError("redis password should-not-leak")
            ),
            now=datetime(2026, 7, 9, 12, 0, tzinfo=UTC),
            after_market_status_path=None,
        )

    assert payload["status"] == "failed"
    assert payload["components"]["db"]["status"] == "ok"
    assert payload["components"]["redis"]["status"] == "failed"
    assert payload["components"]["redis"]["error_type"] == "ConnectionError"
    assert payload["components"]["redis"]["error_message"] is None
    assert _contains_no_secret_words(payload)


def test_runtime_health_never_exposes_arbitrary_exception_messages() -> None:
    """Catches internal paths, hosts, or query text escaping when no secret keyword is present."""
    TestingSessionLocal = _session_factory()
    with TestingSessionLocal() as session:
        payload = build_runtime_health(
            session,
            redis_factory=lambda: FakeRedis(
                exc=ConnectionError(
                    "127.0.0.1 /private/runtime/catalog.db select internal_table"
                )
            ),
            after_market_status_path=None,
        )

    assert payload["components"]["redis"]["error_type"] == "ConnectionError"
    assert payload["components"]["redis"]["error_message"] is None


class FakeRedis:
    def __init__(
        self, exc: Exception | None = None, values: dict[str, object] | None = None
    ) -> None:
        self.exc = exc
        self.values = values or {}

    def ping(self) -> bool:
        if self.exc is not None:
            raise self.exc
        return True

    def get(self, key: str) -> object:
        return self.values.get(key)

    def mget(self, *keys: str) -> list[object]:
        return [self.values.get(key) for key in keys]


def _completed_after_market_status(
    *,
    trading_day: str = "2026-08-24",
    started_at: str = "2026-08-24T18:05:00+08:00",
    finished_at: str = "2026-08-24T18:10:00+08:00",
    last_successful_trading_day: str = "2026-08-24",
) -> dict[str, object]:
    return {
        "schema_version": 2,
        "current_run": None,
        "last_run": {
            "trading_day": trading_day,
            "status": "passed",
            "attempts": 1,
            "started_at": started_at,
            "finished_at": finished_at,
            "products": ["jm"],
            "error_code": None,
            "failure_notification": None,
        },
        "last_successful_trading_day": last_successful_trading_day,
        "last_failure": None,
    }


def _seed_calendar(
    session,
    *,
    exchanges: dict[str, tuple[str, ...]],
    days: dict[str, tuple[tuple[date, bool], ...]],
) -> None:
    for exchange_code, products in exchanges.items():
        session.add(
            Exchange(
                code=exchange_code,
                name=exchange_code,
                country="CN",
                timezone="Asia/Shanghai",
                is_active=True,
            )
        )
        for product in products:
            session.add(
                Instrument(
                    symbol=product,
                    name=product,
                    exchange_code=exchange_code,
                    is_active=True,
                )
            )
        for trade_date, is_trading_day in days.get(exchange_code, ()):
            session.add(
                TradingCalendar(
                    exchange_code=exchange_code,
                    trade_date=trade_date,
                    is_trading_day=is_trading_day,
                    has_night_session=False,
                )
            )
    session.commit()


def _session_factory():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    return TestingSessionLocal


def _contains_no_secret_words(payload: dict) -> bool:
    public = json.loads(json.dumps(payload, ensure_ascii=False, default=str))

    text = json.dumps(public, ensure_ascii=False, default=str).lower()
    return not any(
        secret in text
        for secret in (
            "webhook",
            "token",
            "password",
            "cookie",
            "secret",
            "must-not-leak",
        )
    )


def test_formal_mixed_runtime_cannot_report_disabled_healthy(monkeypatch):
    import app.services.runtime_health as module
    monkeypatch.setenv("GUIYI_RUNTIME_COMMIT", "a" * 40)
    monkeypatch.setattr(module, "deployment_identity_health", lambda **_: {
        "status": "mismatch", "services": {"live_market": {"status": "mismatch"},
        "after_market": {"status": "mismatch"},
        "weekly_audit": {"status": "mismatch"}}})
    with _session_factory()() as session:
        result = build_runtime_health(session, redis_factory=lambda: FakeRedis(),
            live_runtime_enabled=False, after_market_automation_enabled=False,
             weekly_audit_enabled=False,
            )
    assert result["status"] == "degraded"
    assert result["runtime_identity"]["status"] == "mismatch"
    for name in ("live_market", "after_market", "weekly_audit"):
        assert result["components"][name]["status"] == "unknown"
    from app.schemas.runtime import RuntimeHealthOut
    public = RuntimeHealthOut.model_validate(result).model_dump()
    assert public["runtime_identity"]["status"] == "mismatch"


def test_local_runtime_does_not_probe_host(monkeypatch):
    import app.services.runtime_health as module
    monkeypatch.delenv("GUIYI_RUNTIME_COMMIT", raising=False)
    monkeypatch.setattr(module, "deployment_identity_health", lambda **_: pytest.fail("host probe"))
    with _session_factory()() as session:
        result = build_runtime_health(session, redis_factory=lambda: FakeRedis(),
            live_runtime_enabled=False, after_market_automation_enabled=False,
             weekly_audit_enabled=False,
            )
    assert result["runtime_identity"] is None


def test_base_only_formal_install_preserves_default_off_health(monkeypatch):
    import app.services.runtime_health as module
    monkeypatch.setenv("GUIYI_RUNTIME_COMMIT", "a" * 40)
    monkeypatch.setattr(module, "deployment_identity_health", lambda **_: {
        "status": "matched", "services": {name: {"status": "disabled"}
            for name in ("live_market", "after_market", "weekly_audit", "indicator_archive")}})
    with _session_factory()() as session:
        result = build_runtime_health(session, redis_factory=lambda: FakeRedis(),
            live_runtime_enabled=False, after_market_automation_enabled=False,
             weekly_audit_enabled=False,
            )
    assert result["status"] == "ok"
    assert result["components"]["live_market"]["status"] == "disabled"
    assert result["components"]["after_market"]["status"] == "disabled"


@pytest.mark.parametrize("stage,blocked,expected", [("scan", 0, "degraded"), ("cycle", 0, "degraded"), ("cycle", 1, "degraded"), ("observation_quarantined", 1, "degraded")])
def test_retired_strategy_proof_cannot_establish_archive_health(stage, blocked, expected):
    from types import SimpleNamespace
    from app.services.runtime_health import _reference_owner_health
    now = datetime(2026, 10, 13, 2, tzinfo=UTC)
    binding = SimpleNamespace(generation=19)
    identity = {"status": "matched", "loaded_pid": 123}
    state = {"generation": 19, "pid": 123, "phase": "active", "at": now.isoformat(),
        "ready": stage == "cycle" and not blocked, "proof": {"reference_runtime": {
        "stage": stage, "blocked_count": blocked, "blocked_counts": {"REFERENCE_CANONICAL_MISMATCH": blocked}, "ready": not blocked}}}
    result = _reference_owner_health(binding, identity, state, now)
    assert result["status"] == expected
    state["pid"] = 122
    assert _reference_owner_health(binding, identity, state, now)["status"] == "degraded"


@pytest.mark.parametrize(
    ("stage", "count", "status", "error_type"),
    [
        ("partial", 40, "degraded", "newow_indicator_archive_partial"),
        ("current", 0, "ok", None),
        ("waiting_archive", 0, "pending", None),
        ("unavailable", None, "degraded", "newow_indicator_archive_unavailable"),
    ],
)
def test_formal_indicator_archive_proof_and_public_fields(monkeypatch, stage, count, status, error_type):
    from types import SimpleNamespace
    from app.schemas.runtime import RuntimeIndicatorArchiveHealth
    from app.services.runtime_health import _collect_reference_owner_health, _reference_owner_health

    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_minute")
    now = datetime(2026, 12, 7, 11, tzinfo=UTC)
    binding = SimpleNamespace(generation=132, enabled=True, root="/release", commit="a" * 40)
    identity = {"status": "matched", "loaded_pid": 123}
    state = {"generation": 132, "pid": 123, "phase": "active", "at": now.isoformat(),
             "proof": {"reference_retired": True, "reference_receipts": "calculation_paused",
                       "indicator_archive": stage, "indicator_archive_unavailable": count}}
    monkeypatch.setattr("app.services.runtime_health.resolve_service_binding", lambda name: binding)
    monkeypatch.setattr("app.runtime_handover.read_service_state", lambda name: state)

    def read_identity(**options):
        assert options["service_keys"] == {"indicator_archive"}
        return {"services": {"indicator_archive": identity}}

    monkeypatch.setattr("app.services.runtime_health.deployment_identity_health", read_identity)
    business = _collect_reference_owner_health(now, None)
    public = RuntimeIndicatorArchiveHealth.model_validate(business).model_dump()
    assert (public["status"], public["error_type"], public["stage"]) == (status, error_type, stage)
    assert public.get("indicator_archive_unavailable") == count
    state["pid"] = 124
    assert _reference_owner_health(binding, identity, state, now)["error_type"] == "newow_indicator_archive_proof_unavailable"


def test_runtime_live_health_exposes_preparation_separately_without_raw_error_text():
    now = datetime(2026,10,26,14,tzinfo=UTC)
    prep = {'running':True,'error':None,'counts':{'WAITING_SOURCE':1},
            'active':[{'product':'eg','contract':'EG2701','trading_day':'2026-10-27',
                       'frequency':'5m','status':'WAITING_SOURCE','reason':'RQDATA_NOT_READY'}],
            'active_truncated':False,'budgets':{'2026-10-27':{'requests':10,'bars':1000}}}
    heartbeat = {'generated_at':now.isoformat(),'operational_count':0,'subscribed_count':0,
                 'last_bar_at':None,'phase_counts':{},'coverage_schema_version':1,
                 'coverage':{},'available':True,'contract_preparation':prep}
    connection = FakeRedis(values={'live:heartbeat':json.dumps(heartbeat)})
    payload = _collect_live_market_health(connection,now=now,configured_enabled=True,freshness_seconds=300)
    assert payload['contract_preparation']==prep
    prep['error']='secret=must-not-leak'
    connection = FakeRedis(values={'live:heartbeat':json.dumps(heartbeat)})
    payload = _collect_live_market_health(connection,now=now,configured_enabled=True,freshness_seconds=300)
    assert 'must-not-leak' not in json.dumps(payload)
    assert payload['contract_preparation']['error']=='CONTRACT_PREPARATION_STATUS_INVALID'


def test_preparation_authority_wait_is_bounded_and_does_not_invent_contract():
    from app.services.runtime_health import _public_contract_preparation
    raw = {"running": True, "error": None, "counts": {"WAITING_AUTHORITY": 1},
           "active": [], "active_truncated": False, "budgets": {},
           "authority_waiting": [{"product": "eg", "status": "WAITING_AUTHORITY",
                                  "reason": "CONTRACT_PREPARATION_AUTHORITY_UNAVAILABLE"}],
           "authority_waiting_truncated": False}
    result = _public_contract_preparation(raw)
    assert result == raw
    assert "contract" not in result["authority_waiting"][0]
    raw["authority_waiting"][0]["reason"] = "secret=must-not-leak"
    invalid = _public_contract_preparation(raw)
    assert invalid["error"] == "CONTRACT_PREPARATION_STATUS_INVALID"
    assert "must-not-leak" not in json.dumps(invalid)
    raw["authority_waiting"] = [{}] * 17
    assert _public_contract_preparation(raw)["error"] == "CONTRACT_PREPARATION_STATUS_INVALID"


def test_paused_strategy_alone_cannot_establish_indicator_progress(monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from app.api.runtime import router
    from app.market_data.newow.market_reference_after_close import REFERENCE_CALCULATION_PAUSED
    from app.services.runtime_health import _reference_owner_health

    monkeypatch.setattr("app.market_data.market_foundation_scope.formal_minute_requested", lambda: True)
    at = datetime(2026, 12, 4, 0, tzinfo=UTC)
    reference = _reference_owner_health(
        SimpleNamespace(generation=117),
        {"status": "matched", "loaded_pid": 123},
        {"at": at.isoformat(), "pid": 123, "generation": 117, "phase": "active",
         "proof": {"reference_receipts": REFERENCE_CALCULATION_PAUSED}},
        at,
    )
    api = FastAPI()
    api.include_router(router)
    api.dependency_overrides[get_db] = lambda: None
    monkeypatch.setattr("app.api.runtime.build_runtime_health", lambda _session: {
        "status": "ok", "generated_at": at.isoformat(), "components": {
            "db": {"status": "ok"}, "redis": {"status": "ok"}, "live_market": {"status": "ok"},
            "after_market": {"status": "ok"}, "indicator_archive": reference,
        },
    })
    response = TestClient(api).get("/api/runtime/health")
    assert response.status_code == 200
    summary = response.json()["components"]["indicator_archive"]
    assert summary["status"] == "degraded"
    assert summary["error_type"] == "newow_indicator_archive_proof_unavailable"
    assert "reference_worker" not in response.json()["components"]
    assert "receipt_stage" not in summary

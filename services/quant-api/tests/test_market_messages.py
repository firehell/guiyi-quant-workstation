from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api import market_messages as api
from app.main import app
from app.services.message_snapshots import MessageSnapshots


PARAMS = {"start_day": "2026-10-01", "end_day": "2026-10-15"}


@pytest.fixture
def messages(monkeypatch):
    app = FastAPI()
    app.include_router(api.router)
    monkeypatch.setattr(api, "_snapshots", MessageSnapshots())
    return TestClient(app)


def test_newow_snapshot_binds_cutoff_and_active_revision(messages, monkeypatch):
    start = datetime(2026, 10, 12, tzinfo=UTC)
    events = [
        dict(id=str(index), symbol="jm", contract="JM2612",
             bar_end=(start + timedelta(minutes=index)).isoformat(), revision_id="r1")
        for index in range(25)
    ]
    scope = [("s", "r1")]
    cutoffs = []

    def load(*_, observed_before, **kwargs):
        cutoffs.append(observed_before)
        assert kwargs["product"] is None
        return {"items": events, "truncated": False, "revision_snapshot": scope}

    monkeypatch.setattr(api, "read_messages", load)
    monkeypatch.setattr(api, "read_message_scope", lambda *_, **__: scope)
    first = messages.get("/api/market/messages", params=PARAMS).json()
    assert set(first["sources"]) == {"newow"}
    assert first["coverage"] == "complete"
    assert first["snapshot"] == {"cutoff": cutoffs[0].isoformat()}
    assert first["available_count"] == 25
    assert all(row["source"] == "newow" for row in first["items"])
    page_two = dict(PARAMS, cursor=first["next_cursor"])
    events.append(dict(id="after-snapshot", symbol="jm", bar_end=start.isoformat()))
    second = messages.get("/api/market/messages", params=page_two).json()
    assert [row["id"] for row in second["items"]] == ["4", "3", "2", "1", "0"]
    assert second["snapshot"] == first["snapshot"]
    assert len(cutoffs) == 1
    scope[:] = [("s", "r2")]
    stale = messages.get("/api/market/messages", params=page_two)
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "MESSAGE_SNAPSHOT_STALE"


@pytest.mark.parametrize("change", [
    {"source": "newow"}, {"rule_code": "unused"}, {"end_day": "2027-01-10"},
    {"start_day": "2026-11-01"}, {"resume_count": 301},
])
def test_rejects_removed_filters_and_invalid_bounds(messages, change):
    response = messages.get("/api/market/messages", params=PARAMS | change)
    assert response.status_code == 422


def test_newow_unready_streams_make_coverage_partial(messages, monkeypatch):
    monkeypatch.setattr(api, "read_messages", lambda *_, **__: {
        "items": [], "truncated": False, "excluded_streams": 3,
    })
    body = messages.get("/api/market/messages", params=PARAMS).json()
    assert body["sources"]["newow"]["excluded_streams"] == 3
    assert body["coverage"] == "partial"


def test_alert_api_has_no_routes():
    assert all(not path.startswith("/api/alerts") for path in app.openapi()["paths"])


def test_action_filter_is_proven_and_bound_to_pagination(messages, monkeypatch):
    at = datetime(2026, 10, 12, tzinfo=UTC).isoformat()

    def load(*_, action, **kwargs):
        assert action == "BUILD"
        return {"items": [dict(id=str(i), symbol="ag", bar_end=at) for i in range(25)],
                "truncated": False}

    monkeypatch.setattr(api, "read_messages", load)
    first = messages.get("/api/market/messages", params=PARAMS | {"action": "BUILD"}).json()
    assert first["sources"]["newow"]["action_filter"] == "BUILD"
    assert first["available_count"] == 25
    stale = messages.get("/api/market/messages", params=PARAMS | {"action": "CLEAR", "cursor": first["next_cursor"]})
    assert stale.status_code == 409

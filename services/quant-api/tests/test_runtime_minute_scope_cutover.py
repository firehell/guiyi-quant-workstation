from contextlib import nullcontext
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app import runtime_minute_scope_cutover as cutover
from app.runtime_cohort_errors import CohortError

OLD = date(2026, 12, 10)
NEXT = date(2026, 12, 11)


class ReadOnlyMinuteRedis:
    def __init__(self):
        self.serialized = {"old-journal": b"old entries", "old-index": b"old index", "old-live-cursor": b"1-0"}
        self.terminal = "1-0"
        self.cursor = "1-0"

    def dump(self, key):
        return self.serialized.get(key)

    def xlen(self, key):
        return 1

    def hlen(self, key):
        return 1

    def exists(self, *keys):
        return sum(key in self.serialized for key in keys)


def stream(client):
    return SimpleNamespace(
        redis=client,
        tail=lambda day: client.terminal,
        cursor=lambda name, day: client.cursor,
        registered_day=lambda name: OLD,
        key=lambda day: "old-journal",
        identity_key=lambda day: "old-index",
        cursor_key=lambda name, day: "old-live-cursor",
    )


def test_retained_proof_tracks_original_stream_index_and_cursor(monkeypatch):
    client = ReadOnlyMinuteRedis()
    monkeypatch.setattr(cutover, "_consumers", lambda value: ("live",))
    before = cutover._proof(stream(client), OLD, ("live",))
    assert set(before["keys"]) == {"old-journal", "old-index", "old-live-cursor"}
    client.serialized["old-index"] = b"changed index at the same tail"
    assert before != cutover._proof(stream(client), OLD, ("live",))
    client.cursor = "0-0"
    with pytest.raises(CohortError, match="MINUTE_RETIREMENT_JOURNAL_UNPROVEN"):
        cutover._proof(stream(client), OLD, ("live",))


def test_next_day_conflict_leaves_target_data_untouched():
    client = ReadOnlyMinuteRedis()
    cutover._target_empty(client, NEXT)
    key = cutover.RedisLiveStore._subscription_key(NEXT)
    client.serialized[key] = b"already frozen"
    with pytest.raises(CohortError, match="MINUTE_RETIREMENT_TARGET_DAY_OCCUPIED"):
        cutover._target_empty(client, NEXT)
    assert client.serialized[key] == b"already frozen"


def test_minute_retirement_stage_and_verify_use_only_retained_readback(monkeypatch):
    host = cutover.RetainedMinuteStartHost()
    calls = []
    monkeypatch.setattr(host, "_check_retained", lambda plan, config: calls.append((plan, config)))
    plan, settings = {"day": NEXT.isoformat()}, {"scope": 43}
    host.stage(plan, settings, may_exist=False)
    host.stage(plan, settings, may_exist=True)
    host.verify_staged(plan, settings)
    assert calls == [(plan, settings)] * 3


@pytest.mark.parametrize(("minutes_until_open", "seconds_since_close", "ready"), [
    (60, 3600, True),
    (60, 59, False),
    (11, 3600, False),
])
def test_same_scope_release_requires_authoritative_quiet_window(monkeypatch, tmp_path,
                                                               minutes_until_open, seconds_since_close, ready):
    now = datetime(2026, 12, 11, 8, tzinfo=cutover.SHANGHAI)
    opening = now + timedelta(minutes=minutes_until_open)
    closing = now - timedelta(seconds=seconds_since_close)
    windows = (SimpleNamespace(start=closing - timedelta(hours=2), end=closing),
               SimpleNamespace(start=opening, end=opening + timedelta(hours=1)))
    host = cutover.RetainedMinuteStartHost(same_scope=True)
    session = SimpleNamespace(scalars=lambda _: SimpleNamespace(all=lambda: ["schema"]))
    monkeypatch.setattr(host, "now", lambda: now)
    monkeypatch.setattr(host, "_catalog_session", lambda _: nullcontext((session, tmp_path)))
    monkeypatch.setattr(cutover, "load_operational_products", lambda: ("rb",))
    monkeypatch.setattr(cutover, "ScriptDirectory", lambda _: SimpleNamespace(get_heads=lambda: ["schema"]))
    monkeypatch.setattr(cutover, "catalog_day_ready", lambda *_: True)
    monkeypatch.setattr(cutover, "catalog_day_fingerprint", lambda *_: "catalog")
    monkeypatch.setattr(cutover, "MarketPhaseResolver", lambda _: SimpleNamespace(
        resolve=lambda *_: SimpleNamespace(phase=cutover.MarketPhase.CLOSED, current_session=None,
                                           next_session_start=opening, trading_day=NEXT)))
    monkeypatch.setattr(cutover, "MarketDataService", lambda *_: SimpleNamespace(
        session_windows=lambda **_: windows,
        dominant_segment_for_day=lambda *_: SimpleNamespace(contract="RB2701")))

    if ready:
        proof = host._quiet_authority({}, tmp_path, NEXT)
        assert proof["subscriptions"] == {"rb": "RB2701"}
        assert proof["first_session"] == opening.isoformat()
    else:
        with pytest.raises(CohortError, match="MINUTE_RELEASE_QUIET_WINDOW_UNPROVEN"):
            host._quiet_authority({}, tmp_path, NEXT)

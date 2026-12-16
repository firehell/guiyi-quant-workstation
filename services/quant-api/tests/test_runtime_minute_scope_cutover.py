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

    def get(self, key):
        return self.serialized.get(key)

    def scan_iter(self, *, match):
        return (key for key in self.serialized if key.startswith(match.rstrip("*")))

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


@pytest.mark.parametrize("key", [cutover.RedisLiveStore._subscription_key(NEXT), f"live:bars:{NEXT}:rb:1m"])
def test_next_day_conflict_leaves_target_data_untouched(key):
    client = ReadOnlyMinuteRedis()
    cutover._target_empty(client, NEXT)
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


@pytest.mark.parametrize("defect", [
    None, "pending", "partial", "tail", "late", "different_day", "trading", "later_session", "wrong_owner", "civil",
])
def test_after_archive_uses_prior_journal_and_next_sessions(monkeypatch, tmp_path, defect):
    from app import runtime_market_direct_start as direct

    now = datetime(2026, 12, 10, 20, tzinfo=cutover.SHANGHAI)
    opens = {"rb": now + timedelta(minutes=11 if defect == "late" else 60), "if": now + timedelta(hours=13, minutes=30)}
    prior_close = now - timedelta(seconds=59 if defect == "tail" else 60)
    products = tuple(opens)
    host = cutover.RetainedMinuteStartHost(same_scope=True, after_archive=True)
    session = SimpleNamespace(scalars=lambda _: SimpleNamespace(all=lambda: ["schema"]))
    monkeypatch.setattr(host, "_catalog_session", lambda _: nullcontext((session, tmp_path)))
    monkeypatch.setattr(host, "now", lambda: now)
    monkeypatch.setattr(host, "bindings", lambda: None)
    monkeypatch.setattr(host, "_archive_owner", lambda _: ("old", products))

    def resolve(symbol, instant):
        if instant == opens[symbol]:
            return SimpleNamespace(trading_day=OLD if defect == "wrong_owner" else NEXT,
                                   phase=cutover.MarketPhase.TRADING, current_session=SimpleNamespace(start=instant))
        return SimpleNamespace(phase=cutover.MarketPhase.TRADING if defect == "trading" else cutover.MarketPhase.CLOSED,
                               current_session=None, trading_day=NEXT if defect == "civil" else OLD,
                               next_session_start=opens[symbol])

    def windows(*, symbol, trading_day):
        if trading_day == OLD:
            return [SimpleNamespace(start=prior_close - timedelta(hours=1), end=prior_close)]
        assert trading_day == NEXT
        first = opens[symbol] - timedelta(hours=1 if defect == "later_session" else 0)
        return [SimpleNamespace(start=first, end=first + timedelta(hours=1))]

    def dominant(symbol, day):
        assert day == NEXT
        if defect == "pending":
            raise cutover.MarketDataError("MAIN_CONTRACT_MAP_MISSING")
        return SimpleNamespace(contract=symbol.upper() + "2701")

    for module in (cutover, direct):
        monkeypatch.setattr(module, "load_operational_products", lambda: products)
        monkeypatch.setattr(module, "MarketDataService", lambda *_: SimpleNamespace(
            session_windows=windows, dominant_segment_for_day=dominant))
    monkeypatch.setattr(direct, "ScriptDirectory", lambda _: SimpleNamespace(get_heads=lambda: ["schema"]))
    monkeypatch.setattr(direct, "MarketPhaseResolver", lambda _: SimpleNamespace(
        resolve=resolve, completed_observation_trading_day=lambda p, _: (
            NEXT if defect == "different_day" and p == "if" else OLD)))
    monkeypatch.setattr(cutover, "MarketPhaseResolver", direct.MarketPhaseResolver)
    monkeypatch.setattr(cutover, "catalog_day_ready", lambda *_: defect != "partial")
    monkeypatch.setattr(cutover, "catalog_day_fingerprint", lambda *_: "catalog")
    monkeypatch.setattr(cutover, "verify_live_preparation_handoff", lambda root, formal_minute: "prepared")
    if defect:
        reason = ("MINUTE_RELEASE_NEXT_DAY_RANK1_PENDING" if defect in {"pending", "partial"}
                  else cutover._WINDOW if defect in {"tail", "civil"} else "MARKET_DIRECT_START_PREOPEN_UNPROVEN")
        with pytest.raises(CohortError, match=reason):
            host.authority({}, tmp_path, NEXT)
        return

    def retained(self, settings, day, commit, scope, *, target_day):
        assert (day, commit, scope, target_day) == (OLD, "old", products, NEXT)
        return {"archive_commit": commit, "products": list(scope), "archive": "original"}

    monkeypatch.setattr(cutover.RetainedMinuteStartHost, "_retained", retained)
    authority = host.authority({}, tmp_path, NEXT)
    assert authority["scope_change"] == cutover.MINUTE_SAME_SCOPE_RELEASE
    assert authority["prior_day"] == OLD.isoformat()
    assert authority["after_archive"] and authority["preparation_sha256"] == "prepared"
    assert authority["first_session"] == opens["rb"].isoformat()
    assert authority["subscriptions"] == {"rb": "RB2701", "if": "IF2701"}
    plan = {"authority": authority, "day": NEXT.isoformat()}
    resumed = cutover.RetainedMinuteStartHost(plan=plan, same_scope=True)
    assert resumed.after_archive
    resumed.verify_staged(plan, {})
    authority["retained_minute"]["archive"] = "changed"
    with pytest.raises(CohortError, match=cutover._JOURNAL):
        resumed.verify_staged(plan, {})
    del authority["after_archive"]
    with pytest.raises(CohortError, match=cutover._WINDOW):
        cutover.RetainedMinuteStartHost(plan=plan, same_scope=True)


def test_after_archive_rejects_other_launch_modes(tmp_path):
    from app import runtime_market_direct_start as direct

    with pytest.raises(SystemExit) as exc:
        direct.main(["plan", "--candidate-root", str(tmp_path), "--tag", "v1", "--commit", "a" * 40,
                     "--trading-day", NEXT.isoformat(), "--after-archive", "--active-session"])
    assert exc.value.code == 2
    with pytest.raises(CohortError, match=cutover._WINDOW):
        cutover.RetainedMinuteStartHost(after_archive=True)


def test_cleaned_owners_must_match_day_commit_and_retained_live_cursor():
    authority = {"prior_day": OLD.isoformat(), "retained_minute": {
        "archive_commit": "old", "streams": {"source": {"tail": "1-0"}}}}
    cleaned = {"status": "CLOSED_CLEANED", "trading_day": OLD.isoformat(), "cleanup_verified": True,
               "source_commit": "old", "source_cursor": "1-0"}
    assert cutover._matches_archive({"proof": {"closed_cleaned": cleaned}}, authority)
    assert not cutover._matches_archive({"proof": {"cycle_ok": True}}, authority)
    for field in cleaned:
        assert not cutover._matches_archive({"proof": {"closed_cleaned": {**cleaned, field: None}}}, authority)


def test_after_archive_cannot_restart_after_window():
    host = cutover.RetainedMinuteStartHost(same_scope=True, after_archive=True)
    with pytest.raises(CohortError, match=cutover._WINDOW):
        host.start_new({}, verify_running_only=True)

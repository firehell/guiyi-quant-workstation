"""Local stream tests only. The operational day and account stay outside these tests."""
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.market_data.aggregation import SessionWindow
from app.market_data.market_foundation_scope import MINUTE_SOURCE_POLICY
from app.market_data.observation_stream import ObservationEnvelope, completed_observation_id
from scripts.research.htdy_forward_feed import Feed, PRODUCTS, _Day, _schedule

DAY = date(2026, 12, 17)
END = datetime(2026, 12, 16, 13, 5, tzinfo=UTC)
SEC = timedelta(seconds=1)
CONTRACT = "ZN2701"


def event(period="1m", seq=1, delay=3, contract=CONTRACT, eligible=True, end=END):
    return ObservationEnvelope(
        completed_observation_id(DAY, contract, period, end), DAY, end,
        "live:bar:zn:" + period,
        dict(contract=contract, trading_day=str(DAY), bar_end=end.isoformat(),
             market_source=MINUTE_SOURCE_POLICY, open="20000", high="20010", low="19995", close="20005",
             volume="18", turnover="900000", open_interest="25000"),
        eligible, f"100-{seq}", end + SEC, end + delay * SEC, "rqdata-minute:" + "a" * 32 + ":1",
    )


class ReadOnly:
    def __init__(self, rows):
        self.rows = rows
        self.redis = self
        self.cursors = []

    def key(self, day):
        assert day == DAY
        return str(day)

    def xrange(self, name, min, count):
        self.cursors.append(min)
        assert name == str(DAY)
        return [(e.stream_id, {b"envelope": e.to_json().encode()})
                for e in self.rows if min == "-" or int(e.stream_id.split("-")[1]) >= int(min.split("-")[1])][:count]

    def read_original(self, day, identity):
        assert day == DAY
        return next(e for e in self.rows if e.observation_id == identity)


def feed(*items):
    f = Feed.__new__(Feed)
    f.days = {DAY: _Day(DAY, {"zn": CONTRACT}, {("zn", f): (END,) for f in ("1m", "5m")})}
    f.stream = ReadOnly(list(items))
    return f


def test_batch_holds_same_confirmation_until_all_expected_rows_then_restart():
    first = event("5m", 1)
    second = event("1m", 2)
    f = feed(first)
    now = END + SEC * 5
    after = END - SEC
    assert f.poll(DAY, after, now) == []
    f.stream.rows.append(second)
    assert f.poll(DAY, after, now) == [second, first]
    assert f.stream.cursors == ["-", first.stream_id]
    assert not f.poll(DAY, first.confirmed_at, now)
    assert not feed(first, second).poll(DAY, first.confirmed_at, now)
    assert f.signal_ends(DAY, "zn", "5m") == [END]
    f.stream.rows.clear()
    with pytest.raises(ValueError, match="PAPER_STREAM_RESET"):
        f.poll(DAY, first.confirmed_at, now)


def test_gap_delay_provenance_and_duplicate_checks():
    end = END + SEC * 32
    after = END - SEC
    with pytest.raises(ValueError, match="PAPER_COMPLETED_STREAM_GAP"):
        feed(event()).poll(DAY, after, end)
    with pytest.raises(ValueError, match="PAPER_DUPLICATE_ENDPOINT"):
        feed(event(), event(seq=2)).poll(DAY, after, end)
    with pytest.raises(ValueError, match="PAPER_OFF_SESSION"):
        feed(event(end=END + 60 * SEC)).poll(DAY, after, end)
    for bad in [event(delay=31), event(contract="ZN2702"), event(eligible=False)]:
        with pytest.raises(ValueError, match="ORIGINAL_INVALID"):
            feed(bad, event("5m", 2)).poll(DAY, after, end)
    with pytest.raises(ValueError, match="PAPER_POLL_CLOCK"):
        feed().poll(DAY, after.replace(tzinfo=None), end)


def test_minute_bound_to_physical_day_and_terms_available_at_open():
    m = event()
    f = feed(m)
    facts = SimpleNamespace(day=DAY, contract=CONTRACT, tick=Decimal(5), limit_down=Decimal(18000),
                            limit_up=Decimal(22000), known=END - 60 * SEC, source_id="terms", multiplier=Decimal(5))
    actual = f.minute(m, facts, 1)
    assert actual.contract == CONTRACT and actual.source_id == m.observation_id and actual.terms_id == "terms"
    assert actual.open == Decimal(20000) and actual.volume == Decimal(18)
    facts.known += SEC
    with pytest.raises(ValueError, match="PAPER_MINUTE_UNPROVEN"):
        f.minute(m, facts, 1)
    with pytest.raises(ValueError, match="PAPER_MINUTE_SCOPE"):
        f.minute(event("5m"), facts, 1)


class Calendar:
    def main_contracts(self, *, symbol, since, through):
        return (SimpleNamespace(symbol=symbol, trade_date=since, contract=symbol.upper() + "2701"),)

    def session_windows(self, *, symbol, trading_day):
        return (SessionWindow(END - SEC * 300, END), SessionWindow(END + SEC * 60, END + SEC * 300))


def test_schedule_uses_session_ends_for_each_frequency_and_rejects_missing_owner():
    market = Calendar()
    owners, ends = _schedule(market, DAY)
    assert len(owners) == len(PRODUCTS) == 6
    assert ends["zn", "60m"] == (END, END + SEC * 300)
    assert ends["zn", "5m"] == ends["zn", "60m"]
    assert len(ends["zn", "1m"]) == 9 and END + SEC * 60 not in ends["zn", "1m"]
    market.main_contracts = lambda **kw: ()
    with pytest.raises(ValueError, match="PAPER_RANK1_UNPROVEN"):
        _schedule(market, DAY)


def test_verified_timestamp_before_activation_excluded_and_rewind_fails():
    stale = event(contract="ZN2702", end=END - 60 * SEC)
    recent = [event(seq=2), event("5m", 3)]
    f = feed(stale, *recent)
    assert f.poll(DAY, END - SEC, END + SEC * 5) == recent
    with pytest.raises(ValueError, match="PAPER_CURSOR_REWIND"):
        f.poll(DAY, END - 90 * SEC, END + SEC * 5)
    with pytest.raises(ValueError, match="PAPER_ORIGINAL_INVALID_ZN_1M"):
        feed(stale, *recent).poll(DAY, END - 90 * SEC, END + SEC * 5)


def test_distinguish_window_and_strategy_faults(monkeypatch):
    from contextlib import nullcontext
    from scripts.research import htdy_forward_feed as module

    f = feed(event())
    f._market = lambda: nullcontext((None, None))
    f.scope, f.store = set(PRODUCTS), None
    monkeypatch.setattr(module, "MarketReadService", lambda **kwargs: None)
    monkeypatch.setattr(module, "RedisLiveStore", lambda _: None)
    for error, expected in [(module.MarketReadWindowError, "PAPER_WINDOW_UNPROVEN"),
                            (module.HtdyEvaluationError, "PAPER_EVALUATION_UNPROVEN")]:
        def fail(*args, **kwargs):
            raise error("test")
        monkeypatch.setattr(module, "observe", fail)
        with pytest.raises(ValueError, match=expected):
            f.signal(event("5m"), "B", END + SEC * 6)


def multi_feed(*rows):
    f = feed(*rows)
    ends = (END, END + 60 * SEC)
    f.days[DAY] = _Day(DAY, {"zn": CONTRACT, "al": "AL2702"},
                       {("zn", "1m"): ends, ("zn", "5m"): (END,), ("al", "1m"): ends})
    return f


def aluminum(seq, **kw):
    from dataclasses import replace
    return replace(event(seq=seq, contract="AL2702", **kw), channel="live:bar:al:1m")


def test_isolated_immediate_healthy_route_and_reordered_same_minute_survive_restart():
    first = aluminum(1, delay=5)
    signal = event("5m", 2)
    after = END - SEC
    f = multi_feed(first, signal)
    # A missing zinc minute holds only the zinc strategy endpoint.
    batch, issues, cursor = f.poll_isolated(DAY, after, END + 6 * SEC, set())
    assert batch == [first] and not issues and cursor == after
    seen = {first.observation_id}
    assert f.poll_isolated(DAY, cursor, END + 7 * SEC, seen) == ([], [], after)
    m = event(seq=3, delay=3)
    resumed = multi_feed(first, signal, m)
    batch, issues, cursor = resumed.poll_isolated(DAY, cursor, END + 9 * SEC, seen)
    assert batch == [m, signal] and not issues and cursor == first.confirmed_at
    assert resumed.poll_isolated(DAY, cursor, END + 10 * SEC, set()) == ([], [], cursor)


def test_isolated_gap_expiry_does_not_drop_next_minute_or_replay_late_row():
    after = END - SEC
    first = aluminum(1)
    f = multi_feed(first)
    batch, issues, cursor = f.poll_isolated(DAY, after, END + 4 * SEC, set())
    assert batch == [first] and not issues and cursor == after
    batch, issues, cursor = f.poll_isolated(DAY, after, END + 31 * SEC, {first.observation_id})
    assert not batch and issues == ["zn:1m:STREAM_GAP", "zn:5m:STREAM_GAP"]
    assert cursor == first.confirmed_at
    fresh = [event(seq=3, end=END + 60 * SEC), aluminum(4, end=END + 60 * SEC)]
    f.stream.rows.extend([event(seq=2, delay=62), *fresh])
    batch, issues, cursor = f.poll_isolated(DAY, cursor, END + 65 * SEC, {first.observation_id})
    assert batch == fresh[::-1] and not issues and cursor == fresh[0].confirmed_at


def test_isolated_recovery_rejects_backdated_execution_and_preboot_signal():
    old = [event(), event("5m", 2), aluminum(3, delay=66)]
    fresh = event(seq=4, end=END + 60 * SEC)
    f = multi_feed(*old, fresh)
    now = END + 68 * SEC
    batch, issues, cursor = f.poll_isolated(DAY, END - SEC, now, set())
    assert batch == [fresh]
    assert set(issues) == {"zn:1m:EXPIRED", "zn:5m:EXPIRED", "al:1m:INELIGIBLE"}
    assert cursor == old[0].confirmed_at  # The ineligible late confirmation never jumps over the second slot.
    f = multi_feed(*old, fresh)
    batch, issues, cursor = f.poll_isolated(DAY, END - SEC, now, set(), resume_at=now)
    assert not batch and "al:1m:STREAM_GAP" in issues and cursor == fresh.confirmed_at
    with pytest.raises(ValueError, match="PAPER_POLL_CLOCK"):
        f.poll_isolated(DAY, cursor, now, set(), resume_at=now + SEC)


@pytest.mark.parametrize("case", ["bad_provenance", "ineligible", "bad_bar", "duplicate", "bad_index"])
def test_isolated_original_fault_never_admits_bad_route_or_blocks_healthy_one(case):
    bad = event(contract="ZN2702" if case == "bad_provenance" else CONTRACT, eligible=case != "ineligible")
    good = aluminum(2)
    f = multi_feed(bad, good, event("5m", 3))
    if case == "bad_bar":
        bad.data["open"] = "NaN"
    if case == "duplicate":
        f.stream.rows.append(event(seq=4))
    if case == "bad_index":
        f.stream.read_original = lambda day, source: good
    batch, issues, cursor = f.poll_isolated(DAY, END - SEC, END + 5 * SEC, set())
    assert batch == [good] and any(s.startswith("zn:1m:") for s in issues)
    assert cursor == END - SEC
    batch, issues, cursor = f.poll_isolated(DAY, cursor, END + 31 * SEC, {good.observation_id})
    assert not batch and cursor >= END


def test_isolated_stream_reset_still_fails_closed():
    f = feed(event())
    f.poll_isolated(DAY, END - SEC, END + 4 * SEC, set())
    f.stream.rows.clear()
    with pytest.raises(ValueError, match="PAPER_STREAM_RESET"):
        f.poll_isolated(DAY, END - SEC, END + 5 * SEC, set())


def test_shared_schedule_waits_for_verified_reopen_and_leaves_legacy_routes_intact():
    from contextlib import nullcontext
    from scripts.research.htdy_forward_feed import SharedFeed

    assert len(Feed.routes) == 13 and "live:bar:zn:5m" in Feed.routes
    assert len(SharedFeed.routes) == 16 and "live:bar:zn:5m" not in SharedFeed.routes
    f = SharedFeed.__new__(SharedFeed)
    f.latest, f.days = None, {}
    calls = []

    def started(p, now):
        calls.append(p)
        return DAY

    f._market = lambda: nullcontext((Calendar(), SimpleNamespace(completed_observation_trading_day=started)))
    day, owners, clocks = f.schedule(END + SEC)
    assert day == DAY and owners["jm"] == "JM2701" and len(clocks["jm"]) == 9
    for period in ("15m", "30m", "60m"):
        assert f.signal_ends(DAY, "jm", period) == [END, END + SEC * 300]
    assert len(calls) == 7
    assert f.poll_isolated(DAY, END + SEC, END + 15 * SEC, set()) == ([], [], END + SEC)
    assert f.schedule(END + SEC * 60)[1] == owners
    assert len(calls) == 14


def test_shared_weekend_break_uses_same_bound_day_until_session_reopens():
    from contextlib import nullcontext
    from scripts.research.htdy_forward_feed import SharedFeed

    calls = []
    market = Calendar()
    reopen = END + timedelta(days=2)
    market.session_windows = lambda **kwargs: (
        SessionWindow(END - 300 * SEC, END), SessionWindow(reopen, reopen + 300 * SEC)
    )
    resolver = SimpleNamespace(completed_observation_trading_day=lambda p, now: calls.append(p) or DAY)
    f = SharedFeed.__new__(SharedFeed)
    f.latest, f.days = None, {}
    f._market = lambda: nullcontext((market, resolver))
    current = f.schedule(END)
    assert f.schedule(END + timedelta(days=1)) == current and len(calls) == 7
    assert f.schedule(reopen) == current and len(calls) == 14


def test_shared_fence_prioritizes_physical_minutes_then_symbol_regardless_of_confirmation():
    from dataclasses import replace
    from scripts.research.htdy_forward_feed import SharedFeed

    jm = replace(event(seq=1, contract="JM2705"), channel="live:bar:jm:1m")
    jm15 = replace(event("15m", 2, delay=4, contract="JM2705"), channel="live:bar:jm:15m")
    al = aluminum(3, delay=7)
    f = SharedFeed.__new__(SharedFeed)
    routes = {("jm", "1m"): (END,), ("jm", "15m"): (END,), ("al", "1m"): (END,)}
    f.days = {DAY: _Day(DAY, {"jm": "JM2705", "al": "AL2702"}, routes, synchronize=True)}
    f.stream = ReadOnly([jm, jm15, al])
    after = END - SEC
    assert f.poll_isolated(DAY, after, END + 5 * SEC, set()) == ([], [], after)
    assert f.poll_isolated(DAY, after, END + 8 * SEC, set()) == ([al, jm, jm15], [], al.confirmed_at)
    with pytest.raises(ValueError, match="PAPER_SIGNAL_SCOPE"):
        f.signal(jm15, "CAP30", END + 8 * SEC)


def test_shared_missing_route_marks_gap_without_losing_other_executions_or_replaying_late():
    from dataclasses import replace
    from scripts.research.htdy_forward_feed import SharedFeed

    jm = replace(event(seq=1, contract="JM2705"), channel="live:bar:jm:1m")
    jm15 = replace(event("15m", 2, delay=21, contract="JM2705"), channel="live:bar:jm:15m")
    f = SharedFeed.__new__(SharedFeed)
    routes = {("jm", "1m"): (END,), ("jm", "15m"): (END,)}
    f.days = {DAY: _Day(DAY, {"jm": "JM2705"}, routes, synchronize=True)}
    f.stream = ReadOnly([jm])
    after = END - SEC
    assert f.poll_isolated(DAY, after, END + 19 * SEC, set()) == ([], [], after)
    batch, issues, cursor = f.poll_isolated(DAY, after, END + 20 * SEC, set())
    assert batch == [jm] and issues == ["jm:15m:STREAM_GAP"] and cursor == jm.confirmed_at
    f.stream.rows.append(jm15)
    assert f.poll_isolated(DAY, cursor, END + 22 * SEC, set()) == ([], [], cursor)
    assert not f.poll_isolated(DAY, after, END + 31 * SEC, set())[0]

from datetime import date, datetime, timedelta
from dataclasses import replace

import pytest

from tests.data_foundation import test_observation_stream as stream_tests
from app.market_data import live_recovery_guard
from app.market_data.aggregation import SessionWindow
from app.market_data.live_market import RedisLiveStore, _bar_payload
from app.market_data.market_phase import MarketPhase, ProductMarketPhase
from app.market_data.live_recovery import LiveRecoveryRequest, recover_product
from app.market_data.market_feed import DurableLiveMarketService, StreamLiveProvider
from app.market_data.observation_stream import ObservationEnvelope, ObservationStream, completed_observation_id
from tests.data_foundation.test_live_market import FakeDominants, FakePhases, _bar, _phase


@pytest.fixture
def isolated_redis():
    yield from stream_tests.isolated_redis.__wrapped__()


def test_night_prefix_keeps_exchange_trading_day_across_midnight_and_weekend():
    start = datetime.fromisoformat("2026-12-04T21:00:00+08:00")
    midnight = datetime.fromisoformat("2026-12-05T00:00:00+08:00")
    monday = datetime.fromisoformat("2026-12-07T09:00:00+08:00")
    request = LiveRecoveryRequest(
        trading_day=date(2026, 12, 7),
        symbol="ag",
        contract="AG2702",
        snapshot=(("ag", "AG2702"),),
        sessions=(
            SessionWindow(start, midnight + timedelta(hours=2, minutes=30)),
            SessionWindow(monday, monday + timedelta(hours=1, minutes=15)),
        ),
        cutoff=midnight + timedelta(minutes=1, seconds=2),
    )

    assert request.endpoints() == tuple(start + timedelta(minutes=i) for i in range(1, 182))
    assert request.trading_day == date(2026, 12, 7)


@pytest.mark.parametrize("night", [True, False])
def test_tick_worker_checks_the_final_minute_after_market_phase_closes(isolated_redis, night):
    day = date(2026, 12, 9)
    start = datetime.fromisoformat("2026-12-08T21:00:00+08:00" if night else "2026-12-09T13:30:00+08:00")
    end = start + timedelta(minutes=120 if night else 90)
    window = SessionWindow(start, end)
    next_daytime = datetime.fromisoformat("2026-12-09T09:00:00+08:00")
    windows = (window, SessionWindow(next_daytime, next_daytime + timedelta(minutes=75))) if night else (window,)
    source = ObservationStream(isolated_redis, kind="source")
    source.initialize("live", day, cursor="0-0")
    phases = FakePhases({"rb": ProductMarketPhase("rb", MarketPhase.CLOSED, end.date(), None, None)})
    store = RedisLiveStore(isolated_redis)
    store.set_subscriptions(day, {"rb": "RB2705"})
    service = DurableLiveMarketService(
        source_provider=StreamLiveProvider(source, require_tick=True),
        dominant_source=FakeDominants({("rb", day): "RB2705"}),
        phase_resolver=phases, store=store, operational_products=("rb",),
        coverage_sessions=lambda *_: windows, recovery_sessions=lambda *_: windows,
        recovery_fetch_factory=lambda: pytest.fail("use captured scheduling evidence"),
    )
    calls = []
    worker = service._recovery_worker
    try:
        worker.schedule = lambda requests, now: calls.extend(requests)
        assert service.poll(end + timedelta(seconds=2)) is None
        (request,) = calls
        assert request.trading_day == day
        assert request.endpoints()[-1] == end
        calls.clear()
        assert service.poll(end + timedelta(minutes=5)) is None
        assert service._halted is None
        assert not calls
        assert not isolated_redis.xlen(source.key(day))
    finally:
        worker.close()


def test_tick_recovery_cannot_replace_a_missing_cache_entry_with_a_retained_original(isolated_redis):
    bar = _bar(1)
    day = bar.trading_day
    contract = "RB2505"
    now = bar.bar_end + timedelta(seconds=2)
    window = SessionWindow(bar.bar_end - timedelta(minutes=1), bar.bar_end + timedelta(minutes=59))
    store = RedisLiveStore(isolated_redis)
    store.set_subscriptions(day, {"rb": contract})
    completed = ObservationStream(isolated_redis, kind="completed")
    request = LiveRecoveryRequest(day, "rb", contract, (("rb", contract),), (window,), now)
    identity = completed_observation_id(day, contract, "1m", bar.bar_end)
    original = ObservationEnvelope(identity, day, bar.bar_end, "live:bar:rb:1m",
                                   _bar_payload(bar, contract=contract), True, confirmed_at=now)

    def fetch(_):
        completed.append(original)
        return (replace(bar, high=bar.high + 1),)

    with pytest.raises(ValueError, match="^LIVE_RECOVERY_ORIGINAL_EXISTS$"):
        recover_product(store, request, fetch, clock=lambda: now, tick_gap_fill=True)
    assert store.bars_after(day, "rb", "1m", None) == ()
    assert store.recovery_state(day, "rb", contract) is None
    assert completed.read_original(day, identity).data == original.data


@pytest.mark.parametrize("order", [
    "recovery_first", "recovery_first_conflict", "recovery_first_matching_then_conflict",
    "tick_first", "recovery_busy",
])
def test_native_night_tick_and_recovery_share_commit_guards(isolated_redis, monkeypatch, tmp_path, order):
    day = date(2026, 12, 7)
    start = datetime.fromisoformat("2026-12-04T21:00:00+08:00")
    window = SessionWindow(start, start + timedelta(hours=2))
    bar = replace(_bar(1), trading_day=day, bar_end=start + timedelta(minutes=1))
    now = bar.bar_end + timedelta(seconds=3)
    contracts = {"rb": "RB2705"}
    source = ObservationStream(isolated_redis, kind="source")
    source.initialize("live", day, cursor="0-0")
    completed = ObservationStream(isolated_redis, kind="completed")
    completed.initialize("audit", day, cursor="0-0")
    store = RedisLiveStore(isolated_redis)
    store.set_subscriptions(day, contracts)
    request = LiveRecoveryRequest(day, "rb", "RB2705", tuple(contracts.items()), (window,), now)
    after_market = live_recovery_guard.after_market_recovery_guard
    monkeypatch.setattr(live_recovery_guard, "after_market_recovery_guard",
                        lambda: after_market(root=tmp_path, legacy_root=True))

    def product_guard(symbol):
        return live_recovery_guard.recovery_guard(symbol, root=tmp_path, legacy_root=True)

    data = {**_bar_payload(bar, contract="RB2705"), "subscription_snapshot": contracts}
    observed = bar.bar_end + timedelta(seconds=1)
    raw = source.append(ObservationEnvelope(
        "late-native", day, observed, "live:bar:rb:1m", data, True,
        raw_received_at=observed, source_generation=f"rqdata-tick:{'a' * 32}:1",
    ))
    service = DurableLiveMarketService(
        source_provider=StreamLiveProvider(source, require_tick=True),
        dominant_source=FakeDominants({("rb", day): "RB2705"}),
        phase_resolver=FakePhases({"rb": _phase("rb", day, window)}),
        store=store, operational_products=("rb",), coverage_sessions=lambda *_: (window,),
        recovery_guard_factory=product_guard,
    )
    gap_fill = order in {"recovery_first_conflict", "recovery_first_matching_then_conflict"}

    def recover():
        recovery_bar = replace(bar, high=bar.high + 1) if order == "recovery_first_conflict" else bar
        return recover_product(store, request, lambda _: (recovery_bar,), clock=lambda: now,
                               commit_guard=lambda: service._recovery_commit_guard("rb"), tick_gap_fill=gap_fill)

    if order == "recovery_first" or gap_fill:
        assert recover() == "RECOVERED"
        assert completed.tail(day) == source.cursor("live", day) == "0-0"
        assert source.tail(day) == raw
    elif order == "tick_first":
        original_eval = isolated_redis.eval
        interleaved = []

        def interposed_eval(script, key_count, *args):
            if script.startswith("-- live-observation-commit-v2") and key_count > 5:
                interleaved.append(True)
                with pytest.raises(RuntimeError, match="^LIVE_RECOVERY_BUSY$"):
                    recover()
                with pytest.raises(RuntimeError, match="^LIVE_RECOVERY_BUSY$"):
                    with product_guard("rb"):
                        pytest.fail("product guard was released before the Tick commit")
            return original_eval(script, key_count, *args)

        monkeypatch.setattr(isolated_redis, "eval", interposed_eval)
    else:
        with service._recovery_commit_guard("rb"):
            assert service.poll(now) is None
            assert service._halted is None
            assert completed.tail(day) == source.cursor("live", day) == "0-0"
            assert store.bars_after(day, "rb", "1m", None) == ()
            assert service._pending

    assert service.poll(now) is None
    assert service._halted is None
    assert source.cursor("live", day) == raw
    if gap_fill:
        assert source.read_original(day, "late-native").data == data
        assert completed.tail(day) == "0-0"
        expected = replace(bar, high=bar.high + 1) if order == "recovery_first_conflict" else bar
        assert store.bars_after(day, "rb", "1m", None) == (expected,)
        if order == "recovery_first_matching_then_conflict":
            revised = {**data, "high": str(bar.high + 2)}
            late = source.append(ObservationEnvelope(
                "late-native-difference", day, now, "live:bar:rb:1m", revised, True,
                raw_received_at=now, source_generation=f"rqdata-tick:{'a' * 32}:1",
            ))
            assert service.poll(now + timedelta(seconds=1)) is None
            assert source.cursor("live", day) == late
            assert source.read_original(day, "late-native-difference").data == revised
            assert completed.tail(day) == "0-0"
            assert store.bars_after(day, "rb", "1m", None) == (expected,)
        assert service.poll(now + timedelta(seconds=1)) is None
        return
    (event,) = completed.read("audit", day)
    assert event.notification_eligible is (order != "recovery_first")
    assert event.source_observed_at == observed
    assert store.bars_after(day, "rb", "1m", None) == (bar,)
    if order == "tick_first":
        assert interleaved == [True]
        assert recover() == "NO_GAP"

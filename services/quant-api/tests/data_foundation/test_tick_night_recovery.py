from datetime import date, datetime, timedelta
from dataclasses import replace

import pytest

from app.market_data import live_recovery_guard
from app.market_data.aggregation import SessionWindow
from app.market_data.live_market import RedisLiveStore, _bar_payload
from app.market_data.live_recovery import LiveRecoveryRequest, recover_product
from app.market_data.market_feed import DurableLiveMarketService, StreamLiveProvider
from app.market_data.observation_stream import ObservationEnvelope, ObservationStream
from tests.data_foundation.test_live_market import FakeDominants, FakePhases, _bar, _phase
from tests.data_foundation.test_observation_stream import isolated_redis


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


@pytest.mark.parametrize("order", ["recovery_first", "tick_first", "recovery_busy"])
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
    def recover():
        return recover_product(store, request, lambda _: (bar,), clock=lambda: now,
                               commit_guard=lambda: service._recovery_commit_guard("rb"))

    if order == "recovery_first":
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
    (event,) = completed.read("audit", day)
    assert event.notification_eligible is (order != "recovery_first")
    assert event.source_observed_at == observed
    assert store.bars_after(day, "rb", "1m", None) == (bar,)
    if order == "tick_first":
        assert interleaved == [True]
        assert recover() == "NO_GAP"

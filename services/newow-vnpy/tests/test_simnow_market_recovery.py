"""SimNow recovery gates using indexed completed originals and a local live-store fixture."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.market_data.live_market import LiveBarObservation, LiveRecoveryState, _bar_payload
from app.market_data.market_read_service import MarketReadWindow
import subing_simnow_market as market
from test_combined_simnow_market import (
    DAY, END, START, candle, formal, original, scenario,
)


def minute(offset):
    return START + timedelta(minutes=offset)


NOW = minute(62) + timedelta(seconds=5)
SINCE = minute(46)
GAPS = {minute(i) for i in (44, 45, 46)}


@pytest.fixture
def feed(scenario, monkeypatch):
    day, redis, stepped = scenario
    day.minutes = [minute(i) for i in range(1, 91)]
    day.ends = {"60m": {END}, "30m": {minute(30), END, minute(90)}, "1m": set(day.minutes)}
    day.context["sessions"] = [(START.isoformat(), minute(90).isoformat())]
    for frequency, ends in day.ends.items():
        day.context["expected_" + frequency] = [at.isoformat() for at in sorted(ends)]
    monkeypatch.setattr(market, "prepare_day", lambda *a, **kw: (day.contexts, None))
    redis.state = LiveRecoveryState(1, minute(47))
    redis.originals = []
    redis.live = {}
    for i in range(1, 63):
        end = minute(i)
        redis.live["1m", end] = LiveBarObservation(
            candle(end), day.contract, market.MINUTE_GAP_FILL_POLICY if end in GAPS else None,
        )
        if end not in GAPS:
            redis.originals.append(original(end, "1m", 1000 + i * 10))
        for width in (30, 60):
            if i % width:
                continue
            frequency = f"{width}m"
            bucket = market.SessionWindow(minute(i - width), end)
            (bar,) = market.aggregate_from_1m(
                tuple(candle(minute(j)) for j in range(i - width + 1, i + 1)),
                target_frequency=frequency, sessions=(bucket,),
            )
            event = original(end, frequency, 1000 + i * 10 + width // 30)
            redis.originals.append(replace(
                event, data={**event.data, **_bar_payload(bar, contract=day.contract)},
                notification_eligible=end != END,
            ))
            redis.live[frequency, end] = LiveBarObservation(bar, day.contract)

    def observations(store, trading_day, product, frequency, after, until, *,
                     inclusive_after, expected_contract):
        assert (trading_day, product, expected_contract) == (DAY, "jm", day.contract)
        return tuple(
            item for (period, at), item in redis.live.items() if period == frequency
            and (after < at or inclusive_after and after == at) and at <= until
        )

    def window(reader, identity, *, trading_day, end, limit):
        frequency = identity.frequency.value
        bars = tuple(
            item.bar for (period, at), item in redis.live.items()
            if period == frequency and at <= end
        )[-limit:]
        return MarketReadWindow(
            "jm", "actual_dominant", frequency, trading_day, day.contract, end,
            bars, (day.contract,) * len(bars), recovery_state=redis.state,
        )

    monkeypatch.setattr(market.RedisLiveStore, "recovery_state", lambda *a: redis.state)
    monkeypatch.setattr(market.RedisLiveStore, "bar_observations", observations)
    monkeypatch.setattr(market.MarketReadService, "bars_until", window)
    return day, redis, stepped


def test_gap_filled_bucket_only_primes_and_the_next_natural_minute_can_trade(feed):
    day, redis, stepped = feed
    assert day.recovery_prefix(NOW, SINCE) == (minute(61), minute(62))
    assert day.index == 0 and day.cursor == "0-0" and not stepped
    assert set(day.recovered_warmup) == {(end, "jm", "1m") for end in GAPS}
    assert list(day.poll(NOW, NOW, None)) == []
    assert stepped == [("30m", minute(30)), ("60m", END), ("30m", END)]
    assert day.index == 62
    assert day.recovery_prefix(NOW, SINCE) == (minute(61), minute(62))
    assert list(day.poll(NOW, NOW, None)) == []
    redis.originals.append(original(minute(63), "1m", 1630))
    (fresh,) = day.poll(NOW + timedelta(minutes=1), NOW, None)
    assert fresh["originals"] == {"1m": redis.originals[-1].observation_id}
    assert len(stepped) == 3


def test_timely_rebuilt_bucket_is_never_executable(feed):
    day, _, stepped = feed
    day.recovery_prefix(NOW, SINCE)
    with pytest.raises(market.PilotError, match="DELAYED_AFTER_ACTIVATION"):
        list(day.poll(NOW, minute(59), None))
    assert stepped == [("30m", minute(30))]


def test_eligible_flag_cannot_promote_a_bucket_containing_gap_fills(feed):
    day, redis, _ = feed
    redis.originals[-3] = replace(redis.originals[-3], notification_eligible=True)
    with pytest.raises(market.PilotError, match="CONFLICT"):
        day.recovery_prefix(NOW, SINCE)


@pytest.mark.parametrize("eligible", [False, True])
def test_later_bucket_covering_a_primed_minute_cannot_trade(feed, eligible):
    day, redis, stepped = feed
    arrival = redis.originals[-5:-2]
    redis.originals = redis.originals[:-5]
    before = minute(59) + timedelta(seconds=5)
    assert day.recovery_prefix(before, SINCE) == (minute(58), minute(59))
    assert list(day.poll(before, before, None)) == []
    redis.originals.extend(replace(event, notification_eligible=True) if eligible else event
                           for event in arrival)
    with pytest.raises(market.PilotError, match="CONFLICT" if eligible else "DELAYED_AFTER_ACTIVATION"):
        list(day.poll(END + timedelta(seconds=5), before, None))
    assert stepped == [("30m", minute(30))]
    assert day.index == 59


@pytest.mark.parametrize("stage", ["recheck", "poll"])
def test_prefix_replacement_cannot_pass_the_second_read_or_drain(feed, stage):
    day, redis, stepped = feed
    assert day.recovery_prefix(NOW, SINCE)
    event = redis.originals[-1]
    redis.originals[-1] = replace(event, data={**event.data, "volume": "11"})
    with pytest.raises(market.PilotError, match="CONFLICT"):
        if stage == "recheck":
            day.recovery_prefix(NOW, SINCE)
        else:
            list(day.poll(NOW, NOW, None))
    assert day.index == 0 and not stepped


def test_delayed_minute_requires_two_new_confirmations_after_its_arrival(feed):
    day, redis, stepped = feed
    redis.originals[-2] = replace(
        redis.originals[-2], notification_eligible=False,
        confirmed_at=minute(61) + timedelta(seconds=45),
    )
    assert day.recovery_prefix(NOW, SINCE) is None
    redis.originals.append(original(minute(63), "1m", 1630))
    assert day.recovery_prefix(NOW + timedelta(minutes=1), SINCE) == (minute(62), minute(63))
    assert day.index == 0 and not stepped


@pytest.mark.parametrize("fault", ["aggregate", "minute", "policy", "owner", "future", "state"])
def test_unproven_or_conflicting_recovery_fails_closed(feed, fault):
    day, redis, stepped = feed
    if fault == "aggregate":
        event = redis.originals[-3]
        assert event.channel.endswith(":60m")
        redis.originals[-3] = replace(event, data={**event.data, "turnover": "17"})
    elif fault == "minute":
        # The change cancels at the aggregate level. Each retained natural minute must match.
        for i, amount in ((50, 1), (51, -1)):
            key = ("1m", minute(i))
            item = redis.live[key]
            redis.live[key] = replace(item, bar=replace(item.bar, volume=item.bar.volume + amount))
    elif fault in ("policy", "owner"):
        key = ("1m", minute(45))
        change = {"recovery_policy": "other"} if fault == "policy" else {"contract": "JM2705"}
        redis.live[key] = replace(redis.live[key], **change)
    elif fault == "future":
        redis.originals[-1] = replace(redis.originals[-1], confirmed_at=NOW + timedelta(seconds=1))
    else:
        redis.state = LiveRecoveryState(2, NOW + timedelta(seconds=1))
    with pytest.raises(market.PilotError, match="CONFLICT|FROM_FUTURE"):
        day.recovery_prefix(NOW, SINCE)
    assert day.index == 0 and not stepped


@pytest.mark.parametrize("fault", ["gap", "derived", "batch", "since", "session", "late", "repair"])
def test_incomplete_or_nonconsecutive_recovery_waits_without_advancing(feed, fault):
    day, redis, stepped = feed
    since = SINCE
    if fault == "gap":
        del redis.live["1m", minute(45)]
    elif fault == "derived":
        del redis.originals[-3]
    elif fault == "batch":
        redis.originals[-1] = replace(redis.originals[-1], stream_id="1610-1")
    elif fault == "since":
        since = minute(61)
    elif fault == "session":
        day.context["sessions"] = [
            (START.isoformat(), minute(61).isoformat()),
            (minute(61).isoformat(), minute(90).isoformat()),
        ]
    elif fault == "late":
        redis.originals[-2] = replace(
            redis.originals[-2], notification_eligible=False,
            confirmed_at=minute(61) + timedelta(seconds=45),
        )
    else:
        redis.state = LiveRecoveryState(2, minute(61))
    assert day.recovery_prefix(NOW, since) is None
    assert day.index == 0 and day.cursor == "0-0" and not stepped


@pytest.mark.parametrize("conflict", [False, True])
def test_late_original_must_match_the_already_consumed_recovery(feed, conflict):
    day, redis, stepped = feed
    day.recovery_prefix(NOW, SINCE)
    assert list(day.poll(NOW, NOW, None)) == []
    event = original(minute(44), "1m", 1625)
    redis.originals.append(replace(
        event, notification_eligible=False, confirmed_at=NOW + timedelta(seconds=1),
        data={**event.data, "volume": "11"} if conflict else event.data,
    ))
    poll = day.poll(NOW + timedelta(seconds=2), NOW, None)
    if conflict:
        with pytest.raises(market.PilotError, match="CONFLICT"):
            list(poll)
    else:
        assert list(poll) == []
    assert day.index == 62 and len(stepped) == 3

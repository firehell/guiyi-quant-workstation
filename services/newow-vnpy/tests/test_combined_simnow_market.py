from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app.htdy_execution import htdy_window_digest
from app.market_data.domain import BarFrequency, CanonicalBar, SeriesKind
from app.market_data.live_market import (
    LiveBarObservation,
    LiveRecoveryState,
    _bar_payload,
)
from app.market_data.market_foundation_scope import formal_minute_fingerprint
from app.market_data.market_read_service import MarketReadWindow, MarketReadWindowError
from app.market_data.observation_stream import ObservationEnvelope
from app.subing_portfolio_journal import SCHEDULE_FIELDS
import subing_simnow_market as market


DAY = date(2026, 12, 8)
END = datetime(2026, 12, 8, 2, tzinfo=UTC)
NEXT = END + timedelta(minutes=1)
START = END - timedelta(hours=1)
DSN = "postgresql+psycopg://fixture@127.0.0.1/guiyi_quant"
MINUTE_URL = "redis://127.0.0.1:7483/0"


def candle(end):
    return CanonicalBar(
        end,
        DAY,
        Decimal("1000"),
        Decimal("1001"),
        Decimal("999"),
        Decimal("1000"),
        Decimal("10"),
        Decimal("10000"),
        Decimal("500"),
    )


def original(end, frequency, row):
    return ObservationEnvelope(
        observation_id=f"{DAY}:JM2701:{frequency}:{end.isoformat()}",
        trading_day=DAY,
        source_observed_at=end,
        channel=f"live:bar:jm:{frequency}",
        data={**_bar_payload(candle(end), contract="JM2701"), "market_source": "rqdata-minute-v1"},
        notification_eligible=True,
        stream_id=f"{row}-0",
        raw_received_at=end + timedelta(seconds=1),
        confirmed_at=end + timedelta(seconds=3 if frequency == "30m" else 2),
        source_generation=f"rqdata-minute:{'1' * 32}:1",
    )


class MinuteRedis:
    connection_pool = SimpleNamespace(
        connection_kwargs={"host": "127.0.0.1", "port": 7483}
    )

    def __init__(self, root):
        self.bound = formal_minute_fingerprint(self, make_url(DSN), root)
        self.originals = [
            original(END, "1m", 1),
            original(END, "30m", 2),
            original(END, "60m", 3),
            original(NEXT, "1m", 4),
        ]
        self.closed = False

    def mget(self, *_):
        return [self.bound, None, "rqdata-minute-v1", None]

    def xrange(self, key, min, count, max=None):
        assert key == f"live:observations:completed:{DAY}"
        if max is not None:
            assert min == max and count == 1
            return [(min, {"envelope": event.to_json()}) for event in self.originals
                    if event.stream_id == min]
        return [
            (event.stream_id, {"envelope": event.to_json()})
            for event in self.originals
            if event.stream_id > min[1:]
        ][:count]

    def hget(self, key, field):
        assert key == f"live:observations:completed:{DAY}:identities"
        indexed = next(
            event for event in self.originals if event.observation_id == field
        )
        return json.dumps({"id": indexed.stream_id, "payload": indexed.to_json()})

    def close(self):
        self.closed = True


@pytest.fixture
def formal(monkeypatch, tmp_path):
    def profile(name, *, root=tmp_path, dsn=DSN, marked=True):
        path = tmp_path / name
        marker = "# guiyi-market-source: rqdata_minute\n" if marked else ""
        url = MINUTE_URL if name == "market-minute.env" else "redis://127.0.0.1:6379/0"
        path.write_text(
            f'{marker}DATABASE_URL={dsn}\nGUIYI_CANONICAL_DATA_ROOT="{root}"\nREDIS_URL={url}\n'
        )
        path.chmod(0o600)

    profile("project.env", marked=False)
    profile("market-minute.env")
    redis = MinuteRedis(tmp_path)

    def connect(url, **_):
        assert url == MINUTE_URL
        return redis

    monkeypatch.setattr(market, "runtime_directory", lambda: tmp_path)
    monkeypatch.setattr(market.Redis, "from_url", connect)
    return profile, redis


@pytest.fixture
def scenario(formal, monkeypatch):
    _, redis = formal
    stepped = []
    factors = SimpleNamespace(
        step=lambda frequency, bar: stepped.append((frequency, bar.bar_end)),
        observation=lambda bar, _: {"at": bar.bar_end.isoformat()},
        frame={"regime": "fixture"},
        structure_point={},
        hourly={},
    )
    context = {
        **dict.fromkeys(SCHEDULE_FIELDS, "fixture"),
        "contract": "JM2701",
        "sessions": [(START.isoformat(), NEXT.isoformat())],
        "expected_60m": [END.isoformat()],
        "expected_30m": [END.isoformat()],
        "expected_1m": [END.isoformat(), NEXT.isoformat()],
    }
    monkeypatch.setattr(
        market, "create_engine", lambda *_a, **_kw: create_engine("sqlite://")
    )
    monkeypatch.setattr(
        market, "prepare_day", lambda *_: ({"jm": context}, {"jm": factors})
    )
    monkeypatch.setattr(market, "registered_facts", lambda *_a, **_kw: {"jm": {}})
    monkeypatch.setattr(market, "encode_minute", lambda *_: {"execution": "fixture"})
    day = market.MarketDay(DAY)
    yield day, redis, stepped
    day.close()
    assert redis.closed


@pytest.fixture
def h1_reader(monkeypatch):
    window = MarketReadWindow(
        "jm",
        "actual_dominant",
        "60m",
        DAY,
        "JM2701",
        END,
        tuple(candle(END - timedelta(hours=offset)) for offset in range(31, -1, -1)),
        ("JM2701",) * 32,
    )
    observed = SimpleNamespace(window=window, reads=[], validated=[])

    def bars_until(self, identity, *, trading_day, end, limit):
        assert identity.series_kind is SeriesKind.ACTUAL_DOMINANT
        assert identity.frequency is BarFrequency.H1 and identity.symbol == "jm"
        assert (trading_day, end, limit) == (DAY, END, 32)
        observed.reads.append(self)
        return observed.window

    def validate(self, window, *, context_bars):
        observed.validated.append((window, context_bars))

    monkeypatch.setattr(market.MarketReadService, "bars_until", bars_until)
    monkeypatch.setattr(
        market.MarketReadService, "validate_observation_window", validate
    )
    return observed


@pytest.mark.parametrize("fault", ["marker", "root", "database"])
def test_formal_profile_has_to_match_catalog_used_for_execution_facts(
    formal, tmp_path, fault
):
    profile, _ = formal
    if fault == "marker":
        profile("market-minute.env", marked=False)
    elif fault == "root":
        profile("market-minute.env", root=tmp_path / "wrong")
    else:
        profile("market-minute.env", dsn=DSN.replace("guiyi_quant", "another_catalog"))
    with pytest.raises(market.PilotError, match="FORMAL_MARKET_SETTINGS_UNPROVEN"):
        market.MarketDay(DAY)


def test_minute_binding_is_checked_before_sql_and_fenced_on_completed_reads(
    formal, scenario
):
    _, redis = formal
    day, *_ = scenario
    redis.bound = "invalid"
    with pytest.raises(market.PilotError, match="FORMAL_MINUTE_BINDING_UNPROVEN"):
        list(day.poll(END + timedelta(seconds=4), START, None))
    with pytest.raises(market.PilotError, match="FORMAL_MINUTE_BINDING_UNPROVEN"):
        market.MarketDay(DAY)
    assert redis.closed


@pytest.mark.parametrize("directions", [[], ["buy"]])
def test_only_fresh_h1_uses_original_and_shared_signal_evaluation(
    scenario, h1_reader, directions
):
    day, redis, stepped = scenario
    if directions:
        # Three consecutive bars now sit below the official HTDY lower band.
        bars = h1_reader.window.bars
        high_prefix = tuple(
            replace(
                bar,
                open=Decimal("1100"),
                close=Decimal("1100"),
                high=Decimal("1101"),
                low=Decimal("1099"),
            )
            for bar in bars[:-3]
        )
        h1_reader.window = replace(h1_reader.window, bars=high_prefix + bars[-3:])
    (row,) = day.poll(END + timedelta(seconds=4), START, None)
    h1 = redis.originals[2]
    assert row["originals"]["60m"] == h1.observation_id
    assert row["signal_known_at"] == redis.originals[1].confirmed_at.isoformat()
    assert row["htdy"] == {
        "source_id": h1.observation_id,
        "bar_end": END.isoformat(),
        "observed_at": h1.confirmed_at.isoformat(),
        "directions": directions,
        "contract": day.contract,
        "previous_bar_end": h1_reader.window.bars[-2].bar_end.isoformat(),
        "input_hash": htdy_window_digest(h1_reader.window),
    }
    assert h1_reader.validated == [(h1_reader.window, 32)]
    assert stepped == [("60m", END), ("30m", END)]
    (following,) = day.poll(NEXT + timedelta(seconds=4), START, None)
    assert following["htdy"] is None
    assert following["signal_known_at"] == redis.originals[3].confirmed_at.isoformat()
    assert len(h1_reader.reads) == 1


def test_pre_activation_hourly_original_only_primes(scenario, h1_reader):
    day, _, stepped = scenario
    (following,) = day.poll(NEXT + timedelta(seconds=4), END, None)
    assert following["htdy"] is None
    assert stepped == [("60m", END), ("30m", END)]
    assert h1_reader.reads == []


def test_recovered_prefix_only_primes_then_fresh_original_can_trade(
    scenario, monkeypatch
):
    day, redis, stepped = scenario
    recovered_at = END + timedelta(seconds=9)
    state = LiveRecoveryState(1, recovered_at)
    monkeypatch.setattr(market.RedisLiveStore, "recovery_state", lambda *args: state)
    monkeypatch.setattr(
        market.RedisLiveStore,
        "bar_observations",
        lambda *args, **kw: (LiveBarObservation(candle(END), "JM2701"),),
    )
    redis.originals = [
        event
        for event in redis.originals
        if event.channel.endswith(":30m") or event.data["bar_end"] != END.isoformat()
    ]
    keys = {(END, "jm", "1m"), (END, "jm", "60m")}

    def window_read(self, identity, *, trading_day, end, limit):
        assert limit == 1 and end == END and trading_day == DAY
        return MarketReadWindow(
            "jm",
            "actual_dominant",
            identity.frequency.value,
            DAY,
            "JM2701",
            END,
            (candle(END),),
            ("JM2701",),
            recovery_state=state,
        )

    monkeypatch.setattr(market.MarketReadService, "bars_until", window_read)
    day.load_recovered_warmup(keys, recovered_at)
    assert day.recovered_warmup.keys() == keys
    with pytest.raises(
        market.PilotError, match="SIMNOW_SHARED_RECOVERY_AFTER_ACTIVATION"
    ):
        day.require_recovery_before(END)
    day.require_recovery_before(recovered_at)
    (following,) = day.poll(NEXT + timedelta(seconds=4), recovered_at, None)
    assert following["originals"] == {"1m": redis.originals[-1].observation_id}
    assert following["htdy"] is None
    assert stepped == [("60m", END), ("30m", END)]

    monkeypatch.setattr(
        market.RedisLiveStore, "bar_observations", lambda *args, **kw: ()
    )
    with pytest.raises(
        market.PilotError, match="SIMNOW_SHARED_COMPLETED_PREFIX_PENDING"
    ):
        day.load_recovered_warmup(keys, recovered_at)

    def unavailable(*args, **kwargs):
        raise MarketReadWindowError("MARKET_READ_WINDOW_INCOMPLETE")

    monkeypatch.setattr(market.MarketReadService, "bars_until", unavailable)
    with pytest.raises(
        market.PilotError, match="SIMNOW_SHARED_COMPLETED_PREFIX_PENDING"
    ):
        day.load_recovered_warmup(keys, recovered_at)
    assert day.recovered_warmup == {}


def test_recovered_warmup_cannot_satisfy_missing_execution_endpoint(scenario):
    day, redis, stepped = scenario
    redis.originals = [
        event
        for event in redis.originals
        if event.data["bar_end"] != END.isoformat() or not event.channel.endswith(":1m")
    ]
    day.recovered_warmup[(END, "jm", "1m")] = candle(END)
    with pytest.raises(market.PilotError, match="SUBING_SIMNOW_COMPLETED_GAP"):
        list(day.poll(END + timedelta(minutes=3), START, None))
    assert stepped == [] and day.index == 0


def test_stale_post_activation_original_is_still_evaluated_for_exit(
    scenario, h1_reader
):
    day, redis, stepped = scenario
    hourly, following = day.poll(NEXT + timedelta(seconds=4), START, None)
    assert hourly["htdy"]["source_id"] == redis.originals[2].observation_id
    assert hourly["htdy"]["observed_at"] == redis.originals[2].confirmed_at.isoformat()
    assert following["htdy"] is None
    assert stepped == [("60m", END), ("30m", END)]
    assert h1_reader.validated == [(h1_reader.window, 32)]


@pytest.mark.parametrize(
    "fault", ["unavailable", "short", "recovered", "original_conflict"]
)
def test_due_h1_input_failure_never_advances_or_appears_as_no_signal(
    scenario, h1_reader, monkeypatch, fault
):
    day, _, stepped = scenario
    window = h1_reader.window
    if fault == "unavailable":

        def unavailable(*_a, **_kw):
            raise MarketReadWindowError("MARKET_READ_WINDOW_INCOMPLETE")

        monkeypatch.setattr(market.MarketReadService, "bars_until", unavailable)
    elif fault == "short":
        h1_reader.window = replace(
            window, bars=window.bars[1:], bar_contracts=window.bar_contracts[1:]
        )
    elif fault == "recovered":
        h1_reader.window = replace(window, recovery_state=LiveRecoveryState(1, END))
    else:
        changed = replace(window.bars[-1], turnover=Decimal("10001"))
        h1_reader.window = replace(window, bars=(*window.bars[:-1], changed))
    expected = (
        "COMPLETED_ORIGINAL_CONFLICT"
        if fault == "original_conflict"
        else "WINDOW_UNAVAILABLE"
    )
    with pytest.raises(market.PilotError, match=f"HTDY_SIMNOW_{expected}"):
        list(day.poll(END + timedelta(seconds=4), START, None))
    assert day.index == 0
    assert stepped == []


def test_delayed_indexed_minutes_prime_only_before_activation(scenario, h1_reader):
    from app.compute_runtime.owned_live import verify_minute_original

    day, redis, stepped = scenario
    confirmed = END + timedelta(seconds=45)
    redis.originals[:3] = [
        replace(event, notification_eligible=False, confirmed_at=confirmed)
        for event in redis.originals[:3]
    ]
    with pytest.raises(ValueError, match="COMPUTE_OWNED_LIVE_ORIGINAL_INVALID"):
        verify_minute_original(redis.originals[0], "jm", "JM2701", "1m", DAY)
    (fresh,) = day.poll(NEXT + timedelta(seconds=5), confirmed, None)
    assert fresh["originals"] == {"1m": redis.originals[3].observation_id}
    assert fresh["htdy"] is None and not h1_reader.reads
    assert stepped == [("60m", END), ("30m", END)]


@pytest.mark.parametrize("fault", ["after_activation", "ineligible", "source", "index"])
def test_warmup_does_not_admit_unproven_or_newly_late_input(scenario, fault):
    day, redis, stepped = scenario
    changes = dict(notification_eligible=False, confirmed_at=END + timedelta(seconds=42))
    if fault == "ineligible":
        changes["confirmed_at"] = END + timedelta(seconds=3)
    if fault == "source":
        changes["source_generation"] = None
    if fault == "index":
        redis.hget = lambda *_: None
    redis.originals[0] = replace(redis.originals[0], **changes)
    after = END if fault == "after_activation" else END + timedelta(seconds=50)
    with pytest.raises(ValueError, match="DELAYED_AFTER_ACTIVATION|OBSERVATION_INVALID|ORIGINAL_INVALID|ORIGINAL_UNPROVEN"):
        list(day.poll(NEXT + timedelta(seconds=4), after, None))
    assert stepped == [] and day.index == 0

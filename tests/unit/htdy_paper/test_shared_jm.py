"""Isolated V5 adapter tests. Historical source clocks below are test inputs only."""

import os
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from test_shared_books import DAY, SEC, MIN, account, candidate, intent, plan

from app.market_data.domain import BarFrequency, CanonicalBar
from app.market_data.observation_stream import ObservationEnvelope, completed_observation_id
from guiyi_quant.htdy_paper.execution import INDEPENDENT
from guiyi_quant.htdy_paper.local import LocalPaper
from guiyi_quant.htdy_paper.session import Account, Terms
from guiyi_quant.paper import FeeSchedule
from scripts.research.shared_jm import JM, Sleeve, universe, provider, input_digest


def test_sleeve_uses_receipts_and_separate_settlement(tmp_path):
    b = LocalPaper(tmp_path / "jm" / "book", account())
    obs = intent()
    b.commit("open", "plan", **plan(obs))
    b.commit("fill", "execute", bar=candidate())
    at = obs.end + 15 * MIN
    b.commit("reduce", "plan", **plan(intent("REDUCE", 1, at, "sell")))
    b.commit("partial", "execute", bar=candidate(1003, at=at, qty=1))
    after, entries = b.audit()
    model = Sleeve(entries, DAY)
    assert model.signed == 3 and model.cash == after.balance == 200013
    after, _ = b.commit(
        "settle",
        "mark",
        day=DAY,
        at=at + 10 * MIN,
        marks={"JM2705": (D(990), D(".15"))},
        source_id="test",
        settlement=True,
    )
    tomorrow = Sleeve(b.audit()[1], DAY + timedelta(days=1))
    assert tomorrow.start == after.equity == 198213
    assert tomorrow.cash == 200013


def event(frequency, candle):
    at, day = candle.bar_end, candle.trading_day
    body = dict(universe._wire(candle.as_record()), contract="JM2405", market_source="rqdata-minute-v1")
    return ObservationEnvelope(
        completed_observation_id(day, "JM2405", frequency, at),
        day,
        at,
        "live:bar:jm:" + frequency,
        body,
        True,
        "5-0",
        at + SEC,
        at + 3 * SEC,
        "rqdata-minute:" + "1" * 32 + ":1",
    )


def test_clock_ineligible():
    j = JM(None)
    j.key = "JM2705"
    j.live = {}
    j.feed = SimpleNamespace(
        stream=SimpleNamespace(read_original=lambda *_: (_ for _ in ()).throw(ValueError()))
    )
    with pytest.raises(ValueError, match="PREFIX_PENDING"):
        j._original(DAY, "15m", intent().end, intent().seen)


def test_halt_while_ordinary_clear_remains_pending(tmp_path):
    ledger = LocalPaper(tmp_path / "jm" / "paper", account())
    start = intent().end
    ledger.commit("p", "plan", **plan(intent()))
    ledger.commit("f", "execute", bar=candidate())
    ledger.commit("exit", "plan", **plan(intent("CLOSE", 4, start + 4 * MIN, "sell")))
    ledger.commit("closed", "execute", bar=candidate(1005, at=start + 4 * MIN))
    sleeve = Sleeve(ledger.audit()[1], DAY)
    assert not sleeve.day_halt and not sleeve.signed
    times = tuple(start + i * MIN for i in range(3, 8))

    def halted(price):
        candles = [CanonicalBar(t, DAY, D(1000), D(1000), D(950), D(price), D(4), None, None) for t in times]
        events = {t: event("1m", c) for t, c in zip(times, candles, strict=True)}
        jm = JM(SimpleNamespace(_day=lambda d: SimpleNamespace(ends={("jm", "1m"): times})))
        jm.key, jm.day, jm.checked = "JM2705", DAY, set()
        jm._original = lambda day, f, t, now: events[t]
        jm.verify_input = lambda *args: None
        return jm._daily_halt(sleeve, times[-1] + SEC)

    assert not halted(959)
    assert halted(958)


def test_coverage_binds_decimal_values_and_activation():
    candle = CanonicalBar(intent().end, DAY, D(1000), D(1001), D(950), D(1000), D(4), None, None)
    assert input_digest(candle) == input_digest(replace(candle, close=D("1000.0")))
    assert input_digest(candle) != input_digest(replace(candle, low=D("949.5")))
    model = JM(None)
    model.checked = set()
    with pytest.raises(ValueError, match="INPUT_BINDING"):
        model._verified("1m", candle)


@pytest.mark.skipif(os.environ.get("GUIYI_JM_MDS") != "1", reason="requires local physical JM MDS")
@pytest.mark.parametrize(
    "sample",
    [
        (
            (0, (3, 30), "OPEN", 4, (5, 32), D(1863)),
            (0, (5, 45), "REDUCE", 1, (5, 47), D(1861)),
            (0, (6, 45), "CLOSE", 3, (6, 47), D("1854.5")),
        ),
        (
            (5, (3, 30), "OPEN", 4, (5, 32), D(1776)),
            (6, (2, 45), "REDUCE", 1, (2, 47), D("1718.5")),
            (7, (2, 15), "CLOSE", 3, (2, 32), D("1724.5")),
        ),
    ],
)
def test_v5_physical_prefix_and_first_rounds(tmp_path, monkeypatch, sample):
    """First LONG and SHORT in sprint43 v2. Historical prices, test terms & clocks."""
    from contextlib import closing
    from scripts.research.htdy_forward_feed import SharedFeed
    from app.subing_model.pipeline import bar

    fees = FeeSchedule(D(".0001"), D(0), D(".0001"), D(0), D(".0003"), D(0), "test-fees")

    def terms_for(day):
        start = datetime.combine(day - timedelta(days=1), datetime.min.time(), tzinfo=UTC)
        return Terms(
            "JM2405", day, start, "test-terms", 1, 100, D(".5"), D(60), D(".15"), D(1500), D(2200), fees
        )

    monkeypatch.setattr(provider, "load_previous_settlement", lambda *_: D(1800))
    monkeypatch.setattr(provider, "load_terms", lambda _, day, *args: terms_for(day))
    ledger = LocalPaper(
        tmp_path / "jm" / "paper",
        Account("UNCAPPED", datetime(2024, 1, 23, tzinfo=UTC), D(1), 1, execution_policy=INDEPENDENT),
    )
    ledger.initialize()
    with closing(SharedFeed()) as feed:
        prior = None
        events = {}
        feed.stream = SimpleNamespace(read_original=lambda d, oid: events[oid])

        def evaluate(model, at):
            ev = events[completed_observation_id(day, "JM2405", "1m", at)]
            return model.evaluate(ev, at + 5 * SEC, *ledger.audit(), terms)

        def verify(day, f, at, digest):
            assert digest == input_digest(bar(events[completed_observation_id(day, "JM2405", f, at)].data))

        one = JM(feed, verify_input=verify)
        for offset, at, expected, qty, target, price in sample:
            day = date(2024, 1, 25) + timedelta(days=offset)
            terms = terms_for(day)
            if prior != day:
                if prior:
                    ledger.commit(
                        str(prior),
                        "mark",
                        day=prior,
                        at=datetime.combine(prior, datetime.min.time(), UTC) + timedelta(hours=11),
                        marks={"JM2405": (D(1750), D(".15"))},
                        source_id="test",
                        settlement=True,
                    )
                active = feed._day(day)
                with feed._market() as (m, _):
                    for f in ("1m", "15m", "30m", "60m"):
                        ends = active.ends["jm", f]
                        expected_bars = tuple((at, day) for at in ends)
                        prices, gaps, error = universe._read_part(
                            m, "jm", "JM2405", BarFrequency(f), expected_bars, ends[-1]
                        )
                        assert not error and not gaps
                        for key in expected_bars:
                            ev = event(f, prices[key])
                            events[ev.observation_id] = ev
                prior = day
            end = datetime(day.year, day.month, day.day, *at, tzinfo=UTC)
            obs = evaluate(one, end)
            assert obs and (obs.action, obs.quantity) == (expected, qty)
            assert evaluate(JM(feed, verify_input=verify), end) == obs
            when = datetime(day.year, day.month, day.day, *target, tzinfo=UTC)
            if expected != "OPEN":
                ledger.commit("defer-" + expected, "defer", signal=obs, now=end + 5 * SEC)
                assert evaluate(one, when - MIN) is None
            ledger.commit(
                "plan-" + expected, "plan", signal=obs, terms=terms, now=end + 5 * SEC, expected_end=when
            )
            minute = events[completed_observation_id(day, "JM2405", "1m", when)]
            execution = feed.minute(minute, terms, 1)
            _, effect = ledger.commit("fill-" + expected, "execute", bar=execution)
            assert effect and D(effect["price"][1]) == price
            assert evaluate(one, when) is None
        assert not ledger.read().positions

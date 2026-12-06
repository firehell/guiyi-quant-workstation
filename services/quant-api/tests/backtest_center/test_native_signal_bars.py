from collections import deque
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import os
import sys
from types import SimpleNamespace

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.codec import digest
from app.backtest_center.contracts import RunConfig, guided_choices
from app.backtest_center.native_plus import NativeRun, _bar_input, _candidate, _published_payload
from app.backtest_center import native_published_signals, sc_weekly_warmup
from app.backtest_center.native_products import supported_history_window
from app.backtest_center.native_signal_bars import (
    EXECUTION_MINUTE_PROOF,
    LEGACY_DAILY_READBACK,
    LEGACY_WEEKLY_READBACK,
    PUBLISHED_DAILY_TRADE_RANGE_WARMUP_POLICY,
    PUBLISHED_JOINT_MAINTENANCE_WARMUP_POLICY,
    PUBLISHED_JOINT_WARMUP_POLICY,
    PUBLISHED_JOINT_WEEKLY_TRADE_RANGE_POLICY,
    PUBLISHED_WARMUP_POLICY,
    WEEKLY_MAINTENANCE_READBACK,
    PublishedSignalBar,
    intraday_endpoints,
    next_published_open,
    published_schedule,
)
from app.backtest_center.plus_inputs import Day, Minute, NativeConfig, Session, _sc_weekly_warmup_days, _sc_weekly_warmup_prices
from app.backtest_center import selection, worker
from app.market_data.domain import BarFrequency, CanonicalBar, DatasetKey, DatasetKind, canonical_bar_source_sha256


def stamp(h, m):
    return datetime(2026, 11, 27, h, m, tzinfo=UTC)


def test_sc_weekly_settlement_scope_requires_archived_proof_before_activation():
    observed, receipt, weeks, _ = sc_weekly_warmup.archive()
    week = next(iter(weeks))
    day = date.fromisoformat(week)
    activation = date(2026, 11, 6)
    windows = {day: (), activation: (Session(activation, datetime(2026, 11, 5, 13, tzinfo=UTC),
                                            datetime(2026, 11, 5, 18, 30, tzinfo=UTC)),)}
    config = NativeConfig("SC2612", day, activation, activation, Decimal(300000), Decimal(1), 0, "historical",
                          signal_frequency="1w")
    proof = {"proof_scope": sc_weekly_warmup.SCOPE, "bar": {"trading_day": week}, "trading_days": [week],
             "available_at": observed, "receipt": receipt, "archive_sha256": sc_weekly_warmup.ARCHIVE_SHA256,
             "source_sha256": weeks[week]["bar_source_sha256"]}

    assert _sc_weekly_warmup_days(config, windows) == set()
    assert _sc_weekly_warmup_days(replace(config, signal_publications=(proof,)), windows) == {day}
    assert _sc_weekly_warmup_days(replace(config, start=date(2026, 11, 1), signal_publications=(proof,)), windows) == {day}
    for forged in ({**proof, "receipt": "0" * 64}, {**proof, "trading_days": [activation.isoformat(), week]}):
        with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID"):
            _sc_weekly_warmup_days(replace(config, signal_publications=(forged,)), windows)
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID"):
        _sc_weekly_warmup_days(replace(config, start=day, signal_publications=(proof,)), windows)


def test_sc_weekly_zero_trade_prices_keep_settlement_separate_from_the_minute_quote():
    daily = Day(date(2024, 8, 9), Decimal(570), Decimal(470), Decimal("525.6"), Decimal("525.6"), Decimal("525.6"))
    minute = {"open": 526, "high": 526, "low": 526, "close": 526,
              "volume": 0, "total_turnover": 0, "open_interest": 10}
    assert _sc_weekly_warmup_prices(daily, minute, [minute, minute]) == (Decimal("525.6"),) * 4
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH"):
        _sc_weekly_warmup_prices(daily, minute, [minute, {**minute, "high": 527}])


@pytest.mark.parametrize(
    ("frequency", "expected"),
    [
        ("5m", [(9, 5), (9, 10), (9, 15), (9, 20), (9, 25), (9, 30), (9, 35), (9, 40), (9, 45),
                (9, 50), (9, 55), (10, 0), (10, 5), (10, 10), (10, 15), (10, 35), (10, 40), (10, 45)]),
        ("15m", [(9, 15), (9, 30), (9, 45), (10, 0), (10, 15), (10, 45)]),
        ("30m", [(9, 30), (10, 0), (10, 15), (10, 45)]),
        ("60m", [(10, 0), (10, 15), (10, 45)]),
    ],
)
def test_intraday_ends_align_to_sessions_and_keep_short_tails(frequency, expected):
    day = date(2026, 11, 27)
    sessions = (Session(day, stamp(9, 0), stamp(10, 15)),
                Session(day, stamp(10, 30), stamp(10, 45)))
    assert tuple(sorted(intraday_endpoints(sessions, frequency))) == tuple(stamp(*at) for at in expected)


def test_fifteen_minute_payload_is_independent_of_the_execution_clock():
    day = date(2026, 11, 27)
    session = Session(day, stamp(9, 0), stamp(10, 15))
    rows = [
        Minute(at, session, Decimal(2000+i), Decimal(2002+i), Decimal(1999+i),
               Decimal(2001+i), 2, Decimal(6000), 100+i)
        for i, at in enumerate(session.minute_ends()) if i < 15
    ]
    config = NativeConfig("FU2701", date(2026, 11, 20), day, day, Decimal(100000), Decimal(1), 0, "historical")
    payload = _bar_input(rows, "revision", replace(config, signal_frequency="15m"), "owner")
    assert payload.bar.frequency.value == "15m"
    assert payload.bar.bar.bar_end == stamp(9, 15)
    assert payload.bar.bar.open == Decimal(2000)
    assert payload.bar.bar.high == Decimal(2016)
    assert payload.bar.bar.low == Decimal(1999)
    assert payload.bar.bar.close == Decimal(2015)
    assert payload.bar.bar.volume == 30
    assert payload.bar.bar.open_interest == 114
    assert payload.turnover == Decimal(90000)
    assert payload.available_at == stamp(9, 15) + timedelta(seconds=2)
    assert _candidate(payload) == stamp(9, 16)


def daily_bar(session, price=Decimal("2000")):
    return CanonicalBar(session.end, session.day, price, price, price, price, Decimal(2), None, Decimal(3))


def dated_proof(bar, available, days, **changes):
    receipt = PublishedSignalBar(bar, available, "a" * 64, "c" * 64, "b" * 64, canonical_bar_source_sha256(bar), days)
    return {**receipt.proof(), **changes}


def warmup_proof(bar, available, scope=PUBLISHED_WARMUP_POLICY):
    return PublishedSignalBar(
        bar, available, "a" * 64, "c" * 64, "b" * 64, canonical_bar_source_sha256(bar),
        (bar.trading_day,), proof_scope=scope,
    ).proof()


def test_archive_uses_only_the_final_readback_pointer_for_a_physical_month():
    dataset = DatasetKey(DatasetKind.CONTRACT, "fu", "FU2701", BarFrequency.D1)
    old = {
        "dataset": dataset.as_tuple(), "year": 2026, "month": 11, "file_name": "old",
        "provenance": {"input_source": "rqdata"},
    }
    new = {**old, "file_name": "checked"}
    day = date(2026, 11, 27)
    assert tuple(native_published_signals._partitions_for([old, new], dataset, day)) == ("checked",)
    new["provenance"] = {"input_source": "live_observation"}
    assert tuple(native_published_signals._partitions_for([old, new], dataset, day)) == ()


def test_preactivation_prefix_allows_later_joint_evidence_but_cannot_enter_evaluation():
    sessions = tuple(Session(
        stamp(9, 0).date() + timedelta(days=offset),
        stamp(9, 0) + timedelta(days=offset), stamp(9, 2) + timedelta(days=offset),
    ) for offset in range(3))
    packet = SimpleNamespace(sessions=sessions, minutes={
        at: Minute(at, session, *([Decimal(2000)] * 4), 1, Decimal(2000), 3)
        for session in sessions for at in session.minute_ends()
    })
    first, second, evaluation = sessions
    prefix_seen = second.end + timedelta(hours=3)
    warmup = tuple(warmup_proof(daily_bar(session), prefix_seen) for session in (first, second))
    observation = dated_proof(daily_bar(evaluation), evaluation.end + timedelta(hours=1), (evaluation.day,))
    schedule = published_schedule(packet, "1d", (*warmup, observation), evaluation.day, activation_start=evaluation.day)
    assert [item.warmup_only for item in schedule.values()] == [True, True, False]
    assert warmup[0]["proof_scope"] == PUBLISHED_WARMUP_POLICY
    assert warmup[0]["receipt"] == "a" * 64 and warmup[0]["archive_sha256"] == "c" * 64
    assert warmup[0]["available_at"] == prefix_seen.isoformat()
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID") as rejected:
        published_schedule(packet, "1d", (*warmup, warmup_proof(daily_bar(evaluation), evaluation.end + timedelta(hours=1))),
                           evaluation.day, activation_start=evaluation.day)
    assert rejected.value.trading_day == evaluation.day
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID") as rejected:
        published_schedule(packet, "1d", ({**warmup[0], "available_at": evaluation.start.isoformat()}, warmup[1], observation),
                           evaluation.day, activation_start=evaluation.day)
    assert rejected.value.trading_day == first.day
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID"):
        published_schedule(packet, "1d", ({**warmup[0], "archive_sha256": None}, warmup[1], observation),
                           evaluation.day, activation_start=evaluation.day)


def test_reviewed_daily_warmup_checks_traded_range_but_keeps_all_quote_minutes():
    prior = Session(stamp(9, 0).date(), stamp(9, 0), stamp(9, 4))
    following = timedelta(days=1)
    evaluation = Session(prior.day + following, prior.start + following, stamp(9, 2) + following)
    at = tuple(prior.minute_ends())
    price = Decimal(2000)
    first = Minute(at[0], prior, price, Decimal(2010), Decimal(1990), price, 1, price, 3)
    high_quote = Minute(at[1], prior, *([Decimal(2020)] * 4), 0, Decimal(0), 3)
    low_quote = Minute(at[2], prior, *([Decimal(1980)] * 4), 0, Decimal(0), 3)
    last = Minute(at[3], prior, *([price] * 4), 1, price, 3)
    bar = replace(daily_bar(prior), high=first.high, low=first.low)
    availability = prior.end + timedelta(hours=2)
    proof = warmup_proof(bar, availability, PUBLISHED_DAILY_TRADE_RANGE_WARMUP_POLICY)
    observed = dated_proof(daily_bar(evaluation), evaluation.end + timedelta(hours=1), (evaluation.day,))
    evaluation_minutes = {
        end: Minute(end, evaluation, *([price] * 4), 1, price, 3) for end in evaluation.minute_ends()
    }

    def schedule(prefix, high=high_quote, traded=first):
        packet = SimpleNamespace(sessions=(prior, evaluation), minutes={
            row.end: row for row in (traded, high, low_quote, last, *evaluation_minutes.values())
        })
        return published_schedule(packet, "1d", (prefix, observed), evaluation.day, activation_start=evaluation.day)

    assert schedule(proof)[prior.end].bar == bar
    for prefix, high, traded in (
        (warmup_proof(bar, availability), high_quote, first),
        (proof, replace(high_quote, volume=1, turnover=high_quote.open), first),
        (proof, replace(high_quote, turnover=Decimal(1)), first),
        (proof, replace(high_quote, close=Decimal(2021), high=Decimal(2021)), first),
        (proof, high_quote, replace(first, high=Decimal(2005))),
    ):
        with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH"):
            schedule(prefix, high, traded)
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID"):
        schedule({**proof, "available_at": evaluation.start.isoformat()})
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID"):
        PublishedSignalBar.from_proof(proof, "1w")


def test_deferred_warmup_must_match_the_same_first_evaluation_readback():
    prior = Session(stamp(9, 0).date(), stamp(9, 0), stamp(9, 2))
    evaluation = Session(prior.day + timedelta(days=1), prior.start + timedelta(days=1), prior.end + timedelta(days=1))
    sessions = (prior, evaluation)
    packet = SimpleNamespace(sessions=sessions, minutes={
        at: Minute(at, session, *([Decimal(2000)] * 4), 1, Decimal(2000), 3)
        for session in sessions for at in session.minute_ends()
    })
    available = evaluation.end + timedelta(hours=1)
    warmup = warmup_proof(daily_bar(prior), available, PUBLISHED_JOINT_WARMUP_POLICY)
    evaluated = dated_proof(daily_bar(evaluation), available, (evaluation.day,))
    schedule = published_schedule(packet, "1d", (warmup, evaluated), evaluation.day, activation_start=evaluation.day)
    assert schedule[prior.end].warmup_only and not schedule[evaluation.end].warmup_only
    for change in ({"receipt": "d" * 64}, {"partition_sha256": "d" * 64},
                   {"available_at": (available + timedelta(seconds=1)).isoformat()}):
        with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID") as rejected:
            published_schedule(packet, "1d", ({**warmup, **change}, evaluated),
                               evaluation.day, activation_start=evaluation.day)
        assert rejected.value.trading_day == prior.day


def test_reviewed_weekly_batch_can_bind_different_month_partitions_at_the_same_observed_time():
    prior_start = datetime(2026, 10, 30, 9, tzinfo=UTC)
    evaluation_start = prior_start + timedelta(days=7)
    prior, evaluation = (Session(start.date(), start, start + timedelta(minutes=2))
                         for start in (prior_start, evaluation_start))
    sessions = (prior, evaluation)
    packet = SimpleNamespace(sessions=sessions, minutes={
        at: Minute(at, session, *([Decimal(2000)] * 4), 1, Decimal(2000), 3)
        for session in sessions for at in session.minute_ends()
    })
    observed = evaluation.end + timedelta(hours=1)
    warmup = dated_proof(daily_bar(prior), observed, (prior.day,),
                         readback_kind=WEEKLY_MAINTENANCE_READBACK,
                         proof_scope=PUBLISHED_JOINT_MAINTENANCE_WARMUP_POLICY)
    evaluated = dated_proof(daily_bar(evaluation), observed, (evaluation.day,),
                            readback_kind=WEEKLY_MAINTENANCE_READBACK, partition_sha256="d" * 64)
    policy = {"activation_start": evaluation.day}
    schedule = published_schedule(packet, "1w", (warmup, evaluated), evaluation.day, **policy)
    assert schedule[prior.end].warmup_only and not schedule[evaluation.end].warmup_only
    assert schedule[prior.end].partition_sha256 != schedule[evaluation.end].partition_sha256
    for change in ({"receipt": "e" * 64}, {"archive_sha256": "e" * 64},
                   {"available_at": (observed + timedelta(seconds=1)).isoformat()}):
        with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID"):
            published_schedule(packet, "1w", (warmup, {**evaluated, **change}), evaluation.day, **policy)
    evaluated.pop("readback_kind")
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID"):
        published_schedule(packet, "1w", (warmup, evaluated), evaluation.day, **policy)


def test_joint_weekly_trade_range_accepts_only_flat_quotes_in_a_proven_warmup():
    start = datetime(2026, 7, 17, 9, tzinfo=UTC)
    prior = Session(start.date(), start, start + timedelta(minutes=3))
    next_start = start + timedelta(days=7)
    evaluation = Session(next_start.date(), next_start, next_start + timedelta(minutes=2))
    _, quote_at, _ = prior.minute_ends()
    price = Decimal(2000)
    rows = {
        end: Minute(end, session, *([price] * 4), 1, price, 3)
        for session in (prior, evaluation) for end in session.minute_ends()
    }
    quote = Minute(quote_at, prior, *([Decimal(1990)] * 4), 0, Decimal(0), 3)
    rows[quote_at] = quote
    packet = SimpleNamespace(sessions=(prior, evaluation), minutes=rows)
    observed = evaluation.end + timedelta(hours=1)
    warmup = dated_proof(daily_bar(prior), observed, (prior.day,), readback_kind=WEEKLY_MAINTENANCE_READBACK,
                         proof_scope=PUBLISHED_JOINT_WEEKLY_TRADE_RANGE_POLICY)
    evaluated = dated_proof(daily_bar(evaluation), observed, (evaluation.day,), readback_kind=WEEKLY_MAINTENANCE_READBACK)

    def schedule(prefix=warmup, observation=evaluated, activation=evaluation.day):
        return published_schedule(packet, "1w", (prefix, observation), evaluation.day, activation_start=activation)

    assert schedule()[prior.end].bar == daily_bar(prior)
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID"):
        schedule(observation={**evaluated, "receipt": "e" * 64})
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PROOF_SCOPE_INVALID"):
        schedule(activation=prior.day)
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH"):
        schedule(prefix={**warmup, "proof_scope": PUBLISHED_JOINT_MAINTENANCE_WARMUP_POLICY})
    rows[quote_at] = replace(quote, volume=1, turnover=quote.open)
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH"):
        schedule()


def test_weekly_maintenance_quality_flags_block_the_exact_week_even_with_retained_values(monkeypatch, tmp_path):
    monkeypatch.setattr(native_published_signals, "formal_archive_root", lambda: tmp_path)
    day = date(2026, 2, 13)
    dataset = DatasetKey(DatasetKind.CONTRACT, "pg", "PG2612", BarFrequency.W1)
    start = datetime(2026, 2, 13, 9, tzinfo=UTC)
    session = Session(day, start, start + timedelta(minutes=2))
    bar = daily_bar(session)
    scope = {
        "dataset": dataset.as_tuple(), "year": 2026, "month": 2,
        "reason_codes": ["WEEKLY_SOURCE_PRICE_UNAVAILABLE"],
        "weekly_quality_interruptions": [{"week_end": bar.bar_end.isoformat(), "source_identity": "a" * 64}],
    }
    unavailable = native_published_signals._weekly_maintenance_interruptions((scope,), "PG2612")
    assert unavailable == {day}
    with pytest.raises(ValueError, match="PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID"):
        native_published_signals._weekly_maintenance_interruptions(
            ({**scope, "reason_codes": ["WEEKLY_DAILY_VALUE_CONFLICT"]},), "PG2612",
        )
    receipt = native_published_signals.WeeklyMaintenanceReadback("a" * 64, unavailable)
    bound = session.end + timedelta(hours=1)
    name = f"part.{'b' * 64}.parquet"
    readback = (receipt, (name,), bound, "c" * 64)
    market = SimpleNamespace(
        calendar_week_facts=lambda **kw: tuple(
            (d, d == day) for d in (kw["week_monday"] + timedelta(days=n) for n in range(7))
        ),
        query_contract_trading_days=lambda _: SimpleNamespace(
            bars=(bar,), requested_trading_day_window=(day, day),
        ),
        store=SimpleNamespace(read_receipted_month=lambda *_: (bar,)),
    )
    monkeypatch.setattr(native_published_signals, "_received_periods", lambda *_: {day: [readback]})
    monkeypatch.setattr(native_published_signals, "_partitions_for", lambda names, *_: names)
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_RETAINED_BAR_MISMATCH"):
        native_published_signals.read_signal_publications(
            market, product="pg", contract="PG2612", frequency="1w", since=day, through=day,
        )
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PREACTIVATION_EVIDENCE_MISSING"):
        native_published_signals._warmup_proofs(
            market, dataset, {day: (day,)}, {day: bar}, bound + timedelta(hours=1), (readback,), None,
        )


def test_published_daily_signal_requires_both_receipt_time_and_matching_physical_bar():
    day = date(2026, 11, 27)
    session = Session(day, stamp(9, 0), stamp(9, 2))
    packet = SimpleNamespace(sessions=(session,), minutes={
        at: Minute(at, session, *([Decimal(2000)] * 4), 1, Decimal(2000), 3) for at in session.minute_ends()
    })
    bar = daily_bar(session)
    available = stamp(9, 30)
    schedule = published_schedule(packet, "1d", (dated_proof(bar, available, (day,)),), day)
    config = NativeConfig("FU2701", date(2026, 11, 20), day, day, Decimal(100000), Decimal(1), 0, "historical")
    built = _published_payload(schedule[session.end], session, "revision", replace(config, signal_frequency="1d"), "owner")
    assert built.bar.frequency.value == "1d"
    assert built.available_at == available and built.observed_at == available == built.confirmed_at
    assert built.bar.bar.bar_end == session.end
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID"):
        published_schedule(packet, "1d", (dated_proof(bar, session.end, (day,)),), day)
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH"):
        published_schedule(packet, "1d", (dated_proof(daily_bar(session, Decimal(2001)), available, (day,)),), day)


def test_weekly_open_can_match_first_actual_trade_after_a_flat_zero_volume_quote():
    day = stamp(9, 0).date()
    session = Session(day, stamp(9, 0), stamp(9, 2))
    quote_time, trade_time = session.minute_ends()
    quote = Minute(quote_time, session, *([Decimal(1990)] * 4), 0, Decimal(0), 3)
    trade = Minute(trade_time, session, Decimal(2000), Decimal(2010), Decimal(1990), Decimal(2000), 2, Decimal(4000), 3)
    published = replace(daily_bar(session), high=trade.high, low=trade.low)

    def schedule(opening, observation):
        packet = SimpleNamespace(sessions=(session,), minutes={quote_time: opening, trade_time: trade})
        return published_schedule(packet, "1w", (dated_proof(observation, stamp(18, 0), (day,)),), day)

    assert schedule(quote, published)[trade_time].bar == published
    for invalid, altered_publication in (
        (replace(quote, turnover=Decimal(1)), published),
        (replace(quote, high=Decimal(1991)), published),
        (replace(quote, volume=1, turnover=Decimal(1990)), replace(published, volume=Decimal(3))),
        (quote, replace(published, open=Decimal(2001))),
    ):
        with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH"):
            schedule(invalid, altered_publication)


def test_published_order_needs_strict_after_and_two_minute_callbacks():
    next_day = date(2026, 11, 30)
    sessions = (Session(next_day, stamp(18, 0), stamp(18, 1)),
                Session(next_day, stamp(21, 0), stamp(21, 5)))
    assert next_published_open(sessions, stamp(17, 59), 0) == stamp(21, 1)
    assert next_published_open(sessions, stamp(21, 1), 0) == stamp(21, 2)
    assert next_published_open(sessions, stamp(21, 1), 2) == stamp(21, 4)
    assert next_published_open(sessions, stamp(21, 1), 3) is None


def test_late_legacy_terminal_daily_readback_cannot_create_an_in_window_order():
    first_open = datetime(2026, 11, 2, 1, tzinfo=UTC)
    next_open = first_open + timedelta(days=1)
    first, terminal = (Session(start.date(), start, start + timedelta(minutes=2))
                       for start in (first_open, next_open))
    sessions = (first, terminal)
    packet = SimpleNamespace(sessions=sessions, minutes={
        at: Minute(at, session, *([Decimal(2000)] * 4), 1, Decimal(2000), 3)
        for session in sessions for at in session.minute_ends()
    })
    first_available = first.end + timedelta(hours=9)
    terminal_available = terminal.end + timedelta(days=1)
    earlier = dated_proof(daily_bar(first), first_available, (first.day,), readback_kind=LEGACY_DAILY_READBACK)
    late = dated_proof(daily_bar(terminal), terminal_available, (terminal.day,), readback_kind=LEGACY_DAILY_READBACK)
    schedule = published_schedule(packet, "1d", (earlier, late), terminal.day, activation_start=first.day)
    assert schedule[first.end].legacy_daily_readback and schedule[terminal.end].legacy_daily_readback
    assert next_published_open(sessions, schedule[first.end].available_at, 0) == next_open + timedelta(minutes=1)
    assert next_published_open(sessions, schedule[terminal.end].available_at, 0) is None


def test_late_daily_publications_remain_ordered_across_multiple_completed_bars():
    opening = datetime(2026, 11, 9, 1, tzinfo=UTC)
    sessions = tuple(Session(start.date(), start, start + timedelta(minutes=4))
                     for start in (opening + timedelta(days=offset) for offset in range(3)))
    first, second, third = sessions
    packet = SimpleNamespace(sessions=sessions, minutes={
        at: Minute(at, session, *([Decimal(2000)] * 4), 1, Decimal(2000), 3)
        for session in sessions for at in session.minute_ends()
    })
    times = (second.end + timedelta(hours=1), second.end + timedelta(hours=3), third.end + timedelta(hours=2))
    proofs = tuple(dated_proof(replace(daily_bar(session), volume=Decimal(4)), at, (session.day,))
                   for session, at in zip(sessions, times, strict=True))
    schedule = published_schedule(packet, "1d", proofs, third.day, activation_start=first.day)
    pending = tuple(SimpleNamespace(available_at=item.available_at) for item in schedule.values())
    runner = NativeRun.__new__(NativeRun)
    runner.pending = None
    runner.pending_publications = deque(pending)
    observed = []

    def advance(at, *, trading):
        observed.append((runner.pending, at, trading))
        runner.pending = None

    runner.advance = advance
    runner.advance_publications(second.end)
    assert not observed
    callback = next_published_open(sessions, times[0], 0)
    assert callback == next_published_open(sessions, times[1], 0) == third.start + timedelta(minutes=1)
    runner.advance_publications(callback)
    assert observed == [(pending[0], callback, True), (pending[1], callback, True)]
    runner.finish_signals()
    assert observed[-1] == (pending[2], times[2], False)
    assert not runner.pending_publications and runner.pending is None

    reversed_readback = dict(proofs[1], available_at=(times[0] - timedelta(minutes=1)).isoformat())
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_ORDER_INVALID") as rejected:
        published_schedule(packet, "1d", (proofs[0], reversed_readback, proofs[2]), third.day)
    assert rejected.value.trading_day == second.day


def test_weekly_calendar_excludes_unfinished_and_leading_partial_weeks():
    def week(*, symbol, week_monday):
        assert symbol == "fu"
        days = tuple(week_monday + timedelta(days=i) for i in range(7))
        return tuple((day, day.weekday() < 5 and day != date(2026, 11, 27))
                     for day in days)

    market = SimpleNamespace(calendar_week_facts=week)
    assert native_published_signals.expected_signal_periods(
        market, "fu", "1w", date(2026, 11, 19), date(2026, 12, 3),
    ) == {date(2026, 11, 26): tuple(date(2026, 11, n) for n in range(23, 27))}


def test_legacy_weekly_signal_is_not_admitted_as_daily():
    friday = stamp(9, 0).date()
    session = Session(friday, stamp(9, 0), stamp(9, 2))
    proof = dated_proof(daily_bar(session), stamp(18, 4), (friday,), readback_kind=LEGACY_WEEKLY_READBACK)
    accepted = PublishedSignalBar.from_proof(proof, "1w")
    assert accepted.legacy_weekly_readback and accepted.proof() == proof
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_EVIDENCE_INVALID"):
        PublishedSignalBar.from_proof(proof, "1d")


def test_weekly_signal_does_not_drop_trading_days_from_its_proven_prefix():
    thursday, friday = date(2026, 11, 26), date(2026, 11, 27)
    prior = Session(thursday, stamp(9, 0)-timedelta(days=1), stamp(9, 2)-timedelta(days=1))
    last = Session(friday, stamp(9, 0), stamp(9, 2))
    packet = SimpleNamespace(sessions=(prior, last), minutes={
        at: Minute(at, session, *([Decimal(2000)] * 4), 1, Decimal(2000), 3)
        for session in (prior, last) for at in session.minute_ends()
    })
    week = replace(daily_bar(last), volume=Decimal(4))
    available = stamp(18, 4)
    schedule = published_schedule(packet, "1w", (dated_proof(week, available, (thursday, friday)),), friday)
    assert tuple(schedule) == (last.end,)
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_WINDOW_MISMATCH"):
        published_schedule(packet, "1w", (dated_proof(week, available, (friday,)),), friday)


def test_canonical_signal_uses_matching_retained_file_and_clear_missing_day(tmp_path, monkeypatch):
    day = date(2026, 11, 27)
    archived = daily_bar(Session(day, stamp(9, 0), stamp(9, 2)))
    dir_path = tmp_path / native_published_signals.RECEIPT_DIRECTORY
    dir_path.mkdir()
    receipt = "c" * 64
    filename = f"part.{'d' * 64}.parquet"
    (dir_path / f"{receipt}.json").touch()
    seen = []

    def read_month(dataset, year, month, file_name):
        seen.append((dataset.as_tuple(), year, month, file_name))
        return (archived,)

    market = SimpleNamespace(
        calendar_day_facts=lambda **_: ((day, True),),
        query_contract_trading_days=lambda _: SimpleNamespace(bars=(archived,), requested_trading_day_window=(day, day)),
        store=SimpleNamespace(read_receipted_month=read_month),
    )
    expected = ("contract", "fu", "FU2701", "1d")
    monkeypatch.setattr(native_published_signals, "_verified_receipt", lambda _path, **_: (
        SimpleNamespace(revisions={"fu": "verified"}, trading_day=day, finished_at=stamp(18, 6), identity=receipt),
        [{"dataset": list(expected), "year": 2026, "month": 11, "file_name": filename,
          "provenance": {"input_source": "rqdata"}}],
        stamp(18, 7), "e" * 64,
    ))
    accepted, = native_published_signals.read_signal_publications(
        market, product="fu", contract="FU2701", frequency="1d", since=day, through=day, archive_root=tmp_path,
    )
    assert seen == [(expected, 2026, 11, filename)]
    assert accepted["available_at"] == stamp(18, 7).isoformat() and accepted["partition_sha256"] == "d" * 64
    assert accepted["archive_sha256"] == "e" * 64

    monkeypatch.setitem(native_published_signals._REVIEWED_LEGACY_MARKET_READBACKS, day, ("f" * 64, "a" * 40, stamp(19, 0)))
    monkeypatch.setenv("GUIYI_BACKTEST_LEGACY_D1_READBACKS", json.dumps({day.isoformat(): str(tmp_path / "missing")}))
    valid, = native_published_signals.read_signal_publications(
        market, product="fu", contract="FU2701", frequency="1d", since=day, through=day, archive_root=tmp_path,
    )
    assert valid == accepted

    (dir_path / f"{receipt}.json").unlink()
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_LEGACY_READBACK_INVALID"):
        native_published_signals.read_signal_publications(
            market, product="fu", contract="FU2701", frequency="1d", since=day, through=day, archive_root=tmp_path,
        )
    monkeypatch.delenv("GUIYI_BACKTEST_LEGACY_D1_READBACKS")
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING") as rejected:
        native_published_signals.read_signal_publications(
            market, product="fu", contract="FU2701", frequency="1d", since=day, through=day, archive_root=tmp_path,
        )
    assert rejected.value.trading_day == day


def test_reviewed_legacy_daily_status_is_bound_to_original_time_and_physical_contract(tmp_path, monkeypatch):
    day = stamp(0, 0).date()
    code, rank = "a" * 40, "b" * 64
    started = stamp(18, 0).isoformat()
    publications = [
        {"dataset": ["contract", product, contract, frequency], "provenance": {"input_source": "rqdata"}}
        for product, contract, frequencies in (("ap", "AP2701", ("1m", "1d", "1w")), ("pk", "PK2703", ("1d",)))
        for frequency in frequencies
    ]
    status = {
        "schema_version": 3, "current_run": None, "last_failure": None,
        "last_successful_trading_day": day.isoformat(),
        "last_run": {
            "status": "passed", "attempts": 1, "error_code": None, "trading_day": day.isoformat(),
            "started_at": started, "finished_at": stamp(18, 3).isoformat(), "historical_publications": publications,
            "live_evidence": {
                "code_commit": code, "run_started_at": started, "attempt": 1, "trading_day": day.isoformat(),
                "reconciled_at": stamp(18, 1).isoformat(), "cleanup_checked_at": stamp(18, 2).isoformat(),
                "rank1_matches_snapshot": True, "snapshot_sha256": rank, "formal_rank1_sha256": rank,
                "cleanup_verified": True, "remaining_bar_keys": 0, "subscription_present": False,
                "canonical_live_exclusion": "historical_publications_recorded",
            },
        },
    }
    raw = json.dumps(status).encode()
    digest = sha256(raw).hexdigest()
    bound, cutoff, now = stamp(18, 4), stamp(18, 5), stamp(18, 6)
    monkeypatch.setitem(native_published_signals._REVIEWED_LEGACY_MARKET_READBACKS, day, (digest, code, cutoff))
    monkeypatch.setattr(native_published_signals, "public_after_market_status", lambda value: value)
    monkeypatch.setattr(native_published_signals, "_observed_archive", lambda _: (raw, bound))
    read = native_published_signals._reviewed_legacy_market_readback
    receipt, rows, available, archive = read(tmp_path / "original", day, now, "ap", "AP2701", "1d")
    assert rows == publications[:3] and available == bound and archive == digest
    assert read(tmp_path / "original", day, now, "ap", "AP2701", "1w") == (receipt, rows, bound, digest)
    assert read(tmp_path / "original", day, now, "ap", "AP2705", "1d") is None
    assert read(tmp_path / "original", day, now, "pk", "PK2703", "1w") is None
    monkeypatch.setattr(native_published_signals, "_observed_archive", lambda _: (raw, cutoff))
    with pytest.raises(ValueError, match="PLUS_SIGNAL_LEGACY_READBACK_INVALID"):
        read(tmp_path / "original", day, now, "ap", "AP2701", "1d")


def test_exchange_daily_volume_is_preserved_only_with_exact_same_receipt_minutes(monkeypatch, tmp_path):
    monkeypatch.setattr(native_published_signals, "formal_archive_root", lambda: tmp_path)
    session = Session(stamp(9, 0).date(), stamp(9, 0), stamp(9, 2))
    day = session.day
    daily = replace(daily_bar(session), volume=Decimal(17), open_interest=Decimal(8))
    minutes = tuple(replace(daily_bar(session), bar_end=at, volume=Decimal(2), turnover=Decimal("4000.00"))
                    for at in session.minute_ends())
    daily_name, minute_name = (f"part.{char * 64}.parquet" for char in "db")
    files = {daily_name: (daily,), minute_name: minutes}
    market = SimpleNamespace(
        calendar_day_facts=lambda **_: ((day, True),),
        query_contract_trading_days=lambda _: SimpleNamespace(bars=(daily,), requested_trading_day_window=(day, day)),
        store=SimpleNamespace(read_receipted_month=lambda _dataset, _year, _month, name: files[name]),
    )
    daily_partition, minute_partition = [
        {"dataset": ("contract", "fu", "FU2701", frequency), "year": day.year, "month": day.month,
         "provenance": {"input_source": "rqdata"}, "file_name": name}
        for frequency, name in (("1d", daily_name), ("1m", minute_name))
    ]
    original = (SimpleNamespace(identity="a" * 64), [daily_partition, minute_partition], stamp(18, 6), "c" * 64)
    receipts = [original]
    monkeypatch.setattr(native_published_signals, "_received_periods", lambda *_: {day: receipts})
    params = dict(product="fu", contract="FU2701", frequency="1d", since=day, through=day)
    proof, = native_published_signals.read_signal_publications(market, **params)
    assert proof["execution_minutes"]["policy"] == EXECUTION_MINUTE_PROOF
    assert proof["execution_minutes"]["partition_sha256"] == "b" * 64
    native = {at: Minute(at, session, *([Decimal(2000)] * 4), 2, Decimal(4000), 3)
              for at in session.minute_ends()}
    packet = SimpleNamespace(sessions=(session,), minutes=native)
    assert published_schedule(packet, "1d", (proof,), day)[session.end].bar == daily

    # An unchanged day total and close cannot hide a change to the source minutes.
    first, last = native.values()
    changed = {first.end: replace(first, volume=1), last.end: replace(last, volume=3)}
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_EXECUTION_MINUTE_EVIDENCE_MISMATCH"):
        published_schedule(SimpleNamespace(sessions=(session,), minutes=changed), "1d", (proof,), day)
    bad_price = replace(daily, high=Decimal(2001))
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH"):
        published_schedule(packet, "1d", (dated_proof(bad_price, stamp(18, 6), (day,),
                                                    execution_minutes=proof["execution_minutes"]),), day)

    # Later publication of the minute partition cannot prove what the earlier receipt contained.
    original[1].remove(minute_partition)
    receipts.append((SimpleNamespace(identity="f" * 64), [minute_partition], stamp(18, 7), "e" * 64))
    unwitnessed, = native_published_signals.read_signal_publications(market, **params)
    assert "execution_minutes" not in unwitnessed
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_NATIVE_BAR_MISMATCH"):
        published_schedule(packet, "1d", (unwitnessed,), day)


def test_canonical_warmup_matches_exact_bar_but_does_not_replace_dated_evaluation_receipt(monkeypatch, tmp_path):
    monkeypatch.setattr(native_published_signals, "formal_archive_root", lambda: tmp_path)
    prior = Session(stamp(9, 0).date(), stamp(9, 0), stamp(9, 2))
    evaluation = Session(prior.day + timedelta(days=1), stamp(9, 0) + timedelta(days=1), stamp(9, 2) + timedelta(days=1))
    old_bar, eval_bar = daily_bar(prior), daily_bar(evaluation)
    proof_clock = prior.end + timedelta(hours=1)
    old_name, different_name, eval_name = (f"part.{char * 64}.parquet" for char in "dba")
    files = {
        different_name: (daily_bar(prior, Decimal(2026)),),
        old_name: (old_bar,),
        eval_name: (eval_bar,),
    }
    market = SimpleNamespace(
        calendar_day_facts=lambda **_: ((prior.day, True), (evaluation.day, True)),
        session_windows=lambda **_: (evaluation,),
        query_contract_trading_days=lambda _: SimpleNamespace(
            bars=(old_bar, eval_bar), requested_trading_day_window=(prior.day, evaluation.day),
        ),
        store=SimpleNamespace(read_receipted_month=lambda _, year, month, name: files[name]),
    )
    older_receipts = [
        (SimpleNamespace(identity="b" * 64), (different_name,), proof_clock - timedelta(minutes=1), "f" * 64),
        (SimpleNamespace(identity="d" * 64), (old_name,), proof_clock, "b" * 64),
    ]
    receipt = SimpleNamespace(identity="e" * 64)
    eval_receipts = [(receipt, (eval_name,), evaluation.end + timedelta(hours=1), "c" * 64)]
    monkeypatch.setattr(native_published_signals, "_received_periods", lambda *_: {
        prior.day: older_receipts, evaluation.day: eval_receipts,
    })
    monkeypatch.setattr(native_published_signals, "_partitions_for", lambda names, *_: names)
    params = dict(product="fu", contract="FU2701", frequency="1d", since=prior.day, through=evaluation.day,
                  activation_start=evaluation.day, now=evaluation.end + timedelta(hours=2))
    prefix, evaluated = native_published_signals.read_signal_publications(market, **params)
    assert prefix["partition_sha256"] == "d" * 64 and prefix["available_at"] == proof_clock.isoformat()
    assert prefix["proof_scope"] == PUBLISHED_WARMUP_POLICY
    assert prefix["receipt"] == "d" * 64 and prefix["archive_sha256"] == "b" * 64
    assert evaluated["receipt"] == receipt.identity and evaluated["archive_sha256"] == "c" * 64

    # The exact physical file still exists. Its Catalog readback was too late.
    older_receipts[-1] = (older_receipts[-1][0], (old_name,), evaluation.start, "b" * 64)
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PREACTIVATION_EVIDENCE_MISSING") as rejected:
        native_published_signals.read_signal_publications(market, **params)
    assert rejected.value.trading_day == prior.day

    # The same immutable partition and readback can prove both bars at once.
    files[eval_name] = (old_bar, eval_bar)
    prefix, evaluated = native_published_signals.read_signal_publications(market, **params)
    fields = ("receipt", "partition_sha256", "archive_sha256", "available_at")
    assert prefix["proof_scope"] == PUBLISHED_JOINT_WARMUP_POLICY
    assert [prefix[key] for key in fields] == [evaluated[key] for key in fields]

    # A separate reviewed maintenance batch can initialize the strategy only
    # with a prior readback. Evaluation still uses its own dated publication.
    files[eval_name] = (eval_bar,)
    monkeypatch.setenv("GUIYI_BACKTEST_DAILY_WARMUP_READBACK_DIR", "/reviewed")
    key = ("contract", "fu", "FU2701", "1d")
    archives = native_published_signals._REVIEWED_DAILY_WARMUP_ARCHIVES
    monkeypatch.setitem(archives, key, replace(archives[key], since=prior.day, through=prior.day))
    maintenance = native_published_signals.DailyWarmupMaintenanceReadback("4" * 64)
    maintenance_readback = [maintenance, (old_name, eval_name), proof_clock, "5" * 64]
    monkeypatch.setattr(native_published_signals, "_reviewed_daily_warmup",
                        lambda *_: tuple(maintenance_readback))
    prefix, evaluated = native_published_signals.read_signal_publications(market, **params)
    assert prefix["proof_scope"] == PUBLISHED_WARMUP_POLICY
    assert prefix["receipt"] == maintenance.identity and evaluated["receipt"] == receipt.identity
    maintenance_readback[2] = evaluation.start
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PREACTIVATION_EVIDENCE_MISSING"):
        native_published_signals.read_signal_publications(market, **params)
    maintenance_readback[2] = proof_clock

    def invalid_maintenance(*_):
        raise ValueError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")

    with monkeypatch.context() as invalid_batch:
        invalid_batch.setattr(native_published_signals, "_reviewed_daily_warmup", invalid_maintenance)
        with pytest.raises(BacktestError, match="PLUS_SIGNAL_WARMUP_PREACTIVATION_EVIDENCE_MISSING"):
            native_published_signals.read_signal_publications(market, **params)
        older_receipts[-1] = (older_receipts[-1][0], (old_name,), proof_clock, "b" * 64)
        prefix, _ = native_published_signals.read_signal_publications(market, **params)
        assert prefix["receipt"] == older_receipts[-1][0].identity

    eval_receipts.clear()
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING") as rejected:
        native_published_signals.read_signal_publications(market, **params)
    assert rejected.value.trading_day == evaluation.day

    market.calendar_day_facts = lambda **_: ((evaluation.day, True),)
    with pytest.raises(BacktestError, match="TRADING_CALENDAR_MISSING") as rejected:
        native_published_signals.read_signal_publications(market, **params)
    assert rejected.value.trading_day == prior.day


def test_receipt_time_cannot_precede_the_observed_archive_file(tmp_path, monkeypatch):
    identity = "a" * 64
    path = tmp_path / f"{identity}.json"
    raw = b"{}"
    path.write_bytes(raw)
    now = datetime.now(UTC)
    finished = now - timedelta(hours=1)
    file_change = now + timedelta(seconds=1)
    os.utime(path, (file_change.timestamp(), file_change.timestamp()))
    monkeypatch.setattr(native_published_signals, "public_after_market_status", lambda _: {
        "last_run": {"historical_publications": []},
    })
    monkeypatch.setattr(native_published_signals, "archive_receipt", lambda *_args, **_kwargs: SimpleNamespace(
        finished_at=finished, identity=identity,
    ))
    with pytest.raises(ValueError, match="PLUS_SIGNAL_PUBLICATION_ARCHIVE_CLOCK_INVALID"):
        native_published_signals._verified_receipt(path, now=now)
    _, _, available, content_sha = native_published_signals._verified_receipt(path, now=now + timedelta(seconds=2))
    assert available >= file_change - timedelta(microseconds=1)
    assert content_sha != identity


def test_weekly_evaluation_budget_is_independent_of_bounded_warmup():
    start = date(2026, 11, 27)
    warmup = start - timedelta(weeks=120)
    assert supported_history_window(warmup, start, start + timedelta(days=730), "1w")
    assert not supported_history_window(warmup, start, start + timedelta(days=731), "1w")
    assert not supported_history_window(start - timedelta(days=1100), start, start, "1w")
    assert not supported_history_window(warmup, start, start, "1d")
    choices = [row for row in guided_choices() if row["product"] == "fu"]
    assert {row["strategy_id"] for row in choices} == {
        "newow_trend", "newow_oscillation", "newow_main_rise", "newow_dual_fusion",
    }
    assert all(row["frequencies"] == ["5m", "15m", "30m", "60m", "1d", "1w"] for row in choices)


def test_worker_rechecks_dated_receipt_identity_before_launch(tmp_path, monkeypatch):
    config = RunConfig(
        product="fu", contract="FU2701", signal_frequency="1d",
        warmup_start=date(2026, 5, 1), start=date(2026, 11, 27), end=date(2026, 11, 27),
    )
    chosen = {"product": "fu", "strategy_id": config.strategy_id, "signal_frequency": "1d",
              "start": "2026-11-27", "end": "2026-11-27"}
    sessions = {"2026-11-27": [["2026-11-27T01:00:00+00:00", "2026-11-27T07:00:00+00:00"]]}
    plan = selection.SelectionPlan(config, (), "mapping", sessions, signal_publications=(({"receipt": "live"},),))
    submitted = {
        "code_sha256": "execution", "bundle_signature": "bundle",
        "selection_proof": {"selection": chosen, "mapping_sha256": plan.mapping_sha256,
                            "sessions_sha256": digest(sessions), "signal_authority_sha256": "authority",
                            "signal_publications_sha256": digest((({"receipt": "submitted"},),))},
    }
    settings = SimpleNamespace(
        python=Path(sys.executable).resolve(), bundle_path=lambda: tmp_path,
        code_identity=lambda _: {"code_sha256": "execution"}, bundle_signature=lambda _contract, _strategy, **_: "bundle",
    )
    service = worker.Worker(settings, SimpleNamespace(path=tmp_path / "research.sqlite3"))
    monkeypatch.setattr(selection, "load_selection_plan", lambda _: plan)
    monkeypatch.setattr(worker, "signal_authority_digest", lambda: "authority")
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("Submitted stale proof"))
    with pytest.raises(BacktestError, match="BACKTEST_PREFLIGHT_INPUT_CHANGED"):
        service._execute({"run_id": "test", "config": config.model_dump(mode="json"),
                          "submission_identity": submitted}, None)

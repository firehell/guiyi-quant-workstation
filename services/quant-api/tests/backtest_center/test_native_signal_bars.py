from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
import os
import sys
from types import SimpleNamespace

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.codec import digest
from app.backtest_center.contracts import RunConfig, guided_choices
from app.backtest_center.native_plus import _bar_input, _candidate, _published_payload
from app.backtest_center import native_published_signals
from app.backtest_center.native_products import supported_history_window
from app.backtest_center.native_signal_bars import (
    PublishedSignalBar,
    intraday_endpoints,
    next_published_open,
    published_schedule,
)
from app.backtest_center.plus_inputs import Minute, NativeConfig, Session
from app.backtest_center import selection, worker
from app.market_data.domain import CanonicalBar, canonical_bar_source_sha256


def stamp(h, m):
    return datetime(2026, 11, 27, h, m, tzinfo=UTC)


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


def test_published_order_needs_strict_after_and_two_minute_callbacks():
    next_day = date(2026, 11, 30)
    sessions = (Session(next_day, stamp(18, 0), stamp(18, 1)),
                Session(next_day, stamp(21, 0), stamp(21, 5)))
    assert next_published_open(sessions, stamp(17, 59), 0) == stamp(21, 1)
    assert next_published_open(sessions, stamp(21, 1), 0) == stamp(21, 2)
    assert next_published_open(sessions, stamp(21, 1), 2) == stamp(21, 4)
    assert next_published_open(sessions, stamp(21, 1), 3) is None


def test_weekly_calendar_excludes_unfinished_and_leading_partial_weeks():
    def week(*, symbol, week_monday):
        assert symbol == "fu"
        days = tuple(week_monday + timedelta(days=i) for i in range(7))
        return tuple((day, day.weekday() < 5 and day != date(2026, 11, 27))
                     for day in days)

    market = SimpleNamespace(calendar_week_facts=week)
    assert native_published_signals._expected_periods(  # test the API's Calendar contract
        market, "fu", "1w", date(2026, 11, 19), date(2026, 12, 3),
    ) == {date(2026, 11, 26): tuple(date(2026, 11, n) for n in range(23, 27))}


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

    (dir_path / f"{receipt}.json").unlink()
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING") as rejected:
        native_published_signals.read_signal_publications(
            market, product="fu", contract="FU2701", frequency="1d", since=day, through=day, archive_root=tmp_path,
        )
    assert rejected.value.trading_day == day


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
    row = next(row for row in guided_choices() if (row["product"], row["strategy_id"]) == ("fu", "newow_trend"))
    assert row["frequencies"] == ["5m", "15m", "30m", "60m", "1d", "1w"]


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
        code_identity=lambda _: {"code_sha256": "execution"}, bundle_signature=lambda _: "bundle",
    )
    service = worker.Worker(settings, SimpleNamespace(path=tmp_path / "research.sqlite3"))
    monkeypatch.setattr(selection, "load_selection_plan", lambda _: plan)
    monkeypatch.setattr(worker, "signal_authority_digest", lambda: "authority")
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("Submitted stale proof"))
    with pytest.raises(BacktestError, match="BACKTEST_PREFLIGHT_INPUT_CHANGED"):
        service._execute({"run_id": "test", "config": config.model_dump(mode="json"),
                          "submission_identity": submitted}, None)

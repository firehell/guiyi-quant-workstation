from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.backtest_center import luyao_blind_market as market
from app.backtest_center.errors import BacktestError


def bar(low, high, close):
    return SimpleNamespace(low=Decimal(low), high=Decimal(high), close=Decimal(close))


def prefix():
    return dict(
        current="100",
        tick="1",
        atr="4",
        pivots=[dict(side="low", price="95"), dict(side="high", price="102")],
        reward_distance={"LONG": "6", "SHORT": "6"},
    )


def judgments(side="LONG"):
    return {
        r: dict(direction=side, anchor="95", pressure="102", take=False)
        for r in ("A", "B")
    }


def test_direction_band_gap_and_counterfactual_veto():
    answers = judgments()
    score = market._score(prefix(), answers, [bar(94, 96, 95), bar(99, 101, 101)])
    assert score["outcome_direction"] == "NEUTRAL"
    assert score["by_reviewer"]["A"] == dict(
        direction_correct=False, anchor_touched=True, pressure_touched=False
    )
    assert all(score["candidates"].values())
    answers["B"].update(pressure="107")
    assert market._score(prefix(), answers, [])["candidates"]["veto_2r"] is False
    answers["B"].update(direction="SHORT")
    assert market._score(prefix(), answers, [])["candidates"]["veto_2r"] is None


def test_gap_between_candles_is_not_a_touch():
    answers = judgments()
    answers["A"].update(pressure="103")
    score = market._score(prefix(), answers, [bar(98, 101, 100), bar(105, 107, 106)])
    assert score["by_reviewer"]["A"]["pressure_touched"] is False
    assert score["by_reviewer"]["A"]["direction_correct"] is True


def test_pivot_confirmation_waits_for_right_prefix():
    bars = [bar(90, 95, 91) for _ in range(13)]
    bars[6] = bar(90, 99, 91)
    assert market._pivots(bars[:-1]) == []
    assert market._pivots(bars) == [dict(i=6, confirmed_i=12, side="high", price="99")]


def test_missing_historical_spec_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("GUIYI_BACKTEST_PLUS_COST_PROFILE", str(tmp_path / "index.json"))
    monkeypatch.setattr(
        market.DatedCosts, "read_historical_costs", lambda *args: object()
    )
    monkeypatch.setenv("GUIYI_BACKTEST_CONTRACT_SPECS", str(tmp_path / "missing.json"))
    with pytest.raises(BacktestError, match="CONTRACT_SPECS_UNAVAILABLE"):
        market._historical_terms("Y2409", date(2024, 4, 9))


def test_future_stops_at_next_session_roll_before_loading_other_contract_prices():
    from datetime import datetime

    cutoff = datetime.fromisoformat("2024-04-10T15:00:00+08:00")
    next_day = date(2024, 4, 11)
    source = SimpleNamespace(
        calendar_day_facts=lambda **kwargs: [(next_day, True)],
        dominant_segment_for_day=lambda *args: SimpleNamespace(contract="OI2409"),
    )
    assert market._outcome_path(source, "oi", "OI2405", cutoff, next_day) == (
        [],
        "ROLLOVER_INTERRUPTED",
        {"next_contract": "OI2409"},
    )
    source.dominant_segment_for_day = lambda *args: SimpleNamespace(contract="OI2405")

    def missing(*args):
        raise market.MarketDataError("DATASET_OR_PARTITION_MISSING")

    source.query_contract_trading_days = missing
    assert market._outcome_path(source, "oi", "OI2405", cutoff, next_day) == (
        [],
        "INSUFFICIENT",
        {"source_reason": "DATASET_OR_PARTITION_MISSING"},
    )


def test_unrecorded_calendar_day_cannot_be_skipped_as_a_closure():
    from datetime import datetime

    cutoff = datetime.fromisoformat("2024-03-08T15:00:00+08:00")
    source = SimpleNamespace(calendar_day_facts=lambda **kwargs: [])
    assert market._outcome_path(source, "ma", "MA2405", cutoff, date(2024, 3, 11)) == (
        [],
        "INSUFFICIENT",
        {"source_reason": "TRADING_CALENDAR_MISSING"},
    )

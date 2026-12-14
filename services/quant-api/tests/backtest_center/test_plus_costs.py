from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import pytest

from app.backtest_center import plus_costs
from app.backtest_center.codec import digest, encode
from app.backtest_center.errors import BacktestError


def test_silicon_trend_minimum_size_covers_first_physical_warmup():
    first, locked, reopened = date(2022, 12, 22), date(2022, 12, 23), date(2022, 12, 26)
    costs = plus_costs.DatedCosts.load(
        None, "SI2308", (first, locked, reopened),
        signal_frequency="60m", minimum_order_size=True,
    )
    assert plus_costs.uses_minimum_size("si", "newow_trend", "60m")
    assert not plus_costs.uses_minimum_size("si", "newow_oscillation", "60m")
    assert not plus_costs.uses_minimum_size("si", "newow_trend", "5m")
    assert costs.minimum_market_bounds[locked] == (1, 1, 1000)
    assert Decimal(costs.rows[locked]["long_margin_ratio"]) == Decimal("0.10")
    assert Decimal(costs.margin_at_settlement[locked]["long_margin_ratio"]) == Decimal("0.13")
    assert Decimal(costs.margin_at_settlement[reopened]["long_margin_ratio"]) == Decimal("0.10")
    costs.verify_unchanged()
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(
            None, "SI2308", (date(2022, 12, 21),),
            signal_frequency="60m", minimum_order_size=True,
        )


def test_cost_snapshot_rejects_changes_to_terms_and_requires_window_coverage(tmp_path, monkeypatch):
    first, second = date(2026, 1, 5), date(2026, 1, 6)
    terms = {
        "contract": "FU2603", "commission_type": "by_money", "long_margin_ratio": "0.09",
        "short_margin_ratio": "0.09", "open_commission": "0.00005", "close_commission": "0.00005",
        "close_commission_today": "0.0",
    }
    rows = [{**terms, "trading_date": day.isoformat()} for day in (first, second)]
    monkeypatch.setattr(plus_costs, "ROWS_SHA256", digest(rows))
    path = tmp_path / "costs.json"
    path.write_text(encode({"source": plus_costs.SOURCE, "rows": rows}))
    costs = plus_costs.DatedCosts.load(path, "FU2603", (second,))
    assert tuple(costs.rows) == (second,)
    assert costs.snapshot()["cost_rows_sha256"] == digest(rows)
    costs.verify_unchanged()
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(path, "FU2603", (date(2026, 1, 7),))
    with pytest.raises(BacktestError, match="PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE"):
        plus_costs.DatedCosts.load(Path("relative"), "FU2603", (second,))
    rows[-1]["open_commission"] = "0.00006"
    path.write_text(encode({"source": plus_costs.SOURCE, "rows": rows}))
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_NOT_VERIFIED"):
        plus_costs.DatedCosts.load(path, "FU2603", (second,))
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_CHANGED_DURING_RUN"):
        costs.verify_unchanged()


def test_settlement_uses_verifiable_next_margin_even_when_run_ends_before_the_next_session(tmp_path, monkeypatch):
    from decimal import Decimal

    first, second = date(2026, 1, 15), date(2026, 1, 16)
    rows = [
        {"contract": "FU2603", "trading_date": day.isoformat(), "long_margin_ratio": margin}
        for day, margin in ((first, "0.09"), (second, "0.10"))
    ]
    monkeypatch.setattr(plus_costs, "ROWS_SHA256", digest(rows))
    path = tmp_path / "costs.json"
    path.write_text(encode({"source": plus_costs.SOURCE, "rows": rows}))
    costs = plus_costs.DatedCosts.load(path, "FU2603", (first,))
    assert tuple(costs.rows) == (first,)
    assert costs.rows[first]["long_margin_ratio"] == "0.09"
    assert costs.settlement_long_margin(first) == Decimal("0.10")
    assert costs.snapshot()["margin_change_at_preceding_settlement"] == {"2026-01-15": "2026-01-16"}


def test_adjacent_cost_profiles_record_their_own_settlement_effective_days(tmp_path, monkeypatch):
    rows = [
        {"contract": contract, "trading_date": trading_day, "long_margin_ratio": margin}
        for contract, trading_day, margin in (
            ("FU2603", "2026-02-05", "0.10"), ("FU2603", "2026-02-06", "0.11"),
            ("FU2604", "2026-02-12", "0.11"), ("FU2604", "2026-02-13", "0.14"),
        )
    ]
    monkeypatch.setattr(plus_costs, "ADJACENT_ROWS_SHA256", digest(rows))
    profile = tmp_path / "adjacent.json"
    profile.write_text(encode({"source": plus_costs.SOURCE, "rows": rows}))
    for contract, previous, effective in (
        ("FU2603", "2026-02-05", "2026-02-06"), ("FU2604", "2026-02-12", "2026-02-13"),
    ):
        day = date.fromisoformat(previous)
        costs = plus_costs.DatedCosts.load(profile, contract, (day,))
        assert costs.rows[day] != costs.margin_at_settlement[day]
        assert costs.margin_at_settlement[day]["trading_date"] == effective
        assert costs.snapshot()["margin_change_at_preceding_settlement"] == {previous: effective}
        assert costs.snapshot()["cost_profile_id"] == plus_costs.ADJACENT_COST_PROFILE


def test_packaged_costs_reject_a_byte_change_even_with_the_same_rows(tmp_path, monkeypatch):
    source = plus_costs.reviewed_cost_path("FU2701")
    changed = tmp_path / source.name
    changed.write_bytes(source.read_bytes() + b"\n")
    monkeypatch.setattr(plus_costs, "reviewed_cost_path", lambda _contract, **_: changed)
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_NOT_VERIFIED"):
        plus_costs.DatedCosts.load(None, "FU2701", (date(2026, 12, 2),))


def test_dated_shfe_costs_enforce_the_verified_order_reporting_budget(tmp_path, monkeypatch):
    contract = "AL2612"
    day = date(2026, 10, 23)
    path = plus_costs.reviewed_cost_path(contract)
    terms = json.loads(path.read_bytes())
    reporting = terms["evidence"]["shfe_order_report_fee"]
    assert reporting["notice"] in plus_costs.DatedCosts.load(None, contract, (day,)).evidence
    reporting["zero_fee_max_daily_messages"] = 100
    changed = tmp_path / path.name
    raw = encode(terms).encode()
    changed.write_bytes(raw)
    file_name, _, profile = plus_costs.REVIEWED_COSTS[contract]
    monkeypatch.setitem(plus_costs.REVIEWED_COSTS, contract, (file_name, sha256(raw).hexdigest(), profile))
    monkeypatch.setattr(plus_costs, "reviewed_cost_path", lambda _contract, **_: changed)
    with pytest.raises(BacktestError, match="PLUS_ORDER_REPORT_FEE_UNVERIFIED"):
        plus_costs.DatedCosts.load(None, contract, (day,), signal_frequency="1d")


def test_combined_shfe_profiles_use_the_physical_contract_opening_limit():
    day = date(2026, 10, 23)
    profile = plus_costs.reviewed_cost_path("ZN2612")
    evidence = json.loads(profile.read_bytes())["evidence"]
    market_order = evidence["shfe_market_order_quantity"]
    reporting = evidence["shfe_order_report_fee"]
    assert market_order["separate_daily_opening_limit"] == {"NI2612": 2500, "ZN2612": 3000}
    nickel = plus_costs.DatedCosts.load(None, "NI2612", (day,), signal_frequency="1w")
    zinc = plus_costs.DatedCosts.load(None, "ZN2612", (day,), signal_frequency="1w")
    assert nickel.rows[day]["close_commission_today"] == "3.0"
    assert zinc.rows[day]["close_commission_today"] == "0.0"
    limits = {**market_order["separate_daily_opening_limit"], "NI2612": 1}
    constrained = {**market_order, "separate_daily_opening_limit": limits}
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT"):
        plus_costs._verify_order_budgets("NI2612", nickel.rows, constrained, reporting, "1w")
    plus_costs._verify_order_budgets("ZN2612", zinc.rows, constrained, reporting, "1w")


@pytest.mark.parametrize(("contract", "day", "during", "at_settlement"), [
    ("FU2701", date(2026, 10, 23), "0.18", "0.18"),
    ("FU2701", date(2026, 10, 26), "0.18", "0.18"),
    ("FU2701", date(2026, 11, 3), "0.18", "0.2"),
    ("RB2701", date(2026, 11, 30), "0.07", "0.1"),
    ("HC2705", date(2026, 12, 2), "0.07", "0.07"),
    ("BU2701", date(2026, 11, 3), "0.14", "0.16"),
    ("RU2701", date(2026, 11, 30), "0.09", "0.1"),
    ("AL2701", date(2026, 12, 1), "0.11", "0.11"),
    ("AL2612", date(2026, 10, 23), "0.11", "0.11"),
    ("AL2612", date(2026, 11, 13), "0.11", "0.11"),
    ("CU2701", date(2026, 12, 1), "0.11", "0.11"),
    ("ZN2701", date(2026, 12, 1), "0.11", "0.11"),
    ("NI2701", date(2026, 12, 1), "0.12", "0.12"),
    ("NI2612", date(2026, 10, 23), "0.12", "0.12"),
    ("NI2612", date(2026, 11, 13), "0.12", "0.12"),
    ("ZN2612", date(2026, 10, 23), "0.11", "0.11"),
    ("ZN2612", date(2026, 11, 13), "0.11", "0.11"),
    ("SN2701", date(2026, 12, 1), "0.14", "0.14"),
    ("AU2702", date(2026, 12, 1), "0.16", "0.16"),
    ("AG2702", date(2026, 12, 1), "0.22", "0.22"),
    ("SC2701", date(2026, 11, 3), "0.18", "0.2"),
    ("EC2701", date(2026, 12, 1), "0.17", "0.17"),
    ("AO2701", date(2026, 12, 1), "0.11", "0.11"),
    ("PB2701", date(2026, 12, 1), "0.11", "0.11"),
    ("SS2701", date(2026, 11, 30), "0.07", "0.1"),
    ("BU2701", date(2026, 12, 2), "0.16", "0.16"),
    ("CU2701", date(2026, 12, 2), "0.11", "0.11"),
    ("NI2701", date(2026, 12, 2), "0.12", "0.12"),
    ("AG2702", date(2026, 12, 2), "0.22", "0.22"),
    ("SS2701", date(2026, 12, 2), "0.1", "0.1"),
    ("C2701", date(2026, 12, 1), "0.07", "0.07"),
    ("I2701", date(2026, 12, 1), "0.08", "0.08"),
    ("J2701", date(2026, 12, 1), "0.12", "0.12"),
    ("JM2701", date(2026, 12, 1), "0.12", "0.12"),
    ("L2701", date(2026, 11, 5), "0.07", "0.11"),
    ("L2701", date(2026, 11, 6), "0.11", "0.07"),
    ("PP2701", date(2026, 11, 5), "0.07", "0.11"),
    ("PP2701", date(2026, 11, 6), "0.11", "0.07"),
    ("PG2701", date(2026, 11, 5), "0.11", "0.14"),
    ("PG2701", date(2026, 11, 6), "0.14", "0.11"),
    ("LH2703", date(2026, 10, 30), "0.08", "0.1"),
    ("CF2701", date(2026, 12, 1), "0.07", "0.07"),
    ("FG2701", date(2026, 12, 1), "0.09", "0.09"),
    ("MA2701", date(2026, 12, 1), "0.09", "0.09"),
    ("TA2701", date(2026, 12, 1), "0.09", "0.09"),
    ("OI2701", date(2026, 12, 1), "0.07", "0.07"),
    ("RM2701", date(2026, 12, 1), "0.07", "0.07"),
    ("SA2701", date(2026, 12, 1), "0.08", "0.08"),
    ("SM2701", date(2026, 10, 28), "0.07", "0.07"),
    ("SM2701", date(2026, 12, 1), "0.07", "0.07"),
    ("SR2701", date(2026, 12, 1), "0.06", "0.06"),
    ("SH2601", date(2025, 10, 13), "0.08", "0.08"),
    ("SH2601", date(2025, 11, 11), "0.08", "0.08"),
    ("UR2409", date(2024, 7, 1), "0.1", "0.1"),
    ("UR2409", date(2024, 8, 14), "0.1", "0.1"),
    ("B2312", date(2023, 10, 11), "0.08", "0.08"),
    ("B2312", date(2023, 11, 17), "0.08", "0.08"),
    ("SI2612", date(2026, 10, 23), "0.1", "0.1"),
    ("SI2612", date(2026, 10, 26), "0.1", "0.1"),
    ("SI2612", date(2026, 11, 2), "0.1", "0.1"),
    ("SI2612", date(2026, 11, 3), "0.1", "0.1"),
    ("SI2701", date(2026, 10, 28), "0.1", "0.1"),
    ("SI2701", date(2026, 12, 1), "0.1", "0.1"),
    ("LC2605", date(2025, 11, 21), "0.11", "0.14"),
    ("LC2605", date(2025, 11, 24), "0.14", "0.11"),
    ("LC2605", date(2025, 12, 25), "0.11", "0.11"),
    ("PS2601", date(2025, 12, 3), "0.11", "0.13"),
    ("PS2601", date(2025, 12, 10), "0.13", "0.13"),
    ("LH2701", date(2026, 11, 23), "0.1", "0.11"),
    ("LH2701", date(2026, 11, 24), "0.11", "0.1"),
    ("PG2612", date(2026, 11, 19), "0.11", "0.11"),
    ("PG2612", date(2026, 10, 23), "0.11", "0.11"),
    ("PG2612", date(2026, 11, 5), "0.11", "0.14"),
    ("PG2612", date(2026, 11, 6), "0.14", "0.11"),
])
def test_packaged_futures_terms_verify_exact_lot_and_settlement_boundaries(contract, day, during, at_settlement):
    from decimal import Decimal

    costs = plus_costs.DatedCosts.load(None, contract, (day,))
    assert Decimal(costs.rows[day]["min_order_quantity"]) <= 1
    assert costs.rows[day]["long_margin_ratio"] == during
    assert costs.settlement_long_margin(day) == Decimal(at_settlement)
    costs.verify_unchanged()
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, contract, (date(2026, 12, 3),))


def test_livestock_outgoing_contract_successor_margin_is_settlement_only():
    switch = date(2026, 11, 24)
    successor = date(2026, 11, 25)
    costs = plus_costs.DatedCosts.load(None, "LH2701", (switch,))
    assert costs.effective_at_settlement[switch] == successor
    assert costs.margin_at_settlement[switch]["trading_date"] == successor.isoformat()
    with pytest.raises(BacktestError, match="PLUS_ONE_LOT_NOT_ADMITTED"):
        plus_costs.DatedCosts.load(None, "LH2701", (successor,))


@pytest.mark.parametrize(("contract", "first", "second", "limits"), [
    ("LH2311", date(2023, 9, 20), date(2023, 9, 21), ("500", "1000")),
    ("LH2701", date(2026, 10, 28), date(2026, 10, 29), ("1000", "500")),
])
def test_live_hog_order_caps_follow_dated_exchange_notices(contract, first, second, limits):
    costs = plus_costs.DatedCosts.load(None, contract, (first, second), signal_frequency="5m")
    assert tuple(row["max_order_quantity"] for row in costs.rows.values()) == limits
    assert all(row["exchange_market_order_max_quantity"] == "50" for row in costs.rows.values())


def test_energy_exchange_costs_keep_ordinary_fee_and_close_today_tiers():
    day = date(2026, 12, 1)
    costs = plus_costs.DatedCosts.load(None, "SC2701", (day,))
    assert costs.profile_id == "ine_sc_20261030_20261201_dated_terms_v1"
    row = costs.rows[day]
    assert (row["open_commission"], row["close_commission"], row["close_commission_today"]) == ("20.0", "20.0", "0.0")
    assert row["max_order_quantity"] == "500.0"


def test_corn_fees_preserve_distinct_order_limits_and_report_budget():
    day = date(2026, 12, 1)
    costs = plus_costs.DatedCosts.load(None, "C2701", (day,))
    row = costs.rows[day]
    assert (row["open_commission"], row["close_commission"], row["close_commission_today"]) == ("1.2", "1.2", "1.2")
    assert row["max_order_quantity"] == "8000.0"
    assert row["exchange_market_order_max_quantity"] == "2000"
    sources = json.loads(costs.path.read_bytes())["evidence"]
    orders, reporting = sources["dce_market_order_quantity"], sources["dce_order_report_fee"]
    assert reporting["exchange_document_copy"] in costs.evidence
    with pytest.raises(BacktestError, match="PLUS_ORDER_REPORT_FEE_UNVERIFIED"):
        plus_costs._verify_order_budgets(
            "C2701", costs.rows, orders, {**reporting, "zero_fee_max_daily_messages": 1034}, "5m",
        )
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, "C2701", (date(2026, 12, 2),))


@pytest.mark.parametrize(("frequency", "opening_limit"), [("5m", 45), ("15m", 15), ("30m", 8), ("60m", 5)])
def test_daily_opening_bound_counts_signal_buckets_and_short_session_tails(frequency, opening_limit):
    day = date(2024, 7, 25)
    rows = {day: {"max_order_quantity": str(opening_limit)}}
    market = {"separate_daily_opening_limit": opening_limit}
    reporting = {
        "effective_from_trading_date": day.isoformat(), "valid_through_sample_trading_date": day.isoformat(),
        "modeled_max_native_minutes": 225, "max_modeled_messages_per_contract_per_day": 675,
        "zero_fee_max_daily_messages": 675, "zero_fee_cny_per_message": "0",
    }
    plus_costs._verify_order_budgets("CJ2409", rows, market, reporting, frequency)
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT"):
        plus_costs._verify_order_budgets(
            "CJ2409", rows, {"separate_daily_opening_limit": opening_limit - 1}, reporting, frequency,
        )
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT"):
        plus_costs._verify_order_budgets(
            "CJ2409", {day: {"max_order_quantity": str(opening_limit - 1)}}, market, reporting, frequency,
        )


@pytest.mark.parametrize("frequency", [None, "1d", "1w", "unsupported"])
def test_opening_bound_preserves_the_native_minute_ceiling_for_other_signal_paths(frequency):
    day = date(2024, 7, 25)
    rows = {day: {"max_order_quantity": "100"}}
    market = {"separate_daily_opening_limit": 100}
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT"):
        plus_costs._verify_order_budgets("CJ2409", rows, market, {}, frequency)


def test_czce_no_published_limit_requires_both_exchange_sources_for_every_day():
    first, second = date(2026, 11, 20), date(2026, 11, 23)
    rows = {day: {"max_order_quantity": None} for day in (first, second)}
    witness = {
        "exchange_contract": "AP701", "clearing_limit": "", "reference_limit": "",
        "clearing_sha256": "a" * 64, "reference_sha256": "b" * 64,
    }
    evidence = {
        "source": plus_costs.CZCE_NO_PUBLISHED_DAILY_LIMIT, "physical_contract": "AP2701",
        "trading_days": {first.isoformat(): witness, second.isoformat(): witness},
    }
    market = {"separate_daily_opening_limit": None}
    reporting = {
        "effective_from_trading_date": first.isoformat(), "valid_through_sample_trading_date": second.isoformat(),
        "modeled_max_native_minutes": 225, "max_modeled_messages_per_contract_per_day": 675,
        "zero_fee_max_daily_messages": 4000, "zero_fee_cny_per_message": "0",
    }
    plus_costs._verify_order_budgets("AP2701", rows, market, reporting, "5m", czce_daily_limit_evidence=evidence)
    with pytest.raises(BacktestError, match="PLUS_ORDER_REPORT_FEE_UNVERIFIED"):
        plus_costs._verify_order_budgets(
            "AP2701", rows, market, {**reporting, "zero_fee_max_daily_messages": 674}, "5m",
            czce_daily_limit_evidence=evidence,
        )
    invalid_evidence = [None, {**evidence, "physical_contract": "AP2601"}, {
        **evidence, "trading_days": {first.isoformat(): witness},
    }]
    for change in ({"reference_sha256": None}, {"reference_limit": "100"}, {"exchange_contract": "AP702"}):
        invalid_evidence.append({
            **evidence, "trading_days": {first.isoformat(): witness, second.isoformat(): {**witness, **change}},
        })
    for invalid in invalid_evidence:
        with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_UNVERIFIED"):
            plus_costs._verify_order_budgets("AP2701", rows, market, reporting, "5m", czce_daily_limit_evidence=invalid)
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_UNVERIFIED"):
        plus_costs._verify_order_budgets(
            "AP2701", {**rows, second: {"max_order_quantity": "100"}}, market, reporting, "5m",
            czce_daily_limit_evidence=evidence,
        )


@pytest.mark.parametrize(("contract", "last", "open_fee", "today_fee", "margin"), [
    ("AP2701", date(2026, 11, 23), "5.0", "10.0", "0.09"),
    ("PF2701", date(2026, 12, 1), "2.0", "0.0", "0.07"),
    ("PK2703", date(2026, 12, 1), "2.0", "2.0", "0.07"),
    ("PL2701", date(2026, 12, 2), "3.0", "0.0", "0.07"),
    ("PR2701", date(2026, 12, 2), "0.00005", "0.0", "0.07"),
    ("PX2701", date(2026, 12, 2), "0.0001", "0.0", "0.10"),
    ("SF2701", date(2026, 12, 1), "2.0", "0.0", "0.07"),
])
def test_reviewed_czce_contracts_preserve_uncapped_exchange_rows_and_dated_terms(
    contract, last, open_fee, today_fee, margin,
):
    costs = plus_costs.DatedCosts.load(None, contract, (last,), signal_frequency="5m")
    row = costs.rows[last]
    assert row["max_order_quantity"] is None
    assert row["exchange_market_order_max_quantity"] == "200"
    assert row["open_commission"] == row["close_commission"] == open_fee
    assert row["close_commission_today"] == today_fee
    assert costs.settlement_long_margin(last) == Decimal(margin)
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, contract, (last + timedelta(days=1),), signal_frequency="5m")


@pytest.mark.parametrize(("contract", "closing", "successor", "margin"), [
    ("PL2701", date(2026, 11, 5), date(2026, 11, 6), "0.11"),
    ("PL2701", date(2026, 11, 6), date(2026, 11, 9), "0.07"),
    ("PR2701", date(2026, 11, 5), date(2026, 11, 6), "0.11"),
    ("PR2701", date(2026, 11, 6), date(2026, 11, 9), "0.07"),
    ("PX2701", date(2026, 10, 26), date(2026, 10, 27), "0.09"),
    ("PX2701", date(2026, 11, 30), date(2026, 12, 1), "0.10"),
])
def test_czce_margin_changes_apply_after_the_clearing_snapshot(contract, closing, successor, margin):
    costs = plus_costs.DatedCosts.load(None, contract, (closing,), signal_frequency="60m")
    assert costs.rows[closing]["long_margin_ratio"] != margin
    assert costs.settlement_long_margin(closing) == Decimal(margin)
    assert costs.effective_at_settlement == {closing: successor}


@pytest.mark.parametrize("frequency", ["5m", "15m", "30m", "60m"])
def test_historical_red_date_costs_keep_the_special_market_and_daily_opening_limits(frequency):
    first, last = date(2024, 6, 19), date(2024, 7, 25)
    costs = plus_costs.DatedCosts.load(None, "CJ2409", (first, last), signal_frequency=frequency)
    for day, row in costs.rows.items():
        assert row["exchange_market_order_max_quantity"] == "20"
        assert row["max_order_quantity"] == "100.0"
        assert row["open_commission"] == row["close_commission"] == row["close_commission_today"] == "10.0"
        assert costs.settlement_long_margin(day) == Decimal("0.15")
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, "CJ2409", (date(2024, 7, 26),), signal_frequency=frequency)


@pytest.mark.parametrize(("contract", "market_max", "daily_open", "close_today", "through"), [
    ("J2701", "500", 500, "0.00014", date(2026, 12, 2)),
    ("JM2701", "1000", 2000, "0.0001", date(2026, 12, 2)),
])
def test_dalian_steelmaking_contracts_use_their_own_market_limit_and_close_today_fee(
    contract, market_max, daily_open, close_today, through,
):
    day = date(2026, 12, 1)
    costs = plus_costs.DatedCosts.load(None, contract, (day,))
    row = costs.rows[day]
    assert row["open_commission"] == row["close_commission"] == "0.0001"
    assert row["close_commission_today"] == close_today
    assert row["exchange_market_order_max_quantity"] == market_max
    orders = json.loads(costs.path.read_bytes())["evidence"]["dce_market_order_quantity"]
    assert orders["separate_daily_opening_limit"] == daily_open
    assert through in plus_costs.DatedCosts.load(None, contract, (through,)).rows
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, contract, (date(2026, 12, through.day + 1),))


def test_coke_admission_respects_historical_daily_open_limit():
    before = date(2026, 6, 11)
    after = date(2026, 6, 12)
    costs = plus_costs.DatedCosts.load(None, "J2609", (before, after), signal_frequency="15m")
    assert [Decimal(costs.rows[day]["max_order_quantity"]) for day in (before, after)] == [50, 500]
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT"):
        plus_costs.DatedCosts.load(None, "J2609", (before,), signal_frequency="5m")


def test_palm_warmup_does_not_apply_changed_margin_before_settlement():
    boundary = date(2023, 4, 12)
    successor = date(2023, 4, 13)
    costs = plus_costs.DatedCosts.load(None, "P2309", (boundary, successor), signal_frequency="60m")
    assert Decimal(costs.rows[boundary]["long_margin_ratio"]) == Decimal("0.12")
    assert costs.settlement_long_margin(boundary) == Decimal("0.08")
    assert Decimal(costs.rows[successor]["long_margin_ratio"]) == Decimal("0.08")


def test_coal_warmup_reconciles_limit_expansion_with_settlement_margin():
    first = date(2025, 7, 21)
    second = date(2025, 7, 22)
    recovered = date(2025, 7, 23)
    dates = (first, second, recovered)
    costs = plus_costs.DatedCosts.load(None, "JM2601", dates, signal_frequency="60m")
    assert [Decimal(costs.rows[day]["long_margin_ratio"]) for day in dates] == [
        Decimal("0.12"), Decimal("0.13"), Decimal("0.15"),
    ]
    assert [costs.settlement_long_margin(day) for day in dates] == [
        Decimal("0.13"), Decimal("0.15"), Decimal("0.12"),
    ]


def test_iron_timeline_preserves_both_dated_opening_limits_and_december_coverage():
    old = date(2026, 9, 8)
    new = date(2026, 9, 9)
    tail = date(2026, 12, 2)
    costs = plus_costs.DatedCosts.load(None, "I2701", (old, new, tail), signal_frequency="5m")
    assert {day: Decimal(costs.rows[day]["max_order_quantity"]) for day in costs.rows} == {
        old: Decimal(2000), new: Decimal(5000), tail: Decimal(5000),
    }
    assert all(row["exchange_market_order_max_quantity"] == "1000" for row in costs.rows.values())
    assert costs.rows[tail]["open_commission"] == costs.rows[tail]["close_commission"] == "0.0001"
    assert costs.rows[tail]["close_commission_today"] == "0.0001"
    proof = json.loads(costs.path.read_bytes())["evidence"]["dce_market_order_quantity"]
    assert proof["separate_daily_opening_limit"] == 2000
    assert [item["separate_limit"] for item in proof["daily_opening_limit_evidence"]] == [2000, 5000]
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, "I2701", (date(2026, 12, 3),))


@pytest.mark.parametrize(("contract", "ordinary", "close_today"), [
    ("CF2701", "4.3", "0.0"),
    ("FG2701", "2.0", "2.0"),
    ("MA2701", "0.0001", "0.0001"),
    ("TA2701", "3.0", "0.0"),
    ("OI2701", "2.0", "2.0"),
    ("RM2701", "1.5", "0.0"),
    ("SA2701", "0.0001", "0.0001"),
    ("SM2701", "2.0", "0.0"),
    ("SR2701", "2.0", "0.0"),
])
def test_zhengzhou_dated_terms_keep_order_limits_and_close_today_fees(contract, ordinary, close_today):
    day = date(2026, 12, 1)
    costs = plus_costs.DatedCosts.load(None, contract, (day,))
    row = costs.rows[day]
    assert row["open_commission"] == row["close_commission"] == ordinary
    assert row["close_commission_today"] == close_today
    assert row["exchange_market_order_max_quantity"] == "200"
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, contract, (date(2026, 12, 2),))


def test_industrial_silicon_fee_and_market_order_bounds_are_not_the_daily_open_limit():
    day = date(2026, 11, 3)
    costs = plus_costs.DatedCosts.load(None, "SI2612", (day,))
    row = costs.rows[day]
    assert row["max_order_quantity"] == "10000.0"
    assert row["exchange_market_order_max_quantity"] == "1000"
    assert row["open_commission"] == row["close_commission"] == "0.0001"
    assert row["close_commission_today"] == "0.0"
    covered = date(2026, 11, 4)
    assert covered in plus_costs.DatedCosts.load(None, "SI2612", (covered,)).rows
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, "SI2612", (date(2026, 11, 20),))


def test_silicon_warmup_keeps_holiday_margins_on_their_settlement_date():
    holiday = date(2025, 1, 24)
    recovery = date(2025, 2, 5)
    costs = plus_costs.DatedCosts.load(None, "SI2505", (holiday, recovery), signal_frequency="5m")
    assert Decimal(costs.rows[holiday]["long_margin_ratio"]) == Decimal("0.09")
    assert costs.settlement_long_margin(holiday) == Decimal("0.11")
    assert Decimal(costs.rows[recovery]["long_margin_ratio"]) == Decimal("0.11")
    assert costs.settlement_long_margin(recovery) == Decimal("0.09")


def test_caustic_soda_keeps_the_historical_close_today_exemption_and_market_order_bounds():
    day = date(2025, 11, 11)
    costs = plus_costs.DatedCosts.load(None, "SH2601", (day,))
    row = costs.rows[day]
    assert row["open_commission"] == row["close_commission"] == "0.0001"
    assert row["close_commission_today"] == "0.0"
    assert row["exchange_market_order_max_quantity"] == "200"
    assert Decimal(row["max_order_quantity"]) == 10000
    later = plus_costs.DatedCosts.load(None, "SH2601", (date(2025, 12, 11),))
    assert Decimal(later.rows[date(2025, 12, 11)]["max_order_quantity"]) == 10000
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, "SH2601", (date(2025, 12, 12),))


def test_historical_urea_costs_are_scoped_to_the_reviewed_main_contract_window():
    day = date(2024, 8, 14)
    costs = plus_costs.DatedCosts.load(None, "UR2409", (day,))
    row = costs.rows[day]
    assert row["open_commission"] == row["close_commission"] == row["close_commission_today"] == "0.0001"
    assert row["exchange_market_order_max_quantity"] == "200"
    assert row["max_order_quantity"] == "2000.0"
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, "UR2409", (date(2024, 8, 15),))


def test_historical_soybean_two_keeps_its_fixed_fee_and_separate_daily_opening_limit():
    day = date(2023, 11, 17)
    costs = plus_costs.DatedCosts.load(None, "B2312", (day,))
    row = costs.rows[day]
    assert row["commission_type"] == "by_volume"
    assert row["open_commission"] == row["close_commission"] == row["close_commission_today"] == "1.0"
    assert row["exchange_market_order_max_quantity"] == "1000"
    assert row["max_order_quantity"] == "2000.0"
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, "B2312", (date(2023, 11, 20),))


@pytest.mark.parametrize(("contract", "day", "market_limit", "day_limit", "fee"), [
    ("LC2605", date(2025, 12, 25), "1000", "800.0", "0.00032"),
    ("PS2601", date(2025, 12, 10), "1000", "500.0", "0.0001"),
])
def test_historical_gfex_one_lot_windows_have_their_own_limit_and_exclude_later_terms(
    contract, day, market_limit, day_limit, fee,
):
    costs = plus_costs.DatedCosts.load(None, contract, (day,))
    row = costs.rows[day]
    assert row["exchange_market_order_max_quantity"] == market_limit
    assert row["max_order_quantity"] == day_limit
    assert row["open_commission"] == row["close_commission"] == row["close_commission_today"] == fee
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(None, contract, (day + timedelta(days=1),))


def test_separately_proven_market_order_bound_does_not_hide_provider_conflict():
    day = date(2026, 12, 1)
    costs = plus_costs.DatedCosts.load(None, "AO2701", (day,))
    row = costs.rows[day]
    market_order = json.loads(costs.path.read_bytes())["evidence"]["shfe_market_order_quantity"]
    assert row["max_order_quantity"] is None
    assert market_order["official_notice"] in costs.evidence
    assert plus_costs._one_lot_admitted(row, market_order, "AO2701", day)
    assert not plus_costs._one_lot_admitted(row, None, "AO2701", day)
    assert not plus_costs._one_lot_admitted(row, market_order, "AU2702", day)
    assert not plus_costs._one_lot_admitted(row, market_order, "AO2701", date(2026, 12, 3))
    assert not plus_costs._one_lot_admitted({**row, "min_order_quantity": "2"}, market_order, "AO2701", day)


def test_energy_exchange_container_terms_keep_distinct_close_today_fee():
    day = date(2026, 12, 1)
    costs = plus_costs.DatedCosts.load(None, "EC2701", (day,))
    row = costs.rows[day]
    assert row["max_order_quantity"] == "2000.0"
    assert row["exchange_market_order_max_quantity"] == 60
    assert (row["open_commission"], row["close_commission"], row["close_commission_today"]) == (
        "0.0006", "0.0006", "0.0012",
    )


def test_dated_opening_minimum_is_distinct_from_exchange_order_bounds():
    day = date(2026, 12, 1)
    costs = plus_costs.DatedCosts.load(None, "LC2605", (date(2025, 12, 24),), minimum_order_size=True)
    assert costs.minimum_market_bounds[date(2025, 12, 24)][0] == 1
    costs = plus_costs.DatedCosts.load(None, "AO2701", (day,), minimum_order_size=True)
    row = costs.rows[day]
    market_order = json.loads(costs.path.read_bytes())["evidence"]["shfe_market_order_quantity"]
    assert plus_costs._minimum_order_bounds({**row, "min_order_quantity": "5"}, market_order, "AO2701", day) == (5, 1, 60)
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
        plus_costs._minimum_order_bounds({**row, "min_order_quantity": "5.5"}, market_order, "AO2701", day)


def test_lc_full_window_terms_are_selected_only_for_minimum_size():
    from app.backtest_center.worker import Settings

    settings = Settings(None, None, None)
    contract = "LC2605"
    new_day = date(2025, 12, 26)
    legacy = settings.costs_for(contract)
    full_window = settings.costs_for(contract, minimum_order_size=True)
    assert legacy.name == "gfex-lc2605-20251121-20251225.json"
    assert full_window.name == "gfex-lc2605-listing-through-20261202.json"
    costs = plus_costs.DatedCosts.load(full_window, contract, (new_day,), minimum_order_size=True, signal_frequency="15m")
    assert costs.minimum_market_bounds[new_day] == (5, 1, 1000)
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        plus_costs.DatedCosts.load(legacy, contract, (new_day,))


def test_ps_full_window_admits_only_the_safe_opening_budget():
    from datetime import datetime, time
    from app.backtest_center.native_signal_bars import PUBLISHED_FREQUENCIES
    from app.backtest_center.plus_inputs import Session, SHANGHAI, session_windows

    def verified_sessions(windows):
        return tuple(Session(day, datetime.combine(day, opening, SHANGHAI), datetime.combine(day, closing, SHANGHAI))
                     for opening, closing in windows)

    contract = "PS2605"
    day = date(2025, 12, 29)
    terms = plus_costs.reviewed_cost_path(contract, minimum_order_size=True)
    assert plus_costs.reviewed_cost_path(contract) is None
    assert plus_costs.reviewed_cost_path("PS2601").name == "gfex-ps2601-20251106-20251210.json"

    sessions = verified_sessions(session_windows(contract))
    original = plus_costs.DatedCosts.load(terms, contract, (day,), minimum_order_size=True, signal_frequency="60m")
    with_sessions = plus_costs.DatedCosts.load(
        terms, contract, (day,), minimum_order_size=True, signal_frequency="60m", verified_sessions=sessions,
    )
    assert original.snapshot() == with_sessions.snapshot()
    assert original.minimum_market_bounds[day] == (10, 1, 1000)
    assert Decimal(original.rows[day]["max_order_quantity"]) == 50
    assert "30m" not in PUBLISHED_FREQUENCIES

    costs = plus_costs.DatedCosts.load(
        terms, contract, (day,), minimum_order_size=True, signal_frequency="30m", verified_sessions=sessions,
    )
    assert costs.minimum_market_bounds[day] == (10, 1, 1000)
    assert costs.snapshot()["opening_budget_by_day"][day.isoformat()] == {"slots": 5, "gross_daily_open_cap": 50}
    assert costs.snapshot()["opening_budget_policy"] == plus_costs.PS_SAME_SESSION_OPENING_BUDGET

    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT"):
        plus_costs.DatedCosts.load(terms, contract, (day,), minimum_order_size=True, signal_frequency="30m")
    with pytest.raises(BacktestError, match="BACKTEST_SESSION_UNVERIFIED"):
        plus_costs.DatedCosts.load(
            terms, contract, (day,), minimum_order_size=True, signal_frequency="30m", verified_sessions=(),
        )
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT"):
        plus_costs.DatedCosts.load(terms, contract, (day,), minimum_order_size=True, signal_frequency="15m")
    guarded = plus_costs.DatedCosts.load(
        terms, contract, (day,), minimum_order_size=True, signal_frequency="15m", verified_sessions=sessions,
    )
    assert guarded.snapshot()["opening_budget_policy"] == plus_costs.PS_GROSS_OPENING_BUDGET
    assert guarded.snapshot()["opening_budget_by_day"][day.isoformat()] == {"slots": 12, "gross_daily_open_cap": 50}
    assert guarded.minimum_market_bounds[day] == (10, 1, 1000)

    six_slot_sessions = verified_sessions(((time(9), time(10, 15)), (time(10, 30), time(11, 45)), (time(13, 30), time(14, 45))))
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT"):
        plus_costs.DatedCosts.load(
            terms, contract, (day,), minimum_order_size=True, signal_frequency="30m", verified_sessions=six_slot_sessions,
        )


def test_czce_paired_contract_day_caps_apply_to_dated_opening_size():
    day = date(2026, 4, 3)
    row = {"max_order_quantity": "50"}
    proof = {"source": plus_costs.CZCE_DATED_DAILY_LIMIT, "physical_contract": "SH2605",
             "trading_days": {day.isoformat(): {
                 "exchange_contract": "SH605", "clearing_limit": "50", "reference_limit": "50",
                 "clearing_sha256": "a" * 64, "reference_sha256": "b" * 64,
             }}}
    plus_costs._verify_czce_daily_limits("SH2605", {day: row}, proof, 12, {day: (4, 1, 200)})
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT"):
        plus_costs._verify_czce_daily_limits("SH2605", {day: row}, proof, 13, {day: (4, 1, 200)})
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_LIMIT_UNVERIFIED"):
        plus_costs._verify_czce_daily_limits("SH2605", {day: {"max_order_quantity": None}}, proof, 12, None)

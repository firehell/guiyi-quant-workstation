from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center import native_plus, verified_physical_close
from app.backtest_center.native_plus import NativeRun, _bar_input, _candidate
from app.backtest_center.plus_inputs import (
    Day, Minute, NativeConfig, Session, SHANGHAI, _cash_day, _minute, _sessions, _verify_dated_close,
    native_trading_hours, session_windows,
)
from app.backtest_center.plus_reconcile import AccountWitness, candidate_quote, raw_money, trade_amounts
from app.backtest_center.verified_physical_close import (
    POST_SESSION_ARTIFACT, POST_SESSION_SHA256, _proofs, confirmed_post_session_report,
)
from guiyi_quant.newow.decision_adapter import ExecutionContext, MarketSource, V2Strategy, seed_decision_state, step_completed
from guiyi_quant.newow.product_adapters import build_product_identity, replay_strategy
from guiyi_quant.newow.product_contracts import ActionKind, ProductBar
from guiyi_quant.newow.profile import NEWOW_TREND_D1_PAGE_V2

DEC = Decimal
JAN5 = date(2026, 1, 5)
JAN6 = date(2026, 1, 6)


def clock(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), SHANGHAI)


def minute(session, at, price=DEC("2485"), volume=100):
    return Minute(at, session, price, price, price, price, volume, DEC(0), 100)


def config():
    return NativeConfig("FU2603", date(2025, 12, 31), JAN5, JAN6, DEC("10000"), DEC(1), 0, "historical")


def test_verified_outside_limit_carry_cannot_freeze_cash_for_a_later_order():
    quote = DEC("2299")
    facts = Day(JAN5, DEC("2800"), DEC("2300"), DEC("2500"), DEC("2500"), DEC("2510"),
                verified_carry_price=quote)
    run = NativeRun.__new__(NativeRun)
    run.packet = SimpleNamespace(days={JAN5: facts})
    payload = SimpleNamespace(bar=SimpleNamespace(bar=SimpleNamespace(close=quote, trading_day=JAN5)))
    attempt = {}
    run.submit(ActionKind.BUILD, payload, clock(JAN5, 9, 7), attempt)
    assert attempt["reason"] == "OBSERVATION_ONLY_CARRY_REFERENCE"


def test_verified_delivery_notional_is_separate_from_matching_volume():
    row = {"limit_up": "2800", "limit_down": "2300", "settlement": "2810", "prev_settlement": "2500",
           "close": "2810", "open": "2500", "high": "2500", "low": "2500", "volume": 3, "open_interest": 2,
           "total_turnover": 84300, "datetime": 20260105150000, "trading_date": 20260105}
    with pytest.raises(BacktestError, match="PLUS_DAILY_TRADING_FACTS_INVALID"):
        _cash_day(JAN5, row)
    daily = _cash_day(JAN5, row, delivery=True)
    minute_row = {**row, "close": "2500"}
    market = _minute(clock(JAN5, 15), _sessions(JAN5, date(2025, 12, 31))[-1], minute_row, daily,
                     settlement_only=True)
    assert market.volume == market.turnover == 0
    assert market.open_interest is None
    assert market.native_volume == 3 and market.close == DEC("2500") and daily.settlement == DEC("2810")
    for buying in (False, True):
        assert candidate_quote(market, daily, DEC(1), 0, buying=buying)[1] == "FIRST_CANDIDATE_ZERO_VOLUME"


def test_post_session_report_preserves_the_regular_close_without_weakening_daily_limits():
    day = date(2023, 7, 14)
    with pytest.raises(BacktestError, match="PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID"):
        changed = SimpleNamespace(tobytes=lambda: b"changed")
        confirmed_post_session_report("A2307", day, changed, changed)

    row = {key: "5273" for key in ("settlement", "prev_settlement", "close")}
    row.update(limit_down="5000", limit_up="5500")
    daily = _cash_day(day, row)
    proof = {"physical_mark": "5174", "daily_settlement": "5273"}
    assert _verify_dated_close(DEC("5174"), daily, row, [], post_session=proof) == POST_SESSION_SHA256
    with pytest.raises(BacktestError, match="PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID"):
        _verify_dated_close(DEC("5173"), daily, row, [], post_session=proof)
    with pytest.raises(BacktestError, match="PLUS_DAILY_TRADING_FACTS_INVALID"):
        _cash_day(day, {**row, "limit_up": "5200"})


def test_c2401_post_session_report_retains_fifty_in_session_lots(monkeypatch):
    day = date(2024, 1, 15)
    sessions = _sessions(day, date(2024, 1, 12), session_windows("C2401"))
    key = ("C2401", day.isoformat())
    proof = dict(_proofs(POST_SESSION_ARTIFACT, POST_SESSION_SHA256, "reviewed_post_session_reported_volume_v1")[key])

    class NativeRow(dict):
        def tobytes(self):
            return repr(self).encode()

    class NativeMinutes(tuple):
        def tobytes(self):
            return repr(self).encode()

    common = dict(trading_date=20240115, open=2335, high=2335, low=2335, close=2335, open_interest=0)
    rows = NativeMinutes((
        dict(common, datetime=20240115090200, volume=40, total_turnover=934000),
        dict(common, datetime=20240115091600, volume=10, total_turnover=233500),
        dict(common, datetime=20240115150000, volume=950, total_turnover=22828500),
    ))
    daily_row = NativeRow(limit_up=2475, limit_down=2195, settlement=2403, prev_settlement=2335, close=2403,
                          volume=1000, total_turnover=23996000)
    proof.update(native_daily_row_sha256=sha256(daily_row.tobytes()).hexdigest(),
                 physical_minutes_sha256=sha256(rows.tobytes()).hexdigest())
    monkeypatch.setattr(verified_physical_close, "_proofs", lambda *_: {key: proof})
    verified = confirmed_post_session_report("C2401", day, daily_row, rows)
    assert verified is not None

    daily = _cash_day(day, daily_row)
    projected = [
        _minute(at, session, row, daily, settlement_only=row["datetime"] == verified["last_minute"])
        for at, session, row in zip((clock(day, 9, 2), clock(day, 9, 16), clock(day, 15)),
                                    (sessions[-3], sessions[-3], sessions[-1]), rows, strict=True)
    ]
    assert [minute.volume for minute in projected] == [40, 10, 0]
    assert sum(minute.turnover for minute in projected) == DEC("1167500")
    final = projected[-1]
    assert final.native_volume == 950 and final.close == DEC("2335")
    assert final.open_interest is None
    assert candidate_quote(final, daily, DEC(1), 0, buying=True)[1] == "FIRST_CANDIDATE_ZERO_VOLUME"
    proof["session_volume"] = 51
    with pytest.raises(BacktestError, match="PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID"):
        confirmed_post_session_report("C2401", day, daily_row, rows)


def test_first_clock_and_holiday_coverage_fail_closed():
    day_sessions = _sessions(JAN5, date(2025, 12, 31))
    next_day = _sessions(JAN6, JAN5)
    assert len(day_sessions) == 3
    assert next_day[0].start == clock(JAN5, 21)
    assert next_day[0].day == JAN6
    monday = date(2025, 12, 29)
    assert _sessions(monday, date(2025, 12, 26))[0].start == clock(date(2025, 12, 26), 21)
    assert sum(len(list(session.minute_ends())) for session in day_sessions) == 225
    assert sum(len(list(session.minute_ends())) for session in next_day) == 345
    session = day_sessions[0]
    row = {"datetime": 20260105090200, "trading_date": 20260105}
    with pytest.raises(BacktestError, match="PLUS_EXECUTION_MINUTE_COVERAGE_MISSING"):
        _minute(clock(JAN5, 9, 1), session, row, None)


@pytest.mark.parametrize(
    ("stamp", "raw_day", "matches"),
    [(20260105210100, 0, True), (20260105210100, 20260106, True),
     (20260105210100, 20260105, False), (20260105210200, 0, False),
     (20260105210100, 0.5, False), (20260105210100.5, 0, False)],
)
def test_plus_native_minute_uses_indexed_session_trading_day(stamp, raw_day, matches):
    session = _sessions(JAN6, JAN5)[0]
    expected = next(session.minute_ends())
    daily = Day(JAN6, DEC(2800), DEC(2300), DEC(2500), DEC(2500), DEC(2500))
    row = {
        "datetime": stamp, "trading_date": raw_day, "open": 2500, "high": 2500, "low": 2500,
        "close": 2500, "volume": 1, "open_interest": 10, "total_turnover": 2500,
    }
    if not matches:
        with pytest.raises(BacktestError, match="PLUS_EXECUTION_MINUTE_COVERAGE_MISSING"):
            _minute(expected, session, row, daily)
        return
    minute = _minute(expected, session, row, daily)
    assert minute.end.date() == JAN5
    assert minute.session.day == JAN6
    assert row["trading_date"] == raw_day


@pytest.mark.parametrize("contract", ["UR2605", "EC2701"])
def test_day_only_admission_has_no_overnight_predecessor(contract):
    windows = session_windows(contract)
    ordinary = _sessions(JAN6, JAN5, windows)
    monday = date(2026, 1, 12)
    after_weekend = _sessions(monday, date(2026, 1, 9), windows)
    for day, sessions in ((JAN6, ordinary), (monday, after_weekend)):
        assert [(s.start, s.end) for s in sessions] == [
            (clock(day, 9), clock(day, 10, 15)),
            (clock(day, 10, 30), clock(day, 11, 30)),
            (clock(day, 13, 30), clock(day, 15)),
        ]
        assert sum(len(list(s.minute_ends())) for s in sessions) == 225
    assert _sessions(monday, date(2026, 1, 9), session_windows("RB2605"))[0].start == clock(date(2026, 1, 9), 21)
    with pytest.raises(BacktestError, match="PLUS_NATIVE_INSTRUMENT_SESSIONS_UNVERIFIED"):
        session_windows("OTHER2605")


@pytest.mark.parametrize("contract", [
    "AL2701", "CU2701", "ZN2701", "NI2701", "SN2701", "AU2702", "AG2702", "SC2701",
    "AO2701", "PB2701", "SS2701",
])
def test_overnight_session_crosses_civil_midnight_under_one_indexed_trading_day(contract):
    friday, saturday, monday = date(2026, 11, 27), date(2026, 11, 28), date(2026, 11, 30)
    windows = session_windows(contract)
    sessions = _sessions(monday, friday, windows)
    night = sessions[0]
    close, minute_count = (time(2, 30), 330) if contract in {"AU2702", "AG2702", "SC2701"} else (time(1), 240)
    assert (night.start, night.end, night.day) == (clock(friday, 21), datetime.combine(saturday, close, SHANGHAI), monday)
    ends = tuple(night.minute_ends())
    assert len(ends) == minute_count
    assert ends[178:181] == (clock(friday, 23, 59), clock(saturday, 0), clock(saturday, 0, 1))
    assert sum(len(tuple(session.minute_ends())) for session in sessions) == minute_count + 225
    assert native_trading_hours(contract)[:2] == ((time(21, 1), time(23, 59)), (time(0), close))
    assert len(_sessions(monday, date(2026, 11, 26), windows)) == 3


def test_5m_information_is_strictly_before_modeled_open_and_stays_in_session():
    session = Session(JAN5, clock(JAN5, 9), clock(JAN5, 9, 10))
    rows = [minute(session, stamp) for stamp in session.minute_ends()]
    payload = _bar_input(rows[:5], "data", config(), "owner")
    assert payload.source is MarketSource.RQALPHA_PLUS
    assert payload.bar.series_kind == "physical_futures"
    assert payload.available_at.isoformat() == "2026-01-05T09:05:02+08:00"
    assert _candidate(payload) == clock(JAN5, 9, 6)
    assert _candidate(payload, 3) == clock(JAN5, 9, 9)
    assert payload.observed_at == clock(JAN5, 9, 5) and payload.confirmed_at == payload.available_at
    nearly_closed = replace(payload, session=(session.start, clock(JAN5, 9, 9)))
    assert _candidate(nearly_closed, 3) is None
    tail = _bar_input(rows[5:], "data", config(), "owner")
    assert _candidate(tail) is None


def test_plus_calculation_agrees_with_legacy_batch_formula_on_same_price_prefix():
    session = Session(JAN5, clock(JAN5, 9), clock(JAN5, 14))
    prices = [2720 + (i % 31) * (2 if (i // 31) % 2 == 0 else -3) for i in range(300)]
    minutes = [minute(session, stamp, DEC(price)) for stamp, price in zip(session.minute_ends(), prices, strict=True)]
    packet = SimpleNamespace(dataset_revision="revision")
    payloads = [
        _bar_input(minutes[begin:begin + 5], packet.dataset_revision, config(), "fu:FU2603:research")
        for begin in range(0, len(minutes), 5)
    ]
    context = ExecutionContext("run", "config", (V2Strategy.TREND,))
    state = seed_decision_state()
    trace = []
    for payload in payloads:
        state, (decision,) = step_completed(state, payload.completed_input(), context)
        trace.append((decision.state.value, decision.main_action.value if decision.main_action else None))

    legacy_bars = [
        ProductBar(replace(item.bar.bar, series_kind="actual_dominant"), item.bar.frequency)
        for item in payloads
    ]
    legacy = replay_strategy(build_product_identity("fu", "trend", "5m"), tuple(legacy_bars))
    assert trace == [
        (frame.main_state.value, frame.actions[-1].kind.value if frame.actions else None)
        for frame in legacy.frames
    ]
    suffix = seed_decision_state()
    for payload, decision in zip(payloads[:32], trace[:32], strict=True):
        suffix, (prefix,) = step_completed(suffix, payload.completed_input(), context)
        assert decision == (prefix.state.value, prefix.main_action.value if prefix.main_action else None)
    with pytest.raises(ValueError, match="V2_DECISION_COMPLETED_INPUT_INVALID"):
        replace(payloads[0], source=MarketSource.CANONICAL)


def test_p1_decimal_hand_pair_matches_research_cost_and_closed_equity():
    # Independent P1 arithmetic: 2485→2480 × 10 minus 1.2425 open fee and zero same-day close fee.
    session = _sessions(JAN5, date(2025, 12, 31))[0]
    daily = Day(JAN5, DEC(2800), DEC(2300), DEC(2490), DEC(2485), DEC(2495))
    rates = {"OPEN": DEC(".00005"), "CLOSE": DEC(".00005"), "CLOSE_TODAY": DEC(0), "scheme": "BY_MONEY"}
    open_bar = minute(session, clock(JAN5, 9, 32))
    close_bar = minute(session, clock(JAN5, 9, 37), DEC(2480))
    opening, open_fee = trade_amounts(
        rates, "OPEN", open_bar, daily, DEC(1), 10, slippage=0, commission_multiplier=DEC(1)
    )
    closing, close_fee = trade_amounts(
        rates, "CLOSE_TODAY", close_bar, daily, DEC(1), 10, slippage=0, commission_multiplier=DEC(1)
    )
    assert (opening, open_fee, closing, close_fee) == (DEC(2485), DEC("1.2425"), DEC(2480), DEC(0))
    assert raw_money(open_fee, 1.2425000000000002)["hex"] == float(1.2425000000000002).hex()
    witness = AccountWitness(DEC("10000"), "FU2603", 10)
    base = {"signal_id": "one", "modeled_fill_at": clock(JAN5, 9, 6).isoformat(),
            "native_trade_id": "1", "quantity": 1, "position_effect": "OPEN", "price": "2485"}
    witness.trade(base, JAN5, opening, open_fee)
    witness.trade({**base, "native_trade_id": "2", "signal_id": "two", "position_effect": "CLOSE_TODAY"},
                  JAN5, closing, close_fee)
    cash = 9948.7575
    account = SimpleNamespace(get_positions=list, cash=cash, total_value=cash, margin=0., frozen_cash=0.)
    _, result = witness.account(account, JAN5, daily.settlement, DEC(".20"), settled=True)
    assert result == DEC("9948.7575")
    assert witness.trades[0]["net_pnl"] == "-51.24250000"
    assert witness.trades[0]["native_exit_id"] == "2"


def test_zero_volume_or_limit_does_not_accept_inferred_fill():
    session = _sessions(JAN5, date(2025, 12, 31))[0]
    daily = Day(JAN5, DEC(2800), DEC(2300), DEC(2490), DEC(2485), DEC(2495))
    rates = {"OPEN": DEC(".00005"), "CLOSE": DEC(".00005"), "CLOSE_TODAY": DEC(0), "scheme": "BY_MONEY"}
    for bar, slippage in (
        (minute(session, clock(JAN5, 9, 7), volume=0), 0),
        (minute(session, clock(JAN5, 9, 7), DEC(2800)), 0),
        (minute(session, clock(JAN5, 9, 7), DEC(2799)), 2),
    ):
        with pytest.raises(BacktestError, match="PLUS_NATIVE_INELIGIBLE_FILL"):
            trade_amounts(rates, "OPEN", bar, daily, DEC(1), 10, slippage=slippage,
                          commission_multiplier=DEC(1))


def test_pre_settlement_marks_a_carried_position_at_the_last_native_minute():
    daily = Day(JAN6, DEC(2800), DEC(2300), DEC(2510), DEC(2485), DEC(2485), minute_close=DEC(2501))
    witness = AccountWitness(DEC(10000), "FU2603", 10)
    witness.trade({"signal_id": "open", "modeled_fill_at": clock(JAN5, 9, 6).isoformat(),
                   "native_trade_id": "1", "quantity": 1, "position_effect": "OPEN", "price": "2500"}, JAN5, DEC(2500), DEC(0))
    witness.settlement_basis = DEC(2485)
    position = SimpleNamespace(quantity=1, order_book_id="FU2603", direction=SimpleNamespace(name="LONG"),
                               today_quantity=0, old_quantity=1, last_price=2501.0, avg_price=2485.0, equity=160.0)
    run = NativeRun.__new__(NativeRun)
    account = SimpleNamespace(get_positions=lambda: [position], cash=4848.0, total_value=10010.0,
                              margin=5002.0, frozen_cash=0.0)
    run.contract = "FU2603"
    run.env = SimpleNamespace(trading_dt=clock(JAN6, 15), calendar_dt=clock(JAN6, 15),
                              get_account=lambda _: account)
    run.packet, run.witness = SimpleNamespace(days={JAN6: daily}), witness
    run.rates, run.expiry = {JAN6: {"margin": DEC(".2")}}, date(2026, 3, 1)
    run.settle_signal_clock = lambda _: None
    run.cost_data_source = SimpleNamespace(begin_settlement=lambda *_: None)
    run.ec_transition = None
    run.instrument = None
    run.pre_settlement(None)
    assert run.pre_settlement_account["native_position"]["last_price"]["repr"] == "2501.0"
    assert witness.settlement_basis == DEC(2485)


def test_cost_mismatch_and_at_expiry_mark_never_look_like_a_closed_trade():
    witness = AccountWitness(DEC("10000"), "FU2603", 10)
    entry = {"signal_id": "open", "modeled_fill_at": clock(JAN5, 9, 6).isoformat(),
             "native_trade_id": "1", "quantity": 1, "position_effect": "OPEN", "price": "2485"}
    witness.trade(entry, JAN5, DEC(2485), DEC("1.2425"))
    terminal = witness.terminal(clock(JAN6, 15), DEC(2475), expired=True)
    assert (terminal["status"], terminal["exit_at"], terminal["unrealized_pnl"]) == (
        "ROLLOVER_INTERRUPTED", None, "-100.00000000"
    )
    with pytest.raises(BacktestError, match="PLUS_DECIMAL_RECONCILIATION_FAILED"):
        raw_money(DEC("1.2425"), 1.2)



def test_prematch_slippage_outside_daily_limit_cancels_only_on_candidate_callback():
    session = _sessions(JAN5, date(2025, 12, 31))[0]
    at = clock(JAN5, 9, 7)
    daily = Day(JAN5, DEC(2800), DEC(2300), DEC(2490), DEC(2485), DEC(2495))
    packet = SimpleNamespace(minutes={at: minute(session, at, DEC(2799))}, days={JAN5: daily})
    run = NativeRun.__new__(NativeRun)
    run.config, run.packet, run.tick = replace(config(), slippage_ticks=2), packet, DEC(1)
    run.limit_orders = False
    run.ao_dated_orders = False
    order = SimpleNamespace(is_final=lambda: False)
    attempt = {"action": "BUILD", "candidate_bar_end": at.isoformat()}
    canceled = []
    run.outstanding = (order, attempt)
    run.env = SimpleNamespace(calendar_dt=clock(JAN5, 9, 6),
                              broker=SimpleNamespace(cancel_order=canceled.append))
    with pytest.raises(BacktestError, match="PLUS_NATIVE_ORDER_EXPIRY_CLOCK_MISMATCH"):
        run.guard_candidate(None)
    assert canceled == []
    run.env.calendar_dt = at
    run.guard_candidate(None)
    assert canceled == [order]
    assert attempt["candidate_guard"] == "FIRST_CANDIDATE_SLIPPAGE_LIMIT"


def test_account_binary_tolerance_preserves_exact_fee_and_rejects_real_discrepancy():
    capital = DEC("1000000000")
    exact_cost = DEC("1.242500003")
    witness = AccountWitness(capital, "FU2603", 10)
    clock_at = clock(JAN5, 9, 31).isoformat()
    base = {"signal_id": "one", "modeled_fill_at": clock_at, "native_trade_id": "1", "quantity": 1, "price": "2485"}
    witness.trade({**base, "position_effect": "OPEN"}, JAN5, DEC(2485), exact_cost)
    witness.trade({**base, "position_effect": "CLOSE_TODAY"}, JAN5, DEC(2485), exact_cost)
    assert witness.cash_basis == capital - 2 * exact_cost
    expected = capital - 2 * exact_cost
    report = raw_money(expected, float(expected), account=True)
    assert DEC(report["binary_delta"]) != 0
    with pytest.raises(BacktestError, match="PLUS_DECIMAL_RECONCILIATION_FAILED"):
        raw_money(expected, float(expected - DEC("0.00002")), account=True)



def test_pinned_offline_future_info_requires_a_verified_dated_profile(monkeypatch):
    monkeypatch.setenv("RQSDK_LICENSE", "placeholder-not-a-license")
    monkeypatch.setattr(native_plus, "preflight", lambda *_, **_options: SimpleNamespace(
        days={JAN5: None}, sessions=(),
    ))
    config = {
        "strategy_id": "newow_trend", "formula_version": NEWOW_TREND_D1_PAGE_V2.trend_band_formula,
        "profile_id": NEWOW_TREND_D1_PAGE_V2.profile_id, "contract": "FU2603", "contract_selection": "physical",
        "rollover_policy": "interrupt", "parameters": {}, "benchmark": "cash",
        "warmup_start": "2025-12-31", "start": "2026-01-05", "end": "2026-01-05",
        "signal_frequency": "5m", "execution_frequency": "1m",
        "initial_capital": "10000", "commission_multiplier": "1", "slippage_ticks": 0, "sample_type": "historical",
    }
    with pytest.raises(BacktestError, match="PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE"):
        native_plus.execute(config, "run", Path("unused"), None, lambda *_: pytest.fail("Unexpected admission"))


def test_native_ambient_decimal_precision_does_not_affect_settlement():
    from decimal import localcontext

    from app.backtest_center.plus_reconcile import money

    run = NativeRun.__new__(NativeRun)
    with localcontext() as vendor_context:
        vendor_context.prec = 10
        amount = DEC("100000.00000000")
        assert money(amount) == amount
        assert run.checked(lambda: DEC(1000000000) + DEC("0.00012345"))() == DEC("1000000000.00012345")
        assert vendor_context.prec == 10


def test_authoritative_input_sessions_skip_night_on_listing_day_only():
    from app.backtest_center.plus_inputs import _input_sessions

    previous = date(2025, 12, 31)
    dates = ((JAN5, previous), (JAN6, JAN5))
    day_only = _sessions(JAN5, previous, session_windows("LC2605"))
    full_session = _sessions(JAN6, JAN5)
    windows = {
        day.isoformat(): [(window.start.isoformat(), window.end.isoformat()) for window in sessions]
        for day, sessions in zip((JAN5, JAN6), (day_only, full_session), strict=True)
    }
    assert _input_sessions(config(), dates, windows) == {JAN5: day_only, JAN6: full_session}
    with pytest.raises(BacktestError, match="BACKTEST_PLUS_CALENDAR_SESSION_MISMATCH"):
        _input_sessions(config(), dates, {JAN5.isoformat(): windows[JAN5.isoformat()]})


@pytest.mark.parametrize(("guarded", "fill_drift"), ((False, False), (True, False), (True, True)))
def test_dated_minimum_orders_close_actual_quantity_and_reconcile_fees(monkeypatch, guarded, fill_drift):
    from contextlib import nullcontext
    import sys

    from app.backtest_center.plus_inputs import MINUTE

    start = clock(JAN5, 9, 6)
    session = Session(JAN5, clock(JAN5, 9), clock(JAN5, 10, 15))
    facts = Day(JAN5, DEC(2800), DEC(2300), DEC(2490), DEC(2485), DEC(2485))
    fills = {start + MINUTE: minute(session, start + MINUTE),
             start + 3 * MINUTE: minute(session, start + 3 * MINUTE, price=DEC(2490))}
    qty = 5
    orders = []

    def send(contract, size, **kwargs):
        orders.append((size, kwargs))
        return SimpleNamespace(datetime=start + (len(orders) - 1) * 2 * MINUTE, trading_datetime=start,
                               order_book_id=contract, order_id=str(len(orders)), quantity=size, frozen_price=2485.0)

    monkeypatch.setitem(sys.modules, "rqalpha", SimpleNamespace(api=SimpleNamespace(buy_open=send, sell_close=send)))
    run = NativeRun.__new__(NativeRun)
    run.config = replace(config(), minimum_order_size=True, initial_capital=DEC(1_000_000))
    run.packet = SimpleNamespace(minutes=fills, days={JAN5: facts})
    run.contract = "FU2603"
    run.limit_orders = False
    run.ao_dated_orders = False
    run.costs = SimpleNamespace(minimum_market_bounds={JAN5: (qty, 1, 100)})
    run.gross_opening_budget = {JAN5: (5, 50)} if guarded else None
    run.witness = AccountWitness(DEC(1_000_000), run.contract, 10)
    run.board = SimpleNamespace(freeze=lambda *_: nullcontext())
    position = SimpleNamespace(quantity=qty, today_quantity=qty)
    run.env = SimpleNamespace(trading_dt=start, get_account=lambda _: SimpleNamespace(get_positions=lambda: [position]))
    run.rates = {JAN5: {"scheme": "BY_VOLUME", "OPEN": DEC(2), "CLOSE_TODAY": DEC(3)}}
    run.multiplier = 10
    run.expiry = JAN6
    run.fills, run.markers, run.fills_hash = [], [], "test"
    payload = SimpleNamespace(bar=SimpleNamespace(bar=SimpleNamespace(close=DEC(2485), trading_day=JAN5)))
    for i, action in enumerate((ActionKind.BUILD, ActionKind.CLEAR)):
        submit_at = start + 2 * i * MINUTE
        attempt = {"action": action.value, "signal_id": str(i), "trading_day": JAN5.isoformat()}
        run.outstanding = None
        run.submit(action, payload, submit_at, attempt)
        assert attempt["order_quantity"] == qty
        if guarded and action is ActionKind.BUILD:
            assert attempt["gross_opened_lots_at_submit"] == 0
        stamp = submit_at + MINUTE
        fee = 15.0 if i else 10.0
        trade = SimpleNamespace(datetime=stamp, trading_datetime=stamp, exec_id=i, order_id=str(i + 1),
                                order_book_id=run.contract, last_price=float(fills[stamp].open),
                                last_quantity=qty, position_direction=SimpleNamespace(name="LONG"),
                                position_effect=SimpleNamespace(name="CLOSE_TODAY" if i else "OPEN"),
                                side=SimpleNamespace(name="SELL" if i else "BUY"),
                                close_today_amount=qty if i else 0, transaction_cost=fee, commission=fee, tax=0.0)
        if fill_drift:
            run.fills.append({"trading_day": JAN5.isoformat(), "contract": run.contract,
                              "position_effect": "OPEN", "quantity": 50})
            with pytest.raises(BacktestError, match="PLUS_NATIVE_DAILY_OPENING_BUDGET_MISMATCH"):
                run.fill(SimpleNamespace(trade=trade))
            assert run.witness.open_fill is None
            return
        run.fill(SimpleNamespace(trade=trade))
    assert orders == [(qty, {}), (qty, {"close_today": True})]
    assert [row["quantity"] for row in run.fills] == [qty, qty]
    assert run.witness.trades[0]["net_pnl"] == "225.00000000"


def test_ps_gross_opening_guard_counts_shared_fills_and_blocks_over_cap(monkeypatch):
    from contextlib import nullcontext
    import sys

    from app.backtest_center.rollover_native import _Leg

    orders = []
    run = _Leg.__new__(_Leg)
    run.contract = "PS2605"
    run.packet = SimpleNamespace(days={JAN5: None, JAN6: None})
    run.config = replace(config(), minimum_order_size=True)
    run.costs = SimpleNamespace(minimum_market_bounds={day: (10, 1, 1000) for day in (JAN5, JAN6)})
    run.witness = SimpleNamespace(open_fill=None)
    run.limit_orders = False
    run.ao_dated_orders = False
    run.gross_opening_budget = {day: (12, 50) for day in (JAN5, JAN6)}
    run.board = SimpleNamespace(freeze=lambda *_: nullcontext())
    run.fills = []
    run.manager = SimpleNamespace(fills=[
        {"trading_day": JAN5.isoformat(), "contract": contract, "quantity": quantity, "position_effect": effect}
        for contract, quantity, effect in (
            ("PS2605", 40, "OPEN"), ("PS2605", 40, "CLOSE"), ("PS2601", 50, "OPEN"),
        )
    ])
    run.outstanding = None

    def buy_open(contract, size):
        orders.append((contract, size))
        opening = run.env.trading_dt
        return SimpleNamespace(datetime=opening, trading_datetime=opening, order_book_id=contract, quantity=size,
                               order_id=str(len(orders)), frozen_price=2485.0)

    monkeypatch.setitem(sys.modules, "rqalpha", SimpleNamespace(api=SimpleNamespace(buy_open=buy_open)))

    def submit(day):
        opening = clock(day, 9, 31)
        run.env = SimpleNamespace(trading_dt=opening)
        payload = SimpleNamespace(bar=SimpleNamespace(bar=SimpleNamespace(close=DEC(2485), trading_day=day)))
        attempt = {}
        NativeRun.submit(run, ActionKind.BUILD, payload, opening, attempt)
        return attempt

    at_cap = submit(JAN5)
    assert at_cap["gross_opened_lots_at_submit"] == 40
    assert at_cap["native_order_id"] == "1"
    with pytest.raises(BacktestError, match="PLUS_DAILY_OPENING_BUDGET_STATE_INVALID"):
        submit(JAN5)
    run.outstanding = None   # First candidate expired without any additional fill.
    assert submit(JAN5)["native_order_id"] == "2"

    run.outstanding = None
    run.manager.fills.extend([
        {"trading_day": JAN5.isoformat(), "contract": "PS2605", "quantity": 10, "position_effect": effect}
        for effect in ("OPEN", "CLOSE_TODAY")
    ])
    rejected = submit(JAN5)
    assert rejected["gross_opened_lots_at_submit"] == 50
    assert rejected["reason"] == "DATED_GROSS_DAILY_OPENING_LIMIT"
    assert "native_order_id" not in rejected
    assert len(orders) == 2

    resumed = submit(JAN6)
    assert resumed["gross_opened_lots_at_submit"] == 0
    assert resumed["native_order_id"] == "3"

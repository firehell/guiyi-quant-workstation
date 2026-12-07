from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.backtest_center import selection
from app.backtest_center.contracts import BacktestSelection
from app.backtest_center.errors import BacktestError
from app.backtest_center.native_plus import NativeRun, _input_identity, _published_payload
from app.backtest_center.native_signal_bars import PUBLISHED_JOINT_WARMUP_POLICY, PublishedSignalBar, execution_days
from app.backtest_center.plus_inputs import Day, Minute, NativeConfig, Session, SHANGHAI
from app.backtest_center.rollover_native import NativeRollover
from app.market_data.domain import CanonicalBar, canonical_bar_source_sha256
from guiyi_quant.newow.product_contracts import ActionKind, MainState


FIRST = date(2026, 11, 26)
NEXT = date(2026, 11, 27)
PRICE = Decimal("2000")


def close(day):
    return datetime.combine(day, time(15), SHANGHAI)


def published_bar(sessions):
    last = sessions[-1]
    volume = sum(len(tuple(s.minute_ends())) for s in sessions)
    canonical = CanonicalBar(last.end, last.day, PRICE, PRICE, PRICE, PRICE, Decimal(volume), None, Decimal(3))
    return PublishedSignalBar(
        canonical, canonical.bar_end + timedelta(minutes=1), "a" * 64, "b" * 64, "c" * 64,
        canonical_bar_source_sha256(canonical), (last.day,),
    )


def test_same_receipt_warmup_is_ineligible_until_the_first_evaluation_signal_is_due():
    prior = Session(FIRST, close(FIRST) - timedelta(minutes=2), close(FIRST))
    evaluation = Session(NEXT, close(NEXT) - timedelta(minutes=2), close(NEXT))
    sessions = (prior, evaluation)
    evaluated = published_bar((evaluation,))
    prefix = replace(published_bar((prior,)), available_at=evaluated.available_at,
                     proof_scope=PUBLISHED_JOINT_WARMUP_POLICY)
    config = NativeConfig(
        "FU2701", FIRST, NEXT, NEXT, Decimal("100000"), Decimal(1), 0, "historical",
        signal_frequency="1d", signal_publications=(prefix.proof(), evaluated.proof()),
    )
    minutes = {at: Minute(at, session, PRICE, PRICE, PRICE, PRICE, 1, PRICE, 3)
               for session in sessions for at in session.minute_ends()}
    packet = SimpleNamespace(sessions=sessions, days={FIRST: None, NEXT: None}, minutes=minutes,
                             dataset_revision="revision", slice_hash="input")
    run = NativeRun(packet, config, "run", lambda *_: None, None, None)
    assert run.engine_start == NEXT
    assert run.execution_days == (NEXT,)
    assert tuple(run.visited) == tuple(evaluation.minute_ends())
    run.owner = "owner"
    run.witness = SimpleNamespace(open_fill=None)
    seen = []
    decision = SimpleNamespace(state=MainState.FLAT, main_action=None)

    def advance(state, payload, *, account_as_of, **_):
        raw = payload.bar.bar
        seen.append((raw.trading_day, raw.observation_eligible, payload.available_at, account_as_of))
        return state, decision

    run.strategy = SimpleNamespace(advance=advance)
    run.pending = _published_payload(evaluated, evaluation, "revision", config, run.owner)
    run.advance(evaluated.available_at - timedelta(microseconds=1), trading=False)
    assert not seen and not run.bars and not run.attempts
    run.advance(evaluated.available_at, trading=False)
    assert seen == [(FIRST, False, evaluated.available_at, prior.start),
                    (NEXT, True, evaluated.available_at, evaluation.start)]
    assert [bar["trading_day"] for bar in run.bars] == [NEXT.isoformat()]
    assert not run.attempts


@pytest.mark.parametrize("frequency", ["1d", "1w"])
def test_published_cost_scope_preserves_the_outgoing_close_day_and_input_identity(frequency):
    switch = NEXT + timedelta(days=3)
    packet = SimpleNamespace(days=dict.fromkeys((FIRST, NEXT, switch)), slice_hash="same physical input")
    config = NativeConfig("FU2701", FIRST, NEXT, switch, Decimal("100000"), Decimal(1), 0, "historical",
                          signal_frequency=frequency)

    assert execution_days(config, packet) == (NEXT, switch)
    assert execution_days(replace(config, signal_frequency="5m"), packet) == (FIRST, NEXT, switch)
    full = SimpleNamespace(rows_sha256="same source", rows=packet.days)
    scoped = SimpleNamespace(rows_sha256=full.rows_sha256, rows=dict.fromkeys((NEXT, switch)))
    proofs = ({"receipt": "same receipt"},)
    assert _input_identity(packet, full, proofs) != _input_identity(packet, scoped, proofs)


@pytest.mark.parametrize("rollover", [False, True], ids=["single-contract", "rollover-leg"])
def test_published_signal_due_during_settlement_waits_for_native_order_callback(rollover):
    day_session = Session(FIRST, close(FIRST) - timedelta(minutes=3), close(FIRST))
    night = Session(NEXT, close(FIRST) + timedelta(hours=6), close(FIRST) + timedelta(hours=6, minutes=3))
    next_day_session = Session(NEXT, close(NEXT) - timedelta(minutes=3), close(NEXT))
    source, target = published_bar((day_session,)), published_bar((night, next_day_session))
    config = NativeConfig(
        "FU2701", FIRST - timedelta(days=3), FIRST, NEXT, Decimal("100000"), Decimal(1), 0, "historical",
        signal_frequency="1d", signal_publications=(source.proof(), target.proof()),
    )
    sessions = (day_session, night, next_day_session)
    minutes = {at: Minute(at, session, PRICE, PRICE, PRICE, PRICE, 1, PRICE, 3)
               for session in sessions for at in session.minute_ends()}
    days = {day: Day(day, PRICE + 10, PRICE - 10, PRICE, PRICE, PRICE) for day in (FIRST, NEXT)}
    packet = SimpleNamespace(sessions=sessions, days=days, minutes=minutes, dataset_revision="revision", slice_hash="input")
    run = NativeRun(packet, config, "run", lambda *_: None, None, None)
    run.owner = "owner"
    pending = _published_payload(source, day_session, "revision", config, run.owner)
    run.pending_publications.append(pending)
    run.env = SimpleNamespace(calendar_dt=close(FIRST) + timedelta(minutes=2),
                              trading_dt=close(FIRST), get_account=lambda _: object())
    run.witness = SimpleNamespace(open_fill=None, account=lambda *_a, **_k: ({}, None))
    run.expiry = NEXT + timedelta(days=30)
    run.rates = {FIRST: {"margin": Decimal("0.1")}}
    run.instrument = object()
    run.cost_data_source = SimpleNamespace(begin_settlement=lambda *_: None)
    decision = SimpleNamespace(state=MainState.BUILD, main_action=ActionKind.BUILD, reason="BUILD",
                               decision_id="decision", input_ref="input", formula_versions=(),
                               profiles=(), execution_candidate=True)
    run.strategy = SimpleNamespace(advance=lambda state, *_a, **_k: (state, decision))
    submitted = []
    run.submit = lambda action, payload, at, evidence: submitted.append(
        (action, payload, at, evidence["execution_trading_day"]),
    )

    if rollover:
        manager = object.__new__(NativeRollover)
        manager.active, manager.legs, manager.days, manager.reporting = 0, [run], {}, None
        manager.env, manager.config = run.env, config
        manager.router = SimpleNamespace(routes={run.contract: run.cost_data_source})
        manager.pre_settlement(None)
    else:
        run.pre_settlement(None)

    assert tuple(run.pending_publications) == (pending,)
    assert run.pending is None
    assert run.awaiting_submission is None
    assert not submitted
    opening = night.start + timedelta(minutes=1)
    run.env.calendar_dt, run.env.trading_dt = opening, close(NEXT)
    run.visited = iter((opening,))
    native_bar = SimpleNamespace(datetime=opening, open=PRICE, high=PRICE, low=PRICE, close=PRICE, volume=1)
    run.handle_bar(None, {run.contract: native_bar})
    assert submitted == [(ActionKind.BUILD, pending, opening, NEXT.isoformat())]
    assert not run.pending_publications
    assert run.pending is None and run.awaiting_submission is None


@pytest.mark.parametrize(("earlier_action", "later_action", "position", "later_reason"), [
    (ActionKind.BUILD, ActionKind.CLEAR, None, "NO_CONFIRMED_POSITION"),
    (ActionKind.CLEAR, ActionKind.BUILD, object(), "POSITION_ALREADY_LONG"),
])
def test_late_opposing_signal_cannot_submit_the_old_action(earlier_action, later_action, position, later_reason):
    last_day = NEXT + timedelta(days=3)
    sessions = tuple(Session(day, close(day) - timedelta(minutes=3), close(day))
                     for day in (FIRST, NEXT, last_day))
    first, second, last = sessions
    earlier = replace(published_bar((first,)), available_at=second.end + timedelta(minutes=1))
    later = replace(published_bar((second,)), available_at=second.end + timedelta(minutes=2))
    final = published_bar((last,))
    minutes = {at: Minute(at, session, PRICE, PRICE, PRICE, PRICE, 1, PRICE, 3)
               for session in sessions for at in session.minute_ends()}
    packet = SimpleNamespace(sessions=sessions, days=dict.fromkeys(s.day for s in sessions), minutes=minutes,
                             dataset_revision="revision", slice_hash="input")
    config = NativeConfig(
        "FU2701", FIRST - timedelta(days=3), FIRST, last_day, Decimal("100000"), Decimal(1), 0, "historical",
        signal_frequency="1d", signal_publications=(earlier.proof(), later.proof(), final.proof()),
    )
    run = NativeRun(packet, config, "run", lambda *_: None, None, None)
    run.owner = "owner"
    run.witness = SimpleNamespace(open_fill=position)
    run.pending_publications.extend((
        _published_payload(earlier, first, "revision", config, run.owner),
        _published_payload(later, second, "revision", config, run.owner),
    ))
    decisions = iter((
        SimpleNamespace(state=MainState.BUILD, main_action=earlier_action, reason=earlier_action.value,
                        decision_id="earlier", input_ref="input", formula_versions=(), profiles=(), execution_candidate=True),
        SimpleNamespace(state=MainState.BUILD, main_action=later_action, reason=later_reason,
                        decision_id="later", input_ref="input", formula_versions=(), profiles=(), execution_candidate=False),
    ))
    run.strategy = SimpleNamespace(advance=lambda state, *_args, **_kwargs: (state, next(decisions)))
    with pytest.raises(BacktestError, match="PLUS_SIGNAL_PUBLICATION_EXECUTION_CONFLICT"):
        run.advance_publications(last.start + timedelta(minutes=1))
    assert [attempt["signal_id"] for attempt in run.attempts] == ["earlier", "later"]
    assert not run.fills


def test_published_future_intent_survives_settlement_but_live_or_overdue_orders_fail():
    run = object.__new__(NativeRun)
    run.publication_signals = True
    run.ao_dated_orders = False
    run.outstanding = None
    clock = close(FIRST)
    queued = (ActionKind.BUILD, object(), clock + timedelta(hours=6, minutes=1), {})
    run.awaiting_submission = queued
    run.settle_signal_clock(clock)
    assert run.awaiting_submission == queued

    with pytest.raises(BacktestError, match="PLUS_SETTLEMENT_WITH_LIVE_ORDER"):
        run.settle_signal_clock(queued[2])

    run.outstanding = object()
    with pytest.raises(BacktestError, match="PLUS_SETTLEMENT_WITH_LIVE_ORDER"):
        run.settle_signal_clock(clock)


def weekly_plan(monkeypatch, *, second_closed: bool, rollover: bool, stop_before_close=False, listed_date=None):
    monday = date(2026, 1, 5)
    friday = monday + timedelta(days=4)
    previous_friday = monday - timedelta(days=3)
    end = friday - timedelta(days=1) if stop_before_close else friday
    body = BacktestSelection(product="fu", strategy_id="newow_trend", signal_frequency="1w", start=monday, end=end)

    def session_windows(*, symbol, trading_day):
        at = datetime.combine(trading_day, time(9), UTC)
        return (SimpleNamespace(start=at, end=at+timedelta(hours=5)),)

    market = SimpleNamespace(
        calendar_day_facts=lambda *, symbol, since, through: tuple(
            (since + timedelta(days=i), True) for i in range((through - since).days + 1)
        ),
        calendar_week_facts=lambda *, symbol, week_monday: tuple(
            (week_monday + timedelta(days=i), i < 5) for i in range(7)
        ),
        contract_lifecycle_start=lambda **_: listed_date or previous_friday,
        session_windows=session_windows,
    )
    rows = {monday + timedelta(days=i): "FU2604" if rollover and i else "FU2603"
            for i in range((end - monday).days + 1)}

    def rank(day, at):
        window, = session_windows(symbol="fu", trading_day=day)
        return (selection.Rank1Publication(rows[day], "a" * 64, at - timedelta(minutes=5),
                                           ((window.start.isoformat(), window.end.isoformat()),)),)

    def received(_market, *, through, **_unused):
        assert not stop_before_close, "a clipped week should be rejected before checking historical receipts"
        assert listed_date is None or listed_date <= previous_friday, "unlisted warmup must be rejected first"
        days = [previous_friday, friday] if second_closed and through == friday else [previous_friday]
        return tuple({"bar": {"trading_day": day.isoformat()}} for day in days)

    monkeypatch.setattr(selection, "_warmup_start", lambda *_a: previous_friday)
    monkeypatch.setattr(selection, "read_signal_publications", received)
    return selection.resolve_selection(body, market, rows.items(), rank)


def test_weekly_preflight_reports_when_physical_warmup_predates_listing(monkeypatch):
    with pytest.raises(selection.SelectionBlocked, match="BACKTEST_PHYSICAL_WARMUP_BEFORE_LISTING") as error:
        weekly_plan(monkeypatch, second_closed=True, rollover=False, listed_date=date(2026, 1, 5))
    assert error.value.trading_day == date(2026, 1, 2)
    assert error.value.contract == "FU2603"


@pytest.mark.parametrize("rollover", [False, True])
def test_weekly_selection_with_only_warmup_is_blocked(monkeypatch, rollover):
    with pytest.raises(selection.SelectionBlocked, match="BACKTEST_WEEKLY_NO_CLOSED_PERIOD") as error:
        weekly_plan(monkeypatch, second_closed=False, rollover=rollover)
    assert error.value.trading_day == date(2026, 1, 9)
    assert error.value.contract == ("FU2604" if rollover else "FU2603")


def test_weekly_rollover_accepts_if_one_segment_has_a_completed_evaluation_week(monkeypatch):
    plan = weekly_plan(monkeypatch, second_closed=True, rollover=True)
    assert len(plan.signal_publications[0]) == 1
    assert len(plan.signal_publications[1]) == 2


def test_weekly_selection_rejects_an_open_week_before_fetching_receipts(monkeypatch):
    with pytest.raises(selection.SelectionBlocked, match="BACKTEST_WEEKLY_NO_CLOSED_PERIOD") as error:
        weekly_plan(monkeypatch, second_closed=False, rollover=False, stop_before_close=True)
    assert error.value.trading_day == date(2026, 1, 8)
    assert error.value.contract == "FU2603"

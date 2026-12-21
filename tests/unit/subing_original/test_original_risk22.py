from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_capital16 as capital
from guiyi_quant import subing_original_risk22 as risk
from guiyi_quant.subing_original_discipline import SessionProof
from guiyi_quant.subing_original_risk17 import ClosedRound, ReconciledFunding
from guiyi_quant.subing_original_sizing import RiskBudget
from tests.unit.subing_original.test_account import minute


NOW = datetime(2025, 12, 16, 2, 0, tzinfo=UTC)
BEFORE = NOW - timedelta(minutes=1)
NEXT_DAY = datetime(2025, 12, 16, 13, 30, tzinfo=UTC)


def sizing():
    facts = replace(minute(1).execution.facts, trading_day=NOW.date(), tick_size=D('0.5'))
    clock = SessionProof(NOW.date(), NOW-timedelta(hours=1), NOW+timedelta(hours=1), BEFORE, 'session')
    return dict(at=NOW, entry=capital.EntryPrice('JM2605', NOW.date(), '15m', 'SHORT', D(100), NOW, 'quote'),
                average=risk.Average('JM2605', '15m', NOW.date(), NOW, NOW, D(100), 'ma', 'EMA21'),
                completion=risk.Completion('JM2605', '15m', NOW, NOW, clock),
                execution=capital.ExecutionReceipt(facts, BEFORE, 2, 20, 'bounds'),
                costs=capital.KnownCosts(1, 2, BEFORE, 'costs'),
                account_id='account', ledger_source='ledger',
                budget=RiskBudget(D(10000), NOW.date(), BEFORE, 'trade budget'),
                funding=ReconciledFunding('account', 'ledger', capital.MarginRoom(D(10000), NOW.date(), NOW, 'room')))


def test_p6_directional_protection_and_exact_quantity_without_extra_fixed_budget():
    evidence = sizing()
    view = risk.review_sizing(**evidence)
    assert (view.status, view.target_lots, view.formula_price) == ('P6_RISK_AND_MARGIN_REVIEWED', 8, D(115))
    assert view.target_loss == view.loss_per_lot * 8
    assert view.loss_per_lot > D('16.5') * evidence['execution'].facts.multiplier
    long = risk.review_sizing(**(evidence | {'entry': replace(evidence['entry'], side='LONG')}))
    assert long.status == 'P6_RISK_AND_MARGIN_REVIEWED' and long.formula_price == D(85)
    assert long.target_lots == 8 and long.target_loss >= D(16.5) * evidence['execution'].facts.multiplier * 8
    without_budget = risk.review_sizing(**(evidence | {'budget': None}))
    assert without_budget.status == 'P6_RISK_AND_MARGIN_REVIEWED' and without_budget.target_loss == view.target_loss
    estimated = risk.review_sizing(**(evidence | {'budget': None, 'funding': None}))
    assert estimated.status == 'P6_RISK_ESTIMATED' and estimated.target_lots == 8


def test_p6_never_rounds_trigger_shrinks_quantity_or_licenses_cross_account_funds():
    evidence = sizing()
    average = replace(evidence['average'], price=D('100.001'))
    short = risk.review_sizing(**(evidence | {'average': average}))
    long = risk.review_sizing(**(evidence | {'average': average, 'entry': replace(evidence['entry'], side='LONG')}))
    assert (short.formula_price, short.execution_protection, short.exit_with_slippage) == (D('115.001'), D('115.5'), D('116.5'))
    assert (long.formula_price, long.execution_protection, long.exit_with_slippage) == (D('85.001'), D('85'), D('84'))
    changes = (
        ({'entry': replace(evidence['entry'], price=D('100.001'))}, 'WAIT_TICK_OR_DAILY_LIMIT_EVIDENCE'),
        ({'average': replace(evidence['average'], known_at=NOW + timedelta(microseconds=1))}, 'WAIT_CURRENT_AVERAGE'),
        ({'average': replace(evidence['average'], formula='SMA21')}, 'WAIT_CURRENT_AVERAGE'),
        ({'execution': replace(evidence['execution'], minimum_order=None)}, 'WAIT_VERIFIED_MINIMUM_ORDER'),
        ({'execution': replace(evidence['execution'], maximum_order=7)}, 'REJECT_TARGET_ABOVE_MAXIMUM'),
        ({'budget': replace(evidence['budget'], amount=D(1))}, 'REJECT_P6_TARGET_EXCEEDS_P1_OR_FUNDS'),
        ({'funding': replace(evidence['funding'], account_id='somebody-else')}, 'WAIT_AVAILABLE_MARGIN'),
    )
    for fields, status in changes:
        result = risk.review_sizing(**(evidence | fields))
        assert result.status == status
        assert result.target_lots in (None, 8)


def test_sizing_rejects_stale_same_day_ma_even_when_restamped_as_expected():
    evidence = sizing()
    completion = evidence['completion']
    for minutes in (15, 240):
        stale = NOW-timedelta(minutes=minutes)
        proof = replace(completion, expected_end=stale,
                        session=replace(completion.session, start=NOW-timedelta(hours=6)))
        average = replace(evidence['average'], bar_end=stale)
        assert risk.review_sizing(**(evidence | {'average': average, 'completion': proof})).status == 'WAIT_CURRENT_AVERAGE'


def frame(at=NOW, *, day=None, basis=risk.FLOATING, cap=D(100), **changes):
    day = day or at.date()
    limit = risk.DailyLimit('account', day, cap, basis, BEFORE, 'supplied-risk-limit') if cap is not None else None
    return replace(risk.Frame('account', 'ledger', at, day, (), (), (), D(0), D(1000), D(1000),
                              limit=limit, rounds_complete=True), **changes)


def closed(at, day, number, *, contract='JM2605', gross=D(-1), fees=D(1)):
    return ClosedRound(f'round-{number}', contract, '15m', 4, (f'entry-{number}', f'close-{number}'), at, day, gross, fees)


def opportunity(at, day):
    session = SessionProof(day, at - timedelta(minutes=30), at + timedelta(minutes=30), BEFORE, 'calendar')
    return risk.Opportunity('JM2605', day, at, at, 'fresh-independent-setup', True,
                            risk.Completion('JM2605', '15m', at, at, session))


def test_daily_clear_all_keeps_other_product_positions_and_pending_opens_until_proven_flat():
    holdings = (('JM2605', 'LONG', 4), ('SA605', 'SHORT', 2))
    event = frame(floating=D(-100), positions=holdings, pending_opens=(('open-SA', 'SA605'),))
    state, result = risk.advance(risk.State('account', 'ledger'), event)
    assert (result.daily, result.clear_positions, result.pending_open_ids) == (
        'ACCOUNT_CLEAR_REQUIRED', holdings, ('open-SA',))
    assert risk.advance(state, event) == (state, result)
    last = frame(NEXT_DAY, day=NOW.date()+timedelta(days=1), positions=None, pending_opens=None, pending_exits=None)
    state, result = risk.advance(state, last)
    assert state.clear_required and result.daily == 'ACCOUNT_CLEAR_REQUIRED'
    state, result = risk.advance(state, replace(last, at=last.at+timedelta(seconds=1),
                                                positions=(), pending_opens=(), pending_exits=()))
    assert not state.clear_required and result.daily == 'RECHECK_DAILY_RISK'


def test_daily_basis_needs_externally_supplied_threshold_and_fixed_equity_base():
    initial = risk.State('account', 'ledger')
    _, unknown = risk.advance(initial, frame(cap=None, floating=D(-10000)))
    assert unknown.daily == 'WAIT_DAILY_LOSS_EVIDENCE' and unknown.daily_loss is None
    at = NOW + timedelta(minutes=1)
    state, earlier = risk.advance(initial, frame(basis=risk.EQUITY, floating=D(-110), equity=D(950)))
    assert earlier.daily == 'RECHECK_DAILY_RISK' and earlier.daily_loss == 50
    with pytest.raises(ValueError, match='BASIS_DRIFT'):
        risk.advance(state, frame(at, basis=risk.EQUITY, day_start=D(980)))
    with pytest.raises(ValueError, match='BASIS_DRIFT'):
        risk.advance(state, frame(at, basis=risk.FLOATING))


def test_daily_five_percent_requires_fixed_day_start_equity_and_only_floating_loss():
    initial = risk.State('account', 'ledger')
    cap = risk.DayStartEquity('account', NOW.date(), D(2000), BEFORE, 'book')
    positions = (('JM2605', 'LONG', 4),)
    event = frame(cap=None, limit=cap, day_start=D(2000), floating=D('-99.99'), equity=D(800), positions=positions)
    state, near = risk.advance(initial, event)
    _, equal = risk.advance(initial, replace(event, floating=D(-100)))
    assert near.daily == 'RECHECK_DAILY_RISK' and equal.daily == 'ACCOUNT_CLEAR_REQUIRED'
    assert equal.daily_loss == D(100) and equal.clear_positions == positions
    with pytest.raises(ValueError, match='DAY_START_EQUITY_IDENTITY'):
        risk.advance(initial, replace(event, limit=replace(cap, known_at=NOW+timedelta(minutes=1))))
    with pytest.raises(ValueError, match='BASIS_DRIFT'):
        risk.advance(state, replace(event, at=NOW+timedelta(minutes=1), day_start=D(1900),
                                    limit=replace(cap, equity=D(1900))))


def test_product_streak_is_separate_and_next_exchange_day_needs_fresh_qualified_opportunity():
    state = risk.State('account', 'ledger', risk.NET)
    for n in range(1, 4):
        at = NOW + timedelta(minutes=n)
        rows = [closed(at, NOW.date(), n)]
        if n == 2:
            rows.append(closed(at, NOW.date(), 20, contract='SA605', gross=D(2)))
        event = frame(at, closed_rounds=tuple(rows), opportunity=opportunity(at, NOW.date()))
        state, result = risk.advance(state, event)
    assert result.product == 'PRODUCT_PAUSED'
    assert state.halted_products == (('jm', NOW.date()),) and state.counters == (('jm', 3), ('sa', 0))
    at = NOW + timedelta(minutes=4)
    state, same_day = risk.advance(state, frame(at, opportunity=opportunity(at, NOW.date())))
    assert same_day.product == 'PRODUCT_PAUSED'
    day = NOW.date() + timedelta(days=1)
    stale = replace(opportunity(NEXT_DAY, day), bar_end=NOW)
    state, no_recovery = risk.advance(state, frame(NEXT_DAY, day=day, opportunity=stale))
    assert no_recovery.product == 'PRODUCT_PAUSED'
    later = NEXT_DAY + timedelta(minutes=9)
    fresh = opportunity(later, day)
    closed_session = replace(fresh.completion.session, end=NEXT_DAY)
    expired = replace(fresh, bar_end=NEXT_DAY, completion=replace(fresh.completion, session=closed_session,
                                                               expected_end=NEXT_DAY))
    state, no_recovery = risk.advance(state, frame(later, day=day, opportunity=expired))
    assert no_recovery.product == 'PRODUCT_PAUSED'
    later += timedelta(minutes=1)
    state, review = risk.advance(state, frame(later, day=day, opportunity=opportunity(later, day),
                                             pending_opens=(('foreign-product-order', 'SA605'),)))
    assert review.recovery_product == 'jm' and review.product == 'REVIEW_RECOVERY_OPPORTUNITY'
    assert not state.halted_products and state.counters == (('jm', 0), ('sa', 0))


def test_streak_keeps_profit_break_unknown_scope_missing_rounds_and_duplicate_fills_separate():
    state = risk.State('account', 'ledger', risk.NET)
    for number, gross in enumerate((D(-1), D(1), D(-1))):
        at = NOW + timedelta(minutes=number)
        state, _ = risk.advance(state, frame(at, closed_rounds=(closed(at, NOW.date(), number, gross=gross),)))
    assert state.counters == (('jm', 1),)
    at = NOW + timedelta(minutes=4)
    row = closed(at, at.date(), 9)
    with pytest.raises(ValueError, match='ROUND_IDENTITY_OR_CLOCK'):
        risk.advance(state, frame(at, closed_rounds=(replace(row, fill_ids=('entry-0', 'close-9')),)))
    state, _ = risk.advance(state, frame(at, rounds_complete=False))
    at += timedelta(minutes=1)
    state, unresolved = risk.advance(state, frame(at, closed_rounds=(closed(at, at.date(), 10),)))
    assert unresolved.product == 'WAIT_ROUND_LOSS_BASIS' and state.counters == (('jm', 1),)

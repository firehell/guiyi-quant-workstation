from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy, SubmitOpenings, replay_account
from guiyi_quant.subing_original_admission import (
    COMPARISON_BASIS, AdmissionOpportunity, evaluate_admission, submit_admissions,
)
from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts
from guiyi_quant.subing_original_priority_v2 import HigherDirection, ReviewedOrder
from guiyi_quant.subing_original_sizing import RiskBudget, TechnicalStop, plan_position
from tests.unit.subing_original.test_account import minute


TICK = timedelta(microseconds=1)


def opportunity(mark, *, name, quantity, closeness='0.0008', volume='1.25', side='LONG', support=True):
    bar, facts = mark.execution.bar, mark.execution.facts
    at = bar.bar_end
    scope = ChartScope(bar.product, '15m', side)
    height = D(closeness) * bar.close * (1 if side == 'LONG' else -1)
    ratio = D(volume)
    frame = CrossChartFacts(scope, bar.physical_contract, at, at, f'{name}:chart', f'{name}:previous', height,
                            bar.close, height / bar.close, ratio, 'HIGHER', None)
    earlier = at - timedelta(hours=1)
    upper = HigherDirection(bar.physical_contract, '60m', earlier, earlier, f'{name}:upper',
                            ('UP' if side == 'LONG' else 'DOWN') if support else 'NEUTRAL')
    stop = TechnicalStop(bar.physical_contract, '15m', side, bar.close + (-2 if side == 'LONG' else 2),
                         at, at, f'{name}:stop')
    plan = plan_position(contract=bar.physical_contract, frequency='15m', side=side, trading_day=bar.trading_day,
                         decision_at=at + TICK, entry_reference=bar.close, multiplier=facts.multiplier,
                         budget=RiskBudget(D(5000), bar.trading_day, earlier, f'{name}:budget'), stop=stop)
    request = OpenRequest(name, bar.product, bar.physical_contract, side, quantity, at + TICK, stop.price, name)
    return AdmissionOpportunity(request, frame, plan, upper)


def market(number=1):
    return minute(number, product='rb', contract='RB2605'), minute(number, product='fg', contract='FG2605')


def setup(*, cash='850', day_limit='20000', sides=('LONG', 'LONG')):
    account = OriginalAccount('case', ResearchPolicy(('fg', 'rb'), initial_cash=D(cash), day_loss_limit=D(day_limit)))
    near_mark, far_mark = market()
    account.apply(MinuteBatch((near_mark, far_mark)))
    near = opportunity(near_mark, name='near', quantity=4, side=sides[0])
    far = opportunity(far_mark, name='far', quantity=2, closeness='0.0016', volume='2.00', side=sides[1])
    as_of = near.request.confirmed_at
    order = ReviewedOrder(('near', 'far'), as_of, 'scope-matched-fixture-scale', COMPARISON_BASIS)
    return account, near, far, as_of, order


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize(('cash', 'day_limit', 'expected', 'rejection'), [
    ('850', '20000', 'near', 'SHARED_MARGIN_LIMIT'),
    ('500', '20000', 'far', 'SHARED_MARGIN_LIMIT'),
    ('1000', '120', 'far', 'SHARED_RISK_LIMIT'),
])
def test_shared_competition_uses_reviewed_order_and_skips_only_the_fixed_plan(reverse, cash, day_limit, expected, rejection):
    account, near, far, as_of, order = setup(cash=cash, day_limit=day_limit)
    candidates = (far, near) if reverse else (near, far)
    before = account.tape
    decisions = evaluate_admission(account, candidates, as_of=as_of, reviewed_order=order)
    assert account.tape == before and not account.pending_opens
    assert [row.request.decision_id for row in decisions] == ['near', 'far']
    assert [(row.request.decision_id, row.reason) for row in decisions if row.status == 'SKIP_INSUFFICIENT_FUNDS'] == [
        ('far' if expected == 'near' else 'near', rejection),
    ]
    assert all(row.comparison_evidence_id == order.source_identity for row in decisions)
    assert submit_admissions(account, candidates, as_of=as_of, reviewed_order=order) == decisions
    accepted = near.request if expected == 'near' else far.request
    assert account.tape[-1] == SubmitOpenings(as_of, (accepted,))
    assert not account.fills
    account.apply(MinuteBatch(market(2)))
    assert [(fill.contract, fill.quantity) for fill in account.fills] == [(accepted.contract, accepted.quantity)]
    assert replay_account(account.run_id, account.policy, account.tape).fills == account.fills


def test_single_candidate_needs_no_peer_scale_and_preserves_request_and_tape():
    account, near, _, as_of, _ = setup()
    near = replace(near, higher=None)
    old = replay_account(account.run_id, account.policy, account.tape)
    old.apply(SubmitOpenings(as_of, (near.request,)))
    decision, = submit_admissions(account, (near,), as_of=as_of)
    assert (decision.status, decision.request, decision.comparison_evidence_id) == ('ADMITTED', near.request, None)
    assert (account.tape, account.order_events, account.pending_opens) == (old.tape, old.order_events, old.pending_opens)
    repeated, = submit_admissions(account, (near,), as_of=as_of)
    assert repeated.status == 'ALREADY_SUBMITTED' and account.tape == old.tape
    taken, = submit_admissions(account, (replace(near, request=replace(near.request, quantity=1)),), as_of=as_of)
    assert taken.reason == 'ORDER_IDENTITY_CONFLICT' and account.tape == old.tape


def test_two_fitting_orders_enter_as_separate_commands_in_proven_priority():
    account, near, far, as_of, order = setup(cash='1000')
    rows = submit_admissions(account, (far, near), as_of=as_of, reviewed_order=order)
    assert [row.status for row in rows] == ['ADMITTED', 'ADMITTED']
    assert account.tape[-2:] == (SubmitOpenings(as_of, (near.request,)), SubmitOpenings(as_of, (far.request,)))
    assert [event.decision_id for event in account.order_events] == ['near', 'far']


@pytest.mark.parametrize('problem', ['missing', 'distance', 'peers_tied', 'wrong_order', 'late', 'mixed_side', 'late_upper'])
def test_unproven_comparability_waits_even_if_both_plans_would_fit(problem):
    account, near, far, as_of, order = setup(cash='1000', sides=('LONG', 'SHORT') if problem == 'mixed_side' else ('LONG', 'LONG'))
    if problem == 'missing':
        order = None
    elif problem == 'distance':
        far = replace(far, frame=replace(far.frame, height_over_close=D('0.05')))
    elif problem == 'peers_tied':
        far = replace(far, frame=replace(far.frame, height_points=near.frame.height_points,
                                        height_over_close=near.frame.height_over_close))
    elif problem == 'wrong_order':
        order = replace(order, opportunity_ids=('far', 'near'))
    elif problem == 'late':
        order = replace(order, reviewed_at=as_of + TICK)
    elif problem == 'late_upper':
        far = replace(far, higher=replace(far.higher, confirmed_at=far.frame.confirmed_at))
    result = submit_admissions(account, (far, near), as_of=as_of, reviewed_order=order)
    assert [(row.status, row.reason) for row in result] == [('WAIT_EVIDENCE', 'PEER_COMPARABILITY_OR_ORDER_UNPROVEN')] * 2
    assert not account.pending_opens and len(account.tape) == 1


def test_verified_higher_support_precedes_the_closer_unsupported_peer():
    account, near, far, as_of, order = setup()
    near = replace(near, higher=replace(near.higher, direction='NEUTRAL'))
    result = submit_admissions(account, (near, far), as_of=as_of,
                               reviewed_order=replace(order, opportunity_ids=('far', 'near')))
    assert [(decision.request.decision_id, decision.status) for decision in result] == [
        ('far', 'ADMITTED'), ('near', 'SKIP_INSUFFICIENT_FUNDS'),
    ]


def test_comparable_short_orders_reserve_margin_and_fill_in_their_actual_direction():
    account, near, far, as_of, order = setup(cash='500', sides=('SHORT', 'SHORT'))
    result = submit_admissions(account, (far, near), as_of=as_of, reviewed_order=order)
    assert [(row.request.decision_id, row.status) for row in result] == [
        ('near', 'SKIP_INSUFFICIENT_FUNDS'), ('far', 'ADMITTED'),
    ]
    account.apply(MinuteBatch(market(2)))
    fill, = account.fills
    assert (fill.contract, fill.side, fill.quantity, fill.price) == ('FG2605', 'SHORT', 2, D(99))


@pytest.mark.parametrize('frequency', ['15m', '30m', '60m', '1d'])
def test_intraday_sizing_price_matches_same_clock_minute_while_daily_uses_its_native_close(frequency):
    account, near, _, as_of, _ = setup()
    changed = D(101)
    sizing = replace(near.plan, frequency=frequency, entry_reference=changed,
                     stop=replace(near.plan.stop, frequency=frequency, price=D(99)))
    frame = replace(near.frame, scope=replace(near.frame.scope, frequency=frequency), close=changed)
    shifted = replace(near, frame=frame, request=replace(near.request, risk_stop=D(99)), plan=sizing)
    decision, = submit_admissions(account, (shifted,), as_of=as_of)
    assert (decision.status, decision.reason) == (
        ('ADMITTED', 'OPEN_ORDER_PENDING_AFTER_SIGNAL') if frequency == '1d'
        else ('REJECTED', 'INTRADAY_CHART_EXECUTION_CLOSE_CONFLICT')
    )


def test_existing_pending_open_is_reserved_and_only_blocks_its_own_product():
    account, near, far, as_of, _ = setup()
    submit_admissions(account, (near,), as_of=as_of)
    same_product = replace(near, request=replace(near.request, decision_id='new'))
    result = submit_admissions(account, (far, same_product), as_of=as_of)
    assert {row.request.decision_id: row.reason for row in result} == {
        'new': 'SAME_PRODUCT_POSITION_OR_PENDING_ORDER', 'far': 'SHARED_MARGIN_LIMIT',
    }
    assert list(account.pending_opens) == ['RB2605']
    account.apply(MinuteBatch(market(2)))
    mark, other_mark = market(2)
    another = opportunity(mark, name='more-rb', quantity=1)
    other = opportunity(other_mark, name='new-fg', quantity=1)
    result = submit_admissions(account, (another, other), as_of=other.request.confirmed_at)
    assert {row.request.decision_id: row.reason for row in result} == {
        'more-rb': 'SAME_PRODUCT_POSITION_OR_PENDING_ORDER', 'new-fg': 'OPEN_ORDER_PENDING_AFTER_SIGNAL',
    }


def test_conflicting_same_product_signals_leave_an_independent_product_eligible():
    account, near, far, as_of, _ = setup(cash='1000')
    left, _ = market()
    opposite = opportunity(left, name='short-rb', quantity=2, side='SHORT')
    result = submit_admissions(account, (opposite, far, near), as_of=as_of)
    assert {row.request.decision_id: row.reason for row in result} == {
        'near': 'SAME_PRODUCT_OPPORTUNITY_CONFLICT', 'short-rb': 'SAME_PRODUCT_OPPORTUNITY_CONFLICT',
        'far': 'OPEN_ORDER_PENDING_AFTER_SIGNAL',
    }


@pytest.mark.parametrize(('change', 'outcome'), [
    ('unknown_limit', 'ORDER_BOUNDS_UNPROVEN'), ('min_above_size', 'ORDER_VOLUME_OUT_OF_BOUNDS'),
    ('size', 'RESEARCH_SIZE_LIMIT'), ('unknown_size', 'CURRENT_SIZING_PLAN_UNPROVEN'),
    ('time', 'SIGNAL_OR_ACCOUNT_CLOCK_UNPROVEN'), ('same_tape_clock', 'CURRENT_EXECUTION_FACTS_UNPROVEN'),
    ('expiry', 'CURRENT_SIZING_PLAN_UNPROVEN'), ('wrong_side', 'OPPORTUNITY_IDENTITY_CONFLICT'),
    ('wrong_physical', 'PHYSICAL_CONTRACT_NOT_RANK1'), ('zero_volume_ratio', 'CHART_PRICE_OR_VOLUME_UNPROVEN'),
    ('unknown_intersection', 'CHART_INTERSECTION_UNPROVEN'),
])
def test_rejects_or_abstains_on_specific_unverified_inputs(change, outcome):
    mark, other = market()
    account = OriginalAccount('conditions', ResearchPolicy(('rb', 'fg')))
    if change == 'unknown_limit':
        mark = replace(mark, maximum_order=None)
    elif change == 'min_above_size':
        mark = replace(mark, minimum_order=5)
    item = opportunity(mark, name='fixed', quantity=4)
    as_of = item.request.confirmed_at
    account.apply(MinuteBatch((other,)) if change == 'same_tape_clock' else MinuteBatch((mark, other)))
    if change == 'size':
        item = replace(item, request=replace(item.request, quantity=item.plan.nominal_size.quantity + 1))
    elif change == 'unknown_size':
        item = replace(item, plan=None)
    elif change == 'time':
        item = replace(item, frame=replace(item.frame, confirmed_at=as_of + TICK))
    elif change == 'expiry':
        item = replace(item, plan=replace(item.plan, decision_at=as_of - TICK))
    elif change == 'wrong_side':
        item = replace(item, request=replace(item.request, side='SHORT'))
    elif change == 'wrong_physical':
        item = replace(item, request=replace(item.request, contract='RB2610'), frame=replace(item.frame, contract='RB2610'))
    elif change == 'zero_volume_ratio':
        item = replace(item, frame=replace(item.frame, volume_ratio=D(0)))
    elif change == 'unknown_intersection':
        item = replace(item, frame=replace(item.frame, height_points=D('NaN')))
    decision, = submit_admissions(account, (item,), as_of=as_of)
    assert decision.reason == outcome
    assert not account.pending_opens and len(account.tape) == 1

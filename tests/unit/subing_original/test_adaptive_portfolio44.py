from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from scripts.research import subing_adaptive_portfolio44 as portfolio
from tests.unit.subing_original.test_admission import setup


D = Decimal


def test_three_sizing_modes_use_current_exchange_margin_and_stop_cost():
    account, near, _, at, _ = setup(cash='1000000')
    minute = account.marks[near.request.contract]
    frame = replace(near.frame, confirmed_at=at)
    kwargs = dict(eligible=True, entry_evidence=near.request.evidence_id, higher=near.higher)
    fixed = portfolio.size(account, minute, frame, near.plan.stop, method=portfolio.METHODS[0], **kwargs)
    risk = portfolio.size(account, minute, frame, near.plan.stop, method=portfolio.METHODS[1], **kwargs)
    volatility = portfolio.VolatilityEvidence(frame.contract, frame.scope.frequency,
                                             frame.bar_end - timedelta(minutes=15), D('.04'), D('.02'), 'prior-bars')
    scaled = portfolio.size(account, minute, frame, near.plan.stop, method=portfolio.METHODS[2],
                            volatility=volatility, **kwargs)
    assert [plan.reason for plan in (fixed, risk, scaled)] == ['COSTED_PLAN_READY'] * 3
    assert fixed.planned_quantity == 4 * minute.minimum_order
    assert risk.per_lot_risk == D(44)
    assert risk.planned_quantity == 113
    assert scaled.budget == D(2500)
    assert scaled.planned_quantity == 56
    assert len({plan.evidence for plan in (fixed, risk, scaled)}) == 3


def test_current_bar_cannot_scale_own_size_and_missing_order_bound_waits():
    account, near, _, at, _ = setup()
    minute = account.marks[near.request.contract]
    frame = replace(near.frame, confirmed_at=at)
    volatility = portfolio.VolatilityEvidence(frame.contract, frame.scope.frequency, frame.bar_end, D('.04'), D('.02'), 'current')
    blocked = portfolio.size(account, minute, frame, near.plan.stop, method=portfolio.METHODS[2],
                             eligible=True, entry_evidence='candidate', volatility=volatility)
    assert blocked.reason == 'STRICT_PRIOR_VOLATILITY_REQUIRED'
    missing = replace(minute, maximum_order=None)
    account.marks[near.request.contract] = missing
    blocked = portfolio.size(account, missing, frame, near.plan.stop, method=portfolio.METHODS[0],
                             eligible=True, entry_evidence='candidate')
    assert blocked.reason == 'ORDER_BOUNDS_UNPROVEN'


def test_proven_priority_skips_insufficient_funds_without_resizing():
    account, near, far, at, order = setup(cash='500')
    ready = [portfolio.Sized(far, 'COSTED_PLAN_READY'), portfolio.Sized(near, 'COSTED_PLAN_READY')]
    tape = account.tape
    result = portfolio.allocate(account, ready, as_of=at, reviewed_order=order)
    assert result['status'] == 'EVALUATED'
    assert [(d.request.decision_id, d.request.quantity, d.status) for d in result['decisions']] == [
        ('near', 4, 'SKIP_INSUFFICIENT_FUNDS'), ('far', 2, 'ADMITTED')]
    assert account.tape == tape
    rejected = portfolio.PriorFundingRejection(near.frame.signal_source, near.request.decision_id, at)
    assert portfolio.allocate(account, ready, as_of=at, reviewed_order=order,
                              previously_rejected=(rejected,))['status'] == 'NEW_PLAN_AFTER_INSUFFICIENT_FUNDS_REQUIRED'


def test_multi_product_exposure_needs_strict_prior_correlation_review():
    account, near, far, at, order = setup(cash='1000')
    ready = [portfolio.Sized(near, 'COSTED_PLAN_READY'), portfolio.Sized(far, 'COSTED_PLAN_READY')]
    blocked = portfolio.allocate(account, ready, as_of=at, reviewed_order=order)
    assert blocked == {'status': 'CORRELATION_REVIEW_UNPROVEN', 'decisions': ()}
    past = at - timedelta(days=1)
    source = portfolio.CorrelationReview(('fg', 'rb'), past, past, 'paired-returns', 'reviewed-policy', True)
    accepted = portfolio.allocate(account, ready, as_of=at, reviewed_order=order, correlations=(source,))
    assert [d.status for d in accepted['decisions']] == ['ADMITTED', 'ADMITTED']
    future = portfolio.allocate(account, ready, as_of=at, reviewed_order=order,
                                correlations=(replace(source, known_at=at),))
    assert future['status'] == 'CORRELATION_REVIEW_UNPROVEN'
    declined = portfolio.allocate(account, ready, as_of=at, reviewed_order=order,
                                  correlations=(replace(source, allowed=False),))
    assert declined['status'] == 'CORRELATION_EXPOSURE_DECLINED'


def test_atr_probe_preserves_strict_prior_window_and_exact_reference():
    _, near, _, _, _ = setup()
    frame = near.frame
    rows = [
        dict(bar_end=(frame.bar_end - timedelta(minutes=15 * i)).isoformat(), close='100', high='101', low='99')
        for i in reversed(range(82))
    ]
    first = portfolio.prior_volatility(rows, frame, 'm15_source')
    assert first is not None
    assert first.current_normalized_atr == first.historical_normalized_atr == D('.02')
    assert first.known_at == frame.bar_end - timedelta(minutes=15) + timedelta(microseconds=1)
    rows[-1].update(close='10000', high='10001')
    assert portfolio.prior_volatility(rows, frame, 'm15_source') == first
    assert portfolio.prior_volatility(rows[1:], frame, 'm15_source') is None


def test_lc2401_approved_market_order_supplement_keeps_daily_limits_distinct():
    from scripts.research import subing_adaptive_portfolio44 as portfolio

    evidence = portfolio.lc_market_order_evidence()
    assert evidence['supplemented_days'] == 86 and evidence['market_only']
    rows = evidence['rows']
    assert len(rows) == 94 and list(rows)[-1] == '2023-12-07'
    assert {(r['minimum_open'],r['maximum_per_market_order']) for r in rows.values()} == {(1,1000)}
    assert rows['2023-11-27']['original_generic'] is None and rows['2023-11-27']['daily_opening_cap'] is None
    assert rows['2023-11-28']['daily_opening_cap'] == 10000
    assert rows['2023-12-06']['daily_opening_cap'] == 2000
    assert portfolio.payload_hash(evidence) == '8e2f7e78b1f984e332fefd662d14ac962f6fb7dd40ecd5786330b26bd150d43d'

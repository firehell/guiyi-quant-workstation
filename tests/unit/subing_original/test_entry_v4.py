from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.entry import DailyBackground, EntryObservation
from guiyi_quant.subing_original_entry_v4 import (
    INNER_SUPPORT, POLICY, NearZeroReview, evaluate_jm_15m_long,
)


AT = datetime(2026, 1, 12, 6, 30, tzinfo=UTC)
PREVIOUS = AT - timedelta(minutes=15)


def inputs(height=D('7.125')):
    days = tuple(DailyBackground('JM2605', at.date(), at, at, close, ema21, f'daily-{at.date()}')
                 for at, close, ema21 in (
                     (datetime(2026, 1, 8, 7, tzinfo=UTC), D(1140), D(1120)),
                     (datetime(2026, 1, 9, 7, tzinfo=UTC), D(1150), D(1125)),
                 ))
    return dict(observation=EntryObservation(
        'jm', 'JM2605', '15m', date(2026, 1, 12), AT, AT, 'physical-current',
        dif=height + 1, dea=height, previous_dif=height - 1, previous_dea=height,
        volume=D(102), previous_volume=D(100), previous_bar_end=PREVIOUS, previous_confirmed_at=PREVIOUS,
        previous_source_identity='physical-previous', prior_trading_day=days[-1].trading_day,
        daily=days[-1], close=D(1135), ema21=D(1130),
    ), prior_local_ema21=D(1129), daily_context=days)


@pytest.mark.parametrize('anchor', INNER_SUPPORT)
def test_exact_reviewed_anchors_stay_inside_opt_in_signed_support(anchor):
    automatic = evaluate_jm_15m_long(**inputs(anchor))
    assumed = evaluate_jm_15m_long(**inputs(anchor), use_inner_support_assumption=True)
    assert automatic.status == 'WAIT_CONFIRMATION' and automatic.evidence.near_zero == 'UNCONFIRMED'
    assert automatic.reasons == ('NEAR_ZERO_BOUNDARY_UNCONFIRMED',)
    assert assumed.status == 'OPEN' and assumed.intent.confirmed_at == AT
    assert assumed.policy == POLICY and assumed.intent.side == 'LONG'
    assert assumed.evidence.cross_height == anchor
    assert assumed.evidence.near_zero_basis == 'SIGNED_INNER_SUPPORT_ASSUMPTION'
    assert assumed.evidence.inner_support_evidence


@pytest.mark.parametrize('height', (D('-4.485'), D('-12'), D('12.836'), D('-16.5968'), D(14)))
def test_outside_near_support_is_unconfirmed_not_far(height):
    result = evaluate_jm_15m_long(**inputs(height), use_inner_support_assumption=True)
    assert result.status == 'WAIT_CONFIRMATION' and result.evidence.near_zero == 'UNCONFIRMED'
    assert result.reasons == ('NEAR_ZERO_BOUNDARY_UNCONFIRMED',) and result.intent is None


def test_exact_zero_requires_no_review_and_equal_scenario_does_not_submit_an_intent():
    kwargs = inputs(D(0))
    actual = evaluate_jm_15m_long(**kwargs)
    equal = evaluate_jm_15m_long(**kwargs, volume_scenario='EQUAL_PREVIOUS')
    assert actual.status == 'OPEN' and actual.evidence.near_zero_basis == 'EXACT_ZERO_INTERSECTION'
    assert actual.evidence.volume_ratio == D('1.02')
    assert equal.status == 'WAIT_CONFIRMATION' and equal.conditional_action == 'OPEN_LONG'
    assert equal.intent is None and equal.evidence.actual_volume == D(102)
    assert (equal.evidence.evaluated_volume, equal.evidence.volume_ratio) == (D(100), D(1))


def test_ninety_percent_counterfactual_preserves_actual_and_rounds_to_whole_lots():
    kwargs = inputs(D(0))
    kwargs['observation'] = replace(kwargs['observation'], previous_volume=D(105))
    result = evaluate_jm_15m_long(**kwargs, volume_scenario='NINETY_PERCENT_PREVIOUS')
    assert result.reasons == ('LOWER_VOLUME_BOUNDARY_UNCONFIRMED',)
    assert result.intent is None and result.conditional_action is None
    assert result.evidence.volume_scenario == 'NINETY_PERCENT_PREVIOUS'
    assert (result.evidence.actual_volume, result.evidence.evaluated_volume) == (D(102), D(95))


@pytest.mark.parametrize('quantity', (D(50), D(65), D(90), D('99.99')))
def test_volume_reduction_keeps_a_specific_unresolved_boundary(quantity):
    kwargs = inputs(D(0))
    kwargs['observation'] = replace(kwargs['observation'], volume=quantity)
    result = evaluate_jm_15m_long(**kwargs)
    assert result.reasons == ('LOWER_VOLUME_BOUNDARY_UNCONFIRMED',)
    assert result.status == 'WAIT_CONFIRMATION' and result.intent is None
    assert result.evidence.volume_relation == 'LOWER' and result.evidence.volume_ratio == quantity / D(100)


def test_mixed_ema_context_stays_unresolved_at_both_volumes_and_retains_daily_history():
    kwargs = inputs(D(0))
    previous, latest = kwargs['daily_context']
    latest = replace(latest, close=D(1100), ema21=D(1115))
    kwargs['daily_context'] = (previous, latest)
    kwargs['observation'] = replace(kwargs['observation'], daily=latest)
    for scenario in ('ACTUAL', 'EQUAL_PREVIOUS'):
        result = evaluate_jm_15m_long(**kwargs, volume_scenario=scenario)
        assert result.reasons == ('EMA21_MIXED_CONTEXT_REQUIRES_REVIEW',)
        assert result.status == 'WAIT_CONFIRMATION' and result.intent is None
        assert result.evidence.daily_ema21_changes == (D(-5),)
        assert result.evidence.prior_daily_close_minus_ema21 == D(-15)
        assert result.evidence.local_close_minus_prior_daily_ema21 == D(20)
        assert result.evidence.local_close_minus_ema21 == D(5)
        assert result.evidence.local_ema21_change == D(1)


@pytest.mark.parametrize('bad_daily', ('future', 'wrong_contract', 'out_of_order'))
def test_invalid_daily_context_cannot_be_used_for_entry(bad_daily):
    kwargs = inputs(D(0))
    first, latest = kwargs['daily_context']
    if bad_daily == 'future':
        first = replace(first, confirmed_at=AT)
    if bad_daily == 'wrong_contract':
        first = replace(first, contract='JM2609')
    kwargs['daily_context'] = (latest, first) if bad_daily == 'out_of_order' else (first, latest)
    result = evaluate_jm_15m_long(**kwargs)
    assert result.reasons == ('EMA21_COMPLETED_CONTEXT_UNPROVEN',) and result.intent is None
    assert result.evidence.daily_context == ()


def test_review_binds_the_cross_and_never_uses_future_review_as_historical_clock():
    kwargs = inputs(D(-8))
    review = NearZeroReview('JM2605', AT, AT, 'technical-review-source', D(-8), 'NEAR', 'CONTEMPORANEOUS')
    assert evaluate_jm_15m_long(**kwargs, near_zero=review).status == 'OPEN'
    late = replace(review, reviewed_at=AT + timedelta(seconds=1))
    r1 = evaluate_jm_15m_long(**kwargs, near_zero=late)
    assert r1.reasons == ('NEAR_ZERO_REVIEW_IDENTITY_OR_CLOCK_UNPROVEN',) and r1.intent is None
    r2 = evaluate_jm_15m_long(**kwargs, near_zero=replace(late, mode='POST_HOC'))
    assert r2.status == 'WAIT_CONFIRMATION' and r2.conditional_action == 'OPEN_LONG' and r2.intent is None
    r3 = evaluate_jm_15m_long(**kwargs, near_zero=replace(review, classification='FAR'))
    assert r3.status == 'DO_NOT_OPEN' and r3.intent is None
    r4 = evaluate_jm_15m_long(**kwargs, near_zero=replace(review, cross_height=D('-8.01')))
    assert r4.status == 'WAIT_CONFIRMATION' and r4.intent is None


def test_predecessor_confirmation_and_golden_cross_have_distinct_results():
    kwargs = inputs(D(0))
    frame = kwargs['observation']
    delayed = evaluate_jm_15m_long(**(kwargs | {'observation': replace(frame, previous_confirmed_at=AT)}))
    assert delayed.reasons == ('ADJACENT_COMPLETED_MACD_UNPROVEN',)
    no_cross = evaluate_jm_15m_long(**(kwargs | {'observation': replace(frame, previous_dif=D(1))}))
    assert no_cross.status == 'DO_NOT_OPEN' and no_cross.reasons == ('NO_COMPLETED_GOLDEN_CROSS',)
    incomplete = evaluate_jm_15m_long(**(kwargs | {'observation': replace(frame, completed=False)}))
    assert incomplete.reasons == ('COMPLETED_SOURCE_UNPROVEN',) and incomplete.evidence.cross_height is None

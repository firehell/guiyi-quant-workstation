from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from guiyi_quant.subing_original_entry_v4 import NearZeroReview
from guiyi_quant.subing_original_entry_v5 import Ema21ShapeObservation, Ema21ShapeReview, INNER_SUPPORT, evaluate_jm_15m_long_v5
from tests.unit.subing_original.test_entry_v4 import AT, inputs

D = Decimal
INFERENCE = dict(use_inner_support_assumption=True, use_ema_shape_assumption=True)


def weak_input(*, anchored_gap=False, height=D('-3.25')):
    options = inputs(height)
    before, prior = options['daily_context']
    prior = replace(prior, close=D(1100), ema21=D(1115))
    options['daily_context'] = (before, prior)
    o = replace(options['observation'], daily=prior, close=D('1130.1') if anchored_gap else D(1135),
                volume=D(110))
    options['observation'] = o
    options['ema_shape_observation'] = Ema21ShapeObservation(
        o.contract, o.bar_end, o.confirmed_at, o.source_identity,
        o.previous_bar_end, o.previous_confirmed_at, o.previous_source_identity,
        D(1127) if anchored_gap else D(1132), D(1127) if anchored_gap else D(1130),
    )
    return options


def test_weak_daily_recovery_uses_two_completed_bars_without_fixed_point_threshold():
    good = weak_input()
    strict = evaluate_jm_15m_long_v5(**good)
    assert strict.intent is None and strict.status == 'WAIT_CONFIRMATION'
    assert strict.evidence.ema_shape is None
    active = evaluate_jm_15m_long_v5(**good, **INFERENCE)
    assert active.status == 'OPEN' and active.intent.confirmed_at == AT
    assert active.evidence.daily_background == 'WEAK'
    assert active.evidence.ema_shape == 'STANDING_ABOVE_RISING'
    assert active.evidence.local_low_minus_ema21 == 2
    assert active.evidence.previous_close_minus_ema21 == 1
    same = evaluate_jm_15m_long_v5(**good, **INFERENCE, volume_scenario='EQUAL_PREVIOUS')
    assert same.conditional_action == 'OPEN_LONG' and same.intent is None
    touched = evaluate_jm_15m_long_v5(**weak_input(anchored_gap=True), **INFERENCE)
    assert touched.evidence.ema_shape == 'JUST_RECLAIMED'
    assert touched.status == 'WAIT_CONFIRMATION' and touched.conditional_action == 'OBSERVE' and touched.intent is None


@pytest.mark.parametrize('changed', ({'completed': False}, {'source_identity': ' '}, {'previous_confirmed_at': AT}))
def test_unconfirmed_market_cannot_be_overridden_by_any_assumption(changed):
    options = weak_input()
    options['observation'] = replace(options['observation'], **changed)
    result = evaluate_jm_15m_long_v5(**options, **INFERENCE, use_lower_volume_observe_assumption=True)
    assert result.status == 'WAIT_CONFIRMATION' and result.intent is None and result.conditional_action is None
    assert result.evidence.near_zero == 'UNCONFIRMED' and result.evidence.ema_shape is None
    assert result.reasons in (('COMPLETED_SOURCE_UNPROVEN',), ('ADJACENT_COMPLETED_MACD_UNPROVEN',))


@pytest.mark.parametrize('field,value', (
    ('confirmed_at', AT + timedelta(seconds=1)), ('previous_confirmed_at', AT),
    ('previous_source_identity', 'unrelated'), ('contract', 'JM2609'), ('current_low', D(1136)),
))
def test_ema_shape_observation_requires_same_completed_market_inputs(field, value):
    options = weak_input()
    options['ema_shape_observation'] = replace(options['ema_shape_observation'], **{field: value})
    result = evaluate_jm_15m_long_v5(**options, **INFERENCE)
    assert result.evidence.ema_shape_observation is None and result.evidence.ema_shape is None
    assert result.reasons[-1] == 'EMA21_MIXED_CONTEXT_REQUIRES_REVIEW' and result.intent is None


def test_shape_review_can_be_separately_passed_and_never_opens_with_late_label():
    opts = weak_input()
    obs = opts['observation']
    review = Ema21ShapeReview(obs.contract, obs.bar_end, AT, 'shape-review', obs.source_identity,
                             obs.previous_source_identity, 'STANDING_ABOVE_RISING', 'CONTEMPORANEOUS')
    near = NearZeroReview(obs.contract, obs.bar_end, AT, 'cross-review', D('-3.25'), 'NEAR', 'CONTEMPORANEOUS')
    assert evaluate_jm_15m_long_v5(**opts, near_zero=near, ema_shape=review).status == 'OPEN'
    invalid = replace(review, reviewed_at=AT + timedelta(seconds=1))
    result = evaluate_jm_15m_long_v5(**opts, near_zero=near, ema_shape=invalid, **INFERENCE)
    assert result.intent is None and result.reasons == ('EMA21_SHAPE_REVIEW_IDENTITY_CLOCK_OR_FACTS_UNPROVEN',)
    result = evaluate_jm_15m_long_v5(**opts, near_zero=near, ema_shape=replace(invalid, mode='POST_HOC'))
    assert result.intent is None and result.conditional_action == 'OPEN_LONG'
    assert 'POST_HOC_EMA21_SHAPE_REVIEW' in result.reasons


def test_a3_anchor_extends_only_opt_in_inner_region_and_risk_of_generalizing_volume_is_visible():
    at_anchor = evaluate_jm_15m_long_v5(**weak_input(height=INNER_SUPPORT[0]), **INFERENCE)
    assert at_anchor.evidence.near_zero == 'NEAR' and at_anchor.evidence.inner_support == INNER_SUPPORT
    outside = evaluate_jm_15m_long_v5(**weak_input(height=INNER_SUPPORT[0] - D('.00001')), **INFERENCE)
    assert outside.evidence.near_zero == 'UNCONFIRMED' and outside.intent is None
    kwargs = {'volume_scenario': 'NINETY_PERCENT_PREVIOUS', **INFERENCE}
    unknown = evaluate_jm_15m_long_v5(**weak_input(), **kwargs)
    assert unknown.conditional_action is None and 'LOWER_VOLUME_BOUNDARY_UNCONFIRMED' in unknown.reasons
    optional = evaluate_jm_15m_long_v5(**weak_input(), **kwargs, use_lower_volume_observe_assumption=True)
    assert optional.conditional_action == 'OBSERVE' and optional.intent is None
    assert optional.evidence.actual_volume == D(110) and optional.evidence.evaluated_volume == D(90)
    assert 'LOWER_VOLUME_OBSERVE_ASSUMPTION' in optional.reasons

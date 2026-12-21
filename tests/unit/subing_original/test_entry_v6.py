from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from guiyi_quant.subing_original.entry import ORIGINAL_CONFIRMED_RANGE, EntryEnvironment
from guiyi_quant.subing_original_entry_v4 import NearZeroReview
from guiyi_quant.subing_original_entry_v6 import (
    INNER_SUPPORT, POLICY, ReviewedIntrabarRecovery, ReviewedVolumeContext, evaluate_jm_15m_long_v6,
)
from tests.unit.subing_original.test_entry_v4 import AT, inputs
from tests.unit.subing_original.test_entry_v5 import weak_input

D = Decimal
RESEARCH = dict(use_inner_support_assumption=True, use_ema_shape_assumption=True,
                use_lower_volume_observe_assumption=True)
LADDER = 'use_a9_volume_ladder_assumption'


def test_reviewed_a7_points_extend_optional_signed_support_only():
    known = inputs(INNER_SUPPORT[0])
    strict = evaluate_jm_15m_long_v6(**known)
    assert strict.evidence.near_zero == 'UNCONFIRMED' and strict.intent is None
    opt_in = evaluate_jm_15m_long_v6(**known, **RESEARCH)
    assert opt_in.evidence.near_zero == 'NEAR' and opt_in.evidence.near_zero_review is None
    assert opt_in.evidence.near_zero_basis == 'SIGNED_INNER_SUPPORT_ASSUMPTION'
    far = evaluate_jm_15m_long_v6(**inputs(D('-11.178')), **RESEARCH)
    assert far.evidence.near_zero == 'UNCONFIRMED' and far.intent is None
    among_old_answers = inputs(D('-11.178'))
    o = among_old_answers['observation']
    proof = NearZeroReview(o.contract, o.bar_end, AT + timedelta(days=1), 'reviewed-A7-right',
                           D('-11.178'), 'FAR', 'POST_HOC')
    reviewed = evaluate_jm_15m_long_v6(**among_old_answers, near_zero=proof, **RESEARCH)
    assert reviewed.evidence.near_zero == 'FAR' and reviewed.intent is None


def test_independently_replay_two_exact_supportive_volume_points():
    opts = inputs(D('-1'))
    opts['observation'] = replace(opts['observation'], volume=D(89471), previous_volume=D(88556))
    options = {**opts, **RESEARCH, LADDER: True}
    for scenario, quantity, expected in (
        ('NINETY_FIVE_PERCENT_PREVIOUS', 84128, 'OBSERVE'), ('NINETY_NINE_PERCENT_PREVIOUS', 87670, 'OPEN_LONG'),
    ):
        result = evaluate_jm_15m_long_v6(**options, volume_scenario=scenario)
        assert result.conditional_action == expected and result.intent is None
        assert result.evidence.actual_volume == D(89471) and result.evidence.evaluated_volume == D(quantity)
        assert result.evidence.reviewed_volume is None and result.evidence.volume_ladder_basis is not None
    old = evaluate_jm_15m_long_v6(**opts, **RESEARCH, volume_scenario='NINETY_NINE_PERCENT_PREVIOUS')
    assert old.conditional_action == 'OBSERVE' and old.evidence.volume_ladder_basis is None
    strict = evaluate_jm_15m_long_v6(**opts, **{LADDER: True}, volume_scenario='NINETY_NINE_PERCENT_PREVIOUS')
    assert strict.conditional_action is None and strict.intent is None


@pytest.mark.parametrize('volume,expected', ((95, 'OBSERVE'), (99, None), (96, 'OBSERVE'), (98, 'OBSERVE')))
def test_ladder_does_not_interpolate_into_unanswered_points(volume, expected):
    options = inputs(D(0))
    options['observation'] = replace(options['observation'], volume=D(volume), previous_volume=D(100))
    result = evaluate_jm_15m_long_v6(**options, **RESEARCH, **{LADDER: True})
    assert result.conditional_action == expected
    if volume == 99:
        assert result.status == 'OPEN' and result.intent.decision_id.startswith(POLICY)
    else:
        assert result.intent is None
    if volume not in (95, 99):
        assert result.evidence.volume_ladder_basis is None


def test_a9_ladder_does_not_generalize_to_weak_daily_even_with_clear_recovery():
    result = evaluate_jm_15m_long_v6(**weak_input(), **RESEARCH, **{LADDER: True},
                                     volume_scenario='NINETY_NINE_PERCENT_PREVIOUS')
    assert result.evidence.ema_shape == 'STANDING_ABOVE_RISING'
    assert result.evidence.volume_ladder_basis is None and result.conditional_action == 'OBSERVE' and result.intent is None


def test_post_hoc_volume_is_bound_to_signal_identity_clock_and_exact_evaluated_quantity():
    options = inputs(D(0))
    o = options['observation']
    review = ReviewedVolumeContext(o.contract, o.bar_end, AT + timedelta(days=1), 'reviewed-volume', o.source_identity,
                                    o.previous_source_identity, D(102), D(100), D(99),
                                    'NINETY_NINE_PERCENT_PREVIOUS', 'ACCEPTABLE', 'POST_HOC')
    for proof in (replace(review, evaluated_volume=D(98)), replace(review, signal_source_identity='different'),
                  replace(review, mode='CONTEMPORANEOUS')):
        decision = evaluate_jm_15m_long_v6(**options, volume_scenario=review.scenario, volume_review=proof)
        assert decision.reasons == ('VOLUME_REVIEW_IDENTITY_CLOCK_OR_FACTS_UNPROVEN',) and decision.intent is None
    valid = evaluate_jm_15m_long_v6(**options, volume_scenario=review.scenario, volume_review=review)
    assert valid.conditional_action == 'OPEN_LONG' and valid.intent is None
    assert 'POST_HOC_SCOPED_VOLUME_REVIEW' in valid.reasons


def test_intrabar_dip_with_prior_close_above_weak_daily_requires_independent_review_or_proxy():
    options = weak_input(height=D(0))
    shape = options['ema_shape_observation']
    options['ema_shape_observation'] = replace(shape, current_low=D(1128))
    strict = evaluate_jm_15m_long_v6(**options)
    assert strict.conditional_action is None and strict.evidence.intrabar_recovery_basis is None
    for scenario in ('ACTUAL', 'EQUAL_PREVIOUS'):
        result = evaluate_jm_15m_long_v6(**options, **RESEARCH, volume_scenario=scenario)
        assert result.conditional_action == 'OBSERVE' and result.intent is None
        assert result.evidence.intrabar_recovery_basis == 'INTRABAR_RECOVERY_GEOMETRY_ASSUMPTION'
    o = options['observation']
    valid = ReviewedIntrabarRecovery(o.contract, o.bar_end, AT + timedelta(days=1), 'reviewed-recovery',
                                     o.source_identity, o.previous_source_identity, 'POST_HOC')
    reviewed = evaluate_jm_15m_long_v6(**options, recovery_review=valid)
    assert reviewed.conditional_action == 'OBSERVE' and reviewed.intent is None
    assert 'POST_HOC_EMA21_RECOVERY_REVIEW' in reviewed.reasons
    invalid = evaluate_jm_15m_long_v6(**options, recovery_review=replace(valid, previous_source_identity='wrong-input'))
    assert invalid.reasons == ('EMA21_RECOVERY_REVIEW_IDENTITY_CLOCK_OR_FACTS_UNPROVEN',)


def test_no_incomplete_market_or_counterfactual_can_emit_an_intent():
    options = inputs(D(0))
    options['observation'] = replace(options['observation'], completed=False)
    result = evaluate_jm_15m_long_v6(**options, **RESEARCH, **{LADDER: True},
                                     volume_scenario='NINETY_NINE_PERCENT_PREVIOUS')
    assert result.intent is None and result.conditional_action is None
    assert result.reasons == ('COMPLETED_SOURCE_UNPROVEN',)


@pytest.mark.parametrize('volume', (D(102), D(99)))
def test_post_hoc_recovery_is_conditional_even_in_a_supportive_daily_context(volume):
    options = inputs(D(1))
    options['observation'] = replace(options['observation'], volume=volume)
    options['ema_shape_observation'] = replace(weak_input()['ema_shape_observation'], current_low=D(1127))
    o = options['observation']
    policy = RESEARCH | {LADDER: True}
    assert evaluate_jm_15m_long_v6(**options, **policy).status == 'OPEN'
    review = ReviewedIntrabarRecovery(o.contract, o.bar_end, AT + timedelta(days=1), 'reviewed-recovery',
                                      o.source_identity, o.previous_source_identity, 'POST_HOC')
    result = evaluate_jm_15m_long_v6(**options, **policy, recovery_review=review)
    assert result.status == 'WAIT_CONFIRMATION' and result.intent is None and result.conditional_action == 'OPEN_LONG'
    assert result.evidence.intrabar_recovery_review == review
    assert 'POST_HOC_EMA21_RECOVERY_REVIEW' in result.reasons


@pytest.mark.parametrize('gate', ('no_cross', 'range', 'far'))
def test_earlier_market_gate_keeps_actual_volume_but_leaves_hypothetical_comparison_unassessed(gate):
    options = inputs(D(1))
    o = options['observation']
    if gate == 'no_cross':
        options['observation'] = replace(o, previous_dif=o.previous_dea + 1)
    elif gate == 'range':
        options['observation'] = replace(o, environment=EntryEnvironment(
            o.contract, o.frequency, o.bar_end, o.confirmed_at, 'CONFIRMED_RANGE', ORIGINAL_CONFIRMED_RANGE, 'market',
        ))
    else:
        options['near_zero'] = NearZeroReview(o.contract, o.bar_end, o.confirmed_at, 'market', D(1), 'FAR', 'CONTEMPORANEOUS')
    actual = evaluate_jm_15m_long_v6(**options)
    assert actual.evidence.actual_volume == actual.evidence.evaluated_volume == D(102)
    for scenario in ('EQUAL_PREVIOUS', 'NINETY_FIVE_PERCENT_PREVIOUS'):
        result = evaluate_jm_15m_long_v6(**options, volume_scenario=scenario)
        assert result.status == actual.status == 'DO_NOT_OPEN' and result.intent is None
        assert result.evidence.volume_scenario == scenario
        assert result.evidence.actual_volume == D(102) and result.evidence.previous_volume == D(100)
        assert (result.evidence.evaluated_volume, result.evidence.volume_ratio, result.evidence.volume_relation) == (None, None, None)

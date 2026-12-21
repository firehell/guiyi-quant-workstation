from dataclasses import replace
from datetime import datetime
from decimal import Decimal
import json

import pytest

from guiyi_quant.subing_original_entry_v6 import ReviewedVolumeContext
from guiyi_quant.subing_original_entry_v7 import NINETY_SEVEN, chart_prefix_sha256, evaluate_jm_15m_long_v7
from scripts.research import subing_original_review03_entry as review

D = Decimal


@pytest.fixture(scope='module')
def review_archive():
    if not (review.questions.OUTPUT / 'question-lock.json').is_file():
        pytest.skip('local opened Review 03 archive is unavailable')
    return review.questions.checked(review.questions.OUTPUT / 'question-lock.json', review.questions.LOCK_SHA)


@pytest.fixture(scope='module')
def original_a12(review_archive):
    chart = review_archive['charts']['A12a']
    options = review._options(chart, {'15m.json': chart['question_sha256'], '1d.json': review.questions.LOCK_SHA})
    at = datetime.fromisoformat(review.read_answers()['recorded_at'])
    return options, review._bound_review(options, at, 'A12', 'EARLY_EMA_APPROACH', chart['question_sha256'])


@pytest.fixture(scope='module')
def original_a15(review_archive):
    original = review.read_review02_answers()['source_sha256']['output/subing-original-owner-review/02/a/question-lock.json']
    locked = review.questions.checked(review.questions.BASE / '02/a/question-lock.json', original)
    options = review._options(locked['facts']['A9'], locked['source_sha256'])
    at = datetime.fromisoformat(review.read_answers()['recorded_at'])
    return options, review._bound_review(options, at, 'A15', 'VOLUME_97_INSUFFICIENT', original)


def test_original_early_approach_preserves_independent_abstention_and_separate_conditional_actions(original_a12):
    options, certificate = original_a12
    actual = evaluate_jm_15m_long_v7(**options)
    shape = actual.evidence.completed_shape
    assert shape.suffix_lows == (D('1124'), D('1126'), D('1127'), D('1127.5'))
    assert shape.suffix_close_minus_ema21 == tuple(map(D, ('-5.384194', '-5.803813', '-3.912557', '-2.193234')))
    assert shape.trailing_moves_closer_from_below == 2 and actual.intent is None
    for scenario, answer in (('ACTUAL', 'OBSERVE'), ('EQUAL_PREVIOUS', 'OPEN_LONG')):
        supplied = evaluate_jm_15m_long_v7(**options, **review.RESEARCH, chart_review=certificate, volume_scenario=scenario)
        assert supplied.conditional_action == answer and supplied.intent is None
    independent = evaluate_jm_15m_long_v7(**options, **review.RESEARCH, volume_scenario='EQUAL_PREVIOUS')
    assert independent.conditional_action is None and independent.intent is None


def test_rehashed_mutated_prefix_cannot_grant_approved_early_approach(original_a12):
    options, proof = original_a12
    original = options['chart_prefix']
    updated = replace(original, bars=(replace(original.bars[0], low=original.bars[0].low - D('.5')), *original.bars[1:]))
    mutated = options | {'chart_prefix': updated}
    forged = replace(proof, chart_prefix_sha256=chart_prefix_sha256(updated))
    rejected = evaluate_jm_15m_long_v7(**mutated, **review.RESEARCH, chart_review=forged, volume_scenario='EQUAL_PREVIOUS')
    assert rejected.reasons == ('CHART_REVIEW_IDENTITY_OR_CLOCK_UNPROVEN',) and rejected.conditional_action is None
    for kwargs in (
        options | {'daily_context': ()},
        options | {'observation': replace(options['observation'], completed=False)},
        options | {'chart_prefix': replace(original, bars=original.bars[:-2] + (original.bars[-1],))},
    ):
        missing = evaluate_jm_15m_long_v7(**kwargs, **review.RESEARCH, chart_review=proof, volume_scenario='EQUAL_PREVIOUS')
        assert missing.evidence.completed_shape is None and missing.intent is None and missing.conditional_action is None


def test_97_scoped_review_binds_actual_chart_and_not_a_scaled_volume(original_a15):
    options, proof = original_a15
    decision = evaluate_jm_15m_long_v7(**options, **review.RESEARCH, chart_review=proof, volume_scenario=NINETY_SEVEN)
    assert decision.conditional_action == 'OBSERVE' and decision.intent is None
    assert decision.evidence.actual_volume == D(89471) and decision.evidence.evaluated_volume == D(85899)
    o, prefix = options['observation'], options['chart_prefix']
    previous, current = (replace(b, volume=b.volume * 2) for b in prefix.bars[-2:])
    doubled = replace(prefix, bars=prefix.bars[:-2] + (previous, current))
    forged = replace(proof, chart_prefix_sha256=chart_prefix_sha256(doubled))
    options = options | {'chart_prefix': doubled, 'observation': replace(o, volume=current.volume, previous_volume=previous.volume)}
    decision = evaluate_jm_15m_long_v7(**options, **review.RESEARCH, chart_review=forged, volume_scenario=NINETY_SEVEN)
    assert decision.evidence.evaluated_volume == D(171799) and decision.evidence.retrospective_chart_review is None
    assert decision.conditional_action is None and decision.intent is None
    assert 'CHART_REVIEW_IDENTITY_OR_CLOCK_UNPROVEN' in decision.reasons


def test_97_cannot_consume_legacy_actual_volume_review_or_missing_daily(original_a15):
    options, proof = original_a15
    o = options['observation']
    legacy = ReviewedVolumeContext(o.contract, o.bar_end, proof.reviewed_at, 'older review', o.source_identity,
                                    o.previous_source_identity, D(85899), o.previous_volume, D(85899),
                                    'ACTUAL', 'ACCEPTABLE', 'POST_HOC')
    result = evaluate_jm_15m_long_v7(**options, **review.RESEARCH, volume_review=legacy, volume_scenario=NINETY_SEVEN)
    assert result.reasons == ('VOLUME_97_LEGACY_VOLUME_REVIEW_NOT_APPLICABLE',)
    assert result.evidence.actual_volume == D(89471) and result.evidence.evaluated_volume is None
    assert result.intent is None and result.conditional_action is None
    missing = evaluate_jm_15m_long_v7(**(options | {'daily_context': ()}), **review.RESEARCH,
                                      chart_review=proof, volume_scenario=NINETY_SEVEN)
    assert missing.intent is None and missing.conditional_action is None
    assert missing.evidence.retrospective_chart_review is None


def test_public_replay_cannot_turn_negative_point_labels_into_trading_judgments(review_archive):
    replay = review.replay()
    assert json.loads(json.dumps(replay)) == replay
    expected = {'A13a': 'NEAR', 'A13b': 'FAR', 'A14': 'FAR'}
    for key, classification in expected.items():
        case = replay['cases'][key]
        assert case['scope'] == 'INTERSECTION_ONLY'
        assert case['evidence']['strict_market_only']['near_zero'] == 'UNCONFIRMED'
        assert case['evidence']['opt_in_market_research']['near_zero'] == 'UNCONFIRMED'
        assert case['evidence']['given_retrospective_chart_review']['near_zero'] == classification
        assert 'forecasts' not in case

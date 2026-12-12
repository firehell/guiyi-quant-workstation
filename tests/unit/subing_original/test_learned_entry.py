from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from guiyi_quant import subing_original_learned_entry as rules
from guiyi_quant.subing_original.entry import EntryNearZero
from guiyi_quant.subing_original_feature_review_v2 import ChartScope
from scripts.research import subing_original_entry_study as study
from tests.unit.subing_original.test_entry_v4 import AT, inputs

D = Decimal


def _factors(height, offset=0):
    options = inputs(height)
    o = options['observation']
    shift = timedelta(minutes=offset)
    o = replace(o, bar_end=o.bar_end + shift, confirmed_at=o.confirmed_at + shift,
                source_identity=f'market:{offset}')
    return rules.market_entry_factors(o, as_of=o.confirmed_at, **{key: value for key, value in options.items() if key != 'observation'})


def _example(height, offset, near='NEAR', action='OPEN'):
    f = _factors(height, offset)
    vote = (rules.ReviewedVolumeAction(f.actual_volume, False, action),) if action else ()
    return rules.ReviewedEntryExample(f, f'review:{offset}', near, vote)


@pytest.fixture
def frozen():
    return rules.fit_entry_model((_example(D(2), 0), _example(D(3), 15),
                                  _example(D(6), 30, near='FAR', action=None),
                                  _example(D(8), 45, near='FAR', action=None)))


def test_known_shape_and_multi_chart_buy_only_create_an_intent_in_market_volume(frozen):
    f = _factors(D('2.25'), 60)
    actual = rules.evaluate_learned_entry(frozen, f, as_of=f.cross.confirmed_at)
    counterfactual = rules.evaluate_learned_entry(frozen, f, as_of=f.cross.confirmed_at, counterfactual_volume=f.actual_volume)
    assert actual.status == 'OPEN' and actual.intent is not None
    assert counterfactual.status == 'OPEN' and counterfactual.counterfactual and counterfactual.intent is None
    changed = replace(f, cross=replace(f.cross, contract='JM2609', signal_source='independent-archive'))
    remapped = rules.evaluate_learned_entry(frozen, changed, as_of=f.cross.confirmed_at)
    assert remapped.status == actual.status and remapped.intent.contract == 'JM2609'


def test_geometry_gap_and_beyond_observed_boundary_abstain(frozen):
    for height, expected in ((D(5), 'WAIT_EVIDENCE'), (D(7), 'DO_NOT_OPEN'), (D(9), 'WAIT_EVIDENCE'), (D(-2), 'WAIT_EVIDENCE')):
        f = _factors(height)
        assert rules.evaluate_learned_entry(frozen, f, as_of=f.cross.confirmed_at).status == expected


def test_cannot_mix_products_frequencies_directions_or_unproven_inputs(frozen):
    f = _factors(D(2))
    for scope, contract in ((ChartScope('jm', '15m', 'SHORT'), 'JM2605'), (ChartScope('jm', '30m', 'LONG'), 'JM2605'),
                            (ChartScope('sa', '15m', 'LONG'), 'SA2605'), (f.cross.scope, 'SA2605')):
        wrong = replace(f, cross=replace(f.cross, scope=scope, contract=contract))
        answer = rules.evaluate_learned_entry(frozen, wrong, as_of=f.cross.confirmed_at)
        assert answer.status == 'WAIT_EVIDENCE' and answer.intent is None
    future = rules.evaluate_learned_entry(frozen, f, as_of=f.cross.confirmed_at - timedelta(microseconds=1))
    assert future.reasons == ('COMPLETED_CROSS_UNAVAILABLE',)
    for missing in (replace(f, actual_volume=None), replace(f, previous_volume=None), replace(f, previous_volume=D(0))):
        for extra in ({}, {'counterfactual_volume': f.actual_volume}):
            answer = rules.evaluate_learned_entry(frozen, missing, as_of=f.cross.confirmed_at, **extra)
            assert answer.reasons == ('VOLUME_COMPARISON_UNPROVEN',) and answer.intent is None


def test_market_observation_rejects_post_hoc_near_zero_evidence():
    opts = inputs(D(2))
    o = opts.pop('observation')
    review = EntryNearZero(o.contract, o.frequency, o.bar_end, AT + timedelta(days=1), 'manual',
                          'owner-reviewed', 'POST_HOC_CONTEXT_ASSUMPTION')
    with pytest.raises(ValueError, match='REVIEW_LABEL_NOT_MARKET_FACT'):
        rules.market_entry_factors(replace(o, near_zero=review), as_of=AT, **opts)


def test_profile_is_deterministic_and_rejects_tampering_and_external_hash_drift(frozen):
    data = rules.entry_model_payload(frozen)
    assert rules.load_entry_model(data, expected_sha256=frozen.model_sha256) == frozen
    with pytest.raises(ValueError, match='MODEL_IDENTITY'):
        rules.load_entry_model(data, expected_sha256='a' * 64)
    changed = replace(frozen, training_sha256='a' * 64)
    with pytest.raises(ValueError, match='MODEL_IDENTITY'):
        rules.evaluate_learned_entry(changed, _factors(D(2)), as_of=AT)
    data['profiles'][0]['geometry'][1]['near_through'] = '300'
    with pytest.raises(ValueError, match='MODEL_IDENTITY'):
        rules.load_entry_model(data)


def test_lone_or_conflicting_volume_charts_cannot_promote_a_midpoint_action():
    for others in ((_example(D(3), 15, action=None),), (_example(D(3), 15, action='OBSERVE'),)):
        model = rules.fit_entry_model((_example(D(2), 0), *others))
        decision = rules.evaluate_learned_entry(model, _factors(D(2)), as_of=AT)
        assert decision.reasons == ('SUPPORTED_VOLUME_AND_CONTEXT_COMBINATION_UNPROVEN',)
        assert decision.intent is None


def test_actual_chart_report_keeps_blind_and_hypothetical_evidence_separate():
    if not (study.OWNER / '03/replay.json').is_file():
        pytest.skip('opened Original archives unavailable')
    cases = study.training_cases()
    model, report = study.study(cases)
    assert report['original_blind_scoring'] is False
    assert report['label_denominators'] == {'unique_charts': 27, 'geometry': 24, 'actual_action': 12, 'counterfactual_action': 16}
    assert sum(p.training_charts for p in model.profiles) == 27
    assert report['cases']['A12a']['runs']['training_replay']['decisions'][1]['inference']['status'] == 'WAIT_EVIDENCE'
    for case in report['cases'].values():
        for mode in case['runs'].values():
            for decision in mode['decisions']:
                if decision['review']['counterfactual']:
                    assert decision['inference']['intent'] is None

from copy import deepcopy
from decimal import Decimal
from fractions import Fraction

import pytest

from scripts.research import subing_adaptive_calibration43 as calibration


@pytest.fixture(scope='module')
def report():
    return calibration.replay()


def test_geometry_keeps_coverage_abstentions_and_original_counterexamples(report):
    counts = report['counts']
    assert [sum(value for key, value in counts.items()
                if key.startswith('geometry04:') and key.endswith(':' + outcome))
            for outcome in ('MATCH', 'DIFFERENCE', 'ABSTAIN', 'OUT_OF_SCOPE')] == [11, 1, 11, 4]
    charts = report['charts']
    assert charts['J2']['geometry04_grade'] == 'DIFFERENCE'
    assert charts['J2']['physical04']['geometry'] == 'FAR'
    assert {v['verdict'] for vote in charts['J2']['physical04']['votes'].values() for v in vote.values()} == {'FAR'}
    assert charts['A29']['label_geometry'] == 'FAR'
    assert charts['A34']['label_geometry'] == 'NEAR'
    for key in ('A29', 'A34'):
        assert charts[key]['historical_geometry'] == 'FAR'
        assert charts[key]['physical04'] is None
    assert report['independent_score'] is None
    assert report['intent'] is None


def test_d3_distinguishes_real_actions_from_labelled_volume_counterfactuals(report):
    charts = report['charts']
    short = charts['A30']['physical04']
    assert short['geometry'] == 'UNPROVEN'
    assert short['votes']['60']['price']['count'] == 46
    assert short['votes']['60']['price']['reason'] == 'INSUFFICIENT_CROSSES'
    assert charts['A31']['physical04']['registered']['relative04'] == 'OPEN_SHORT'
    assert charts['J3']['physical04']['registered']['relative04'] == 'OPEN_LONG'
    assert Fraction(charts['J3']['volume']['raw_ratio']) == Fraction(21038, 23589)
    assert charts['A4']['historical_lanes']['47713'] == 'OBSERVE'
    assert '不用考虑缩量' in report['a23_correction']
    assert charts['J3']['historical_lanes']['22410'] == 'OPEN_LONG'
    assert report['counts']['actual04:MATCH'] == 5
    assert report['counts']['actual04:DIFFERENCE'] == 5
    assert report['counts']['actual04:ABSTAIN'] == 7
    assert report['counts']['trend05:NON_A27'] == 4
    assert report['counts']['trend05:OUT_OF_SCOPE'] == 29


def test_v_charts_preserve_external_scope_and_strict_upper_feature_disagreement(report):
    cases = report['short_charts']
    assert [case['prior_in_open_fold'] for case in cases.values()] == [0, 2, 6, 9, 0, 4]
    assert {case['candidate_scope'] for case in cases.values()} == {'OUT_OF_SCOPE'}
    assert {case['history_status'] for case in cases.values()} == {'LISTING_PREFIX_UNPROVEN'}
    assert all(calibration.AT(case['upper']['known_at']) < calibration.AT(case['at']) for case in cases.values())
    for key, label in (('V02', 'OBSERVE'), ('V05', 'OPEN_SHORT'), ('V06', 'OPEN_SHORT')):
        case = cases[key]
        assert case['upper']['current_delta'] < 0 < case['upper']['slope']
        assert case['labels']['actual'] == case['labels']['equal'] == label
    assert cases['V03']['upper']['current_delta'] == Decimal('24.183107')
    assert cases['V03']['labels']['actual'] == 'OBSERVE'


def test_v_witness_rejects_upper_confirmation_at_signal():
    item = calibration._load('answers')['items']['V02']
    record = calibration._load('seal')['data']['records']['V02']
    event = deepcopy(calibration.archive.load(expected_sha256=calibration.short.ARCHIVE)['events'][record['event']])
    event['higher']['60m'][-1]['confirmed_at'] = item['at']
    with pytest.raises(ValueError, match='CALIBRATION43_UPPER_STRICT_BEFORE'):
        calibration._upper_witness(event, item)

from collections import defaultdict
from fractions import Fraction

from scripts.research.subing_adaptive_geometry48 import _agreement, _case, _counts, _key, _quartiles


def test_timezone_and_source_duplicates_are_one_scoring_identity():
    key1 = _key('jm', 'JM2305.DCE', '30m', '2023-01-10', '2023-01-09T22:00:00+08:00', 'SHORT')
    key2 = _key('jm', 'JM2305', '30m', '2023-01-10', '2023-01-09T14:00:00+00:00', 'SHORT')
    assert key1 == key2
    shared = {'geometry': 'NEAR', 'original_height': '0.23456743'}
    match = {key1: {'height': '0.23456742', 'source': 'bar',
                    'half_median': {'verdict': 'NEAR'}, 'relative04': {'verdict': 'UNPROVEN'}}}
    case = _case(key1, [dict(shared, batch=27), dict(shared, batch=37)], match, set(), defaultdict(list))
    summary = _counts([case])
    assert summary['unique_cases'] == summary['scored'] == 1
    assert summary['metrics']['half_median']['all_agreement'] == '1'
    assert summary['metrics']['relative04']['abstain'] == 1
    assert summary['metrics']['relative04']['determined_agreement'] is None


def test_different_truth_and_different_physical_heights_cannot_be_scored():
    key = _key('jm', 'JM2305', '30m', '2023-01-10', '2023-01-09T22:00:00+08:00', 'SHORT')
    near = {'geometry': 'NEAR', 'original_height': '0.25'}
    old_height = _case(key, [near], {key: {'height': '0.3'}}, set(), defaultdict(list))
    assert old_height['status'] == 'ORIGINAL_HEIGHT_CONFLICT'
    conflict = _case(key, [near, {'geometry': 'FAR'}], {}, set(), defaultdict(list))
    assert conflict['status'] == 'CONFLICTING_HUMAN_ANSWERS'


def test_unsupported_frequency_is_distinct_from_matched_model_abstention():
    key = _key('jm', 'JM2305', '5m', '2023-01-10', '2023-01-09T22:00:00+08:00', 'SHORT')
    case = _case(key, [{'geometry': 'NEAR'}], {}, set(), defaultdict(list))
    assert case['status'] == 'UNSUPPORTED_FREQUENCY'
    assert _counts([case])['metrics']['half_median']['all_agreement'] is None
    assert _agreement('UNPROVEN', 'UNPROVEN') == 'BOTH_ABSTAIN'


def test_fixed_quantiles_exclude_missing_scales_and_keep_count():
    assert _quartiles([Fraction(1), None, Fraction(9)]) == dict(n=2, missing=1, p25='3', p50='5', p75='7')

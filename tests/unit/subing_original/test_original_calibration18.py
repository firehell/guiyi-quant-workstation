from copy import deepcopy
from datetime import timedelta
from fractions import Fraction
import json

import pytest

from scripts.research import subing_original_calibration18 as review


def test_neutral_questions_bind_exact_control_ids_and_no_answers():
    questions = review.questions()
    assert len(questions) == 21
    assert len({row['stamp'] for row in questions.values()}) == 3
    assert sum(bool(row['options']) for row in questions.values()) == 18
    assert list(questions)[::7] == ['J1-交点', 'J2-交点', 'J3-交点']
    assert all(set(question) == {'stamp', 'options'} for question in questions.values())
    assert not hasattr(review, 'compare')
    proof = review._compare({})
    assert proof['answered'] == 0 and proof['unanswered'] == 18
    assert proof['comparisons'] == proof['notes'] == {}
    assert proof['counts'] == {'earlier': {}, 'held_out': {}}


def test_partial_response_isolated_and_no_new_label_updates():
    questions = review.questions()
    one = next(key for key in questions if key.startswith('J2-实量-'))
    untouched = next(key for key in questions if key.startswith('J2-95%-'))
    proof = review._compare({one: '观察', 'J1-交点': '无法判断', 'J3-备注': '  fixture remark  '})
    assert set(proof['comparisons']) == {one, 'J1-交点'} and proof['unanswered'] == 16
    assert proof['notes'] == {'J3-备注': 'fixture remark'}
    assert proof['comparisons']['J1-交点']['earlier'] == {'status': 'OWNER_UNCERTAIN'}
    assert proof['comparisons']['J1-交点']['held_out'] == {'status': 'OWNER_UNCERTAIN'}
    for mode in ('held_out', 'earlier'):
        assert proof['comparisons'][one][mode]['status'] in {'ABSTAIN', 'AGREE', 'DIFFER'}
        assert sum(proof['counts'][mode]['actual'].values()) == 1
    assert untouched not in json.dumps(proof, ensure_ascii=False)
    assert proof['blind_score'] is None and proof['intent'] is None and proof['rule_updated'] is False


@pytest.mark.parametrize('answers,match', [({'J2-95%-0手': '开多'}, 'UNKNOWN_ANSWER_KEY'),
                                         ({'J1-交点': '开多'}, 'INVALID_ANSWER_VALUE'),
                                         ({'J1-交点': ''}, 'INVALID_ANSWER_VALUE')])
def test_unknown_control_and_wrong_option_fail_closed(answers, match):
    with pytest.raises(ValueError, match=match):
        review._compare(answers)


def test_exact_arithmetic_rounds_half_up_and_does_not_assign_gap_edges():
    assert review._lots({'previous_volume': '50.00', 'actual_volume': '52'}) == {
        'actual': 52, '95': 48, '97': 49, '99': 50, '100': 50}
    huge = 10**36 + 13
    interval = review._interval({'lo': Fraction(1, 3), 'hi': Fraction(2, 3)}, huge)
    open_from, observe_to = (2 * huge + 2) // 3, huge // 3
    assert interval['open_from'] == open_from and interval['observe_through'] == observe_to
    assert review._count_status(interval, observe_to) == 'OBSERVE'
    assert review._count_status(interval, observe_to + 1) == 'GAP'
    assert review._count_status(interval, open_from - 1) == 'GAP'
    assert review._count_status(interval, open_from) == 'OPEN'
    for bounds, status in (({'lo': None, 'hi': Fraction(1)}, 'NO_SUPPORT'),
                           ({'lo': Fraction(1), 'hi': Fraction(1)}, 'CONFLICT')):
        assert review._count_status(review._interval(bounds, 50), 49) == status


def test_earlier_requires_both_clocks_and_leaveout_is_entire_physical_chart():
    data = review._load()
    own = data['cases']['A9']
    t = own['factors']
    duplicate = deepcopy(own)
    duplicate['review_identity'] = 'alternate-review-cannot-restore-target'
    later_known = deepcopy(data['cases']['A8'])
    later_known['factors']['cross']['confirmed_at'] = (
        review._dt(t['cross']['confirmed_at']) + timedelta(microseconds=1)).isoformat()
    cases = dict(same_image=duplicate, late_receipt=later_known)
    assert not review._donors(t, cases, earlier=True)
    assert review._donors(t, cases, earlier=False) == (later_known,)
    visible = deepcopy(data)
    first = min(visible['visible'])
    visible['cases']['A9']['factors']['trading_day'] = visible['forecasts'][first]['facts']['trading_day']
    with pytest.raises(ValueError, match='PREFIX_OR_DAY'):
        list(review._rows(visible))


def test_old_chart_and_source_replay_exposes_only_safe_aggregate():
    audit = review.audit()
    assert audit['verified_market_coverage'] == {'training': 35, 'development': 19}
    assert audit['verified_frozen_probe_pairs'] == 108 and audit['underlying_chart_count'] == 3
    original = audit['A9_A15_original']
    assert original['physical_charts'] == 1
    assert original['scenario_quantities']['97'] == 85899 and original['scenario_quantities']['99'] == 87670
    gap = original['integer_gap_in_original_chart']
    assert gap['unknown_from'] == 85900 and gap['unknown_through'] == 87669
    for mode, expected in (('earlier', (11, 6, 8)), ('held_out', (15, 9, 12))):
        summary = audit['historical_checks'][mode]['counts']
        assert tuple(summary[group]['agree'] for group in ('geometry', 'actual', 'hypothetical')) == expected
    fixed = audit['without_quantity_threshold']
    assert fixed['can_replace_shrinkage_rule'] is False
    assert fixed['equal_volume_controlled']['earlier']['counts'] == {'AGREE': 3, 'ABSTAIN': 9}
    assert fixed['equal_volume_controlled']['held_out']['counts'] == {'AGREE': 7, 'ABSTAIN': 5}
    serial = json.dumps(audit)
    assert all(item not in serial for item in ('J1-','J2-', 'J3-', 'forecasts', 'visible'))

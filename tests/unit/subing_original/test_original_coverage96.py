from fractions import Fraction as F

import pytest

from scripts.research import subing_original_coverage96 as audit


def _anchor(name, label, points, price):
    return audit.Anchor(name, 'JM2605', '2026-03-17', name, label, F(points), F(price))


def test_exact_envelope_keeps_the_crossing_of_two_different_near_bounds():
    a, b = _anchor('a', 'NEAR', 6, 6), _anchor('b', 'NEAR', 10, 20)
    pieces = audit.envelope([a, b], 'NEAR')
    assert [(p['start'], p['until'], p['intercept'], p['slope'], p['examples']) for p in pieces] == [
        ('0', '6', '0', '1', ['a']), ('6', '12', '6', '0', ['a']),
        ('12', '20', '0', '1/2', ['b']), ('20', None, '10', '0', ['b'])]
    at_knot = audit.diagnose(F(6), F(12), [a, b])
    assert at_knot['verdict'] == 'NEAR' and at_knot['support']['NEAR'] == ['a', 'b']
    assert at_knot['boundary']['NEAR']['examples'] == ['a', 'b']


def test_two_sided_gap_allows_even_equality_but_keeps_uncertainty_inside():
    near, far = _anchor('near', 'NEAR', 2, 1000), _anchor('far', 'FAR', 4, 1000)
    donors = [near, far]
    assert audit.diagnose(F(3), F(1000), donors)['reason'] == 'BRACKETED_UNCLASSIFIED'
    assert audit.diagnose(F(4), F(1000), donors)['verdict'] == 'FAR'
    pieces = {label: audit.envelope(donors, label) for label in audit.LABELS}
    assert audit._closest_gap(donors, pieces) == dict(close='1000', height_gap='2')


def test_no_anchor_one_sided_exterior_and_incomparability_are_distinct():
    a = _anchor('a', 'NEAR', 2, 1000)
    assert audit.diagnose(F(1), F(900), [])['reason'] == 'NO_GROUP_EXAMPLE'
    outside = audit.diagnose(F(3), F(900), [a])
    assert outside['reason'] == 'UNPROVEN_OUTSIDE_SINGLE_SIDED_EVIDENCE'
    crossed = audit.diagnose(F(1), F(400), [a])
    assert crossed['reason'] == 'INCOMPARABLE_UNCLASSIFIED'
    assert crossed['anchor_relations']['NEAR'] == {'a': 'INCOMPARABLE'}
    assert audit.physical('JM2605.DCE') == audit.physical('JM2605')


@pytest.mark.skipif(not (audit.transfer.OUTPUT / f'{audit.TRANSFER}.json').is_file(),
                    reason='Requires the fixed local research evidence')
def test_archived_518_and_exact_group_frontiers():
    result = audit.study()
    assert len(result['rows']) == 518
    panels = result['groups']
    expected = {'LONG_POS': (152, 149, 147, 2), 'LONG_NEG': (131, 123, 114, 9),
                'SHORT_POS': (37, 20, 17, 3), 'SHORT_NEG': (198, 65, 58, 7)}
    for name, numbers in expected.items():
        g = panels[name]
        assert (g['n'], g['modes'][audit.distance.DAY]['geometry']['NEAR'],
                g['modes'][audit.distance.OTHER]['geometry']['NEAR'], g['lost_with_own_month']['NEAR']) == numbers
    assert panels['LONG_NEG']['modes'][audit.distance.OTHER]['geometry']['FAR'] == 1
    assert panels['LONG_NEG']['lost_requiring_earlier_other_month'] == {'NEAR': 114, 'FAR': 1}
    assert {row['examples'][0] for p in panels.values() for pieces in p['pieces'].values() for row in pieces} == {
        'A34', 'A29', 'J2', 'A13b', 'A31', 'A30'}
    assert all(not panels[g]['pieces']['FAR'] for g in ('SHORT_POS', 'SHORT_NEG'))

from decimal import Decimal as D

import pytest

from scripts.research import subing_original_joint95 as audit


def test_a16_and_a25_remain_earlier_even_with_near_and_an_inside_box():
    state = dict(state=audit.INSIDE, reason='P18_UNPROVEN')
    for why in ('A16_OPPOSITE_30M_AND_60M_AVERAGES', 'LOCAL_AVERAGE_NOT_WITH_TRADE',
                'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE', 'A32_PRIOR_15M_CLOSE_ABOVE_EMA21'):
        assert audit.reachability(why, 'NEAR', state) == 'EARLIER_GATE'


def test_after_first_break_and_first_box_line_are_not_p18():
    reentry = dict(state='AFTER_FIRST_EXIT_BACK_INSIDE', reason=audit.opening.P17)
    first_line = dict(state=audit.FIRST, reason=audit.opening.FIRST)
    assert audit.reachability(audit.GEOMETRY, 'NEAR', reentry) == 'P17_PASSED'
    assert audit.reachability(audit.GEOMETRY, 'UNPROVEN', reentry) == 'D3_ONLY'
    assert audit.reachability(audit.GEOMETRY, 'NEAR', first_line) == 'FIRST_BOX_LINE'


def test_p18_does_not_prove_geometry_or_extend_to_short():
    long = dict(state=audit.INSIDE, reason='P18_UNPROVEN')
    short = dict(state=audit.INSIDE, reason='P18_SCOPE_UNPROVEN')
    assert audit.reachability(audit.GEOMETRY, 'UNPROVEN', long) == 'D3_AND_P18'
    assert audit.reachability(audit.GEOMETRY, 'NEAR', long) == 'P18_AFTER_NEAR'
    assert audit.reachability(audit.GEOMETRY, 'FAR', long) == 'GEOMETRY_FAR'
    assert audit.reachability(audit.GEOMETRY, 'NEAR', short) == 'P18_SCOPE_UNPROVEN'


@pytest.mark.skipif(not (audit.opening.OUTPUT / f'{audit.scope.OPENING86}.json').is_file(),
                    reason='Requires fixed local market and previously answered evidence')
def test_actual_closed_market_confirms_p18_premise_and_smallest_remainder():
    result = audit.study()
    assert result['market']['n'] == 1379 and result['market']['total']['live_open'] == 0
    one, two = result['figures']
    assert one['owner'] == 'OPEN_LONG' and one['observed_action'] == 'DO_NOT_OPEN'
    assert one['prior'] == 'A16_OPPOSITE_30M_AND_60M_AVERAGES'
    assert [one['higher'][f]['slope'] for f in ('30m', '60m')] == [D('-.579458'), D('.132765')]
    assert not one['would_reach_p18_if_only_d3_resolved']
    assert two['owner'] == 'WAIT' and two['state'] == 'D3_AND_P18'
    assert two['would_reach_p18_if_only_d3_resolved']
    orig, revised = (result['answered'][era] for era in audit.ceiling.ERAS)
    assert [x['overall']['retrospective_exact'] for x in (orig, revised)] == [49, 51]
    assert revised['overall']['p18_permission_gains'] == 0
    assert revised['overall']['p18_permission_losses'] == 2
    a12c, = (c for c in revised['cases'] if c['stage'] == 'P18_AFTER_NEAR')
    assert a12c['name'] == 'A12c'
    assert len(a12c['quantities']) == 2 and all(q['answers'] == ['OBSERVE'] for q in a12c['quantities'])
    assert all(q['difference'] == 'EXPLICIT_OBSERVE_VS_TECHNICAL_WAIT' for q in a12c['quantities'])
    u01, v05 = [next(c for c in revised['cases'] if c['name'] == k) for k in ('U01', 'V05')]
    assert (u01['a27_scope'], v05['a27_scope']) == (audit.scope.DIRECT, audit.scope.OTHER)
    assert u01['conditional_if_p18_allowed'] == v05['conditional_if_p18_allowed'] is None
    assert {r['example'] for r in result['earlier_a32']} == {'A32-1', 'A32-2'}

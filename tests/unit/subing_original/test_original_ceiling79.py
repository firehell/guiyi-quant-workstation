from decimal import Decimal as D

import pytest

from scripts.research import subing_original_ceiling79 as audit
from tests.unit.subing_original.test_adaptive_rules62 import _facts


OPTIONS = {'NEAR': 'OPEN_LONG', 'FAR': 'DO_NOT_OPEN', 'UNPROVEN': 'WAIT_EVIDENCE'}


def test_two_individually_possible_quantities_can_conflict_as_one_chart():
    items = {D(10): dict(answers=['OPEN_LONG']), D(20): dict(answers=['DO_NOT_OPEN'])}
    result = audit.score(OPTIONS, items, 'NEAR')
    assert result['independent'] == 2 and result['additional_shared_loss'] == 1
    assert result['joint'] == result['single_action_unrestricted'] == result['oracle'] == 1
    assert result['minimum_conflict'] == result['minimum_joint_only_conflict'] == (D(10), D(20))
    assert result['maximizers'] == ['NEAR', 'FAR']
    assert [r['status'] for r in result['held_out'].values()] == ['DIFFERENT', 'DIFFERENT']


def test_observation_is_singleton_obstruction_even_with_unrestricted_geometry():
    items = {D(10): dict(answers=['OBSERVE']), D(20): dict(answers=['OPEN_LONG'])}
    result = audit.score(OPTIONS, items, 'NEAR')
    assert result['minimum_conflict'] == (D(10),)
    assert not result['minimum_joint_only_conflict']
    assert result['irreducible_singleton'] == 1 and result['additional_shared_loss'] == 0
    assert result['held_out'][D(10)]['status'] == 'DIFFERENT'
    assert result['held_out'][D(20)]['status'] == 'CONFLICTING_TRAINING_QUANTITIES'


def test_equal_volume_lanes_are_one_market_input_with_both_constraints():
    lanes = [dict(lane='actual', quantity=D('10.000'), original='OBSERVE', revised='OPEN_LONG'),
             dict(lane='old:10', quantity=D(10), original='OPEN_LONG', revised='OPEN_LONG')]
    early = audit.score(OPTIONS, audit.merged(lanes, 'original'), 'NEAR')
    newer = audit.score(OPTIONS, audit.merged(lanes, 'revised'), 'NEAR')
    assert early['n'] == newer['n'] == 1
    assert early['joint'] == early['single_action_unrestricted'] == 0
    assert newer['joint'] == newer['single_action_unrestricted'] == 1
    assert newer['held_out'][D(10)]['status'] == 'NO_OTHER_QUANTITY'


def test_forced_geometry_respects_direction_and_opening_evidence():
    range_pass = audit.gate.e.opening.RangeDecision('P17_RANGE_EXIT_CONFIRMED')
    direction_block = audit.forced(_facts(opposed=True), None, range_pass, [('shrinking', D(44))])
    for decision in direction_block.values():
        assert {x['median']['action'] for x in decision.values()} == {'DO_NOT_OPEN'}
        assert {x['median']['reason'] for x in decision.values()} == {'A16_OPPOSITE_30M_AND_60M_AVERAGES'}
    missing_range_proof = audit.gate.e.opening.RangeDecision('P18_UNPROVEN')
    opening_block = audit.forced(_facts(), None, missing_range_proof, [('shrinking', D(44))])
    assert opening_block['NEAR']['shrinking']['median']['before'] == 'OPEN_LONG'
    assert opening_block['NEAR']['shrinking']['median']['action'] == 'WAIT_OPENING_RANGE'
    assert opening_block['UNPROVEN']['actual']['median']['action'] == 'WAIT_EVIDENCE'
    assert opening_block['FAR']['equal']['median']['action'] == 'DO_NOT_OPEN'


@pytest.mark.skipif(not (audit.gate.OUTPUT/(audit.REVIEW+'.json')).is_file(),
                    reason='Requires the fixed, locally archived answered market scope')
def test_all_answered_physical_prefixes_and_archived_revision_scope(tmp_path):
    output = audit.study(tmp_path)
    assert output.stem == '1a71942201500b83fe8ecca5d55fbcd4a6dc76ccb9ffd8a5dc419ba5af64ba5c'
    report = audit.gate.h.d.read(tmp_path, output.stem)
    for era, expected in [('original', (19, 49, 51)), ('revised', (20, 51, 53))]:
        groups = report['results'][era]
        assert [groups[g]['totals']['n'] for g in ('actual', 'equal', 'legacy', 'union')] == [35, 32, 23, 80]
        counts = groups['union']['totals']
        assert (counts['original'], counts['oracle'], counts['joint']) == expected
        assert counts['joint'] == counts['independent']
        assert counts['single_action_unrestricted'] == 70
    assert report['results']['revised']['union']['irreducible'] == {
        'A16_OPPOSITE_30M_AND_60M_AVERAGES': 5, 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE': 11,
        'ACTION_NOT_EXPRESSED_BY_GEOMETRY': 7, 'LOCAL_AVERAGE_NOT_WITH_TRADE': 2, 'P18_UNPROVEN': 2}
    assert report['revisions']['changed'] == [
        [['U01'], 'actual', 'OPEN_SHORT', 'DO_NOT_OPEN'], [['A4'], 'old:47713', 'OBSERVE', 'OPEN_LONG']]
    cases = {x['names'][0]: x for x in report['rows']}
    assert cases['A12b']['geometry_options'] == OPTIONS
    assert cases['A12c']['geometry_options']['NEAR'] == 'WAIT_OPENING_RANGE'
    assert all(row['key'][3] <= '2026-03-31' for row in cases.values())

from collections import Counter
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_gate71 as gate
from tests.unit.subing_original.test_adaptive_rules62 import _facts


MARKET = '9b1d0257aadadb3aec05761ba17961f2caa3a1de5b4d36e8cbbb6b6c6458ac50'
SCORED = '8118dc3c300ef10980bf814ea0608f701128016a4d3d8592e45b582198cf1060'


@pytest.fixture(scope='module')
def rebuilt(tmp_path_factory):
    if not (gate.separation.OUTPUT/(gate.ORIGINAL+'.json')).is_file():
        pytest.skip('Requires the local opened market and answer archives')
    return gate.study(tmp_path_factory.mktemp('gate71'))


def test_dual_entry_rebuilds_fixed_receipts(rebuilt):
    result = rebuilt
    assert result.stem == SCORED
    assert (result.parent/'market'/(MARKET+'.json')).exists()


def test_only_missing_geometry_changes_history_actions(rebuilt):
    market = gate.h.d.read(rebuilt.parent/'market', MARKET)
    results = Counter()
    for row in market['rows']:
        actual, equal = [row['lanes'][k] for k in ('actual', 'equal')]
        assert not actual['hypothetical'] and equal['hypothetical']
        assert actual['original'] == equal['original']
        assert actual['median'] == equal['median']
        original, candidate = actual['original'], actual['median']
        results[original['reason'] == gate.GEOMETRY, candidate['action']] += 1
        if original['reason'] != gate.GEOMETRY:
            assert (candidate['action'], candidate['reason']) == (original['action'], original['reason'])
        if candidate['action'].startswith('OPEN_'):
            assert row['range_reason'] == 'P17_RANGE_EXIT_CONFIRMED'
    assert results == {
        (False, 'DO_NOT_OPEN'): 726, (True, 'DO_NOT_OPEN'): 225, (True, 'WAIT_OPENING_RANGE'): 87,
        (True, 'OPEN_LONG'): 187, (True, 'OPEN_SHORT'): 154,
    }


def test_a23_and_a25_amendments_keep_original_answer_scope(rebuilt):
    result = gate.h.d.read(rebuilt.parent, SCORED)
    cases = {x['names'][0]: x for x in result['cases']}
    assert len(cases) == 35
    assert sum(x['answers']['original']['equal'] is not None for x in cases.values()) == 32
    a12b = cases['A12b']
    assert a12b['answers']['original'] == {'actual': 'OBSERVE', 'equal': 'OPEN_LONG'}
    assert all(a12b['lanes'][lane]['median']['action'] == 'OPEN_LONG' and
               a12b['lanes'][lane]['original']['action'] == 'WAIT_EVIDENCE' for lane in ('actual', 'equal'))
    u01 = cases['U01']['answers']
    assert u01['original'] == {'actual': 'OPEN_SHORT', 'equal': 'OPEN_SHORT'}
    assert u01['revised'] == {'actual': 'DO_NOT_OPEN', 'equal': 'OPEN_SHORT'}
    [a4] = [x for x in result['historical_volume'] if x['original'] != x['revised']]
    assert (a4['case'], a4['lane'], a4['original'], a4['revised']) == ('A4', '47713', 'OBSERVE', 'OPEN_LONG')
    assert a4['decision']['hypothetical'] and a4['decision']['median']['action'] == 'OPEN_LONG'


def test_a16_and_p17_still_bind_after_the_geometry_substitution():
    scale = dict(verdict='NEAR', reason='RANK59_AT_OR_BELOW_MEDIAN')
    p17 = gate.e.opening.RangeDecision('P17_RANGE_EXIT_CONFIRMED')
    blocked = gate.compare(_facts(opposed=True), None, p17, scale, D(44))
    assert blocked['median']['reason'] == 'A16_OPPOSITE_30M_AND_60M_AVERAGES'
    assert blocked['median']['action'] == blocked['original']['action'] == 'DO_NOT_OPEN'
    waiting = gate.e.opening.RangeDecision('P18_UNPROVEN')
    actual = gate.compare(_facts(), None, waiting, scale)
    assert actual['original']['action'] == 'WAIT_EVIDENCE'
    assert actual['median']['before'] == 'OPEN_LONG'
    assert actual['median']['action'] == 'WAIT_OPENING_RANGE'

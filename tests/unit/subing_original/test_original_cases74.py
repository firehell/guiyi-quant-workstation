from dataclasses import replace
from datetime import timedelta

import pytest

from scripts.research import subing_original_cases74 as cases


@pytest.fixture(scope='module')
def evidence():
    return cases.report()


def test_s6_same_given_receipts_only_change_third_inside_obligation(evidence):
    replay = evidence['S6']
    assert replay['market_prefix_formed_without_answer']
    assert cases.AT(replay['source']['known_at']) == cases.BOX_AT + cases.legacy.old.TICK
    plain = replay['baseline']
    scoped = replay['given_reviewed']
    assert plain[-2]['exit'] is None and plain[-1]['result'] == 'NO_MATCHING_OBLIGATION'
    assert [row['inside_streak'] for row in scoped if 'frequency' in row] == [0, 1, 2, 3]
    close = scoped[-2]
    assert close['frequency'] == '30m' and close['lots'] == 3
    assert close['exit']['reasons'] == [cases.s2.SHORT_BOX_INSIDE]
    assert cases.AT(close['exit']['confirmed_at']) == cases.THIRD_INSIDE + cases.legacy.old.TICK
    receipt = scoped[-1]['fill']
    assert cases.AT(receipt['fill_at']) == cases.REDUCE_FILL
    assert receipt['decision_id'] == close['exit']['intent_id']
    assert (receipt['quantity'], cases.D(receipt['price']), receipt['fee_kind']) == (1, cases.D('1074.5'), 'close_today')
    assert (replay['baseline_lots'], replay['reviewed_lots']) == (3, 2)


def test_matching_autonomous_clock_and_lots_do_not_match_the_s6_management_basis(evidence):
    for account in evidence['original71'].values():
        events = account['events']
        assert account['entry_signal']['frequency'] == '15m'
        assert events[0]['lots_after'] == 4
        assert cases.AT(events[3]['fill']['fill_at']) == cases.OPEN_FILL + timedelta(minutes=30)
        assert events[3]['lots_after'] == 3
        assert 'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED' in events[4]['reasons']
        assert events[-1]['frequency'] == '15m' and events[-1]['lots'] == 3
        assert 'S1_EARLIER_PREVIOUS_HIGH_ACTION_UNRESOLVED' in events[-1]['reasons']
        assert events[-1]['exit'] is None
    assert evidence['S7']['source']['simultaneous_cross'] == 'NONE'
    assert evidence['S7']['action'] == 'SHAPE_ONLY'


def test_explicit_witness_rejects_new_geometry_or_the_wrong_opening_size(evidence):
    replay = evidence['S6']
    box = cases.s2.short.RangeReentry(cases.CONTRACT, cases.FREQUENCY, cases.D(1074), cases.D('1099.5'),
                                       cases.AT(replay['source']['known_at']), cases.ORIGIN, cases.D(1070),
                                       replay['given_reviewed'][-2]['exit']['evidence_ids'][-1])
    opening = cases._fill(replay['receipts'][0])
    witness = cases.ReviewedS6(box, opening, cases.OWNER)
    with pytest.raises(ValueError, match='CASES74_REVIEWED_S6_SCOPE'):
        replace(witness, box=replace(box, lower=cases.D('1073.5')))
    with pytest.raises(ValueError, match='CASES74_REVIEWED_S6_SCOPE'):
        replace(witness, opening=replace(opening, quantity=3))
    with pytest.raises(ValueError, match='CASES74_REVIEWED_S6_SCOPE'):
        replace(witness, opening=replace(opening, fill_id='same-clock-other-account'))
    manager = object.__new__(cases.ManagementReplay)
    manager.uses_s6 = True
    reduction = cases._fill(replay['receipts'][1])
    with pytest.raises(ValueError, match='CASES74_GIVEN_RECEIPT'):
        manager.receive(replace(reduction, fee=reduction.fee+1))
    with pytest.raises(ValueError, match='CASES74_REVIEWED_S6_SCOPE'):
        replace(witness, box=replace(box, source_identity='GIVEN_RESEARCH_BOX:another-box'))

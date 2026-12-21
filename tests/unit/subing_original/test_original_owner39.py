from decimal import Decimal as D

import pytest

from scripts.research import subing_original_owner39 as study


def test_first_full_30m_mark_and_owner_intent_are_not_a_fill():
    replay, digest = study._before_tail()
    state = replay.study.owner_state
    assert digest == '1da6adbaf2cc3d32ced7d2899d48cb764fffa44d393bb3d693c961bfe4b5c59c'
    assert state.period.active_frequency == '30m' and state.quantity == 4
    assert state.exit_state.pending.remaining == 1 and state.exit_state.first_break_at is None
    assert replay.study.owner_confirmed_previous_low_count == 0
    assert len(replay.study.owner.fills) == 1
    with pytest.raises(ValueError, match='WRONG_QUESTION'):
        study.independent(render=study.previous.NEXT_SEAL)


def test_verified_next_minute_reduction_and_preclose_protection():
    tail = study.tail_checkpoint()
    entry, reduction = tail['fills']
    assert entry['action'] == 'OPEN' and entry['quantity'] == 4
    assert reduction['action'] == 'REDUCE' and reduction['quantity'] == 1
    assert reduction['contract'] == entry['contract'] == 'JM2605'
    assert reduction['fill_at'] == '2026-04-15T06:31:00+00:00'
    assert D(reduction['price']) == D('1079.5')
    assert tail['reason'] is None and tail['quantity'] == 3
    assert tail['sha256'] == study.TAIL and len(tail['minutes']) == 20


def test_eighth_seal_keeps_model_separate_and_does_not_credit_the_owner_path():
    assert study.reviewed_path() == dict(conditional={'MATCH': 6, 'DIFFERENCE': 1},
                                         independent={'NO_MODEL_POSITION': 7}, seal=study.NEXT_SEAL,
                                         reviewed=7, pending=8)

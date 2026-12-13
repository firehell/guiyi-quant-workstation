from decimal import Decimal

import pytest

from scripts.research.subing_adaptive_intersection45 import _entries, screen


AT = '2025-12-08T01:15:00+00:00'
BEFORE = '2025-12-08T01:00:00+00:00'


def _row(action='OPEN_SHORT', geometry='NEAR', known_through=BEFORE):
    return dict(action=action, geometry=geometry, at=AT, side='SHORT',
                history={horizon: dict(known_through=known_through,
                                      scales={scale: {'verdict': 'NEAR'} for scale in ('price', 'atr20')})
                         for horizon in ('20', '60')})


def test_near_only_retains_a_previously_admitted_action():
    assert screen(_row()) == 'OPEN_SHORT'
    for action in ('DO_NOT_OPEN', 'WAIT_EVIDENCE', 'WAIT_OPENING_RANGE'):
        assert screen(_row(action=action)) == action


def test_far_and_abstention_keep_eligible_timed_signals_waiting():
    assert screen(_row(geometry='FAR')) == 'WAIT_EVIDENCE'
    assert screen(_row(geometry='UNPROVEN')) == 'WAIT_EVIDENCE'


def test_recorded_near_reconciles_all_votes_and_prior_clocks():
    with pytest.raises(ValueError, match='NEAR_FEATURE_PREFIX'):
        screen(_row(known_through=AT))
    updated = _row()
    updated['history']['60']['scales']['atr20']['verdict'] = 'FAR'
    with pytest.raises(ValueError, match='NEAR_FEATURE_PREFIX'):
        screen(updated)


def test_actual_open_paths_reconcile_terminal_mark_separately_from_closed_winner():
    candidate = dict(request_id='one', at=BEFORE, side='SHORT', source='tape:1')
    held = dict(request_id='two', at=AT, side='SHORT', source='tape:2')
    inputs = dict(candidates=[candidate, held],
                  rounds=[dict(round_id='one', gross='4.1', fees='0.1')], fills=[
                      dict(action='OPEN', decision_id='one', contract='JM2605', side='SHORT'),
                      dict(action='OPEN', decision_id='two', contract='JM2605', side='SHORT'),
                  ])
    paths, mark = _entries(inputs, dict(terminal_quantity=1, entries=2, net='1.0'))
    assert mark == ('JM2605', held['source'], AT, 'SHORT')
    assert paths[mark] == Decimal('-3')
    assert sum(paths.values()) == Decimal('1')

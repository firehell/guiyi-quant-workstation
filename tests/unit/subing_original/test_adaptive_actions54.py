from datetime import datetime, timezone
from hashlib import sha256
import json

import pytest

from scripts.research import subing_adaptive_actions54 as a


def test_geometry_cannot_clear_slopes_or_opening_range():
    at = datetime(2026, 3, 2, 3, 30, tzinfo=timezone.utc)
    cross = dict(source='target', half_median={'reason': 'HALF_BAND'})
    candidate = dict(target_source='target', direction='LONG', known_at=at, width=28,
                     verdict='NEAR', reason='INNER_QUARTER_OF_SCREEN')
    veto = dict(source='target', confirmed_at=at, side='LONG', aligned=False, reason='LOCAL_AVERAGE_NOT_WITH_TRADE',
                geometry='UNPROVEN', before_range='DO_NOT_OPEN', action='DO_NOT_OPEN', range_reason='P18_UNPROVEN')
    output = a.screen_technical(veto, cross, candidate)
    assert output['action'] == 'DO_NOT_OPEN'
    assert a.project(output, veto, cross, candidate['reason'], 'NEAR')['first'] == 'LOCAL_SLOPE'
    eligible = dict(veto, aligned=True, reason='HALF_BAND', before_range='WAIT_EVIDENCE', action='WAIT_EVIDENCE')
    output = a.screen_technical(eligible, cross, candidate)
    assert output['before_range'] == 'OPEN_LONG'
    assert output['action'] == 'WAIT_OPENING_RANGE'
    assert a.project(output, eligible, cross, candidate['reason'], 'NEAR')['first'] == 'OPENING_RANGE'
    with pytest.raises(ValueError, match='SCREEN_BINDING'):
        a.screen_technical(eligible, cross, dict(candidate, width=56))


def test_original_consensus_and_confirmed_revision_do_not_create_an_action():
    assert a.make_human([])['revised'] is None
    assert a.make_human([{'action': 'OBSERVE'}, {'action': 'OPEN_LONG'}])['status'] == 'CONFLICT'
    old = a.make_human([{'action': 'OBSERVE'}, {'action': 'OBSERVE'}])
    assert old['original'] == old['revised'] == 'OBSERVE'
    assert old['actual_revision'] is None
    assert a.action_class('OBSERVE') == a.action_class('WAIT_EVIDENCE') == 'WAIT'
    assert a.action_class('DO_NOT_OPEN') == 'ABANDON'


def test_sealed_march_action_keeps_human_technical_and_account_separate(tmp_path):
    # Rebuilds from the pinned local receipts, including strict source identity and order events.
    path = a.study(tmp_path)
    raw = path.read_bytes()
    assert path.stem == sha256(raw).hexdigest()
    body = json.loads(raw)
    assert body['independent_score'] is None
    assert body['statuses'] == {'BOUND': 26, 'OUTSIDE_JM15_TEST_FOLDS': 28}
    assert body['scores']['original'] == body['scores']['revised']
    march = next(row for row in body['cases'] if tuple(row['key']) == a.MARCH)
    assert march['human']['original'] == 'OPEN_LONG'
    assert march['human_geometry'] == 'NEAR'
    assert {arm: row['action'] for arm, row in march['technical'].items()} == {
        'half': 'WAIT_EVIDENCE', 'cross_month_A': 'WAIT_EVIDENCE', 'screen28': 'DO_NOT_OPEN'}
    assert all(row['range_reason'] == 'P17_RANGE_EXIT_CONFIRMED' for row in march['technical'].values())
    assert all(not row['attempt'] and not row['fill'] for arm in march['account'].values() for row in arm.values())
    a2 = next(row for row in body['cases'] if row['case_ids'] == ['A2'])
    assert all(row['order_events'][-1]['reason'] == 'SLIPPAGE_OUTSIDE_BAR'
               for arm in a2['account'].values() for row in arm.values())

from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_replay34 as study


@pytest.fixture(scope='module')
def report():
    return study.replay()


def test_short_actual_volume_replay_reconciles_strictly_later_receipts(report):
    result = report['summary']
    assert (result['trading_days'], result['physical_minutes']) == (43, 14715)
    assert result['candidate_actions'] == {'OPEN_SHORT': 3, 'WAIT_EVIDENCE': 10, 'DO_NOT_OPEN': 23}
    assert (result['autonomous_entries'], result['rounds'], result['fills']) == (3, 3, 9)
    assert not (result['terminal_quantity'] or result['terminal_pending_open'] or result['terminal_pending_exit'])
    assert D(result['fees']) == D('166.755')
    assert D(result['final_equity_change']) == D('-2836.755')
    assert D(result['max_drawdown']) == D('6175.887')
    assert report['restart_reconciled'] and report['independent_score'] is None

    rows = [row for row in report['candidates'] if row['action'] == 'OPEN_SHORT']
    fills = [fill for fill in report['fills'] if fill['action'] == 'OPEN']
    assert [(datetime.fromisoformat(fill['fill_at']) - datetime.fromisoformat(row['at'])).seconds
            for row, fill in zip(rows, fills, strict=True)] == [960, 60, 960]
    assert all(fill['side'] == 'SHORT' and fill['contract'] == 'JM2605' for fill in report['fills'])


def test_first_reduction_rebound_second_and_strict_ema_preserve_offsets(report):
    assert [(fill['action'], fill['quantity']) for fill in report['fills']] == [
        ('OPEN', 4), ('CLEAR', 4),
        ('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3),
        ('OPEN', 4), ('REDUCE', 1), ('REDUCE', 2), ('CLEAR', 1),
    ]
    decisions = [row for row in report['management'] if row['status'] == 'EXIT_INTENT']
    assert sum(study.holding.B19 in row['exit']['reasons'] for row in decisions) == 3
    assert any(row['exit']['action'] == 'REDUCE' and row['exit']['quantity'] == 2 for row in decisions)
    checked = report['reconciliation']
    assert checked['reconciled'] and len(checked['days']) == 43
    assert D(checked['embedded_slippage']) == D(720)
    assert [leg['effect'] for leg in checked['legs']].count('CLOSE') == 1
    assert any(day['quantity'] and day['settlement_short_margin_status'] == 'UNPROVEN' for day in checked['days'])


def test_out_of_scope_actions_fail_before_execution():
    with pytest.raises(ValueError, match='REPLAY34_TRAINING_SHORT_SIGNAL_MISMATCH'):
        study.run([dict(at=datetime.fromisoformat('2026-02-03T21:15:00+08:00'),
                        action='OPEN_SHORT', range_reason='P17_RANGE_EXIT_CONFIRMED')])


def test_three_short_losses_require_later_qualified_p7_recovery(report):
    openings = {datetime.fromisoformat(value) for value in (
        '2025-12-29T10:15:00+08:00', '2025-12-29T14:15:00+08:00',
        '2026-01-14T21:30:00+08:00', '2026-01-15T11:00:00+08:00',
        '2026-01-19T10:15:00+08:00', '2026-01-20T10:00:00+08:00',
    )}
    actions = []
    for row in report['candidates']:
        at = datetime.fromisoformat(row['at'])
        actions.append(dict(at=at, action='OPEN_SHORT' if at in openings else 'WAIT_EVIDENCE',
                            range_reason=row['range_reason']))
    evidence = study.run(actions, label='p7-fixed-admissions')
    session_end, = [row for row in evidence['candidates'] if row['result'] == 'P7_RECOVERY_SESSION_END_UNPROVEN']
    assert datetime.fromisoformat(session_end['at']) == datetime.fromisoformat('2026-01-19T10:15:00+08:00')
    assert 'request_id' not in session_end
    recovery, = [row for row in evidence['candidates'] if row.get('recovery_rechecked')]
    assert datetime.fromisoformat(recovery['at']) == datetime.fromisoformat('2026-01-20T10:00:00+08:00')
    confirmed_at = datetime.fromisoformat(recovery['at']) + timedelta(microseconds=1)
    assert datetime.fromisoformat(recovery['recovery_confirmed_at']) == confirmed_at
    submission = next(event for event in evidence['account']['account']['order_events']
                      if event['decision_id'] == recovery['request_id'] and event['status'] == 'PENDING')
    assert datetime.fromisoformat(submission['at']) == confirmed_at
    assert len(evidence['rounds']) == 4
    assert all(D(item['gross']) < D(item['fees']) for item in evidence['rounds'][:3])
    assert evidence['summary']['requests'] == 5
    assert evidence['restart_reconciled'] and evidence['reconciliation']['reconciled']


def test_caller_cannot_forge_opening_range_proof(report):
    rows = [dict(at=datetime.fromisoformat(row['at']), action='WAIT_EVIDENCE', range_reason=row['range_reason'])
            for row in report['candidates']]
    wrong = next(row for row in rows if row['range_reason'] != 'P17_RANGE_EXIT_CONFIRMED')
    wrong.update(action='OPEN_SHORT', range_reason='P17_RANGE_EXIT_CONFIRMED')
    with pytest.raises(ValueError, match='REPLAY34_OPEN_P17_UNPROVEN'):
        study.run(rows, label='forged-opening-range')

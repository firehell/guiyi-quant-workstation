from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_joint36 as study


def clock(value):
    return datetime.fromisoformat(value)


@pytest.fixture(scope='module')
def rows():
    return study.inputs.signals()


@pytest.fixture(scope='module')
def base(rows):
    return study.run(rows)


@pytest.fixture(scope='module')
def candidate(rows):
    return study.run(rows, key='candidate')


def test_shared_loss_streak_counts_both_sides_before_cross_direction_recovery(base):
    result = base['summary']
    assert (result['trading_days'], result['physical_minutes']) == (43, 14715)
    assert (result['requests'], result['autonomous_entries'], result['rounds']) == (7, 6, 6)
    assert result['opens_by_side'] == {'LONG': 4, 'SHORT': 2}
    assert D(result['final_equity_change']) == D('-14964.108')
    assert D(result['max_drawdown']) == D('16926.960')
    assert [item['side'] for item in base['rounds'][:3]] == ['SHORT', 'LONG', 'LONG']
    assert all(D(item['gross']) < D(item['fees']) for item in base['rounds'][:3])
    assert clock(base['pauses'][0]['at']) == clock(base['rounds'][2]['closed_at'])
    deferred = next(row for row in base['candidates'] if clock(row['at']) == clock('2025-12-29T10:15:00+08:00'))
    assert deferred['result'] == 'P7_RECOVERY_SESSION_END_UNPROVEN' and 'request_id' not in deferred
    recovered, = base['recoveries']
    assert recovered['side'] == 'LONG' and recovered['allowed']
    assert clock(recovered['confirmed_at']) == clock('2025-12-29T10:45:00.000001+08:00')
    assert base['restart_reconciled'] and not (result['terminal_quantity'] or result['terminal_pending_open']
                                              or result['terminal_pending_exit'])


def test_actual_later_admission_cannot_reverse_a_short_exit_still_owed(candidate):
    signal, = [row for row in candidate['candidates'] if row['result'] == 'EXISTING_POSITION_OR_OBLIGATION']
    assert clock(signal['at']) == clock('2026-01-15T09:15:00+08:00')
    assert signal['side'] == 'LONG' and signal['prior_side'] == signal['held_side'] == 'SHORT'
    assert signal['pending_exit_id'] and signal['submission_events'] == 0 and 'request_id' not in signal
    fill, = [item for item in candidate['fills'] if item['decision_id'] == signal['pending_exit_id']]
    assert fill['side'] == 'SHORT' and fill['action'] == 'CLEAR'
    assert clock(fill['fill_at']) == clock('2026-01-15T09:16:00+08:00')
    assert candidate['restart_reconciled']


def test_same_minute_terminal_receipts_never_allow_reverse_entry(rows):
    prepared = study.ledger.longs._prepared()
    data = study.shorts.archive.old.previous.archive._archive()
    replay = study._Joint(prepared, data, study._choices(rows, 'base'), 'fixed-clock-regression')
    clocks = {
        clock('2025-12-11T10:46:00+08:00'): ('LONG', 'SAME_CLOCK_REENTRY_UNCONFIRMED'),
        clock('2026-01-13T11:16:00+08:00'): ('SHORT', 'SAME_CLOCK_PENDING_TERMINAL'),
    }
    # Deliberately inject opposing admissions at actual terminal receipt minutes
    # through the private scheduler. The public entry point rejects changed inputs.
    for at, (side, _) in clocks.items():
        replay.rows[at] = dict(at=at, side=side, action=study.OPEN[side], range_reason='SYNTHETIC_CLOCK_PROBE')
    replay.drive()
    for row in replay.candidates:
        if row['at'] in clocks:
            _, expected = clocks.pop(row['at'])
            assert row['result'] == expected and row['submission_events'] == 0 and 'request_id' not in row
    assert not clocks


def test_frozen_signal_scope_rejects_admission_tampering(rows):
    changed = list(rows)
    changed[0] = dict(changed[0], base='OPEN_LONG', source='modified')
    with pytest.raises(ValueError, match='JOINT36_FROZEN_SIGNAL_DIGEST'):
        study.run(changed)


def test_aligned_candidate_uses_frozen_before_and_after_tapes(rows):
    reference = study._choices(rows, 'candidate')
    aligned = study._choices(rows, 'aligned')
    assert {row['at'] for row in reference} == {row['at'] for row in aligned}
    assert sum(r['action'].startswith('OPEN') for r in reference) == 15
    assert sum(r['action'].startswith('OPEN') for r in aligned) == 10

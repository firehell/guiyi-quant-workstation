from datetime import date, datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_streak57 as audit


def test_streak_carries_across_day_quarter_and_contract():
    whole_rounds = [dict(day=date(2024, 9, 30), contract='JM2501', net=D('-1')),
                    dict(day=date(2024, 10, 8), contract='JM2501', net=D('-2')),
                    dict(day=date(2024, 12, 18), contract='JM2505', net=D('-3'))]
    state = audit.Streak()
    for row in whole_rounds:
        state = state.close(row)
    assert state.losses == tuple(whole_rounds)
    assert state.halted == date(2024, 12, 18)
    assert not state.qualifies_day(date(2024, 12, 18))
    assert state.qualifies_day(date(2024, 12, 19))
    assert state.close(dict(day=date(2024, 12, 19), net=D('5'))) == state


def test_nonnegative_whole_round_resets_only_an_unpaused_streak():
    day = date(2025, 1, 7)
    loss = dict(day=day, net=D('-1'))
    state = audit.Streak().close(loss).close(loss)
    assert state.close(dict(day=day, net=D(0))).losses == ()
    assert state.close(dict(day=day, net=D('1.5'))).losses == ()


def test_unfilled_receipt_does_not_clear_a_working_order():
    def event(minute, status):
        at = datetime(2024, 10, 8, 1, minute, tzinfo=timezone.utc)
        return {'at':at.isoformat(), 'decision_id':'intent', 'status':status}

    rows = [event(1, 'PENDING'), event(2, 'UNFILLED'), event(3, 'FILLED')]
    ledger = SimpleNamespace(orders={'intent':rows})
    assert audit.working(ledger, audit.AT(rows[1]['at'])) == ['intent']
    assert audit.working(ledger, audit.AT(rows[2]['at'])) == []


def test_p7_attribution_requires_bound_third_loss_witness():
    key = 'JM2605', 'SHORT', '2026-01-15T03:00:00+00:00'
    before = dict(status='QUEUED', halted=None)
    after = dict(status=audit.base.p7.STREAK, halted=date(2025, 12, 31))
    cause, linked = audit.classify_change('REMOVED', key, before, after, None, None, None, {}, None)
    assert (cause, linked) == ('DIRECT_P7_REMOVED', None)
    with pytest.raises(ValueError, match='CONTINUOUS_GATE_EVIDENCE'):
        audit.classify_change('REMOVED', key, before, dict(after, halted=None), None, None, None, {}, None)


def test_rolled_or_earlier_held_path_must_be_the_exact_displaced_signal():
    key = 'JM2601', 'LONG', '2025-11-27T02:45:00+00:00'
    removed = 'JM2601', 'SHORT', '2025-11-26T15:00:00+00:00'
    old = dict(status='SAME_CLOCK_CHANGE_OR_OCCUPIED', lots=4, held='JM2601')
    new = dict(status='QUEUED')
    path = SimpleNamespace(contract=removed[0], side=removed[1], signal_at=removed[2],
                           entered=audit.AT('2025-11-26T15:01:00+00:00'), quantity=lambda _: 4)
    old_account = {'ledger':SimpleNamespace(rounds={'p':path})}
    assert audit.classify_change('ADDED', key, old, new, None, None, old_account,
                                 {removed:{'status':audit.base.p7.STREAK}}, None) == ('P7_OCCUPANCY_RELEASE', removed)
    assert audit.classify_change('ADDED', key, old, new, None, None, old_account,
                                 {removed:{'status':'QUEUED'}}, None) == ('OTHER_OR_UNATTRIBUTED', None)

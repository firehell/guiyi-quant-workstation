from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original_risk17 import ClosedRound
from scripts.research import subing_original_long24 as study


@pytest.fixture(scope='module')
def report():
    return study.replay()


def test_confirmed_vetoes_abstain_without_inheriting_old_open_and_conditional_orders_have_new_ids(report):
    result = report['conditional']
    assert report['minutes'] == 14715 and report['window'] == ['2025-12-05', '2026-02-05']
    assert report['old']['fills'] == 22 and report['old']['closed_rounds'] == 9
    assert report['strict_latest'] == {
        'entries': 0, 'statuses': {'DO_NOT_OPEN': 16, 'WAIT_EVIDENCE': 19}, 'independent_score': None,
    }
    assert all(row['strict_latest']['order'] is None for row in result['signals'])
    assert not any(row['closed_round_on_clock'] for row in result['signals'])
    assert result['counts'] == {'A16_OR_J2_BLOCKED': 16, 'FROZEN_ENTRY_OBSERVE': 7,
                               'RESEARCH_OPEN_QUEUED': 9, 'FROZEN_ENTRY_WAIT_EVIDENCE': 3}
    assert result['terminal_open_receipts'] == {'FILLED': 8, 'REJECTED': 1}
    assert len(result['fills']) == 19 and len(result['trades']) == 8
    assert all(row['status'] == 'CLOSED' and row['remaining'] == 0 for row in result['trades'])
    assert [events[-1]['reason'] for events in result['order_receipts'].values()
            if events[-1]['status'] == 'REJECTED'] == ['SLIPPAGE_OUTSIDE_BAR']
    for row in result['signals']:
        assert not row['screen']['counterfactual']
        assert all(datetime.fromisoformat(bar['fact']['bar_end']) < datetime.fromisoformat(row['at'])
                   for bar in row['upper']['strict_prior'].values())
        if row.get('request_id'):
            assert row['request_id'].startswith(study.RUN + ':CONDITIONAL:')
            assert row['p6']['target_lots'] == 4 and D(row['p6']['target_loss']) > 0
            assert D(row['volume_ratio']) > 1
    a16 = 'A16_STRICT_PRIOR_30M_AND_60M_SLOPES_OPPOSE'
    old_open_blocked = [row for row in result['signals']
                        if row['frozen_actual']['status'] == 'OPEN' and row['result'] == 'A16_OR_J2_BLOCKED']
    assert [row['at'] for row in old_open_blocked] == ['2025-12-24T02:00:00+00:00', '2026-01-30T13:30:00+00:00']
    assert all(a16 in row['screen']['reasons'] and 'request_id' not in row for row in old_open_blocked)
    assert any('J2_LOCAL_EMA21_MUST_RISE' in row['screen']['reasons'] for row in result['signals'])


def test_new_fills_pause_by_closed_net_round_and_restart_before_recovery(report):
    condition = report['conditional']
    account = condition['account']
    assert len(condition['restarts']) == 3
    assert set(condition['checkpoints']) == {'open_pending', 'exit_pending', 'product_paused'}
    assert not account['day_loss_triggers'] and D(account['largest_floating_loss']) == 6480
    final = account['account']
    assert not final['positions'] and not final['pending_opens'] and not final['pending_exits']
    assert account['counters'] == [['jm', 2]] and not account['halted_products']
    pauses = condition['p7_pauses']
    assert [x['at'] for x in pauses] == ['2026-01-09T03:17:00+00:00', '2026-01-19T01:32:00+00:00']
    for nth, pause in zip((2, 5), pauses, strict=True):
        trip = condition['trades'][nth]
        assert pause['at'] == trip['fills'][-1]['fill_at'] and pause['round_id'] == trip['open_intent_id']
        assert pause['net'] == trip['net'] and D(trip['net']) < 0
    recoveries = [item['evidence'] for item in account['recoveries'] if item['allowed']]
    assert [item['known_at'] for item in recoveries] == ['2026-01-12T06:30:00+00:00', '2026-01-26T06:30:00+00:00']
    for pause, recovered in zip(pauses, recoveries, strict=True):
        assert recovered['day'] > pause['day'] and recovered['known_at'] == recovered['bar_end']
        candidate, = [row for row in condition['signals'] if row['at'] == recovered['known_at']]
        assert candidate['recovery_rechecked'] and candidate['strict_latest']['status'] == 'WAIT_EVIDENCE'
        assert recovered['source_identity'] == candidate['prefix_sha256']
    receipts = {o['decision_id']: o['at'] for o in final['order_events'] if o['status'] == 'PENDING'}
    assert all(datetime.fromisoformat(fill['bar_end']) > datetime.fromisoformat(receipts[fill['decision_id']])
               for fill in condition['fills'])


def test_invalid_p6_cannot_release_the_previous_day_pause(monkeypatch):
    target = datetime.fromisoformat('2026-01-12T06:30:00+00:00')
    run = study.Replay(study._prepared())
    estimate = run.account.estimate

    def missing_minimum(basis):
        plan = estimate(basis)
        return replace(plan, status='WAIT_VERIFIED_MINIMUM_ORDER', target_lots=None) if basis.bar_end == target else plan

    monkeypatch.setattr(run.account, 'estimate', missing_minimum)
    run.drive(through=target)
    current = run.candidates[-1]
    assert current['at'] == target and current['result'] == 'WAIT_VERIFIED_MINIMUM_ORDER'
    assert not current['recovery_rechecked'] and 'request_id' not in current
    assert not run.account.reviews and not run.account.pending_opens
    assert dict(run.account.risk.halted_products)['jm'].isoformat() == '2026-01-09'


def test_same_clock_flat_receipt_leaves_a_new_signal_pending_evidence(monkeypatch):
    target = datetime.fromisoformat('2025-12-17T03:00:00+00:00')
    run = study.Replay(study._prepared())
    entry = run._entry

    def concurrent_exit(minute, at):
        if at == target:
            # Isolated fault case: the live archive does not supply a close on this signal.
            run.account.closed_rounds.append(ClosedRound('same-clock-fixture', study.CONTRACT, '15m', 4,
                                                         ('fixture-open', 'fixture-close'), minute.received_at,
                                                         minute.execution.bar.trading_day, D(-1), D(1)))
            run.state = replace(run.state, as_of=minute.received_at)
        entry(minute, at)

    monkeypatch.setattr(run, '_entry', concurrent_exit)
    run.drive(through=target)
    current = run.candidates[-1]
    assert current['at'] == target and current['closed_round_on_clock']
    assert current['frozen_actual']['status'] == 'OPEN' and current['result'] == 'SAME_CLOCK_REENTRY_UNCONFIRMED'
    assert not current['recovery_rechecked'] and 'request_id' not in current
    assert not run.account.pending_opens and not run.account.fills

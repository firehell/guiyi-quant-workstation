"""Execution fixtures are never source forecasts or owner responses."""
from collections import defaultdict
from copy import deepcopy
import json

import pytest

from guiyi_quant.subing_original.account import MinuteBatch, SubmitOpenings, replay_account
from guiyi_quant.subing_original_admission import COMPARISON_BASIS, submit_admissions
from guiyi_quant.subing_original_priority_v2 import ReviewedOrder
from scripts.research import subing_original_allocation as routing
from tests.unit.subing_original.test_account import minute
from tests.unit.subing_original.test_admission import setup


@pytest.mark.parametrize('reverse', [False, True])
def test_admission_rank_survives_next_minute_margin_change_and_restore(tmp_path, reverse):
    fixture, near, far, at, order = setup(cash='1000')
    account = routing.ranked.RankedAccount('rank-change-fixture', fixture.policy)
    account.apply(fixture.tape[0])
    with pytest.raises(ValueError, match='SINGLE_ADMISSION'):
        account.apply(SubmitOpenings(at, (far.request, near.request)))
    proposals = (far, near) if reverse else (near, far)
    accepted = submit_admissions(account, proposals, as_of=at, reviewed_order=order)
    assert [item.status for item in accepted] == ['ADMITTED', 'ADMITTED']
    assert list(account.pending_opens) == ['RB2605', 'FG2605']
    rows = tuple(minute(2, contract=c, product=c[:2].lower(), close='130') for c in ('FG2605', 'RB2605'))
    account.apply(MinuteBatch(rows[::-1] if reverse else rows))
    assert [(f.contract, f.quantity) for f in account.fills] == [('RB2605', 4)]
    assert account.order_events[-1].contract == 'FG2605'
    assert account.order_events[-1].reason == 'SHARED_MARGIN_LIMIT'
    # This legacy ledger would silently award the trade to the first listed product.
    assert replay_account(account.run_id, account.policy, account.tape).fills[0].contract == 'FG2605'
    archived = routing._save(account, tmp_path)
    assert routing.restore(archived, tmp_path).fills == account.fills
    changed = deepcopy(archived)
    changed['parts'][-2]['queue'].reverse()
    with pytest.raises(ValueError, match='RESTART_DRIFT'):
        routing.restore(changed, tmp_path)
    archived['identity']['version'] = 'legacy'
    with pytest.raises(ValueError, match='VERSION_DRIFT'):
        routing.restore(archived, tmp_path)


def test_two_qualified_non_identical_contracts_reach_same_clock_and_fill_independently():
    # Synthetic qualifications for routing ONLY. The frozen model abstains on
    # these three signals. No forecasts or orders are injected into run()/replay().
    if not (routing.inputs.OUTPUT / routing.inputs.SEAL_NAME).exists():
        pytest.skip('physical input archive missing')
    at = routing.DT('2026-02-04T02:00:00+00:00')
    until = at + routing.timedelta(minutes=1)
    data = routing.scans.prefix(routing.inputs.load(), until)
    proofs, clocks, grouped, _, series = routing.scans._market(data, until)
    p = routing.Portfolio(proofs, series)
    source = json.loads((routing.baseline.OUTPUT.parent / 'signals/report.json').read_bytes())
    signals = {routing.DT(item['at']): item for item in source['batches']}
    expected = dict(routing.baseline._calendar(data['days']))
    for timestamp, command in zip(clocks, data['minutes'], strict=True):
        batch = routing.baseline._market(command, timestamp, expected[timestamp])
        events = routing.baseline._batch_signals(signals.get(timestamp), expected[timestamp], timestamp)
        frames = defaultdict(dict)
        for product, freq, row in grouped.pop(timestamp, ()):
            frames[row['contract']][freq] = row
        evidence = None
        if timestamp == at - routing.timedelta(minutes=30):
            target, = [s for s in events if s['contract'] == 'I2605' and s['frequency'] == '30m']
            assert target['status'] == 'WAIT_EVIDENCE' and target['side'] == 'SHORT'
            target.update(status='OPEN', reasons=['TEST_ONLY'])
            target['learned'].update(status='OPEN', reasons=['TEST_ONLY'])
            target['strict_short'] = dict(
                mode='ORIGINAL_EVIDENCE', status='OPEN_SHORT',
                evidence=dict(cross=target['cross'], volume_scenario='ACTUAL',
                              actual_volume=frames['I2605']['30m']['volume'],
                              evaluated_volume=frames['I2605']['30m']['volume'],
                              evaluated_volume_ratio=target['cross']['volume_ratio']))
            assert routing._independent(target)
            for key, value in [('mode', 'POST_REVIEW_DIRECTION_MIRROR_PROBE'), ('status', 'OPEN')]:
                change = deepcopy(target)
                change['strict_short'][key] = value
                assert not routing._independent(change)
            change = deepcopy(target)
            change['strict_short']['evidence']['volume_scenario'] = 'EQUAL_PREVIOUS'
            assert not routing._independent(change)
            hypothetical = deepcopy(events)
            hypothetical[0]['learned']['counterfactual'] = True
            prior = p.count, len(p.account.tape)
            with pytest.raises(ValueError, match='INVALID_FORECAST'):
                p.step(batch, hypothetical, frames)
            assert (p.count, len(p.account.tape)) == prior
        if timestamp == at:
            ids = []
            for signal in events:
                if signal['frequency'] == '60m' and signal['contract'] in ('JM2605', 'V2605'):
                    assert signal['status'] == 'WAIT_EVIDENCE'
                    signal.update(status='OPEN', reasons=['TEST_ONLY'])
                    signal['learned'].update(status='OPEN', reasons=['TEST_ONLY'])
                    ids.append(f'{routing.RUN}:SIMULATION_ONLY:{signal["event_id"]}')
            assert len(ids) == 2
            evidence = ReviewedOrder(tuple(ids), timestamp, 'fixture-only', COMPARISON_BASIS)
        p.step(batch, events[::-1], frames, reviewed_order=evidence)
        if timestamp.isoformat() == '2026-02-03T13:45:00+00:00':
            assert p.account.pending_exits['JM2605'].action == 'REDUCE'
            assert p.controls['jm'].last_outcome[0] == 'EXIT_OBLIGATION_FIRST'
            assert p.controls['fg'].last_outcome[0] == 'WAIT_RISK_FACTS'
        if timestamp == at:
            assert list(p.account.pending_opens) == ['JM2605', 'V2605']
            assert set(p.account.positions) == {'I2605'} and p.account.positions['I2605'].side == 'SHORT'
            assert p.shorts['I2605'].day_high.through_bar_end < p.shorts['I2605'].opened_at
            assert p.trace[-1]['contract'] == 'I2605' and p.trace[-1]['frequency'] == '30m'
    assert [(event.contract, event.status) for event in p.account.order_events[-2:]] == [
        ('JM2605', 'FILLED'), ('V2605', 'FILLED')]
    assert all(p.states[k].period.active_frequency == '60m' and p.states[k].quantity == 4
               for k in ('JM2605', 'V2605'))

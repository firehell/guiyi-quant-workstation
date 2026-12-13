from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from scripts.research import subing_candidate38 as study


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_calendar_filter_only_changes_open_at_known_endpoint(side):
    at = datetime.fromisoformat('2026-02-09T10:15:00+08:00')
    interval = (at - timedelta(minutes=75), at)
    row = dict(at=at, action=study.joint.OPEN[side], side=side)
    revised, end = study.screen(row, [interval])
    assert revised['action'] == 'DO_NOT_OPEN' and row['action'] == study.joint.OPEN[side] and at == end
    earlier = dict(row, at=at - timedelta(minutes=15))
    assert study.screen(earlier, [interval])[0] == earlier
    for action in study.joint.NO_OPEN:
        waiting = dict(row, action=action)
        assert study.screen(waiting, [interval])[0] == waiting
    for bad in ([], [interval, interval], [(at, at + timedelta(hours=1))]):
        with pytest.raises(ValueError, match='SIGNAL_SESSION'):
            study.screen(row, bad)
    with pytest.raises(ValueError, match='INCOMPLETE_MINUTE'):
        study.screen(row, [(interval[0], at + timedelta(seconds=30))])


@pytest.mark.parametrize('batch, crossings, boundaries, filtered, orders, rounds, net, drawdown', [
    (36, 71, 15, 4, 5, 4, '-8379.132', '8379.132'),
    (37, 42, 9, 0, 7, 6, '-7819.554', '7885.302'),
])
def test_recompute_both_windows_and_reconcile_all_admissions(batch, crossings, boundaries, filtered,
                                                               orders, rounds, net, drawdown):
    result = study.replay(batch)
    before, after = (result['accounts'][k] for k in ('timed', 'candidate03'))
    assert result['comparisons']['base_to_timed']['changes'] == []
    assert len(result['diagnostics']) == crossings and result['filtered'] == filtered
    assert sum(r['boundary'] for r in result['diagnostics']) == boundaries
    assert before['run_id'] != after['run_id']
    assert after['source_policies']['entry'] == study.ENTRY
    for k, run in result['accounts'].items():
        proof = result['audits'][k]
        assert proof['reconciled'] and proof['input_sha256'] == study.payload_hash(run)
        assert run['restart_reconciled'] and not run['summary']['terminal_quantity']
        assert run['independent_score'] is None and run['study_only'] is True
        assert run['source_policies']['long'] == study.timing.POLICY
        assert not run['long_timing']
    for original, updated, diag in zip(before['candidates'], after['candidates'], result['diagnostics'], strict=True):
        assert original['at'] == updated['at'] == diag['at']
        if diag['boundary']:
            assert 'request_id' not in updated
        else:
            assert original['action'] == updated['action']
    assert (after['summary']['requests'], after['summary']['rounds']) == (orders, rounds)
    assert D(after['summary']['final_equity_change']) == D(net)
    assert D(result['audits']['candidate03']['day_close_drawdown']) == D(drawdown)
    diff = result['comparisons']['timed_to_candidate03']
    if batch == 36:
        assert [D(c['delta']) for c in diff['changes']] == [D('4011.42'), D('2573.556'), 0, 0]
        assert D(diff['delta']) == D('6584.976')
        assert not after['long_checks']
    else:
        assert not diff['changes']
        check, = after['long_checks']
        assert check['status'] == 'NO_TIME_CLEAR' and D(check['remaining_gross']) == 1890

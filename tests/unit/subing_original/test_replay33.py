from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_replay33 as study


def _clock(value):
    return datetime.fromisoformat(value)


@pytest.fixture(scope='module')
def signals():
    return study._signal_tape(study.ledger.longs._prepared())


def test_only_supplied_long_golden_cross_can_reach_account(signals):
    death = next(at for at, kind in signals.items() if kind == 'DEATH')
    with pytest.raises(ValueError, match='OUTSIDE_OPENED_LONG_SIGNAL'):
        study.run({death: 'OPEN_LONG'})
    with pytest.raises(ValueError, match='ACTION_TYPE'):
        study.run({death.replace(tzinfo=None): 'OPEN_SHORT'})
    result = study.run({death: 'OPEN_SHORT'}, run_label='short-declined')
    assert result['summary']['physical_minutes'] == 14715
    assert result['summary']['opening_fills'] == result['summary']['fills'] == 0
    assert result['candidates'][0]['result'] == 'NO_LONG_ADMISSION'
    assert result['summary']['final_equity'] == result['summary']['initial_equity']
    assert result['independent_score'] is None and result['autonomous_entries'] == 0


def test_actual_opening_uses_later_physical_quote_and_b19_preserves_receipts():
    at = _clock('2026-02-03T21:15:00+08:00')
    result = study.run({at: 'OPEN_LONG'}, run_label='given-known-open')
    fills = result['fills']
    assert [(fill['action'], fill['quantity']) for fill in fills] == [('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3)]
    assert [_clock(fill['fill_at']) for fill in fills] == [
        _clock('2026-02-03T21:16:00+08:00'), _clock('2026-02-03T21:46:00+08:00'),
        _clock('2026-02-04T09:16:00+08:00')]
    assert all(fill['contract'] == 'JM2605' and _clock(fill['fill_at']) > at for fill in fills)
    summary = result['summary']
    assert D(summary['closed_round_net']) == D('-3176.496')
    assert D(summary['fees']) == D('56.496') and summary['terminal_quantity'] == 0
    assert result['restart_reconciled']


def test_all_golden_inputs_still_obey_p7_execution_and_full_post_handover_clock(signals):
    given = {at: 'OPEN_LONG' for at, kind in signals.items() if kind == 'GOLDEN'}
    result = study.run(given, run_label='scope-stress')
    summary = result['summary']
    assert (summary['given_open_long'], summary['queued'], summary['opening_fills']) == (35, 34, 28)
    assert summary['opening_order_terminal_statuses'] == {'FILLED': 28, 'REJECTED': 6}
    assert summary['request_outcomes']['P7_PRODUCT_NET_LOSS_STREAK'] == 1
    repair, = result['handover_predecessors']
    position = repair['position_id']
    assert _clock(repair['handover_at']) == _clock('2026-01-07T14:45:00.000001+08:00')
    assert _clock(repair['previous_end']) == _clock('2026-01-07T15:00:00+08:00')
    assert _clock(repair['first_managed_end']) == _clock('2026-01-07T21:30:00+08:00')
    closes = [close['command']['bar_end'] for close in result['account']['management_closes']
              if close['command']['position_id'] == position and close['command']['frequency'] == '30m']
    assert closes[0] == repair['first_managed_end'] and repair['previous_end'] not in closes

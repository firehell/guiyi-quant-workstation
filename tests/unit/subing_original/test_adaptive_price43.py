from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_price43 as price


def sample():
    upper = dict(at='2026-03-19T09:30:00+08:00', known_at='2026-03-19T09:30:00.000001+08:00',
                 upper_close=1010, upper_ema=1000, current_close=999, prior_delta=10, current_delta=-1, slope=1)
    return dict(side='SHORT', action='DO_NOT_OPEN', base_reason=price.study.A27, ratio='1/2',
                at='2026-03-19T09:45:00+08:00', upper=upper)


def test_current_price_cannot_override_discipline_or_preceding_veto():
    row = sample()
    gate = SimpleNamespace(reason='P17_RANGE_EXIT_CONFIRMED')
    assert price.price_action(row, gate) == ('OPEN_SHORT', D(0))
    assert price.price_action(row, SimpleNamespace(reason='BLOCKED'))[0] == 'WAIT_OPENING_RANGE'
    assert price.price_action(dict(row, base_reason='LOCAL_AVERAGE_NOT_WITH_TRADE'), gate)[0] == 'DO_NOT_OPEN'
    assert price.price_action(dict(row, ratio='2'), gate)[0] == 'DO_NOT_OPEN'
    assert price.price_action(dict(row, ratio='1'), gate)[0] == 'WAIT_EVIDENCE'


def test_gate_operates_both_ways_and_equal_means_wait():
    row = sample()
    row.update(action='OPEN_SHORT', base_reason='BACKGROUND_AT_MOST_HALF_MEDIAN')
    row['upper'].update(prior_delta=-10, slope=-1, upper_close=990, current_close=1001, current_delta=1)
    assert price.price_action(row, None)[0] == 'DO_NOT_OPEN'
    row['upper'].update(current_close=1000, current_delta=0)
    assert price.price_action(row, None)[0] == 'WAIT_EVIDENCE'


def test_identical_clock_or_impossible_ema_change_rejected():
    for update in (dict(slope=-1), dict(known_at=sample()['at'])):
        row = sample()
        row['upper'].update(update)
        with pytest.raises(ValueError, match='UPPER_IDENTITY'):
            price.price_action(row, None)


def test_audited_third_window_distinguishes_open_profit_and_realized_net():
    row = price.run_window(40)
    metrics = row['metrics']
    assert metrics['terminal_quantity'] == 3 and metrics['closed']['closed'] == 2
    assert metrics['closed']['total'] == D('19688.340')
    assert metrics['realized_net'] == D('19205.085') and metrics['remaining_mark'] == 9180
    assert metrics['net'] == D('28385.085') and metrics['settlement_net'] == D('27845.085')
    assert row['paired']['settlement_change'] == D('8156.745')

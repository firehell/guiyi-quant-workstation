from datetime import date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from scripts.research.bd_luyao_entries import attribute, signal_context


@pytest.mark.parametrize('side,price,stop', [(1, 122, 120), (-1, 78, 80)])
def test_context_uses_only_prior_bars_and_mirrors_short_positions(side, price, stop):
    bars = [NS(close=100 + side*i, high=101 + side*i, low=99 + side*i) for i in range(21)]
    ctx = signal_context(bars, D(price), side, D('0.5'), D(stop), None, 0)
    assert (ctx['trend6'], ctx['trend20'], ctx['location_group']) == ('with', 'with', 'beyond')
    assert ctx['prior_tr20'] == 2 and ctx['stop_tr'] == 1 and ctx['width_group'] == '1-2'
    assert ctx['room_r'] is None and ctx['room_group'] == 'unknown' and ctx['age_group'] == 'same'
    ctx = signal_context(bars, D(price), side, D('0.5'), D(stop), D(price+side*4), 7)
    assert ctx['room_group'] == '2+' and ctx['age_group'] == '7+'


def test_attribution_rejects_wrong_price_and_excludes_exit_minute_extremes():
    start = datetime.fromisoformat('2025-12-15T09:01:00+08:00')
    t = [start + timedelta(minutes=i) for i in range(3)]
    session = NS(day=date(2025, 12, 15))
    minutes = {t[i]: NS(open=D(px), high=D(500 if i == 2 else 103), low=D(99), volume=10,
                        session=session) for i, px in enumerate([100, 100, 102])}
    signal = dict(contract='RB2605', direction='LONG', initial_stop='99', signal_id='s', risk_per_lot='32',
                  bd_signal='RANGE_BREAK', pattern_kind='rectangle', trigger='BREAKOUT', risk_budget='100',
                  anchor_at=t[0].isoformat(), anchor_price='100', signal_bar_end=t[0].isoformat(),
                  reference_obstacle=None)
    fills = [dict(sleeve='core', contract='RB2605', direction='LONG', quantity=1, price='101', fee='1',
                  signal_id='s', side=side, role='BAND_EXIT', position_effect=effect, one_r='103',
                  modeled_fill_at=t[i].isoformat(), native_fill_at=t[i+1].isoformat())
             for i, (side, effect) in enumerate([('BUY', 'OPEN'), ('SELL', 'CLOSE_TODAY')])]
    trades = [dict(net_pnl='-2', sleeve='core', status='CLOSED', trade_id='t')]
    args = signal, trades, fills, t, minutes, D(1), D(10), 1, session.day, dict(signal_close=D(100))
    row = attribute(*args)
    assert (row['open_pnl'], row['slippage'], row['fees'], row['net']) == (20, 20, 2, -2)
    assert (row['holding_minutes'], row['mfe_r'], row['mae_r']) == (1, 1, -1)
    assert row['forward30_r'] is None
    fills[-1]['price'] = '102'
    with pytest.raises(ValueError, match='PRICE_BRIDGE'):
        attribute(*args)

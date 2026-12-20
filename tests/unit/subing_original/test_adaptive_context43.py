from datetime import datetime as dt, timedelta
from decimal import Decimal as D
import pytest

from scripts.research import subing_adaptive_context43 as context


def test_signal_asof_only_uses_earlier_rounds_and_reconciles_costs():
    at = dt.fromisoformat('2026-03-30T11:00:00+08:00')
    first = dict(closed_at=at-timedelta(minutes=1), spread=D(120), slippage=D(30), fee=D(3), net=D(87))
    future = dict(first, closed_at=at, net=D(0))
    assert context.expectation([future], at)['n'] == 0
    stats = context.expectation([first, future], at)
    assert stats['n'] == 1 and stats['expected_net'] == 87 and not stats['usable']
    assert stats['mean_gain'] == 120 and stats['mean_loss'] is None
    with pytest.raises(ValueError, match='COST_BRIDGE'):
        context.expectation([first, future], at+timedelta(seconds=1))


def test_structure_excludes_current_high_and_requires_strict_break():
    bars = [dict(close='1', high='2', low='1')]*20
    row = context.structure(bars + [dict(close='3', high='5', low='1')])
    assert row['breakout'] == 'UP' and row['efficiency'] == 1
    assert context.structure(bars + [dict(close='2')])['breakout'] == 'INSIDE'
    assert context.structure(bars + bars[:1])['path'] == 'FLAT'


def test_252_previous_normalized_values_required_including_tie():
    at = dt.fromisoformat('2025-01-01T15:00:00+08:00')
    data = [dict(bar_end=(at+timedelta(days=i)).isoformat(), high='11', low='9', close='10') for i in range(266)]
    series = context.daily_context(data)
    assert series[-2]['prior_count'] == 251 and series[-2]['volatility'] == 'UNKNOWN'
    assert series[-1]['prior_count'] == 252 and series[-1]['rank'] == 252 and series[-1]['volatility'] == 'HIGH'


def test_three_frozen_windows_recompute_truncated_prefix_without_future_prices():
    result = context.report()
    frames = context.inputs()['frames']
    daily = context.window.load('context43_daily', context.DAILY)
    for key, count, closed in [('36',71,6), ('37',42,6), ('40',25,2)]:
        rows = result['windows'][key]['rows']
        assert len(rows) == count and sum(x['realized_later'] is not None for x in rows) == closed
        for row in rows:
            at = dt.fromisoformat(row['at'])
            assert dt.fromisoformat(row['daily']['bar_end']) < at
            assert row['daily']['volatility'] == 'UNKNOWN'
            assert not row['prior']['usable']
            if row['prior']['n']:
                assert dt.fromisoformat(row['prior']['last_close']) < at
        for row in (rows[0], rows[len(rows)//2], rows[-1]):
            at = dt.fromisoformat(row['at'])
            prefix = {k: [r for r in frame if dt.fromisoformat(r['bar_end']) < at or
                          (k == '15m' and dt.fromisoformat(r['bar_end']) == at)] for k, frame in frames.items()}
            known = [r for r in daily if dt.fromisoformat(r['bar_end']) < at]
            label = context.window._wire(context.Environment(prefix, known).label(at))
            assert label == {field: row[field] for field in label}


def test_third_window_opening_alternatives_do_not_resolve_r5():
    from scripts.research.subing_original_risk34 import opening_checks

    _, gate, signals = context.window.prepare(context.inputs(), context.evaluation.PHYSICAL)
    different = []
    for signal in signals:
        decision = gate.review(signal['at'], side=signal['side'], frequency='15m')
        checks = opening_checks(decision)
        if len(set(checks.values())) > 1:
            assert signal['action'] == 'DO_NOT_OPEN' and signal['base_reason'] == 'LOCAL_AVERAGE_NOT_WITH_TRADE'
            assert checks == dict(p17_only=False, rising_close=True, rising_close_and_vwap=False)
            different.append(signal['at'].isoformat())
    assert different == ['2026-03-19T14:30:00+00:00','2026-03-31T14:30:00+00:00']

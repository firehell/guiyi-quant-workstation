"""Only synthetic readback fixtures. No research run or account dispatch."""
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_prospective_metrics as metrics
from tests.unit.subing_original.test_evolve_report import stats


def dates(n):
    return [(date(2026, 1, 5) + timedelta(days=i)).isoformat() for i in range(n)]


def body(days, net):
    previous, rows = 1000000, []
    for day in days:
        equity = 1000000 + D(net)
        rows.append(dict(at=day+'T15:30:00+08:00', trading_day=day,
                         previous_equity=str(previous), equity=str(equity)))
        previous = equity
    return dict(evaluation_initial_position='FLAT', evaluation_initial_equity='1000000',
                evaluation_trading_days=days, native_settlements=rows)


def test_returns_include_idle_days_and_divide_by_previous_settled_equity():
    days = dates(3)
    report = body(days, 250000)
    report['native_settlements'][-1]['equity'] = '1125000'
    assert metrics.daily(report, dict(net='125000', days=3)) == dict(zip(days, [D('.25'), D(0), D('-.1')]))


@pytest.mark.parametrize('key,value', [('trading_day', '2026-01-05'), ('previous_equity', '1000001'),
                                       ('at', '2026-01-06T21:00:00Z'), ('at', '2026-01-06'),
                                       ('equity', 'NaN'), ('equity', '0'), ('equity', '1000001')])
def test_reject_wrong_or_discontinuous_settlement(key, value):
    report = body(dates(2), 0)
    report['native_settlements'][-1][key] = value
    with pytest.raises(ValueError, match='PAIR_'):
        metrics.daily(report, dict(net='0', days=2))


def test_flat_start_and_complete_ordered_dates_required():
    report = body(dates(2), 0)
    for defect in [dict(evaluation_initial_equity='0'), dict(evaluation_initial_position='LONG'),
                   dict(evaluation_trading_days=dates(2)[::-1]), dict(evaluation_trading_days=dates(1)*2),
                   dict(native_settlements=report['native_settlements'][:1])]:
        with pytest.raises(ValueError, match='PAIR_'):
            metrics.daily(dict(report, **defect), dict(net='0', days=2))


def panel(before, after, n=2):
    days, records, returns = dates(n), {}, {}
    for arm, sample in zip(metrics.ARMS, [before, after], strict=True):
        records[arm], returns[arm] = {}, {}
        for p, row in [('jm', sample), ('i', stats())]:
            account = records[arm][p] = dict(row, run_id=arm+p, days=n)
            returns[arm][p] = metrics.daily(body(days, row['net']), account)
    return records, returns, ['jm', 'i'], days


def test_panel_weights_idle_accounts_and_separates_unrealized_net_from_closed_rounds():
    args = panel(stats(-2), stats(5, -1, open_mark=2))
    result = metrics.compare(*args, 1)
    trial, paired = result['skip_surge'], result['paired']
    assert trial['total']['rate'] == '50' and trial['detail']['jm']['rate'] == '50'
    assert trial['detail']['i']['rate'] is None and trial['positive'] == ['jm']
    assert trial['total']['closed_net'] == '4' and trial['total']['net'] == '6'
    assert trial['total']['closed_without_best'] == '0' and trial['without_trade'] == '-1'
    assert result['far_before']['without_trade'] is None
    assert result['compare']['rounds']['delta'] == '6' and result['compare']['rounds']['added']['net'] == '-1'
    assert D(paired['mean_daily_return_delta']) == D('.000002')
    assert D(paired['by_product']['jm']['mean_daily_return_delta']) == D('.000004')
    assert paired['calendar_sha256'] == digest(args[-1]) and paired['days'] == 2
    assert digest(result) == digest(metrics.compare(*args, 1)) != digest(metrics.compare(*args, 2))


@pytest.mark.parametrize('n,a,b,low', [(59, 30, 30, True), (60, 29, 30, True), (60, 30, 29, True), (60, 30, 30, False)])
def test_support_thresholds_never_imply_confirmation(n, a, b, low):
    result = metrics.compare(*panel(stats(*([1]*a)), stats(*([2]*b)), n), 2)
    assert result['status'] == ('DESCRIPTIVE_LOW_COUNT' if low else 'DESCRIPTIVE_ONLY')
    assert result['paired']['full_blocks'] == n // 5
    assert result['paired']['by_product']['i']['status'] == 'DESCRIPTIVE_LOW_COUNT'
    assert result['far_before']['detail']['jm']['low_count'] == (a < 30)
    assert result['skip_surge']['detail']['jm']['low_count'] == (b < 30)


def test_better_but_unprofitable_or_concentrated_is_not_an_economic_success():
    a = dict(expected=20, wins=10, closed=40, net='-5', closed_net='-6', positive=7, closed_positive=7,
             median_dd='1', without_best='-10', closed_without_best='-10')
    b = dict(a, wins=11, net='-1', closed_net='-2', positive=10, closed_positive=9)
    rounds = dict(base_only=1, new_only=0, improved=0, impaired=0)
    flags = metrics.economics(dict(total=a), dict(total=b, without_trade=None), rounds)
    assert {k for k, v in flags.items() if v} == {'drawdown', 'wins', 'changed'}
    b.update(net='5', closed_net='4', positive=12, closed_positive=11, without_best='2', closed_without_best='1')
    assert all(metrics.economics(dict(total=a), dict(total=b, without_trade='1'), rounds).values())
    assert not metrics.economics(dict(total=a), dict(total=b, without_trade='0'), rounds)['without_trade']


def test_missing_cells_duplicate_runs_reordered_or_invalid_returns_fail_closed():
    records, returns, products, days = panel(stats(), stats())
    for tick in [0, True, 3]:
        with pytest.raises(ValueError, match='PAIR_SCOPE'):
            metrics.compare(records, returns, products, days, tick)
    for case in [products[:1], products*2, [*products, 'pk']]:
        with pytest.raises(ValueError, match='PAIR_'):
            metrics.compare(records, returns, case, days, 1)
    daily = returns['skip_surge']['i']
    for defect in [{days[0]: D(0)}, dict(reversed(daily.items())), dict(daily, **{days[0]: D('NaN')})]:
        returns['skip_surge']['i'] = defect
        with pytest.raises(ValueError, match='PAIR_'):
            metrics.compare(records, returns, products, days, 1)
    returns['skip_surge']['i'] = daily
    records['skip_surge']['i']['run_id'] = records['far_before']['jm']['run_id']
    with pytest.raises(ValueError, match='PAIR_RUN'):
        metrics.compare(records, returns, products, days, 1)

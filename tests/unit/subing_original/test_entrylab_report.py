"""Coverage, matched trade changes, and denominators. No native or archived input required."""
from decimal import Decimal as D

import pytest

from scripts.research import subing_entrylab_report as report


def account(values, residual='0', prefix=''):
    rows = [dict(contract='JM2305', side='SHORT', frequency='30m', signal_at=prefix + str(i),
                 entry_at=str(i), closed=True, net=str(value)) for i, value in enumerate(values)]
    if D(residual):
        rows.append(dict(contract='JM2305', side='LONG', frequency='60m', closed=False, net=residual))
    return dict(closed=len(values), rounds=rows, wins=sum(v > 0 for v in values), fees='0',
                net=str(sum(values) + D(residual)), thirds=['0']*3, drawdown_pct='0.1',
                additions=0, guards={}, exits={}, fills=len(rows) * 2 - int(bool(D(residual))))


def test_coverage_and_marked_are_separate():
    records = dict(a=account([100, -50], '-55'), b=account([], '1000'), c=account([]))
    total, accounts = report.summarize(records, ('a', 'b', 'c', 'd'))
    assert total['wins'] == 1 and total['closed'] == 2 and D(total['rate']) == 50
    assert total['idle'] == 1 and total['missing'] == ['d']
    assert D(total['net']) == 995 and D(total['closed_net']) == 50
    assert total['closed_positive'] == 1 and total['closed_without_best'] == '0'
    assert accounts['a']['net'] == '-5' and accounts['a']['closed_net'] == '50'
    assert accounts['b']['closed'] == 0 and accounts['b']['open_rounds'] == 1
    assert report.distribution(records)['frequency']['60m']['count'] == 0
    assert not report.compare(total, total)['improved']


def test_paired_pnl_and_winners():
    before = {'a': account([100, -50, 5]), 'b': account([120])}
    after = {'a': account([40, 7], '8'), 'b': account([30], prefix='later')}
    diff = report.paired(after, before)
    assert diff['removed'] == dict(wins=2, count=2, net='125')
    assert diff['added'] == dict(wins=1, count=1, net='30')
    assert diff['largest_missing'] == 1
    assert diff['largest_retained']['net'] == '40' and diff['largest_base']['net'] == '100'
    assert diff['common'] == 2 and diff['to_win'] == 1 and diff['delta'] == '-98'


def test_duplicate_entry_refused():
    record = account([3])
    record['rounds'].append(record['rounds'][0])
    with pytest.raises(ValueError, match='TRADE_IDENTITY'):
        report.settled(record)


def test_no_denominator_changes_or_mark_only_improvement():
    old = dict(expected=5, missing=[], closed=40, wins=12, net='5', positive=2, median_dd='0.7',
               closed_net='5', without_best='1', closed_positive=2, closed_without_best='1')
    now = dict(old, wins=13, net='10', positive=4, closed_net='-1', closed_positive=1)
    assert not report.compare(now, old)['improved']
    assert report.compare(dict(now, closed_net='7'), old)['improved']
    assert not report.compare(now, old)['broad']
    assert not report.compare(dict(now, closed_net='7', median_dd='0.701'), old)['improved']
    with pytest.raises(ValueError, match='UNPAIRED'):
        report.compare(dict(now, missing=['e']), old)


def test_transfer_drift_is_not_hidden_by_cost_pair():
    snap = dict(window='transfer', study='fixed', engine='plus', execution='native', rollover='exit',
                money_policy=dict(initial='1000000', commission='dated', slippage_ticks=1),
                ticks=1, slippage_ticks=1, availability_policy='completed', add='v1', modules={'a': 'abc'})
    registry = {}
    report.consistent(registry, snap)
    report.consistent(registry, dict(snap, product='elsewhere'))
    two = dict(snap, ticks=2, slippage_ticks=2)
    with pytest.raises(ValueError, match='COST_POLICY'):
        report.consistent(registry, two)
    report.consistent(registry, dict(two, money_policy=dict(snap['money_policy'], slippage_ticks=2)))
    with pytest.raises(ValueError, match='ENGINE_DRIFT'):
        report.consistent(registry, dict(snap, rollover='other'))
    with pytest.raises(ValueError, match='MODULE_SCOPE_DRIFT'):
        report.consistent(registry, dict(snap, modules={}))
    with pytest.raises(ValueError, match='SHARED_MODULE_DRIFT'):
        report.consistent(registry, dict(snap, window='universe', modules={'a': 'xyz'}))


def test_no_position_is_not_owner_agreement():
    keys = [f'D{i:02}' for i in range(1, 13)] + ['H01', 'H02']
    cases = [dict(card={'case': k}, owner={'action': 'HOLD'}) for k in keys]
    cards = [dict(arm=a, case=k) for a in report.external.ARMS for k in keys[:-1]]
    report.calibration(cards, cases)
    assert len(cards) == 14 * len(report.external.ARMS)
    assert all(c['reason'] == 'NO_COMPARABLE_POSITION' and c['prediction'] is None
               for c in cards if c['case'] == 'H02')
    with pytest.raises(ValueError, match='ENTRY_CARD_MISSING'):
        report.calibration(cards[1:], cases)

"""Complete rounds, stable denominators, paired evidence and repeat admission."""
from decimal import Decimal as D

import pytest

from scripts.research import subing_evolve_report as report


def stats(*net, open_mark=None):
    rows = [dict(closed=True, net=str(value), signal_at=str(i), entry_at=str(i), side='LONG',
                 frequency='60m', contract='JM2701') for i, value in enumerate(net)]
    if open_mark is not None:
        rows.append(dict(closed=False, net=str(open_mark), side='SHORT', frequency='60m'))
    total = sum(net) + (open_mark or 0)
    return dict(closed=len(net), wins=sum(n > 0 for n in net), net=str(total), rounds=rows,
                drawdown_pct='1', fees='5', thirds=['0', '0', str(total)], additions=0, guards={},
                fills=2 * len(net) + int(open_mark is not None), exits={})


def test_missing_is_not_flat_and_mark_is_not_a_win():
    rows = dict(jm=stats(-3, 0, 1, open_mark=6), i=stats())
    info = report.summary(rows, ['jm', 'i', 'pk'])
    assert (info['closed'], info['wins'], info['open_rounds']) == (3, 1, 1)
    assert (info['net'], info['closed_net'], info['residual']) == ('4', '-2', '6')
    assert (info['expected'], info['products'], info['positive'], info['idle']) == (3, 2, 1, 1)
    assert info['missing'] == ['pk'] and info['without_best'] == '0'
    assert report.account(rows['jm'])['closed_net'] == '-2'
    assert report.summary(dict(i=stats()), ['i'])['rate'] is None
    assert not report.compare(info, info)['passed']
    with pytest.raises(ValueError, match='UNPAIRED'):
        report.compare(info, dict(info, missing=['i']))
    with pytest.raises(ValueError, match='DENOMINATOR'):
        report.summary(rows, ['jm', 'pk'])


def test_all_criteria_must_hold_even_if_rate_is_strong():
    base = dict(expected=20, missing=[], net='1', without_best='-1', closed=30,
                wins=10, positive=6, median_dd='0.3')
    candidate = dict(base, wins=14, net='20', without_best='0.2', positive=11)
    assert report.compare(candidate, base)['passed']
    for flaw in [dict(wins=10), dict(closed=29), dict(median_dd='0.3001'), dict(positive=10),
                 dict(without_best='0'), dict(net='1'), dict(closed=42), dict(missing=['pk'])]:
        assert not report.compare(dict(candidate, **flaw), dict(base, missing=flaw.get('missing', [])))['passed']


def test_compare_real_closed_rounds_and_distinguish_opportunity_drift():
    after = dict(i=stats(1, -2, 0, 0, open_mark=7), jm=stats())
    before = dict(i=stats(-2, 0, 3), jm=stats(-1))
    counts = report.changes(after, before)
    assert counts == dict(better_product=2, worse_product=0, base_only=1, new_only=1,
                          common=3, improved=1, impaired=2, to_win=1, lost_win=1)
    after['i']['rounds'][0]['net'] = str(D('-0.5'))
    assert report.changes(after, before)['to_win'] == 0
    after['i']['rounds'].append(after['i']['rounds'][0])
    with pytest.raises(ValueError, match='DUPLICATE_TRADE'):
        report.changes(after, before)


@pytest.mark.parametrize('field', ['quantity', 'price', 'fee', 'native_fill_at', 'side', 'contract'])
def test_repeat_must_be_another_run_with_identical_receipts(field):
    from copy import deepcopy

    fill = dict(trading_day='2026-10-21', contract='JM2701', direction='SHORT', side='SELL',
                position_effect='OPEN', native_order_at='A', modeled_fill_at='B', native_fill_at='C',
                quantity=1, price='300', fee='2')
    pin = 'subing_evolve_coverage.py'
    original = dict(run_id='left', snapshot=dict(arm='rules', modules={pin: 'v1'}),
                    result=dict(report=dict(native_fills=[fill])))
    current = deepcopy(original)
    current.update(run_id='right', snapshot=dict(arm='rules', modules={pin: 'v2'}))
    a = dict(fills=1, rounds=[dict(net='100', entry_ids=['order_a'])])
    b = dict(fills=1, rounds=[dict(net='100', entry_ids=['order_b'])])
    assert report.verify_repeat(original, current, a, b) == 1
    with pytest.raises(ValueError, match='DUPLICATE_REPEAT'):
        report.verify_repeat(original, original, a, a)
    with pytest.raises(ValueError, match='REPEAT_OUTCOMES'):
        report.verify_repeat(original, current, a, dict(b, wins=20))
    fill[field] = 'changed'
    with pytest.raises(ValueError, match='REPEAT_OUTCOMES'):
        report.verify_repeat(original, current, a, b)


def test_reduction_at_open_then_residual_clear_only_after_the_receipt():
    start = '2023-10-27T14:50:00+08:00'
    receipt = '2023-10-27T14:51:00+08:00'
    reduce = dict(signal_id='reduce', role='REDUCE', orders=[dict(native_order_id='a', filled=2)])
    fill = dict(contract='UR2401', native_order_id='a', signal_id='reduce', native_order_at=start,
                modeled_fill_at=start, native_fill_at=receipt, quantity=2, role='REDUCE',
                positions_before={'UR2401': -4}, positions_after={'UR2401': -2})
    clear = dict(role='CLEAR', signal_bar_end=start, contract='UR2401',
                 signal_available_at='2023-10-27T14:50:02+08:00',
                 prior_reduction=dict(order='a', signal='reduce', initial=4, remaining=2, filled=2),
                 orders=[dict(native_order_id='b', quantity=2, filled=1, candidate_open_at=receipt),
                         dict(native_order_id='c', quantity=1, filled=1,
                              candidate_open_at='2023-10-27T14:52:00+08:00')])
    body = dict(attempts=[reduce, clear], native_fills=[fill])
    assert report.verify_residual(body, 'add') == 1
    with pytest.raises(ValueError, match='CLEAR_LINK'):
        report.verify_residual(body, 'protect')
    clear['orders'][1]['quantity'] = 2
    with pytest.raises(ValueError, match='CLEAR_RETRY'):
        report.verify_residual(body, 'add')
    clear['prior_reduction']['filled'] = 1
    with pytest.raises(ValueError, match='CLEAR_LINK'):
        report.verify_residual(body, 'add')

from decimal import Decimal as D

import pytest

from scripts.research import subing_breadth_report as report


def row(p, vals, **extra):
    return dict(product=p, profits=vals, net=str(sum(map(D, vals))), closed_net=str(sum(map(D, vals))), closed=len(vals),
                wins=sum(D(v) > 0 for v in vals), open_qty=0, drawdown_pct='3',
                fees='0.50', vetoes={}, targets={}, **extra)


def test_pooled_rate_is_weighted_and_zero_trade_accounts_are_kept():
    a = [row('jm', ['2', '4', '-3']), row('p', ['-5']), row('j', [])]
    old = [row('jm', ['-10']), row('p', []), row('j', ['7'])]
    result = report.summarize(a, old)
    assert (result['wins'], result['closed'], result['positive'], result['no_entry']) == (2, 4, 1, 1)
    assert result['rate'] == '50' and result['median'] == '0'
    assert result['mean'] == '-0.5' and result['avg_win'] == '3' and result['avg_loss'] == '-4'
    assert result['improved'] == result['compared'] == result['better_net'] == 1


def test_flat_round_not_a_win_and_unrealized_pnl_not_a_round():
    rows = [row('jm', ['0']), dict(row('m', []), net='1234', open_qty=1)]
    s = report.summarize(rows, rows)
    assert s['rate'] == '0' and s['no_entry'] == 0 and s['no_closed'] == 1
    assert s['mean'] == '0' and s['positive'] == 1
    assert s['positive_closed'] == 0 and s['mark_only'] == ['m']
    assert s['avg_win'] is s['avg_loss'] is None


def test_no_eligible_pairs_are_explicit():
    empty = [row('jm', [])]
    result = report.summarize(empty, empty)
    assert result['rate'] is result['mean'] is None
    assert result['compared'] == 0 and result['no_entry'] == 1


def test_transfer_selects_front_only_and_does_not_promote_small_samples():
    products = ['a', 'b', 'c', 'd']
    cells = []
    for w in report.study.WINDOWS:
        for t in (1, 2):
            for p in products:
                values = ['10'] * (4 if p == 'a' or (w == 'forward' and p == 'c') else 5)
                if w == 'forward' and t == 2 and p == 'd':
                    values[-1] = '-40'
                cells.append(row(p, values, ticks=t, window=w, arm='cash', by_frequency={'30m': {'net': '1'}}))
    comparison = report.transfer(cells, products, 'cash')
    assert comparison['front'] == ['b', 'c', 'd'] and comparison['survived'] == ['b', 'c']
    assert comparison['sampled'] == ['b'] and comparison['stable'] == ['a', 'b', 'c']
    assert comparison['periods'] == {'15m': [], '30m': products, '60m': []}
    with pytest.raises(ValueError, match='TRANSFER_SCOPE'):
        report.transfer(cells[:-1], products, 'cash')


def test_reason_counts_preserve_losses():
    a = dict(distribution={'reentry': [0, 3, '-1.2']})
    b = dict(distribution={'reentry': [2, 4, '2.6']})
    assert report.explain([a, b]) == {'reentry': [2, 7, '1.4']}


def test_report_html_does_not_interpret_forbidden_tags_from_payload():
    content = report.render({'code': '</script><x>'})
    assert '<x>' not in content and '@@PAYLOAD@@' not in content

"""Only integrity checks on small fixtures. No price or trade simulation."""
from decimal import Decimal as D

import pytest

from scripts.research import subing_launch_report as report


def test_stream_cannot_claim_another_cross_or_skip_a_clock():
    parent = dict(contract='C2505', frequency='30m', at='b0', action='OPEN', cross_at='b0')
    next_event = dict(parent, at='b1', action='SKIP')
    original = [parent, next_event]
    facts = dict(lead=dict(aligned=False))
    changed = report.signals.apply(parent, facts, 'lead')
    proofs = {report.audit.event_key(parent): facts}

    def verify(rows):
        report.verify_stream('lead', rows, original, proofs, {})

    verify([changed, next_event])
    for bad in ([changed], [changed, next_event, next_event]):
        with pytest.raises(ValueError, match='EVENT_COVERAGE'):
            verify(bad)
    with pytest.raises(ValueError, match='BRANCH'):
        verify([parent, next_event])
    with pytest.raises(ValueError, match='REUSED_CROSS'):
        rows = [parent, dict(next_event, action='OPEN')]
        report.verify_stream('daily', rows, rows, {}, {})


def b3():
    t = '2025-01-08T10:00:00+08:00'
    anchor = dict(source='a', at='2025-01-08T09:15:00+08:00', cross_at='previous',
                  evidence=dict(edge='10', geometry='NEAR'))
    current = dict(at=t, kind='BREAK', source='d', age=3, launch_sources=list('abcd'),
                   launch_origin=anchor['at'], cross_at='previous', reason='NOT_CONFIRMED')
    mean = dict(known_at=t, source='d', side=True, opening_known=True, chase=True, minutes=20, stable=True)
    facts = dict(upper={'1d': dict(same_side=True, weakening=False)}, local='ALIGNED',
                 gap='1', supports=dict(midpoint=True))
    event = dict(current, reason='PASS', path='TACTICAL', action='OPEN', rejected=[], light=True, aligned=True,
                 facts=facts, structure=dict(confirmed_at=t), opening='P17_RANGE_EXIT_CONFIRMED',
                 band=dict(tick='1'), volume='7', evidence=dict(anchor['evidence'], confirmed=False,
                                                               space='SHORT', mean=mean, held_three=True))
    return event, anchor, current


@pytest.mark.parametrize('field', ('cross', 'time', 'edge', 'source', 'line', 'chase', 'aligned', 'light', 'risk'))
def test_b3_cannot_inherit_earlier_permission(field):
    event, anchor, current = b3()
    report.verify_b3(event, anchor, current)
    if field == 'cross':
        anchor['cross_at'] = 'other'
    elif field == 'time':
        event['evidence']['mean']['known_at'] = '2025-01-08T10:01:00+08:00'
    elif field == 'edge':
        event['evidence']['edge'] = '11'
    elif field == 'source':
        event['launch_sources'] = list('abbd')
    elif field == 'line':
        event['evidence']['mean']['side'] = False
    elif field == 'chase':
        event['evidence']['mean']['minutes'] = 19
    elif field == 'risk':
        event['facts']['gap'] = '0.9999'
    else:
        event[field] = False
    with pytest.raises(ValueError, match='B3_'):
        report.verify_b3(event, anchor, current)


def account(closed, marked):
    rows = [dict(contract='C2505', frequency='15m', side='SHORT',
                 signal_at=f'2025-01-08T10:0{i}:00+08:00', entry_at=f'2025-01-08T10:0{i+1}:00+08:00',
                 net=str(n), closed=i < len(closed)) for i, n in enumerate([*closed, marked])]
    wins = sum(n > 0 for n in closed)
    stats = dict(rounds=rows, net=str(sum(closed) + marked), wins=wins, closed=len(closed), drawdown_pct='0.2',
                 fees='1', thirds=['0', '0', str(sum(closed) + marked)], additions=0, guards={}, exits={}, fills=7)
    outcomes = report.outcomes._empty()
    outcomes['all']['total'].update(wins=wins, closed=len(closed), open=1, net=str(sum(closed)))
    details = dict(outcomes=outcomes, paths=report.prior.paths(dict(filters=[
        dict(r, at=r['signal_at'], action='OPEN', path='TREND') for r in rows]), stats), flow={}, stages={})
    return stats, details


def test_cells_keep_marked_cash_out_of_concentration_and_require_paired_accounts():
    a, ha = account([5, -3, 0], -10)
    b, hb = account([-1], 6)
    data = {(arm, 1): dict(a=a, b=b) for arm in report.ARMS}
    checks = {(arm, 1): dict(a=ha, b=hb) for arm in report.ARMS}
    row = report.cell(data, checks, ('a', 'b', 'c'), 1)['confirm']
    assert row['positive'] == ['a'] and row['total']['missing'] == ['c']
    assert row['total']['open_rounds'] == 2 and row['total']['wins'] == 1 and row['total']['closed'] == 4
    assert D(row['total']['net']) == -3 and D(row['total']['closed_net']) == 1
    assert D(row['total']['closed_without_best']) == -1 and D(row['without_trade']) == -4
    assert row['compare']['swing']['rounds']['common'] == 4 and not row['compare']['probe']['combined']
    del checks['lead', 1]['b']
    with pytest.raises(ValueError, match='SCOPE'):
        report.cell(data, checks, ('a', 'b', 'c'), 1)


def test_stability_uses_both_windows_and_costs_without_counting_transfer():
    def rows(products):
        return {arm: dict(positive=products, total=dict(closed_without_best='0'), without_trade=None,
                          compare={'probe': dict(combined=False)}) for arm in report.ARMS}

    t = {w: {'1': rows(['a', 'b']), '2': rows(['a', 'b'])} for w in report.run.WINDOWS}
    t['forward']['2'] = rows(['a'])
    t['transfer']['1'] = rows(['c'])
    result = report.stability(t)['lead']
    assert result == dict(positive=['a'], combined={'probe': 0}, without_trade=0, without_best=0)


def test_recovery_display_only_uses_observed_closed_rounds():
    from scripts.research import subing_launch_view as view
    parts = report.outcomes._empty()
    bucket = parts['all']['edge']
    bucket['returned'].update(closed=1, wins=1, net='1')
    bucket['held'].update(closed=3, wins=2, net='9', open=4)
    bucket['unknown'].update(closed=5)
    html = view.outcomes(dict(outcomes=parts, stages={}), 'confirm')
    assert '1 / 4' in html and '25.00%' in html and '66.67%' in html and '0 / 0' in html
    assert '100.00%' in html and '缺证' in html and '事后' in html


def test_observation_is_not_scored_as_a_fill():
    from scripts.research import subing_launch_view as view
    row = dict(case='D01', contract='C2505', frequency='15m', side='LONG', reason='OBSERVE_THREE',
               target='OPEN', prediction='OBSERVE', selected=False, ordered=False, filled=False,
               later=dict(at='2025-01-08T10:00:00+08:00', action='OPEN', selected=True, ordered=True,
                          filled=True, fill_at='2025-01-08T10:02:00+08:00'))
    html = view.calibration([dict(row, case=f'D{i:02}') for i in range(1, 13)])
    assert '0 / 12' in html and '10:00 复核通过' in html and '10:02 成交' in html and '观察三根' in html
    later = row['later']
    with pytest.raises(ValueError, match='LATER_CLOCK'):
        view.later_receipt(dict(later, fill_at=later['at']))
    for selected, ordered, label in ((False, False, '未选中'), (True, False, '未下单'), (True, True, '已下单未成交')):
        assert view.later_receipt(dict(later, selected=selected, ordered=ordered, filled=False)).endswith(label)


def test_duplicated_diagnostic_win_is_rejected():
    a, ha = account([1], 0)
    ha['outcomes']['all']['total']['wins'] += 1
    data = {(arm, 1): dict(a=a) for arm in report.ARMS}
    checks = {(arm, 1): dict(a=ha) for arm in report.ARMS}
    with pytest.raises(ValueError, match='CASH'):
        report.cell(data, checks, ('a',), 1)

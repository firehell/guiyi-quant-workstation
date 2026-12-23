"""Invariants for the receipt reader, never a market or execution substitute."""
from decimal import Decimal as D

import pytest

from scripts.research import subing_four_report as report


def test_comparison_needs_closed_breadth_even_when_marks_improve():
    base = dict(expected=5, missing=[], closed=40, wins=10, net='5', positive=2, median_dd='0.7',
                closed_net='5', without_best='1', closed_positive=2, closed_without_best='1')
    now = dict(base, wins=11, net='10', positive=4, closed_net='9')
    assert not report.comparison(now, base)['combined']
    assert report.comparison(dict(now, closed_positive=3), base)['combined']
    assert not report.comparison(dict(now, closed_positive=3, median_dd='0.71'), base)['combined']
    assert not report.comparison(dict(now, closed_positive=3, missing=['a']), dict(base, missing=['a']))['combined']


def test_paths_only_count_closed_rounds_once():
    basis = dict(contract='JM2609', side='SHORT', frequency='15m')
    events, rounds = [], []
    for i, (path, net) in enumerate((('TREND', '1.2'), ('FAR', '0'), ('TACTICAL', '-3'), ('FAR', None))):
        at = f'2026-05-06T1{i}:00:00+08:00'
        events.append(dict(basis, at=at, action='OPEN', path=path))
        rounds.append(dict(basis, signal_at=at, net=net, closed=net is not None))
    groups = report.paths(dict(filters=events), dict(rounds=rounds, closed=3))
    assert groups['FAR'] == dict(count=1, wins=0, net='0')
    result = report.combine([dict(paths=groups), dict(paths=groups)])
    assert sum(x['count'] for x in result.values()) == 6
    assert sum(D(x['net']) for x in result.values()) == D('-3.6')
    assert sum(x['wins'] for x in result.values()) == 2


@pytest.mark.parametrize('held', [True, False])
def test_card_does_not_credit_an_earlier_position_or_later_round(held):
    key = dict(contract='C2607', frequency='30m', source='pin', at='2026-05-06T10:30:00+08:00')
    row = dict(key, evidence={}, rejected=[], structure={}, turns=1, previous='3', volume='6', facts=dict(upper={}))
    item = dict(key, filled=not held, trade_id=None if held else 'first',
                held_entry=dict(trade_id='first') if held else None)
    first = dict(contract='C2607', role='OPEN', price='15', quantity=1, signal_bar_end='2026-05-06T10:30:00+08:00',
                 native_fill_at='2026-05-06T10:32:00+08:00', modeled_fill_at='2026-05-06T10:31:00+08:00',
                 native_trade_id='first', positions_before={}, positions_after={'C2607': 1})
    if held:
        first.update(signal_bar_end='2026-05-06T09:30:00+08:00', native_fill_at='2026-05-06T09:32:00+08:00',
                     modeled_fill_at='2026-05-06T09:31:00+08:00')
    last = dict(first, role='CLEAR', native_trade_id='last', positions_before={'C2607': 1}, positions_after={},
                native_fill_at='2026-05-06T11:02:00+08:00', modeled_fill_at='2026-05-06T11:01:00+08:00',
                signal_bar_end='2026-05-06T11:00:00+08:00')
    body = dict(filters=[row], native_fills=[first, last, dict(first, native_trade_id='next')])
    stats = dict(rounds=[dict(entry_id='first', closed=True, net='-1.25')])
    data = report.attach_round(item, body, stats)['round']
    assert data['origin'] == ('HELD' if held else 'SIGNAL')
    assert data['net'] == '-1.25' and len(data['fills']) == 2
    last['contract'] = 'C2609'
    with pytest.raises(ValueError, match='CARD_SEGMENT'):
        report.attach_round(item, body, stats)


def test_missing_holding_cannot_be_scored_as_skip():
    review = [dict(arm=a, tick=t, case=f'D{i:02}') for i in range(1, 13)
              for t in report.TICKS for a in ('rules', 'discretion', *report.ARMS)]
    groups = dict(holding=[dict(card=dict(case='H01'), owner=dict(action='HOLD'))])
    results = report.calibration(review, [], groups)
    missing = [r for r in results if r['case'] == 'H01']
    assert len(missing) == 2 * len(report.ARMS)
    assert all(r['prediction'] is None and r['reason'] == 'NO_COMPARABLE_POSITION' for r in missing)
    with pytest.raises(ValueError, match='SHEET_SIZE'):
        report.calibration(review[1:], [], groups)


def test_activity_with_warmup_rejects_mixed_epoch_and_excludes_current(monkeypatch):
    bars = [dict(bar_end=f'2026-05-06T10:{i:02d}:00+08:00', confirmed_at=f'2026-05-06T10:{i:02d}:02+08:00',
                 epoch='e', source=f'id{i}', volume=str(i), completed=True, quality='VERIFIED') for i in range(21)]
    bars[-1]['volume'] = '999999'
    data = dict(frequencies={k: dict(bars=bars if k == '15m' else []) for k in ('15m', '30m', '60m')})
    monkeypatch.setattr(report.old.direction.behavior, '_physical', lambda *args: data)
    key = 'C2607', '15m', bars[-1]['bar_end']

    def sample():
        events = [dict(contract=key[0], frequency=key[1], at=key[2])]
        return report.activity_index(None, 'c', {'pins': {key[0]: 'pin'}}, events)[key]

    assert D(sample()['median']) == D('9.5')
    bars[0]['epoch'] = 'other'
    assert sample() is None
    bars[0]['epoch'] = 'e'
    bars[2]['confirmed_at'] = key[2]
    with pytest.raises(ValueError, match='PRIOR_20'):
        sample()


def test_view_distinguishes_held_chain_and_signal():
    from scripts.research import subing_four_view as view
    row = dict(filled=False, selected=True, held_qty=1, position='SAME',
               round=dict(origin='HELD', closed=True, net='100.00'))
    assert '未重复开' in view.receipt(row) and '原持仓' in view.net(row)
    assert view.net(dict(row, round=None)) == '—'
    assert '原持仓' not in view.net(dict(row, round=dict(origin='SIGNAL', closed=True, net='-10')))
    with pytest.raises(ValueError, match='VIEW_PIN'):
        view.read('../report')


def test_plain60_requires_exact_hour_parent_and_cost():
    from scripts.research import subing_four_hour as plain
    lab = plain.lab
    fields = lab.identity()
    rows = [dict(frequency='60m')]
    chosen = {0: rows[0]}
    src = dict(window='universe', arm='hour', study=lab.VERSION, study_protocol=fields['study_protocol'],
               modules=fields['pins'], cohort=fields['prior'], filters=report.digest(rows), entry=['60m'],
               receipt_policy=lab.first.settle.VERSION, add=lab.study.execution.add.VERSION,
               holding=lab.VERSION + '_lock')
    src['input_sha256'] = report.digest(src)
    parent = lab.snapshot(src, rows, chosen, 'hour', 1)
    uid = report.digest(parent)
    now = plain.snapshot(src, rows, chosen, 1, uid)
    assert now['arm'] == 'plain60' and now['holding'] == lab.VERSION + '_management'
    assert now['selected'] == parent['selected'] and now['money_policy'] == parent['money_policy']
    with pytest.raises(ValueError, match='HOUR_INPUT'):
        plain.snapshot(src, rows, chosen, 2, uid)
    with pytest.raises(ValueError, match='FOUR_INPUT'):
        plain.snapshot(src, rows, {0: dict(frequency='15m')}, 1, uid)
    with pytest.raises(ValueError, match='HOUR_INPUT'):
        plain.snapshot(src, rows, {}, 1, uid)

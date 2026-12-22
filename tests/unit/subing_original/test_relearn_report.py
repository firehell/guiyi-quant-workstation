"""A complete round is one observation regardless of how many native child orders it took."""
from decimal import Decimal as D

import pytest

from scripts.research import subing_relearn_report as report
from scripts.research import subing_relearn_cards as source


def make(*pnl, marked=None):
    rows = [dict(net=str(n), closed=True, frequency='30m', side='SHORT') for n in pnl]
    if marked is not None:
        rows.append(dict(net=str(marked), closed=False, frequency='15m', side='LONG'))
    net = str(sum(pnl) + (marked or 0))
    return dict(rounds=rows, wins=sum(n > 0 for n in pnl), closed=len(pnl), net=net,
                drawdown_pct='1.2', fees='7', thirds=[net, '0', '0'], additions=0, guards={}, exits={})


def test_round_denominator_and_idle_coverage():
    records = dict(ap=make(8, 0, -3, marked=12), jm=make(), c=make(-2, 2))
    row = report.aggregate(records)
    assert row['wins'] == 2 and row['closed'] == 5 and D(row['rate']) == 40
    assert row['open_rounds'] == 1 and D(row['net']) == 17 and D(row['profit_factor']) == 2
    assert row['positive'] == 1 and row['idle'] == 1 and D(row['median']) == D(row['without_best']) == 0
    assert report.summarize(records['ap'])['frequency']['15m']['marked'] == 1
    assert report.aggregate(dict(jm=make()))['rate'] is None
    records['ap']['wins'] += 1
    with pytest.raises(ValueError, match='WIN_COUNT'):
        report.aggregate(records)


def test_win_rate_alone_is_never_a_pass():
    base = dict(rate='25', net='12', positive=8, median_dd='2')
    high = dict(base, rate='60', net='13', positive=9)
    assert report.improvements(high, base)
    for k in base:
        if k != 'median_dd':
            assert not report.improvements({**high, k: base[k]}, base)
    assert not report.improvements(dict(high, median_dd='2.1'), base)


def test_earlier_arm_is_never_rewritten_and_sharing_is_excluded():
    if not source.RULES.exists():
        pytest.skip('local lesson archive unavailable')
    rows = source.cards()
    assert len(rows) == 132 and len({r['id'] for r in rows}) == len(rows)
    day, = [r for r in rows if r['id'] == 'c017_r05']
    assert day['previous'] != day['status'] == source.ACTION
    assert all(r['status'] == source.APPENDIX for r in rows if int(r['id'][1:4]) >= 21)
    facts = source.notes(rows)
    assert facts['pages'] == 15 and facts['checks'] == 85 and facts['relations']['本期未找到'] == 12


def test_receipt_and_source_pin_join_for_a_local_completed_control():
    folder = report.study.ROOT / 'forward' / 'oi'
    if not folder.exists():
        pytest.skip('local evidence unavailable')
    matches = report.previous.unique_proof(folder, window='forward', product='oi',
                                            pins=report.study.pins(), study_protocol=report.study.protocol(),
                                            audit=report.study.old.audit_pins())
    record, stats = report.previous.read(folder, matches[1]['runs'][0])
    manifest = report.direction.forward.manifests(['oi'])['oi']
    bars, crosses = report.direction._facts(record['snapshot'], manifest)
    assert report.check_receipts(record, stats, bars, crosses)['openings'] == len(stats['rounds'])
    first = next(a for a in record['result']['report']['attempts'] if a['role'] == 'OPEN')
    first['confirmed_basis']['ema'] = '0'
    with pytest.raises(ValueError, match='PINNED_BASIS'):
        report.check_receipts(record, stats, bars, crosses)


def test_holding_feedback_cannot_jump_over_intervening_fill():
    stamp = lambda n: f'2026-06-02T01:{n:02}:00+00:00'  # noqa: E731
    card = dict(contract='JM2609', quantity=1, side='LONG', frequency='15m', case='H01',
                entry_at=stamp(2), at=stamp(15), price='100')
    row = dict(card=card, owner=dict(action='HOLD'))
    fill = dict(contract='JM2609', position_effect='OPEN', signal_id='s', native_fill_at=stamp(2),
                quantity=1, direction='LONG', price='100')
    body = dict(native_fills=[fill], attempts=[dict(signal_id='s', decision='id', signal_bar_end=stamp(0))],
                applications=[dict(contract='JM2609', at=stamp(0), frequency='15m')],
                management=[dict(card, status='HOLD', reasons=[])])
    assert report.holding_match(row, 'price', body)[0]['prediction'] == 'HOLD'
    body['native_fills'].append(dict(fill, native_fill_at=stamp(3), position_effect='CLOSE'))
    assert not report.holding_match(row, 'price', body)

def test_flow_counts_one_vote_group_per_closed_round_and_separates_turnover(monkeypatch):
    rows = []
    body = dict(filters=[], management=[], applications=[])
    charges = {}
    for index, (net, seen) in enumerate(((4, '20'), (-3, '0'), (-1, '4'), (-4, None), (2, '5'))):
        stamp = f'2026-06-02T0{index}'
        event = dict(contract='C2609', at=stamp+':00:00+00:00', frequency='30m', side='LONG',
                     votes=dict(a=True, b=True, c=True, d=True, e=None if index else True),
                     action='OPEN', kind='CROSS')
        body['filters'].append(event)
        body['applications'].append(dict(status='QUEUED'))
        if seen is not None:
            body['management'].append(dict(at=stamp+':10:00+00:00', gross=seen))
        body['management'].append(dict(at=stamp+':20:00+00:00', gross='90'))
        steps = [dict(action='OPEN', receipt=stamp+':01:00+00:00'), dict(action='EXIT', receipt=stamp+':20:00+00:00')]
        rows.append(dict(event, signal_at=event['at'], closed=index != 4, steps=steps, entry_id=index, net=net))
        charges[index] = dict(round_fees='2')
    monkeypatch.setattr(report.previous, 'chains', lambda body, rounds: rounds)
    r = report.flow(body, dict(rounds=rows, closed=4, wins=1), charges)
    assert r['votes_5'] == r['wins_5'] == r['fees_erased'] == r['unobserved'] == 1
    assert r['votes_4'] == 3 and r['nonpositive'] == 1 and r['positive'] == 1
    assert r['opened'] == r['selected'] == r['eligible'] == 5


def test_invalid_turnover_does_not_count_as_a_viable_comparison():
    assert report.compare({}, ['line'], []) == {'line': {'status': 'DATA_INSUFFICIENT'}}

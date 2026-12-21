from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_history60 as h


def test_consistent_physical_prefix_preserves_original_ownership():
    first = dict(phase='OWNED', quality='VERIFIED', factor_ready=True, close='10', confirmed_at='1')
    bars = [first]
    original = dict(first, phase='WARMUP', fold_phase='PRIOR')
    second = dict(first, close='11', confirmed_at='2')
    h.append_bars(bars, [original, second])
    assert bars == [first, second]
    for field, value in [('close','12'),('confirmed_at','0'),('source','other')]:
        with pytest.raises(ValueError, match='PREFIX'):
            h.append_bars([first], [dict(original, **{field:value}), second])
    with pytest.raises(ValueError, match='GAP'):
        h.append_bars([first], [original, dict(second,phase='WARMUP')])
    with pytest.raises(ValueError, match='QUALITY'):
        h.append_bars([first], [original, dict(second,factor_ready=False)])


def test_calendar_requires_correct_day_counts_and_order():
    pins = [h.base.YEAR, h.base.TERMS, h.w.payload_hash(list(h.w.TERMS.values()))]
    parts = [SimpleNamespace(sources={'snapshot':k}, rank1_by_day={i:'JM2405'}) for i,k in enumerate(pins)]
    with pytest.raises(ValueError, match='DAYS'):
        h.merge(parts)
    with pytest.raises(ValueError, match='SNAPSHOT'):
        h.merge(parts[::-1])
    parts[0].rank1_by_day = parts[1].rank1_by_day
    with pytest.raises(ValueError, match='OVERLAP'):
        h.merge(parts)


def test_bridge_tracks_night_session_and_boundary_carry(monkeypatch):
    monkeypatch.setattr(h.c,'rounds',lambda r:r['legs'])
    previous = ('JM2405','SHORT','2024-03-29T06:45:00+00:00')
    night = ('JM2405','LONG','2024-03-29T14:00:00+00:00')
    fill = [None]*8 + ['2024-03-29T14:01:00+00:00']
    late = dict(day='2024-04-01',equity='1000090')
    parent = dict(daily=[late],settled_net='90',legs={night:[fill]})
    data = dict(daily=[{}]*299 + [dict(day='2024-03-29',equity='999900',open_quantity=2),
                                 dict(late,equity='1000010')],settled_net='10',legs={previous:[fill]})
    summary = h.bridge(data,parent,h.c.AT('2024-03-29T13:01:00+00:00'))
    assert (summary['early'],summary['late'],summary['delta']) == (-100,110,20)
    assert summary['carried'] == [previous] and summary['changes'][0]['key'] == night
    with pytest.raises(ValueError,match='BRIDGE_EQUITY'):
        h.bridge(dict(data,settled_net='110'),parent,h.c.AT('2024-03-29T13:01:00+00:00'))


def test_ledger_coverage_old_decisions_and_cost_pair():
    from decimal import Decimal as D
    from scripts.research import subing_adaptive_report60 as report

    table = h.d.read(h.OUTPUT,h.SUMMARY)
    parents = h.protocol()
    assert table['protocol'] == h.PLAN and table['independent_score'] is None
    assert {(g['arm'],g['cost']) for g in table['groups']} == set(parents)
    for g in table['groups']:
        a = h.d.read(h.OUTPUT/'accounts',g['account'])
        folder,pin = parents[g['arm'],g['cost']]
        old = h.d.read(folder/'accounts',pin)
        assert a['signal_decisions'][573:] == old['signal_decisions']
        assert len(a['signal_decisions']) == 1379 and len(a['daily']) == 783
        assert not g['bridge']['changes'] and not g['bridge']['differing_days']
        assert sum(D(x['net']) for x in g['quarters']) == D(g['net'])
        assert D(g['without_best']) + D(g['best']) == D(g['closed']['total'])
        assert D(g['closed']['total']) + D(g['open_realized']) + D(g['floating']) == D(g['net'])
        assert sum(D(x['gross'])-D(x['fee']) for x in a['fills']) == D(g['realized'])
    stress = h.d.read(h.OUTPUT,report.STRESS)
    b = h.d.read(h.OUTPUT/'accounts',stress['account'])
    control = h.d.read(h.OUTPUT/'accounts',b['parent'])
    assert b['signal_decisions'] == control['signal_decisions']
    assert stress['proof']['filled'] and D(stress['net']) == D('-134234.2884')
    assert not stress['bridge']['changes'] and not stress['bridge']['differing_days']
    html = report.build()
    assert '783 个交易日' in html and '1,346.00' in html and '1,622.50' in html
    assert 'https://' not in html and '@GRID@' not in html

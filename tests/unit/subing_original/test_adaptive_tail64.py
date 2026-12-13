from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_tail64 as t


def test_rank_is_decimal_excludes_unclosed_indirect_and_uses_stable_tiebreak():
    def row(key,delta,kind=t.s.DIRECT,closed=True):
        return dict(anchor=[key,'SHORT','signal'],mechanism=kind,delta=delta,after=dict(closed=closed))
    rows = [row('C','2'),row('B','2'),row('A','10'),row('D','100',closed=False),
            row('E','101',t.s.OTHER),row('F','-1'),row('G','0')]
    assert t.winners(rows)==t.winners(reversed(rows))==[rows[2],rows[1]]
    assert not t.winners(rows[3:])


def test_suppress_uses_microsecond_confirmation_and_side():
    def grant(side):
        return dict(anchor=['JM2501',side,'2024-09-26T06:00:00+00:00'],
                    grant=dict(known_at='2024-09-26T06:00:00.000001+00:00'))
    keys = t.subjects([grant('LONG'),grant('SHORT')])
    assert len(keys)==2 and {k[-1].microsecond for k in keys}=={1}


@pytest.mark.parametrize('field',['daily','fills'])
def test_prefix_ignores_run_ids_but_never_economic_changes(field):
    cut = t.s.AT('2024-09-26T06:01:00+00:00')
    def book(value):
        return dict(run_id=value,attempts=[],management=[],order_events=[],daily=[dict(at='2024-09-25T07:00:00+00:00',equity='100')],
                    fills=[dict(fill_at='2024-09-26T06:00:00+00:00',price='1',fill_id=value+':fill:1',decision_id=value+':order1'),
                           dict(fill_at=cut.isoformat(),price=value)])
    a,b = book('a'),book('b')
    assert t.prefix(a,b,cut)==dict(daily=1,fills=1,attempts=0,management=0,order_events=0)
    b[field][0]['price' if field=='fills' else 'equity']='2'
    with pytest.raises(ValueError,match='PREFIX'):
        t.prefix(a,b,cut)


def test_contract_and_quarter_totals_must_bridge_book():
    parent = dict(all_signals=[dict(anchor=[k],delta=v) for k,v in [('A','4.1'),('A','1'),('B','-2')]],
                  quarters=[dict(end='Q1',delta='3.1')],net_delta='3.1')
    assert t.concentration(parent)['contracts']['without_largest']==D('-2')
    parent['quarters'][0]['delta']='3.2'
    with pytest.raises(ValueError,match='TOTAL'):
        t.concentration(parent)

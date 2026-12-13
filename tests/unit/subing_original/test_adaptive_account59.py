from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_report59 as view

a = view.acct


def test_classified_accounts_share_all_technical_decisions():
    evidence = a.d.read(a.OUTPUT,view.BOOKS)
    methods = a.d.read(a.rank.OUTPUT,view.dec.SOURCE)
    parents = a.protocol()
    assert evidence['protocol']==a.PLAN and evidence['model']==a.rank.PLAN
    assert {x['cost'] for x in evidence['results']}==set(parents)
    tape = {x['key'][4]:x for x in methods['walk']['rows']}
    assert len(tape)==806
    for result in evidence['results']:
        r = a.d.read(a.OUTPUT/'accounts',result['account'])
        assert r['parent']==parents[result['cost']]['account']
        assert r['arm']=='rank59' and r['mode']=='short'
        assert len(r['attempts'])==207 and len(r['signal_decisions'])==806
        for x in r['signal_decisions']:
            fixed = tape[x['at']]
            assert (x['action'],x['scale_source'],x['source'],x['reason'],x['range_reason'])==(
                fixed['rank_action'],fixed['rank']['source'],fixed['rank']['target_source'],
                fixed['entry_reason'],fixed['range_reason'])
        assert sum(map(D,result['by_contract'].values()))+D(result['unrealized_change'])==D(result['delta'])


def test_cash_and_floating_cannot_be_substituted(monkeypatch):
    monkeypatch.setattr(a.c,'compare_paths',lambda old,new:[])
    account = dict(daily=[dict(cash='100')],settled_net='10')
    assert a.attribute(account,dict(account,settled_net='20'))['unrealized_change']==10
    with pytest.raises(ValueError,match='CASH'):
        a.attribute(account,dict(account,daily=[dict(cash='101')]))

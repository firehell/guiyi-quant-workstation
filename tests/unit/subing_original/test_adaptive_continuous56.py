from datetime import datetime,timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from scripts.research import subing_adaptive_continuous56 as c


def test_overlap_and_wrong_fold_fail_closed():
    with pytest.raises(ValueError,match='OVERLAP'):
        c.disjoint([{'a':1},{'a':1}])
    with pytest.raises(ValueError,match='EXECUTION_ORDER'):
        c.merge_execution([NS(sources={'snapshot':c.w.TERMS[2]})])
    with pytest.raises(ValueError,match='MATRIX'):
        c.evaluate({})


def test_cross_seam_rejects_rewritten_physical_bar():
    def part(close):
        row = dict(phase='OWNED',fold_phase='TEST',close=close)
        return NS(item=dict(physical_contract='JM2505',product='jm',frequencies={'15m':dict(bars=[row]*close)},
                            crossings={'15m':[]}))
    with pytest.raises(ValueError,match='PREFIX'):
        c.join_contract([part(1),part(2)])


def test_batch_marks_outgoing_at_own_price_before_settlement():
    start = datetime.fromisoformat('2024-04-10T13:00:00+00:00')
    stamps = [start+timedelta(minutes=i) for i in range(3)]

    def minute(name,i,price,active=True):
        return NS(active_rank1=active,execution=NS(facts=NS(multiplier=D(60)),
                    bar=NS(physical_contract=name,bar_end=stamps[i],trading_day=start.date(),close=D(price))))

    old,new = 'JM2405','JM2409'
    rows = [minute(old,0,100),minute(new,1,80),minute(old,1,99,False),
            minute(new,2,81),minute(old,2,98,False)]
    ex = NS(minutes=rows,rank1_by_day={start.date():new},physical_settlement={(new,start.date()):D(81)})
    fills = [dict(contract=old,side='LONG',action=action,quantity=1,gross=gross,fee='1',
                  price=price,fill_at=stamps[i].isoformat()) for i,action,price,gross in
             [(0,'OPEN','100','0'),(2,'CLEAR','98','-120')]]
    day = dict(day=str(start.date()),at=stamps[-1].isoformat(),cash='999878',equity='999878',
               close_equity='999878',settlement='81',open_quantity=0)
    book = dict(daily=[day],fills=fills,minute_drawdown='122')
    assert c.equity_path(book,ex)==D('0.000122')
    ex.minutes = rows[:2]+rows[3:]
    with pytest.raises(ValueError,match='OUTGOING_MARK'):
        c.equity_path(book,ex)


def test_recompute_pinned_matrix(tmp_path,monkeypatch):
    value = c.short.holding53.read(c.OUTPUT,'212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4')
    ids = {(r['arm'],r['mode'],r['cost']):r['account'] for r in value['groups']}
    store = c.base.entry.store
    monkeypatch.setattr(c.base.entry,'store',lambda path,data:store(tmp_path,data))
    assert c.evaluate(ids).stem=='212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4'


def test_report_from_audited_equity_is_deterministic():
    from hashlib import sha256
    from scripts.research import subing_adaptive_report56 as report
    html = report.build()
    assert sha256(html.encode()).hexdigest()=='ee8847c35a41ec3e896176be2113bb30b6b4007ad89039f97e84b175e1df0200'

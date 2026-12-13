from dataclasses import replace
from datetime import datetime, date
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_window94 as w
from tests.unit.subing_original.test_original_market94 import SmallMarket


@pytest.fixture(scope='module')
def march():
    return w.capture('archive')


def test_no_service_or_price_before_full_close(monkeypatch):
    class Earlier(datetime):
        @classmethod
        def now(cls,tz):
            return w.CLOSE.astimezone(tz)
    monkeypatch.setattr(w,'datetime',Earlier)
    monkeypatch.setattr(w.factors.universe,'local_market',lambda:pytest.fail('market opened'))
    with pytest.raises(ValueError,match='WINDOW_NOT_CLOSED'):
        w.run('forward')


def test_unopened_april_prefix_is_not_loaded(monkeypatch):
    class Later(datetime):
        @classmethod
        def now(cls,tz):
            return datetime(2027,1,1,tzinfo=tz)
    monkeypatch.setattr(w.factors,'datetime',Later)
    market = SmallMarket()
    market.contract_fact = lambda *args: SimpleNamespace(listed_date=date(2026,3,1),expired_date=date(2027,1,31))
    with pytest.raises(w.factors.MissingMarketEvidence,match='PROTECTED_APRIL_PREFIX'):
        w.factors.build(market,{w.calendar.FORWARD[0]:'JM2701'})
    assert not any(x[0]=='bars' for x in market.calls)


def test_dated_identity_and_full_intraday_reconciliation(march):
    assert w.reconcile(march)=={'1m':4140,'15m':276,'30m':144,'60m':84,'1d':12}
    ex,parts,_ = march
    for changed,reason in ((replace(ex,minutes=ex.minutes[1:]),'MINUTE_COVERAGE'),
                           (replace(ex,physical_settlement={}),'LEG_COVERAGE'),
                           (replace(ex,minutes=(replace(ex.minutes[0],active_rank1=False),*ex.minutes[1:])),
                            'MINUTE_EVIDENCE')):
        with pytest.raises(ValueError,match=reason):
            w.reconcile((changed,parts,None))
    row = ex.minutes[0]
    bar = replace(row.execution.bar,volume=row.execution.bar.volume+1)
    changed = replace(row,execution=replace(row.execution,bar=bar))
    with pytest.raises(ValueError,match='BAR_DRIFT_15m'):
        w.reconcile((replace(ex,minutes=(changed,*ex.minutes[1:])),parts,None))
    facts = row.execution.facts
    fixed = replace(facts,fees=replace(facts.fees,open_per_contract=w.D(1)))
    changed = replace(row,execution=replace(row.execution,facts=fixed))
    with pytest.raises(ValueError,match='NON_RATE_FEE'):
        w.reconcile((replace(ex,minutes=(changed,*ex.minutes[1:])),parts,None))


def test_no_rank_reentry_silent_reordering():
    w.supported_rank(dict(enumerate(('A','A','B','B'))))
    with pytest.raises(ValueError,match='RANK_REENTRY'):
        w.supported_rank(dict(enumerate(('A','B','A'))))


def test_cold_replay_and_mutation_fails_before_decisions(tmp_path,march,monkeypatch):
    monkeypatch.setattr(w,'OUTPUT',tmp_path)
    monkeypatch.setattr(w.Replay,'directory',tmp_path)
    pin = w.chain.store(tmp_path/'inputs',w._snapshot(march,'archive'))
    result = w._replay('archive',pin.stem)
    body = w.chain.read(tmp_path,result.stem)
    assert body['baseline']==dict(parent=w.SIGNALS93,matched=16)
    assert body['restored']==dict(commands=0,fills=0,equity='1000000',minutes=4140,pending=0,quantity=0)
    assert body['actions']==dict(WAIT_EVIDENCE=8,DO_NOT_OPEN=8)
    assert body['restart']['offset']==345 and body['terminal']['offset']==4140
    assert body['activity']['complete']==body['rounds']==0
    pin.write_bytes(pin.read_bytes()+b' ')
    with pytest.raises(ValueError,match='DIGEST'):
        w._load(pin.stem,'archive')


def test_no_credit_for_wait_only_or_terminal_open():
    def event(number,action):
        return dict(fill_id=str(number),action=action,contract='JM2605',fill_at=f'2026-03-16T01:0{number}:00Z')
    legs = (event(1,'OPEN'),event(3,'REDUCE'),event(4,'CLEAR'))
    item = SimpleNamespace(legs=legs,path=SimpleNamespace(closed=True))
    report = dict(fills=legs,ending_lots=0,pending_orders=0,
                  management=[dict(status='WAIT',contract='JM2605',at='2026-03-16T01:02:00Z')])
    assert not w.trajectories(report,{0:item})['complete']
    report['management'][0]['status']='HOLD'
    assert w.trajectories(report,{0:item})['complete']==1
    item.path.closed=False
    item.legs=legs[:2]
    report.update(fills=item.legs,ending_lots=3,pending_orders=1)
    result = w.trajectories(report,{0:item})
    assert result['complete']==result['closed']==0 and result['remaining_lots']==3

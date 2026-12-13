from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

from scripts.research import subing_adaptive_friction60 as f


def test_complete_grid_keeps_three_archived_diagonal_ids():
    names = {f.key(factor,ticks) for factor,_ in f.COSTS for _,ticks in f.COSTS}
    assert len(names) == 9
    assert [f.key(*coordinates) for coordinates in f.COSTS] == ['base','medium','high']
    assert f.key(D('1.5'),3) == 'fee1p5_tick3'
    assert set(f.protocol()) == set(f.LEVELS)


def test_fee_difference_can_change_net_without_changing_the_trade_path():
    path_time = '2024-09-26T06:00:00+00:00'
    signal = ('JM2501','LONG',datetime.fromisoformat(path_time))
    attempts = [dict(contract=signal[0],side=signal[1],at=path_time,status='QUEUED',request_id='req')]
    shared = dict(attempts=attempts,order_events=[],ledger_commands=[],projections={'recoveries':[]})
    original = dict(shared,settled_net='30')
    changed = dict(shared,settled_net='25')
    legs = (dict(fill_at='2024-09-26T06:01:00+00:00',action='OPEN',quantity=4),)
    a = f.Round(None,legs,D('22'),D('8'),D('10'))
    b = f.Round(None,legs,D('17'),D('8'),D('10'))
    out = f.path_compare(original,changed,{signal:a},{signal:b},None,1,1)
    assert out['counts'] == {'SAME_LEG_PATH':1}
    assert out['paths'][0]['delta'] == D('-5')
    assert out['p7'] == {'added':[],'removed':[]}


def test_observed_quote_reject_requires_price_outside_the_actual_minute():
    time = datetime(2024,9,26,6,1,tzinfo=timezone.utc)
    q = ('JM2501','LONG',time)
    facts = SimpleNamespace(tick_size=D('.5'),limit_up=D('1450'),limit_down=D('1300'))
    bar = SimpleNamespace(bar_end=time,volume=8,low=D('1340'),high=D('1345.5'),close=D('1345'),
                          source_identity='physical')
    market = SimpleNamespace(rows={(q[0],time):SimpleNamespace(execution=SimpleNamespace(bar=bar,facts=facts))})
    observed = {q:dict(status='QUEUED',request_id='req')}, {
        'req':[dict(status='REJECTED',reason='SLIPPAGE_OUTSIDE_BAR',at=time.isoformat())]}
    reason, proof = f.no_attempt_reason(q,observed,market,1,2)
    assert reason == 'SLIPPAGE_OUTSIDE_BAR'
    assert proof['prior_issue'] is None and proof['prior'] == D('1345.5')
    assert proof['issue'] == 'SLIPPAGE_OUTSIDE_BAR' and proof['price'] == D('1346')

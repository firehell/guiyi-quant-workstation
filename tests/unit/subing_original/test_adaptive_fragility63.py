from datetime import date, datetime
from decimal import Decimal as D
from types import SimpleNamespace as NS

from scripts.research import subing_adaptive_fragility63 as f


def test_same_minute_quote_attribution_needs_executed_same_size_and_real_quote_rejection():
    old = NS(shape='path',path=NS(closed=True))
    at = datetime.fromisoformat('2025-02-03T01:31:00+00:00')
    before = dict(at=at,quantity=4)
    quote = dict(prior_issue=None,issue='SLIPPAGE_OUTSIDE_BAR',quantity=4,volume_or_bounds_issue=None)
    after = dict(at=at,status='SLIPPAGE_OUTSIDE_BAR',quote=quote)
    assert f.classify(old,None,before,after)==(f.LOSS,f.DIRECT)
    assert f.classify(old,None,before,dict(after,at=at.replace(minute=32)))==(
        f.LOSS,'SLIPPAGE_OUTSIDE_BAR')
    assert f.classify(old,None,before,dict(after,quote=dict(quote,volume_or_bounds_issue='LOCKED')))==(
        f.LOSS,'SLIPPAGE_OUTSIDE_BAR')
    assert f.classify(old,None,before,dict(after,status=f.base.p7.STREAK))==(f.LOSS,f.base.p7.STREAK)
    assert f.classify(old,NS(shape='other',path=NS(closed=True)),before,after)==(f.CHANGE,None)


def test_quarter_profit_tracks_partial_inventory_and_clears_the_previous_settlement():
    first,second = '2025-03-31','2025-06-30'
    day = date.fromisoformat(first)
    at = datetime.fromisoformat(first+'T07:00:00+00:00')
    contract = 'JM2505'
    legs = [dict(action='OPEN',contract=contract,side='LONG',trading_day=first,quantity=4,price='100',gross='0',fee='4'),
            dict(action='REDUCE',trading_day=first,quantity=1,gross='40',fee='1'),
            dict(action='CLEAR',trading_day=second,quantity=3,gross='180',fee='6')]
    path = NS(legs=legs,realized=D(209),floating=D(0))
    market = NS(execution=NS(rank1_by_day={day:contract},physical_settlement={(contract,day):D(105)}),
                sessions={(contract,day,at.replace(hour=5)):at},
                rows={(contract,at):NS(execution=NS(facts=NS(multiplier=D(10))))})
    q1,q2 = f.quarter_round(path,market,[first,second])
    assert (q1['cash'],q1['floating'],q1['net'])==(D(35),D(150),D(185))
    assert (q2['cash'],q2['floating'],q2['net'])==(D(174),D(-150),D(24))


def test_direct_fee_and_price_bridge_retains_unrealized_difference():
    one = dict(gross=D(100),fees=D(3),cash=D(97),settlement_mark=D(10),close_mark=D(11),net=D(107))
    two = dict(gross=D(83),fees=D(4),cash=D(79),settlement_mark=D(8),close_mark=D(9),net=D(87))
    assert f.difference(one,two)==dict(gross=D(-17),fee_effect=D(-1),cash=D(-18),
                                        settlement_mark=D(-2),close_mark=D(-2),net=D(-20))

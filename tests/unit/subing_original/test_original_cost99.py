from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_cost99 as cost


DAY = date(2026,3,23)
ZONE = cost.prior.roll.SHANGHAI
LINE = 'a'*64


def fake(**extra):
    return dict(contract='JM2605',trading_date=str(DAY),rank1=True,switch_close_candidate=False,
                min_order_quantity='1',max_order_quantity='2000',provider_sha256=LINE,
                long_margin_ratio='0.13',short_margin_ratio='0.18',commission_type='by_volume',
                open_commission='2',close_commission='3',close_commission_today='4',
                settlement_margin=dict(long_margin_ratio='0.13',short_margin_ratio='0.18'),
                intraday_changes={},settlement_changes={}) | extra


def convert(**extra):
    return cost.typed('JM2605',DAY,fake(**extra),LINE,'b'*64)


def test_typed_fee_sides_and_exact_contract_identity():
    item = convert()
    assert (item.minimum_order,item.maximum_order,item.market_maximum_order)==(1,2000,None)
    assert (item.long_margin_ratio,item.short_margin_ratio)==(D('.13'),D('.18'))
    assert tuple(item.fees.amount(kind,D(1250),D(60)) for kind in ('open','close','close_today'))==(D(2),D(3),D(4))
    # By-money rows use the price and multiplier, with each offset priced independently.
    rate = convert(commission_type='by_money',open_commission='0.0001',close_commission='0.0002',
                   close_commission_today='0.0003')
    assert tuple(rate.fees.amount(kind,D(1000),D(60)) for kind in ('open','close','close_today'))==(D(6),D(12),D(18))
    with pytest.raises(cost.CostBlocked,match='ROW_IDENTITY'):
        convert(trading_date='2026-03-24')
    with pytest.raises(cost.CostBlocked,match='ORDER_QUANTITY'):
        convert(max_order_quantity='2000.5')
    with pytest.raises(cost.CostBlocked,match='DECIMAL_FIELD'):
        convert(short_margin_ratio='NaN')


def test_missing_clock_and_settlement_transition_do_not_become_trade_readiness():
    at = datetime(2026,3,23,15,0,tzinfo=ZONE)
    with pytest.raises(cost.CostBlocked,match='TERMS_AVAILABILITY_CLOCK_UNPROVEN'):
        convert().require_as_of(at,trading_day=DAY)
    with pytest.raises(cost.CostBlocked,match='DATED_COST_MISMATCH'):
        convert().require_as_of(at,trading_day=DAY+timedelta(days=1))
    change = dict(phase='preceding_close_settlement',source='/tmp/historical-proof.json',
                  successor='2026-03-24',successor_provider_sha256=LINE,row=605)
    later = dict(long_margin_ratio='0.16',short_margin_ratio='0.18')
    with pytest.raises(cost.CostBlocked,match='SETTLEMENT_CHANGE_MISMATCH'):
        convert(settlement_margin=later)
    changing = convert(settlement_margin=later,settlement_changes={'long_margin_ratio':change})
    assert changing.settlement_long_margin_ratio==D('.16')
    assert changing.long_margin_ratio==D('.13') and changing.settlement_changes[0].available_at is None
    with pytest.raises(cost.CostBlocked,match='SETTLEMENT_CHANGE_CLOCK_UNPROVEN'):
        changing.require_as_of(at,trading_day=DAY,phase='settlement')
    dated = replace(convert(),available_at=at)
    with pytest.raises(cost.CostBlocked,match='COST_NOT_YET_KNOWN'):
        dated.require_as_of(at-timedelta(microseconds=1),trading_day=DAY)
    assert dated.require_as_of(at,trading_day=DAY) is dated


def test_future_window_and_unopened_period_fail_before_reading_index(monkeypatch):
    def must_not_read(*args,**kwargs):
        pytest.fail('Unsafe date passed to the cost reader')

    monkeypatch.setattr(cost,'read_cost_slice',must_not_read)
    monkeypatch.setattr(cost,'now_shanghai',lambda:datetime(2026,12,14,12,0,tzinfo=ZONE))
    with pytest.raises(cost.CostBlocked,match='FORWARD_WINDOW_NOT_COMPLETED'):
        cost.cost('/unread/index.json','JM2701',date(2026,12,15))
    with pytest.raises(cost.CostBlocked,match='RESEARCH_SCOPE'):
        cost.cost('/unread/index.json','JM2605',date(2026,4,1))
    monkeypatch.setattr(cost,'now_shanghai',lambda:cost.FORWARD_END)
    with pytest.raises(cost.CostBlocked,match='FORWARD_WINDOW_NOT_COMPLETED'):
        cost.cost('/unread/index.json','JM2701',date(2026,12,31))
    monkeypatch.setattr(cost,'now_shanghai',lambda:cost.FORWARD_END+timedelta(microseconds=1))
    # Exercise only the date gate with a simulated future clock. No future archive read.
    cost.scope('JM2701',(date(2026,12,15),date(2026,12,31)))
    with pytest.raises(cost.CostBlocked,match='RESEARCH_SCOPE'):
        cost.scope('JM2701',(date(2026,12,14),date(2026,12,15)))


def test_rehearsal_cost_dates_and_reviewed_order_limits():
    index = cost.default_index()
    if not index.is_file():
        pytest.skip('Local hashed historical index not provisioned')
    report = cost.study(index)
    assert report['counts']==dict(trading_value_differences=0,settlement_ratio_differs_from_archived_trading_ratio=2,
                                  reviewed_market_max_differs_from_archived_bound=12,missing_trading_clock=12,
                                  missing_settlement_clock=12)
    rows = {r['day']:r for r in report['rows']}
    assert len(rows)==12 and sum(r['archived_minutes'] for r in rows.values())==4140
    assert {tuple(r['cost'][k] for k in ('market_minimum_order','market_maximum_order','daily_opening_cap'))
            for r in rows.values()}=={(1,1000,2000)}
    assert rows['2026-03-23']['margin_per_lot_at_settlement']==['12004.800','12004.800']
    assert rows['2026-03-24']['margin_per_lot_at_settlement']==['9855.300','9855.300']
    assert report['timing']['exact_day_witnesses']==[]

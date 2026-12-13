from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.account import Fill, ResearchPolicy
from scripts.research import subing_original_exposure100 as exposure


@pytest.fixture(scope='module')
def march():
    days = exposure.DAYS
    c = exposure.cost
    archive = exposure.execution.archived(dict.fromkeys(days,exposure.CONTRACT))
    return archive,c.cost_days(c.default_index(),exposure.CONTRACT,days)


@pytest.fixture(scope='module')
def legs():
    archive = exposure.archived
    report = archive.read(archive.OUTPUT/'accounts',exposure.PINS[1])
    return [Fill(**(row | dict(price=D(row['price']),fee=D(row['fee']),gross=D(row['gross']),
                               bar_end=archive.AT(row['bar_end']),fill_at=archive.AT(row['fill_at']),
                               trading_day=date.fromisoformat(row['trading_day']))))
            for row in report['fills'] if row['trading_day']>=str(exposure.DAYS[0])]


def test_exact_day_market_review_and_settlement_are_distinct(march):
    archive,costs = march
    exposure.check_plan()
    exposure.check_cost_proof(archive,costs)
    d23,d24 = date(2026,3,23),date(2026,3,24)
    assert [(costs[d].short_margin_ratio,costs[d].settlement_short_margin_ratio) for d in (d23,d24)] == [
        (D('.13'),D('.16')),(D('.16'),D('.13'))]
    c = costs[d23]
    assert (c.minimum_order,c.maximum_order)==(1,2000)
    assert (c.market_minimum_order,c.market_maximum_order,c.daily_opening_cap)==(1,1000,2000)
    close = next(m.execution.bar.session_close_at for m in archive.minutes if m.execution.bar.trading_day==d23)
    assert exposure.clock_status(c,close,'settlement')=='SETTLEMENT_CHANGE_CLOCK_UNPROVEN'
    assert exposure.clock_status(c,close,'trading')=='TERMS_AVAILABILITY_CLOCK_UNPROVEN'
    with pytest.raises(ValueError,match='COST99_PROOF_DRIFT'):
        exposure.check_cost_proof(archive,costs | {d23:replace(c,daily_opening_cap=1000)})


def test_real_market_fill_proof_and_fail_closed_amounts(march,legs):
    archive,costs = march
    leg = legs[0]
    m = next(r for r in archive.minutes if r.execution.bar.bar_end==leg.bar_end)
    c = costs[leg.trading_day]
    row = exposure.market_leg(leg,m,c,1)
    assert row['quantity']==4 and row['fee_recomputed']==D('28.26')
    assert row['minute_volume']>=4
    with pytest.raises(ValueError, match='FILL_VOLUME_OR_MARKET_BOUNDS'):
        exposure.market_leg(leg,m,replace(c,market_maximum_order=3),1)
    bar = replace(m.execution.bar,volume=D(3))
    thin = replace(m,execution=replace(m.execution,bar=bar))
    with pytest.raises(ValueError, match='FILL_VOLUME_OR_MARKET_BOUNDS'):
        exposure.market_leg(leg,thin,c,1)
    with pytest.raises(ValueError, match='FILL_FEE'):
        exposure.market_leg(replace(leg,fee=leg.fee+D('.01')),m,c,1)


def test_night_reduction_uses_exchange_trading_day_and_retains_lots(legs):
    opening,cut = legs[-2:]
    assert cut.fill_at.date()==date(2026,3,27)
    assert cut.trading_day==date(2026,3,30)
    state = exposure.apply_leg(None,opening,D(60))
    assert exposure.apply_leg(state,cut,D(60)) == ('SHORT','JM2605',opening.price,opening.trading_day,3)
    with pytest.raises(ValueError,match='EXIT_SIDE_OR_FEE_KIND'):
        exposure.apply_leg(state,replace(cut,fee_kind='close_today'),D(60))
    with pytest.raises(ValueError,match='EXIT_GROSS'):
        exposure.apply_leg(state,replace(cut,gross=D(0)),D(60))


def test_daily_cap_rejects_later_fill_before_changing_cash(march,legs):
    archive,costs = march
    leg = legs[0]
    m = next(r for r in archive.minutes if r.execution.bar.bar_end==leg.bar_end)
    day = leg.trading_day
    book = exposure.MarketBoundsAccount('test-cap',ResearchPolicy(('jm',)),calendar=archive.calendar,
                                        costs={day:replace(costs[day],daily_opening_cap=7)})
    book._append_fill('one',m,m.received_at,'LONG','OPEN',4,leg.price,'open',D(0))
    before = book.cash
    with pytest.raises(ValueError,match='NATIVE_DAILY_OPENING_CAP'):
        book._append_fill('two',m,m.received_at,'SHORT','OPEN',4,leg.price,'open',D(0))
    assert book.cash==before and book.opened[day]==4 and len(book.fills)==1

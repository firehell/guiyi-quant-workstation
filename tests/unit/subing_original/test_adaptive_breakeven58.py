from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest

from scripts.research import subing_adaptive_breakeven58 as study


DAY = date(2025, 2, 3)
START = datetime(2025, 2, 3, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_physical_money_matches_the_original_42_formula_for_either_side(side):
    contract = study.protect42.CONTRACT
    pos = Obj(contract=contract, side=side, lots=[Obj(price=D('100'), quantity=2, trading_day=DAY)], quantity=2)
    fills = [Obj(contract=contract, side=side, gross=D('20'), fee=D('5'))]
    fees = Obj(amount=lambda kind, price, multiplier: price*multiplier*D('.001'))
    minute = Obj(execution=Obj(bar=Obj(physical_contract=contract, close=D('112'), trading_day=DAY),
                               facts=Obj(physical_contract=contract, multiplier=D('60'), fees=fees, tick_size=D('.5'))))
    assert study.money(fills,pos,minute) == study.protect42._money(Obj(round_legs={contract:fills}),minute,pos)
    pos.contract = minute.execution.bar.physical_contract = minute.execution.facts.physical_contract = 'JM2509'
    fills[0].contract = 'JM2509'
    assert study.money(fills,pos,minute) == study.protect42._money(Obj(round_legs={contract:fills}),minute,pos)


class Fixture:
    def __init__(self):
        self.contract = 'JM2509'
        self.position = Obj(position_id='position',contract=self.contract,side='LONG',quantity=4,
                            lots=[Obj(price=D(100),quantity=4,trading_day=DAY)])
        opening = Obj(contract=self.contract,side='LONG',gross=D(0),fee=D(0),price=D(100),quantity=4,
                      fill_at=START)
        self.period = '15m'
        self.issued, self.approved = [], []
        self.book = Obj(positions={self.contract:self.position}, management_closes={},
                        round_legs={self.contract:[opening]},
                        plans={'position':(Obj(contract=self.contract,side='LONG'),
                                           Obj(formula_price=D(95),status='P6_RISK_ESTIMATED'))},
                        pending_exits={}, management_period=lambda _:Obj(active_frequency=self.period),
                        apply=self.submit)
        self.manager = Obj(pending=None,protect=self.approve)
        self.replay = Obj(book=self.book,managers={self.contract:self.manager},
                          segments={self.contract:(None,Obj(pair=lambda *_:self.pair))})

    def submit(self, command):
        self.issued.append(command.obligation)
        self.book.pending_exits[self.contract] = command.obligation

    def approve(self, order):
        self.approved.append(order)
        self.manager.pending = order

    def mark(self, count, price, *, period='15m', proving=True):
        at = START+timedelta(minutes=count*15)
        now = at+study.TICK
        fees = Obj(amount=lambda *_:D(0))
        minute = Obj(active_rank1=True, received_at=at, facts_known_at=at-study.TICK,
                     execution=Obj(bar=Obj(physical_contract=self.contract,bar_end=at,close=D(price),trading_day=DAY),
                                   facts=Obj(physical_contract=self.contract,multiplier=D(10),fees=fees,tick_size=D('.5'))))
        mark = Obj(source='same-physical-bar',close=D(price),trading_day=DAY,known_at=now)
        self.pair = Obj(known_at=at-timedelta(minutes=14)),mark
        if proving:
            command = Obj(contract=self.contract,frequency=period,source_identity=mark.source,close=mark.close,
                          confirmed_at=now)
            self.book.management_closes['position',at] = (command,)
        return minute


def test_only_confirmed_later_manager_can_trigger_fixed_protection():
    fixture, observer = Fixture(),study.Protection()
    observer.observe(fixture.replay,fixture.mark(1,105,proving=False))
    assert observer.events == []
    initial = fixture.mark(2,105)
    observer.observe(fixture.replay,initial)
    assert [row['stage'] for row in observer.events] == ['ACTIVATED']
    assert observer.events[0]['net'] == observer.events[0]['risk_unit'] == D(200)
    assert observer.events[0]['protection'] == D('100.5')
    observer.observe(fixture.replay,fixture.mark(3,'100.5'))
    assert not fixture.issued
    fixture.period = '30m'
    observer.observe(fixture.replay,fixture.mark(4,'100'))
    assert not fixture.issued
    observer.observe(fixture.replay,fixture.mark(6,'100',period='30m'))
    assert [row['stage'] for row in observer.events] == ['ACTIVATED','FIRST_TRIGGER','SUBMITTED']
    obligation, = fixture.approved
    assert obligation.quantity == 4 and obligation.action == 'CLEAR'
    assert obligation.confirmed_at > initial.received_at+study.TICK


def test_existing_exit_is_preserved_even_if_cost_protection_crossed():
    fixture, observer = Fixture(),study.Protection()
    observer.observe(fixture.replay,fixture.mark(1,105))
    original = Obj(intent_id='original',action='REDUCE',reasons=('A20',))
    fixture.book.pending_exits[fixture.contract] = original
    observer.observe(fixture.replay,fixture.mark(2,'100'))
    assert [row['stage'] for row in observer.events] == ['ACTIVATED','FIRST_TRIGGER','COVERED_BY_ORIGINAL']
    assert fixture.book.pending_exits[fixture.contract] is original
    assert not fixture.approved and not fixture.issued

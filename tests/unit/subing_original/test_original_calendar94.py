from datetime import date, datetime

import pytest

from app.market_data.catalog import MainMapFact
from app.market_data.aggregation import SessionWindow
from scripts.research import subing_original_calendar94 as scope


FRIDAY = date(2026,3,20)
SATURDAY = date(2026,3,21)
SUNDAY = date(2026,3,22)
MONDAY = date(2026,3,23)
DAYS = ((FRIDAY,True),(SATURDAY,False),(SUNDAY,False),(MONDAY,True))


class Market:
    def __init__(self):
        self.days = DAYS
        self.maps = [MainMapFact('jm',FRIDAY,'JM2605'),MainMapFact('jm',MONDAY,'JM2609')]
        self.night = True
        self.dated_fact = True
        self.anchor_shift = False
        self.missing_session = False

    def calendar_day_facts(self, *, symbol, since, through):
        assert symbol=='jm'
        return tuple((d,b) for d,b in self.days if since<=d<=through)

    def main_contracts(self, *, symbol, since, through):
        assert symbol=='jm'
        return [x for x in self.maps if since<=x.trade_date<=through]

    def previous_trading_day(self, symbol, day):
        assert symbol=='jm'
        return {FRIDAY:date(2026,3,19),MONDAY:FRIDAY}[day]

    def historical_metadata_evidence(self, *, symbol, since, through):
        assert symbol=='jm' and since==through
        d = since.isoformat()
        starts = [('night','21:00:00','23:00:00'),('am','09:00:00','10:15:00'),
                  ('am2','10:30:00','11:30:00'),('pm','13:30:00','15:00:00')]
        snapshot = d if self.dated_fact else None
        return dict(schema_version='historical_metadata_evidence_v1',exchange='DCE',symbol='jm',since=d,through=d,
                    calendar=[[d,True,self.night,'rqdata',None]],
                    sessions=[[name,start,end,d,snapshot,False,'rqdata','observed'] for name,start,end in starts])

    def session_windows(self, *, symbol, trading_day):
        assert symbol=='jm'
        if self.missing_session and trading_day==MONDAY:
            return ()
        night = SUNDAY if self.anchor_shift and trading_day==MONDAY else self.previous_trading_day(symbol,trading_day)
        periods = [(night,'21:00:00','23:00:00'),(trading_day,'09:00:00','10:15:00'),
                   (trading_day,'10:30:00','11:30:00'),(trading_day,'13:30:00','15:00:00')]
        return tuple(SessionWindow(datetime.fromisoformat(f'{d}T{start}+08:00'),
                                   datetime.fromisoformat(f'{d}T{end}+08:00')) for d,start,end in periods)


def test_night_roll_uses_following_trading_day_and_next_minute_endpoint():
    market = Market()
    assert list(scope.rank1(market,FRIDAY,MONDAY).items())==[(FRIDAY,'JM2605'),(MONDAY,'JM2609')]
    monday, = scope.ownership(market,MONDAY,MONDAY)
    assert monday.sessions[0].start==datetime.fromisoformat('2026-03-20T21:00:00+08:00')
    roll, = scope.roll_boundaries(scope.ownership(market,FRIDAY,MONDAY))
    assert (roll.trading_day,roll.old_contract,roll.new_contract)==(MONDAY,'JM2605','JM2609')
    assert roll.first_session_start.astimezone(scope.SHANGHAI).isoformat()=='2026-03-20T21:00:00+08:00'
    assert roll.first_minute_end.astimezone(scope.SHANGHAI).isoformat()=='2026-03-20T21:01:00+08:00'
    assert scope.rank1(market,SATURDAY,SUNDAY)=={}


def test_unknown_calendar_duplicate_and_rank1_on_closure_fail_as_separate_evidence():
    market = Market()
    market.days = (DAYS[0],DAYS[2],DAYS[3])
    market.maps = [market.maps[0],market.maps[0],MainMapFact('jm',SUNDAY,'JM2605')]
    with pytest.raises(scope.Calendar94Error) as raised:
        scope.rank1(market,FRIDAY,MONDAY)
    assert {g.code:g.days for g in raised.value.gaps}=={
        'TRADING_CALENDAR_MISSING':(SATURDAY,),
        'MAIN_CONTRACT_MAP_CONFLICT':(FRIDAY,SUNDAY),
        'MAIN_CONTRACT_MAP_MISSING':(MONDAY,),
    }


@pytest.mark.parametrize('field,code',[
    ('anchor_shift','TRADING_SESSION_CONFLICT'),('missing_session','TRADING_SESSION_MISSING'),
    ('night','CALENDAR_NIGHT_SESSION_CONFLICT'),('dated_fact','DATED_SESSION_FACT_UNPROVEN'),
])
def test_session_evidence_cannot_be_replaced_by_natural_day_guess(field,code):
    market = Market()
    setattr(market,field,not getattr(market,field))
    with pytest.raises(scope.Calendar94Error) as raised:
        scope.rank1(market,MONDAY,MONDAY)
    assert raised.value.gaps==(scope.Gap(code,(MONDAY,)),)


def test_blocked_window_cannot_query_calendar():
    with pytest.raises(scope.Calendar94Error,match='CALENDAR94_WINDOW_OUT_OF_SCOPE'):
        scope.rank1(object(),date(2026,4,1),date(2026,4,2))

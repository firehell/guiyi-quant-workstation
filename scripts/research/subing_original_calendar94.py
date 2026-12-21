"""Read-only JM calendar, rank-1 owner, and trading-session boundaries."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import re

from app.market_data.aggregation import AggregationError, SessionWindow
from app.market_data.catalog import CatalogError
from app.market_data.market_data_service import MarketDataError
from app.market_data.session_clock import SHANGHAI, SessionClockError, resolve_session_templates

PRODUCT = 'jm'
HISTORICAL = (date(2026,3,16),date(2026,3,31))
FORWARD = (date(2026,12,15),date(2026,12,31))
PHYSICAL = re.compile(r'JM[0-9]{2}(?:0[1-9]|1[0-2])\Z')


@dataclass(frozen=True, slots=True)
class Gap:
    code: str
    days: tuple[date, ...]


class Calendar94Error(ValueError):
    def __init__(self, gaps):
        self.gaps = tuple(gaps)
        self.code = self.gaps[0].code
        super().__init__('; '.join(g.code+' '+','.join(map(str,g.days)) for g in self.gaps))


@dataclass(frozen=True, slots=True)
class DayOwner:
    trading_day: date
    contract: str
    sessions: tuple[SessionWindow, ...]


@dataclass(frozen=True, slots=True)
class Rollover:
    trading_day: date
    old_contract: str
    new_contract: str
    first_session_start: datetime
    first_minute_end: datetime


@dataclass(frozen=True, slots=True)
class SessionTemplate:
    session_name: str
    start_time: time
    end_time: time
    crosses_midnight: bool


def row_shape(value, width):
    return isinstance(value,(list,tuple)) and len(value)==width


def verified_sessions(market, day):
    """Compare one product's exact dated provider facts and the MDS clock projection."""
    observed = tuple(market.session_windows(symbol=PRODUCT,trading_day=day))
    if not observed:
        raise Calendar94Error((Gap('TRADING_SESSION_MISSING',(day,)),))
    metadata = market.historical_metadata_evidence(symbol=PRODUCT,since=day,through=day)
    stamp = day.isoformat()
    calendar = metadata.get('calendar')
    if (metadata.get('schema_version')!='historical_metadata_evidence_v1' or metadata.get('symbol')!=PRODUCT
            or not metadata.get('exchange') or metadata.get('since')!=stamp or metadata.get('through')!=stamp
            or not row_shape(calendar,1) or not row_shape(calendar[0],5) or
            calendar[0][0]!=stamp or calendar[0][1] is not True or type(calendar[0][2]) is not bool
            or calendar[0][3]!='rqdata'):
        raise Calendar94Error((Gap('CALENDAR_SESSION_IDENTITY_UNPROVEN',(day,)),))
    templates = []
    for row in metadata.get('sessions',()):
        if (not row_shape(row,8) or not all(isinstance(value,str) and value for value in row[:3])
                or row[3]!=stamp or row[4]!=stamp
                or row[6]!='rqdata' or type(row[5]) is not bool):
            raise Calendar94Error((Gap('DATED_SESSION_FACT_UNPROVEN',(day,)),))
        start,end = (time.fromisoformat(row[i]) for i in (1,2))
        if any(x.tzinfo is not None or x.second or x.microsecond for x in (start,end)):
            raise Calendar94Error((Gap('SESSION_MINUTE_BOUNDARY_REQUIRED',(day,)),))
        templates.append(SessionTemplate(row[0],start,end,row[5]))
    has_night_template = any(t.start_time>=time(18) for t in templates)
    if not calendar[0][2] and has_night_template:
        raise Calendar94Error((Gap('CALENDAR_NIGHT_SESSION_CONFLICT',(day,)),))
    prior = market.previous_trading_day(PRODUCT,day) if has_night_template else None
    if has_night_template and (type(prior) is not date or prior>=day):
        raise Calendar94Error((Gap('PREVIOUS_TRADING_DAY_UNPROVEN',(day,)),))
    expected = resolve_session_templates(templates,day,prior)
    if (any(not isinstance(w,SessionWindow) for w in observed) or
            observed!=tuple(s.window for s in expected) or not any(not s.is_night for s in expected) or
            any(a.end>b.start for a,b in zip(observed,observed[1:])) or
            any(s.window.end.astimezone(SHANGHAI).date()!=day for s in expected if not s.is_night) or
            any(s.window.end>observed[-1].start and s.is_night for s in expected)):
        raise Calendar94Error((Gap('TRADING_SESSION_CONFLICT',(day,)),))
    return observed


def ownership(market, first, last):
    """Read complete, fixed research windows. Never treat an unproved date as closed."""
    if (type(first) is not date or type(last) is not date or
            not any(a<=first<=last<=b for a,b in (HISTORICAL,FORWARD))):
        raise Calendar94Error((Gap('CALENDAR94_WINDOW_OUT_OF_SCOPE',()),))
    expected = tuple(first+timedelta(days=i) for i in range((last-first).days+1))
    gaps = defaultdict(set)
    calendar = tuple(market.calendar_day_facts(symbol=PRODUCT,since=first,through=last))
    counts = Counter(day for day,_ in calendar)
    gaps['TRADING_CALENDAR_MISSING'].update(set(expected)-counts.keys())
    gaps['TRADING_CALENDAR_CONFLICT'].update(day for day,opened in calendar
                                             if day not in expected or counts[day]!=1 or type(opened) is not bool)
    opened = {day for day,active in calendar if day in expected and active is True and counts[day]==1}
    closed = {day for day,active in calendar if day in expected and active is False and counts[day]==1}
    known = defaultdict(list)
    for fact in market.main_contracts(symbol=PRODUCT,since=first,through=last):
        day = fact.trade_date
        if (day not in expected or day in closed or fact.symbol!=PRODUCT or
                not isinstance(fact.contract,str) or PHYSICAL.fullmatch(fact.contract) is None):
            gaps['MAIN_CONTRACT_MAP_CONFLICT'].add(day)
        known[day].append(fact.contract)
    gaps['MAIN_CONTRACT_MAP_CONFLICT'].update(day for day,items in known.items() if len(items)!=1)
    gaps['MAIN_CONTRACT_MAP_MISSING'].update(opened-known.keys())
    owners = []
    previous_end = None
    for day in sorted(opened):
        try:
            sessions = verified_sessions(market,day)
        except Calendar94Error as exc:
            for gap in exc.gaps:
                gaps[gap.code].update(gap.days)
            continue
        except (CatalogError,MarketDataError,SessionClockError,AggregationError) as exc:
            gaps[exc.code].add(day)
            continue
        except ValueError:
            gaps['DATED_SESSION_FACT_UNPROVEN'].add(day)
            continue
        if previous_end is not None and sessions[0].start<previous_end:
            gaps['TRADING_SESSIONS_OVERLAP_DAYS'].add(day)
        previous_end = sessions[-1].end
        if len(known[day])==1:
            owners.append(DayOwner(day,known[day][0],sessions))
    failures = tuple(Gap(code,tuple(sorted(days))) for code,days in gaps.items() if days)
    if failures:
        raise Calendar94Error(failures)
    return tuple(owners)


def rank1(market, first, last) -> dict[date,str]:
    """Return verified rank-1 only, ordered by trading-day key."""
    return {day.trading_day:day.contract for day in ownership(market,first,last)}


def roll_boundaries(days: tuple[DayOwner, ...]) -> tuple[Rollover, ...]:
    """Report transitions between checked trading days, with (start,end] Bar semantics."""
    if any(old.trading_day>=new.trading_day or old.sessions[-1].end>new.sessions[0].start
           for old,new in zip(days,days[1:])):
        raise Calendar94Error((Gap('TRADING_DAY_ORDER_UNPROVEN',()),))
    return tuple(Rollover(new.trading_day,old.contract,new.contract,new.sessions[0].start,
                          new.sessions[0].start+timedelta(minutes=1))
                 for old,new in zip(days,days[1:]) if old.contract!=new.contract)


def report():
    from scripts.research.subing_adaptive_universe47 import local_market

    blocked = False
    with local_market() as service:
        for window in (HISTORICAL,FORWARD):
            try:
                daily = ownership(service,*window)
            except Calendar94Error as issue:
                blocked = True
                print(*window,'BLOCKED',str(issue),flush=True)
            else:
                print(*window,{str(day.trading_day):day.contract for day in daily},roll_boundaries(daily),flush=True)
    return 2 if blocked else 0


if __name__=='__main__':
    try:
        raise SystemExit(report())
    except Exception as error:
        print('CALENDAR94_READ_FAILED',type(error).__name__)
        raise SystemExit(2) from None

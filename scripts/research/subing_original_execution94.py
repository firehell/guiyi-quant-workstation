"""Read-only physical execution input for the registered Original JM research windows."""
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, datetime, timedelta
import re
from types import SimpleNamespace

from app.backtest_center.errors import BacktestError
from app.backtest_center.historical_plus_costs import read_cost_slice
from app.market_data.research_inputs import payload_hash, safe_diagnostic
from scripts.research import subing_adaptive_execution50 as execution
from scripts.research import subing_adaptive_roll47 as roll


REHEARSAL = (date(2026,3,16),date(2026,3,31))
FORWARD = (date(2026,12,15),date(2026,12,31))
FOLD9 = 'caa3205cc6d84bb4c2227a6ccf5c44e822b92c7d16d9e1f199f3ed1975ab01d9'
POLICY = 'subing_original94_completed_execution_v1'
CONTRACT = re.compile(r'JM[0-9]{2}(?:0[1-9]|1[0-2])')
TICK = timedelta(microseconds=1)


class ExecutionBlocked(ValueError):
    """No partly tradable inputs are returned when an exact dated fact is absent."""

    def __init__(self, code, gaps=()):
        super().__init__('EXECUTION94_'+code)
        self.code = code
        self.gaps = tuple(gaps)


def require(ok, code):
    if not ok:
        raise ExecutionBlocked(code)


def _rank1(mapping):
    require(isinstance(mapping,Mapping) and mapping and all(type(d) is date and
            isinstance(c,str) and CONTRACT.fullmatch(c) for d,c in mapping.items()),'PHYSICAL_RANK1_IDENTITY')
    days=tuple(mapping)
    require(days==tuple(sorted(days)),'TRADING_DAY_ORDER')
    require(any(a<=days[0]<=days[-1]<=b for a,b in (REHEARSAL,FORWARD)),'RESEARCH_WINDOW')
    return dict(mapping)


def _roles(rank1):
    prior=None
    for day,contract in rank1.items():
        yield contract,day,True
        if prior is not None and contract!=prior:
            yield prior,day,False
        prior=contract


def _blocked(code, roles, *missing):
    return ExecutionBlocked(code, [dict(contract=c,trading_day=str(d),rank1=active,missing=missing)
                                   for c,d,active in roles])


def _now():
    return datetime.now(roll.SHANGHAI)


def local_cost_evidence(index, contract, day):
    """Read the already trusted Backtest Center member for exactly one eligible date."""
    require(isinstance(contract,str) and CONTRACT.fullmatch(contract) and type(day) is date,'COST_SCOPE')
    if day>_now().date():
        return dict(status='TRADING_DAY_NOT_COMPLETED')
    try:
        member=read_cost_slice(index,contract,(day,))
        member.verify_unchanged()
    except BacktestError as error:
        return dict(status=error.code)
    columns=member.rows[day]
    return dict(status='VERIFIED_COST_COLUMNS',index=member.index_sha256,member=member.member_sha256,
                terms=tuple(k for k in ('commission_type','open_commission','close_commission','close_commission_today',
                    'long_margin_ratio','short_margin_ratio','min_order_quantity','max_order_quantity')
                    if columns.get(k) is not None),changes=bool(columns['intraday_changes'] or columns['settlement_changes']))


def _forward_term_gaps(rank1):
    from scripts.research.subing_original_settlement37 import default_index

    try:
        index=default_index()
    except (OSError,ValueError,KeyError):
        index=None
    result=[]
    for contract,day,active in _roles(rank1):
        cost=(local_cost_evidence(index,contract,day) if index is not None else
              dict(status='BACKTEST_COST_INDEX_UNAVAILABLE'))
        missing=['INSTRUMENT_TICK_MULTIPLIER','DAILY_LIMITS_AND_SETTLEMENT','TERMS_AVAILABILITY_CLOCK']
        columns=set(cost.get('terms',()))
        if not {'commission_type','open_commission','close_commission','close_commission_today',
                'long_margin_ratio','short_margin_ratio'}<=columns:
            missing.append('FEE_AND_SIDE_MARGIN')
        if not {'min_order_quantity','max_order_quantity'}<=columns:
            missing.append('MINIMUM_AND_MAXIMUM_ORDER')
        if cost.get('changes'):
            missing.append('INTRADAY_CHANGE_AVAILABILITY_CLOCK')
        result.append(dict(contract=contract,trading_day=str(day),rank1=active,missing=missing,backtest=cost))
    return ExecutionBlocked('DATED_EXECUTION_RECEIPTS_MISSING',result)


def archived(rank1_by_day):
    """Slice the verified March execution tape without querying MDS or opening other folds."""
    rank1=_rank1(rank1_by_day)
    days=tuple(rank1)
    require(REHEARSAL[0]<=days[0]<=days[-1]<=REHEARSAL[1],'ARCHIVED_REHEARSAL_ONLY')
    parent=execution.read_fold(FOLD9)
    require(parent.sources['coverage']=='EXECUTION_INPUTS_COMPLETE' and not parent.sources['missing_outgoing'] and
            parent.sources['fold']==9 and {d:c for d,c in sorted(parent.rank1_by_day.items()) if
            days[0]<=d<=days[-1]}==rank1,'ARCHIVED_CALENDAR_OR_RANK1')
    roles={(c,d):active for c,d,active in _roles(rank1)}
    minutes=tuple(m for m in parent.minutes if (m.execution.bar.physical_contract,m.execution.bar.trading_day) in roles)
    calendar=tuple(w for w in parent.calendar if (w.contract,w.sessions[0].trading_day) in roles)
    keys={(m.execution.bar.physical_contract,m.execution.bar.trading_day) for m in minutes}
    require(keys==roles.keys()=={(s.contract,s.sessions[0].trading_day) for s in calendar} and
            len(calendar)==len(roles),'ARCHIVED_EXACT_LEGS')
    require(all(m.active_rank1==roles[m.execution.bar.physical_contract,m.execution.bar.trading_day] and
                m.minimum_order is not None and m.maximum_order is not None for m in minutes),'ARCHIVED_ROLE_OR_BOUNDS')
    physical={(m.execution.bar.physical_contract,m.received_at) for m in minutes}
    active={m.received_at for m in minutes if m.active_rank1}
    settlements={key:parent.physical_settlement[key] for key in roles}
    dated={(m.execution.bar.physical_contract,m.execution.bar.trading_day):m.execution.facts for m in minutes}
    require(all(price.is_finite() and dated[k].limit_down<=price<=dated[k].limit_up and
                price%dated[k].tick_size==0 for k,price in settlements.items()),'ARCHIVED_SETTLEMENT_PRICE')
    identity=payload_hash((POLICY,FOLD9,list(rank1.items()),list(roles.items())))
    return replace(parent,minutes=minutes,calendar=calendar,rank1_by_day=rank1,
                   settlement={d:settlements[c,d] for d,c in rank1.items()},physical_settlement=settlements,
                   turnover={t:parent.turnover[t] for t in sorted(active)},
                   physical_turnover={k:parent.physical_turnover[k] for k in sorted(physical)},
                   turnover_packets=tuple(p for p in parent.turnover_packets if date.fromisoformat(p['day']) in rank1),
                   turnover_gaps=tuple(k for k in parent.turnover_gaps if (k[0],k[1]) in roles),
                   sources=parent.sources | dict(policy=POLICY,snapshot=identity,parent_snapshot=FOLD9,
                       span=(days[0],days[-1]),source='FROZEN_CANONICAL_FOLD9',terms_clock='HISTORICAL_COMPLETION_PROXY',
                       leading_contract_position=None))


def _validate_closed(market, rank1, now):
    """Calendar and mapping are checked independently, but never used to choose an owner."""
    first,last=next(iter(rank1)),next(reversed(rank1))
    future=[role for role in _roles(rank1) if role[1]>now.date()]
    if future:
        raise _blocked('TRADING_DAY_NOT_COMPLETED',future,'MARKET_SESSION_MINUTES','DAY_SETTLEMENT','DATED_TERMS')
    entries=tuple(market.calendar_day_facts(symbol='jm',since=first,through=last))
    expected=tuple(first+timedelta(days=i) for i in range((last-first).days+1))
    require(tuple(d for d,_ in entries)==expected and all(type(opened) is bool for _,opened in entries),
            'MARKET_CALENDAR_CIVIL_GAP')
    days=[d for d,opened in entries if opened]
    require(days==list(rank1),'MARKET_CALENDAR_MISMATCH')
    mapping=tuple(market.main_contracts(symbol='jm',since=first,through=last))
    require(len(mapping)==len(rank1) and {r.trade_date:r.contract for r in mapping}==rank1,'MARKET_RANK1_MISMATCH')
    incomplete=[]
    for day in days:
        sessions=market.session_windows(symbol='jm',trading_day=day)
        if not sessions or sessions[-1].end>now:
            incomplete.extend(role for role in _roles(rank1) if role[1]==day)
    if incomplete:
        raise _blocked('TRADING_DAY_NOT_COMPLETED',incomplete,'COMPLETED_SESSION_OR_END','MARKET_SESSION_MINUTES','DAY_SETTLEMENT')


def _capture(market, reference):
    grouped=defaultdict(list)
    for minute in reference.minutes:
        bar=minute.execution.bar
        grouped[bar.physical_contract,bar.trading_day].append(minute)
    windows={(w.contract,w.sessions[0].trading_day):w.sessions for w in reference.calendar}
    by_day={}
    for key,rows in grouped.items():
        first=rows[0]
        require(all((m.execution.facts,m.minimum_order,m.maximum_order)==
                    (first.execution.facts,first.minimum_order,first.maximum_order) for m in rows),'INTRADAY_TERMS_CHANGE_UNPROVEN')
        by_day[key]=execution.DatedTerms(first.execution.facts,reference.physical_settlement[key],first.minimum_order,
                                      first.maximum_order,first.execution.facts.source_id)
    rebuilt,witnesses,gaps=[],[],[]
    for contract,day,active in _roles(reference.rank1_by_day):
        key=contract,day
        try:
            proof=roll._capture_jm_day(market,SimpleNamespace(terms=by_day),contract,day)
        except roll.coverage.DATA_ERRORS as error:
            gaps.append(dict(contract=contract,trading_day=str(day),rank1=active,
                             issue=safe_diagnostic(error,product='jm',stage='CANONICAL_1M')))
            continue
        except ValueError as error:
            if not str(error).startswith('ROLL47_'):
                raise
            gaps.append(dict(contract=contract,trading_day=str(day),rank1=active,issue=str(error)))
            continue
        sessions=windows[key]
        require(tuple((s['start'],s['end']) for s in proof['sessions'])==tuple((s.start,s.end) for s in sessions),
                'MDS_REHEARSAL_SESSION_DRIFT')
        archive=grouped[key]
        require(len(archive)==proof['minute_count'],'MDS_REHEARSAL_MINUTE_COUNT')
        native_gaps=[at for c,d,at in reference.turnover_gaps if (c,d)==key]
        require([g['at'] for g in proof['gaps']]==native_gaps,'MDS_REHEARSAL_TURNOVER_GAPS_DRIFT')
        witness=dict(contract=contract,day=day,rank1=active,query=proof['query_sha256'],minutes=proof['bar_sha256'],
                     terms=by_day[key].terms_source_id,sessions=proof['sessions'])
        source=payload_hash((POLICY,witness))
        witnesses.append(witness)
        for bar,row in zip(proof['bars'],archive,strict=True):
            prev=row.execution.bar
            quantity=tuple(roll.D(bar[k]) for k in roll.FIELDS)
            oi=None if bar['open_interest'] is None else roll.D(bar['open_interest'])
            amount=None if bar['turnover'] is None else roll.D(bar['turnover'])
            require((bar['bar_end'],str(bar['trading_day']),quantity,oi,amount)==
                    (prev.bar_end,str(day),tuple(getattr(prev,k) for k in roll.FIELDS),prev.open_interest,
                     reference.physical_turnover[contract,prev.bar_end]),'MDS_REHEARSAL_CANONICAL_DRIFT')
            if bar.get('limit_up') is not None:
                want=row.execution.facts
                require((roll.D(bar['limit_up']),roll.D(bar['limit_down']))==(want.limit_up,want.limit_down),
                        'MDS_REHEARSAL_PRICE_LIMIT_DRIFT')
            native=replace(prev,source_identity=source+':'+prev.bar_end.isoformat())
            rebuilt.append(replace(row,execution=replace(row.execution,bar=native)))
    if gaps:
        raise ExecutionBlocked('PHYSICAL_MINUTE_INPUTS_MISSING',gaps)
    rebuilt.sort(key=lambda m:(m.received_at,not m.active_rank1,m.execution.bar.physical_contract))
    return replace(reference,minutes=tuple(rebuilt),sources=reference.sources | dict(source='MDS_CANONICAL_READBACK',
                  snapshot=payload_hash((reference.sources['snapshot'],witnesses)),witnesses=witnesses))


def build(market,rank1_by_day,*,center=False):
    """Use Canonical MDS minutes and exact-day terms. Full windows only, with typed gaps on failure."""
    rank1=_rank1(rank1_by_day)
    _validate_closed(market,rank1,_now())
    if center or next(iter(rank1))>=FORWARD[0]:
        from scripts.research import subing_original_terms99
        return subing_original_terms99.capture(market,rank1)
    return _capture(market,archived(rank1))

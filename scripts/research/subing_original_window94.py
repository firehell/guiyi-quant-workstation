"""Closed-window verification of Original93 against the local physical JM tapes."""
import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime, time
from decimal import Decimal as D
from hashlib import sha256
import json
from types import SimpleNamespace

from app.market_data.aggregation import SessionWindow, aggregate_from_1m, expected_intraday_ends
from app.market_data.domain import CanonicalBar
from scripts.research import subing_original_calendar94 as calendar
from scripts.research import subing_original_execution94 as execution
from scripts.research import subing_original_holding93 as holding
from scripts.research import subing_original_market94 as factors
from scripts.research import subing_original_risk23 as risk
from scripts.research import subing_original_route93 as route

chain = route.chain
OUTPUT = chain.ROOT/'output/subing-original-94/window'
PLAN = '9a384d4ec8dce2f0eb29b5e59ee88cf9432ecd61166fd6ba500be101b64ddf8b'
SIGNALS93 = 'd63cd26d7fb1e970bf909c431ea7e76164894f981b4c5adfe8ac3c0e147c17ac'
CLOSE = datetime.combine(calendar.FORWARD[-1],time(15),calendar.SHANGHAI)
FIELDS = ('open','high','low','close','volume')
REHEARSAL = '26566917c045f07a9cf5ebc2d0ee37d97bdd80ac111908baf114f4fa234b59ed'
REHEARSED_ACCOUNT = '533b654ff44ddd8bc4ed5b5f22ce1763752e38ee1f652d36db21e0af1be5637f'
CENTER_INPUT = '82a11f25a91465be0e5fd559e018c15332dc05144e0e1407060722de76ecef3b'
CENTER_ACCOUNT = 'f74f8c262cd0af6bf5ab0424e87cea515edd4f1e410582b682447c778a36e5e9'


class Replay(route.Replay):
    directory = OUTPUT


def check(ok, reason):
    if not ok:
        raise ValueError('WINDOW94_'+reason)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-original-window94.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN
          and calendar.HISTORICAL==factors.HISTORICAL==execution.REHEARSAL
          and calendar.FORWARD==factors.FORWARD==execution.FORWARD,'PROTOCOL')
    route.protocol()


def archive_rank():
    first,last = calendar.HISTORICAL
    parent = execution.execution.read_fold(execution.FOLD9)
    rank = {d:k for d,k in sorted(parent.rank1_by_day.items()) if first<=d<=last}
    check(len(rank)==12 and set(rank.values())=={'JM2605'},'FOLD9_SCOPE')
    return rank


def supported_rank(rank):
    # Route93 concatenates chronological contract segments. Never reorder or drop a return leg.
    owners = list(rank.values())
    check(owners and len(set(owners))==1+sum(a!=b for a,b in zip(owners,owners[1:])),
          'ROUTE93_RANK_REENTRY_UNSUPPORTED')


def capture(mode):
    protocol()
    check(mode in ('archive','rehearse','center','forward'),'MODE')
    if mode=='archive':
        rank = archive_rank()
        return execution.archived(rank),factors.archived(rank),None
    forward = mode=='forward'
    check(not forward or datetime.now(calendar.SHANGHAI)>CLOSE,'WINDOW_NOT_CLOSED')
    with factors.universe.local_market() as market:
        days = calendar.ownership(market,*(calendar.FORWARD if forward else calendar.HISTORICAL))
        rank = {d.trading_day:d.contract for d in days}
        supported_rank(rank)
        check(forward or rank==archive_rank(),'HISTORICAL_RANK')
        check(days[-1].sessions[-1].end < datetime.now(calendar.SHANGHAI),'UNFINISHED_SESSION')
        ex = execution.build(market,rank,center=True) if mode=='center' else execution.build(market,rank)
        check(ex.rank1_by_day==rank,'EXECUTION_RANK')
        expected = {d.trading_day:d.sessions for d in days}
        check(all(tuple(SessionWindow(s.start,s.end) for s in w.sessions)==expected[w.sessions[0].trading_day]
                  for w in ex.calendar),'CALENDAR_DRIFT')
        return ex,factors.build(market,rank),None


def reconcile(prepared):
    """Check both roll legs. Rebuild only intraday bars, never derive direct daily data."""
    ex,parts,_ = prepared
    rank = ex.rank1_by_day
    supported_rank(rank)
    roles = {(k,d):active for k,d,active in execution._roles(rank)}
    windows = {(w.contract,w.sessions[0].trading_day):w.sessions for w in ex.calendar}
    check(roles.keys()==windows.keys()==ex.physical_settlement.keys() and len(windows)==len(ex.calendar)
          and set(parts)==set(rank.values()) and ex.settlement=={d:ex.physical_settlement[k,d] for d,k in rank.items()},
          'LEG_COVERAGE')
    owned = defaultdict(list)
    for k,p in parts.items():
        check(k==p.contract and p.identity==chain.digest(p.item) and not p.missing,'FACTOR_IDENTITY')
        for freq in factors.FREQUENCIES:
            for r in p.data[freq]:
                if r['phase']=='OWNED':
                    d = date.fromisoformat(r['trading_day'])
                    check(rank.get(d)==k and r['quality']=='VERIFIED' and r['completed'] and r['factor_ready'],
                          'UNOWNED_OR_NOT_READY')
                    owned[k,d,freq].append(r)
    grouped = defaultdict(list)
    for m in ex.minutes:
        b,f = m.execution.bar,m.execution.facts
        key = b.physical_contract,b.trading_day
        check(not any((f.fees.open_per_contract,f.fees.close_per_contract,f.fees.close_today_per_contract)),
              'ROUTE93_NON_RATE_FEE_UNSUPPORTED')
        check(key in roles and m.active_rank1 is roles[key] and key==(f.physical_contract,f.trading_day)
              and b.product=='jm' and b.frequency=='1m' and b.observation_eligible
              and m.facts_known_at<b.bar_end==m.received_at==b.confirmed_at
              and b.source_identity and f.source_id and f.fees.source_id,'MINUTE_EVIDENCE')
        grouped[key].append(CanonicalBar(b.bar_end,b.trading_day,*(getattr(b,x) for x in FIELDS),
                                        ex.physical_turnover[b.physical_contract,b.bar_end],b.open_interest))
    counts = Counter()
    for (k,d),active in roles.items():
        proof = windows[k,d]
        check(all(s.trading_day==d and s.known_at<=s.start and s.source_identity for s in proof),'SESSION')
        sessions = tuple(SessionWindow(s.start,s.end) for s in proof)
        source = tuple(grouped[k,d])
        check(tuple(b.bar_end for b in source)==expected_intraday_ends(sessions,'1m'),'MINUTE_COVERAGE')
        counts['1m' if active else 'old_leg_1m'] += len(source)
        if not active:
            continue
        daily = owned[k,d,'1d']
        check(len(daily)==1 and datetime.fromisoformat(daily[0]['bar_end'])==sessions[-1].end,'DIRECT_DAILY')
        counts['1d'] += 1
        for freq in ('15m','30m','60m'):
            bars = aggregate_from_1m(source,target_frequency=freq,sessions=sessions)
            rows = owned[k,d,freq]
            check(len(rows)==len(bars) and all(b.bar_end==datetime.fromisoformat(r['bar_end'])
                  and all(getattr(b,x)==D(r[x]) for x in FIELDS) for b,r in zip(bars,rows)),'BAR_DRIFT_'+freq)
            counts[freq] += len(rows)
    return counts


def regression(report, rank):
    parent = chain.read(route.OUTPUT/'signals',SIGNALS93)
    days = set(map(str,rank))
    before = [r for r in parent['rows'] if r['day'] in days]
    after = report['signal_decisions']
    check(len(before)==len(after)==16 and before==after,'SIGNAL_DRIFT')
    return dict(parent=SIGNALS93,matched=len(before))


def _snapshot(prepared,mode):
    ex,parts,_ = prepared
    return dict(protocol=PLAN,mode=mode,rank=ex.rank1_by_day,
        execution=ex.sources,calendar=[asdict(s) for s in ex.calendar],
        minutes=[asdict(m) for m in ex.minutes],settlements=[(k,d,v) for (k,d),v in sorted(ex.physical_settlement.items())],
        turnover=[(k,t,v) for (k,t),v in sorted(ex.physical_turnover.items())],
        factors={k:p.item for k,p in parts.items()})


def _load(pin,mode):
    # Only called with the current capture or the pinned read-only rehearsal.
    raw = chain.read(OUTPUT/'inputs',pin)
    check((raw['protocol'],raw['mode'])==(PLAN,mode),'SNAPSHOT')
    rank = {date.fromisoformat(d):k for d,k in raw['rank'].items()}
    parts = {}
    for k in dict.fromkeys(rank.values()):
        item = raw['factors'][k]
        owned = tuple(d for d in rank if rank[d]==k)
        parts[k] = factors._physical(k,owned,item['listed_date'],item['frequencies'],item['market_source'])
        check(parts[k].item==item,'FACTORS_OR_CROSSINGS')
    sessions = tuple(route.forward.InstrumentDay(w['contract'],tuple(map(risk._proof,w['sessions'])))
                     for w in raw['calendar'])
    minutes = tuple(chain.base.journal._command(dict(kind='MinuteBatch',value=dict(rows=[row]))).rows[0]
                    for row in raw['minutes'])
    settlements = {(k,date.fromisoformat(d)):D(v) for k,d,v in raw['settlements']}
    turnover = {(k,datetime.fromisoformat(t)):D(v) if v is not None else None for k,t,v in raw['turnover']}
    ex = SimpleNamespace(rank1_by_day=rank,minutes=minutes,calendar=sessions,sources=raw['execution'],
                         physical_settlement=settlements,physical_turnover=turnover,
                         settlement={d:settlements[k,d] for d,k in rank.items()})
    prepared = ex,parts,None
    check(chain.digest(_snapshot(prepared,mode))==pin,'INPUT_ROUNDTRIP')
    return prepared


def run(mode):
    protocol()
    if mode=='verify-center':
        result = _replay('center',CENTER_INPUT)
        check(chain.read(OUTPUT,result.stem)['account']==CENTER_ACCOUNT,'CENTER_REPLAY')
        return result
    if mode=='verify':
        result = _replay('rehearse',REHEARSAL)
        check(chain.read(OUTPUT,result.stem)['account']==REHEARSED_ACCOUNT,'OFFLINE_REPLAY')
        return result
    prepared = capture(mode)
    reconcile(prepared)
    return _replay(mode,chain.store(OUTPUT/'inputs',_snapshot(prepared,mode)).stem)


def trajectories(current,rounds):
    """Require a holding decision before an actual reduction and a later complete clearance."""
    paths = []
    for trade in rounds.values():
        first,*exits = trade.legs
        reduced = [leg for leg in exits if leg['action']=='REDUCE']
        terminal = exits[-1] if exits and trade.path.closed else None
        start = datetime.fromisoformat(first['fill_at'])
        stop = datetime.fromisoformat((reduced[0] if reduced else terminal)['fill_at']) if reduced or terminal else None
        held = [r['at'] for r in current['management'] if r['contract']==first['contract'] and
                r['status']=='HOLD' and start<datetime.fromisoformat(r['at'])
                and (stop is None or datetime.fromisoformat(r['at'])<stop)]
        paths.append(dict(opening=first['fill_id'],holds_before_first_exit=held,
                          reductions=[r['fill_id'] for r in reduced],closed=trade.path.closed,
                          terminal=terminal['fill_id'] if terminal else None,
                          complete=bool(held and reduced and terminal and terminal['action']=='CLEAR'
                                        and datetime.fromisoformat(reduced[-1]['fill_at']) <
                                        datetime.fromisoformat(terminal['fill_at']))))
    return dict(paths=paths,closed=sum(p['closed'] for p in paths),complete=sum(p['complete'] for p in paths),
                remaining_lots=current['ending_lots'],pending_orders=current['pending_orders'],
                management=Counter(r['status'] for r in current['management']),
                fills=Counter(r['action'] for r in current['fills']))


def _replay(mode,inputs):
    prepared = _load(inputs,mode)
    counts = reconcile(prepared)
    ex = prepared[0]
    split = next(i for i,m in enumerate(ex.minutes) if m.execution.bar.trading_day!=next(iter(ex.rank1_by_day)))
    live = Replay(prepared).through(split)
    marker = live.checkpoint()
    live.drive()
    report = chain.h.c.audited_report(live)
    if mode in ('center','forward'):
        from scripts.research.subing_original_terms99 import audit_settlement
        report['dated_settlement'] = audit_settlement(ex, report)
    report.update(protocol=PLAN,original_protocol=route.PLAN,proof=live.proof,inputs=inputs,
                  management_policy=holding.POLICY,discipline=route.old.base.discipline.PLAN,
                  preflight=live.reviews,fee_factor=D(1),slippage_ticks=1,b17=live.b17_reclassifications)
    pin = chain.store(OUTPUT/'accounts',report).stem
    current = chain.read(OUTPUT/'accounts',pin)
    check(current['mode']==route.VERSION and current['arm']==route.ARM and current['scale']==route.forward.LIBRARY
          and current['signals']==chain.digest(current['signal_decisions'])
          and current['terms']==ex.sources['snapshot'],'ACCOUNT_IDENTITY')
    baseline = regression(current,ex.rank1_by_day) if mode!='forward' else None
    restored = route.audit.restore_native(current,ex,1)
    rounds = chain.grid.audit_rounds(current,chain.grid.retry.Market(ex),D(1),1)
    restarted = Replay.recover(prepared,marker).drive()
    check(restarted.checkpoint()==live.checkpoint(),'RECOVERY')
    return chain.store(OUTPUT,dict(protocol=PLAN,mode=mode,inputs=inputs,account=pin,baseline=baseline,
        policy=route.VERSION,source=ex.sources['source'],library=route.forward.LIBRARY,proof=live.proof,
        bars=counts,days=len(ex.rank1_by_day),restart=marker,terminal=live.checkpoint(),restored=restored,
        actions=Counter(r['action'] for r in live.visited),attempts=Counter(r['status'] for r in live.attempts),
        orders=Counter(r['status'] for r in current['order_events']),rounds=len(rounds),
        clock=ex.sources['terms_clock'],activity=trajectories(current,rounds),
        switches=len(current['switches']),fees=current['fees'],
        settled_net=current['settled_net']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    for mode in ('archive','rehearse','center','forward','verify','verify-center'):
        group.add_argument('--'+mode,dest='mode',action='store_const',const=mode)
    try:
        print(run(parser.parse_args().mode))
        return 0
    except calendar.Calendar94Error as exc:
        gaps = [asdict(g) for g in exc.gaps]
    except execution.ExecutionBlocked as exc:
        gaps = [dict(code=exc.code,legs=exc.gaps)]
    except Exception as exc:
        code = str(exc) if isinstance(exc,ValueError) and str(exc).startswith(('WINDOW94_','MARKET94_')) else type(exc).__name__
        gaps = [dict(code=code)]
    print(json.dumps(dict(status='BLOCKED',gaps=gaps),default=str))
    return 2


if __name__=='__main__':
    raise SystemExit(main())

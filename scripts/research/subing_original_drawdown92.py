"""Reconstruct drawdown extrema and match signed early buybacks across 89/91 accounts."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
from itertools import groupby
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_replay91 as trial
from scripts.research import subing_original_verify91 as verifier


ROOT, AT = verifier.ROOT, verifier.AT
PLAN = 'bbc5f2537ff3e25550e3e074896d6e736c397f875f15c3f23b0d59e0e017d293'
INITIAL = D(1_000_000)
MINUTE = timedelta(minutes=1)
ARMS = ('89','zero','one')


def check(ok, why):
    if not ok:
        raise ValueError('DRAWDOWN92_'+why)


@dataclass(frozen=True, slots=True)
class Point:
    at: datetime | None
    cash: D
    floating: D
    anchor: tuple | None = None
    lots: int = 0
    mark: D | None = None

    @property
    def equity(self):
        return self.cash+self.floating


START = Point(None,INITIAL,D(0))


def points(book, execution):
    """Yield comparable minute marks using the same contract and ordering as native equity_path."""
    cash=INITIAL
    size=0
    entry=anchor=None
    entries={r['request_id']:(r['contract'],r['side'],r['at']) for r in book['attempts'] if r['status']=='QUEUED'}
    fills={(r['contract'],AT(r['fill_at'])):r for r in book['fills']}
    days={AT(r['at']):r for r in book['daily']}
    check(len(fills)==len(book['fills']) and len(days)==len(book['daily'])==len(execution.rank1_by_day),'INPUT_ROWS')
    yield START
    for at,batch in groupby(execution.minutes,key=lambda m:m.execution.bar.bar_end):
        market=tuple(batch)
        main,=(m for m in market if m.active_rank1)
        physical={m.execution.bar.physical_contract:m for m in market}
        check(len(physical)==len(market),'DUPLICATE_MINUTE')
        for m in sorted(market,key=lambda m:m.active_rank1):
            contract=m.execution.bar.physical_contract
            if (leg:=fills.pop((contract,at),None)) is None:
                continue
            cash+=D(leg['gross'])-D(leg['fee'])
            quantity=leg['quantity']
            if leg['action']=='OPEN':
                check(not size and m.active_rank1 and quantity>0,'OPEN')
                entry,anchor,size=leg,entries[leg['decision_id']],quantity
            else:
                check(size and (contract,leg['side'])==(entry['contract'],entry['side']) and 0<quantity<=size,'EXIT')
                size-=quantity
        name=entry['contract'] if size else main.execution.bar.physical_contract
        check(name in physical,'MARK_OLD_LEG_MISSING')
        bar,facts=physical[name].execution.bar,physical[name].execution.facts
        units=size*facts.multiplier*(1 if entry['side']=='LONG' else -1) if size else 0
        price=D(entry['price']) if size else D(0)
        floating=(bar.close-price)*units
        snap=Point(at,cash,floating,anchor if size else None,size,bar.close if size else None)
        if day:=days.pop(at,None):
            settle=execution.physical_settlement[name,bar.trading_day]
            check((day['day'],D(day['cash']),D(day['settlement']),D(day['equity']),D(day['close_equity']),day['open_quantity'])==
                  (str(bar.trading_day),cash,settle,cash+(settle-price)*units,snap.equity,size),'DAY_SETTLEMENT')
        yield snap
    check(not fills and not days and size==book['ending_lots'],'PROJECT_COVERAGE')


def extrema(series):
    top=peak=trough=START
    draw=relative=D(0)
    for point in series:
        if point.equity>top.equity:
            top=point
        depth=top.equity-point.equity
        if depth>draw:
            draw,peak,trough=depth,top,point
        relative=max(relative,depth/top.equity)
    return dict(drawdown=draw,relative=relative,peak=peak,trough=trough)


def signed_value(path, snapshot, data):
    """One round's observed cash and current open marks at the fixed minute, including fees."""
    if path is None or snapshot.at is None or path.entered>snapshot.at:
        return D(0),D(0)
    legs=(path.opening,*path.exits)
    cash=sum((D(r['gross'])-D(r['fee']) for r in legs if AT(r['fill_at'])<=snapshot.at),D(0))
    qty=path.quantity(snapshot.at)
    if not qty:
        return cash,D(0)
    minute=data.rows[path.contract,snapshot.at].execution
    check(snapshot.anchor==(path.contract,path.side,path.signal_at) and snapshot.lots==qty and
          minute.bar.close==snapshot.mark,'ROUND_OWNER_MARK')
    floating=qty*minute.facts.multiplier*(1 if path.side=='LONG' else -1)*(snapshot.mark-D(path.opening['price']))
    return cash,floating


def at_interval(anchor_paths, moments, market):
    """Use fixed clocks and distinguish a peak balance gap from changes over the interval."""
    start,end=moments
    rows=[]
    for key in sorted(anchor_paths[0].keys()|anchor_paths[1].keys()):
        a,b=(p.get(key) for p in anchor_paths)
        cash_peak,float_peak=(y-x for x,y in zip(signed_value(a,start[0],market),signed_value(b,start[1],market),strict=True))
        cash_end,float_end=(y-x for x,y in zip(signed_value(a,end[0],market),signed_value(b,end[1],market),strict=True))
        interval=(cash_end-cash_peak)+(float_end-float_peak)
        if any((cash_peak,float_peak,cash_end,float_end)):
            rows.append(dict(anchor=key,peak_cash_gap=cash_peak,peak_float_gap=float_peak,trough_cash_gap=cash_end,
                             trough_float_gap=float_end,interval_cash=cash_end-cash_peak,interval_float=float_end,
                             drawdown_change=-interval))
    peak_gap=start[1].equity-start[0].equity
    trough_gap=end[1].equity-end[0].equity
    cash_delta=(end[1].cash-end[0].cash)-(start[1].cash-start[0].cash)
    floating_delta=(end[1].floating-end[0].floating)-(start[1].floating-start[0].floating)
    a=start[0].equity-end[0].equity
    b=start[1].equity-end[1].equity
    check(sum(r['peak_cash_gap']+r['peak_float_gap'] for r in rows)==peak_gap and
          sum(r['trough_cash_gap']+r['trough_float_gap'] for r in rows)==trough_gap and
          b-a==peak_gap-trough_gap==-cash_delta-floating_delta==sum(r['drawdown_change'] for r in rows),'INTERVAL_BRIDGE')
    return dict(peak_clock=start[0].at,trough_clock=end[0].at,peak_gap=peak_gap,trough_gap=trough_gap,
                peak_cash_gap=start[1].cash-start[0].cash,peak_float_gap=start[1].floating-start[0].floating,
                change_cash=cash_delta,change_float=floating_delta,old_drop=a,new_drop=b,drawdown_change=b-a,
                rounds=sorted(rows,key=lambda r:abs(r['drawdown_change']),reverse=True))


def bridge(left,right,snapshots,extremes,book_paths,market):
    pair=(left,right)
    high,low=(extremes[name] for name in pair)
    reference,candidate=(at_interval(tuple(book_paths[k] for k in pair),
                         tuple(tuple(snapshots[k][ext[label].at] for k in pair) for label in ('peak','trough')),market)
                         for ext in (high,low))
    effect=low['drawdown']-high['drawdown']
    retime_new=low['drawdown']-reference['new_drop']
    retime_old=high['drawdown']-candidate['old_drop']
    check(reference['old_drop']==high['drawdown'] and candidate['new_drop']==low['drawdown'] and
          retime_new>=0 and retime_old>=0 and effect==reference['drawdown_change']+retime_new==
          candidate['drawdown_change']-retime_old,'EXTREMA_BRIDGE')
    return dict(old=left,new=right,delta=effect,reference_interval=reference,candidate_interval=candidate,
                new_extrema_retiming=retime_new,old_extrema_retiming=retime_old)


def early_cases(t,books,exchange,by_contract):
    matched,extra=trial.matched(t,books)
    check(not any(extra.values()),'UNMATCHED_ELIGIBILITY')
    _,ledger,_,paths,_=books[2]
    out=[]
    for case in matched:
        k=case['anchor']
        contract=k[0]
        path=paths[k]
        trigger=AT(case['at'])
        known=AT(case['known'])
        one=case['one']['after'][0]
        zero=case['zero']['after'][-1]
        got,late=AT(one['fill']),AT(zero['fill'])
        minute=exchange.rows[contract,got].execution
        forward=exchange.rows[contract,late].execution
        multiplier=minute.facts.multiplier
        check(multiplier==forward.facts.multiplier and minute.facts.tick_size==forward.facts.tick_size and
              known<got<late,'PHYSICAL_EXIT_TIMES')
        order,=[r['order'] for r in books[2][0]['short_reviews'] if r['position_id']==path.position and AT(r['known_at'])==known]
        order_proof=verifier.quote(order,path,ledger,exchange,by_contract,t)
        initial=order_proof['attempts'][0]['at']
        first=exchange.rows[contract,initial].execution.bar.close
        close_at_trigger=exchange.rows[contract,trigger].execution.bar.close
        check(close_at_trigger==D(case['close']),'CURRENT_CLOSE')
        effect=trial.price_effect(case,multiplier)
        commission=effect['extra_fees']
        slip_early=D(one['price'])-minute.bar.close
        slip_late=D(zero['price'])-forward.bar.close
        check(slip_early==slip_late==minute.facts.tick_size*t,'BOTH_SAME_ADVERSE_EXIT_SLIPPAGE')
        path_effect=(forward.bar.close-close_at_trigger)*multiplier
        first_shift=(first-close_at_trigger)*multiplier
        retry_shift=(minute.bar.close-first)*multiplier
        delta=path_effect-first_shift-retry_shift+(slip_late-slip_early)*multiplier-commission
        check(delta==D(case['delta']),'DELAY_PRICE_FEE_BRIDGE')
        clock=by_contract[contract]
        i,j=clock.index(got),clock.index(late)
        holding=clock[i:j]
        check(holding and holding[0]==got,'NONEMPTY_EXPOSURE_CHANGE')
        def effect_at(at):
            row=exchange.rows[contract,at].execution
            return ((row.bar.close-D(one['price']))*multiplier-D(one['fee']),at)
        values=[effect_at(x) for x in holding]
        best=max(values,key=lambda x:x[0])
        worst=min(values,key=lambda x:x[0])
        out.append(dict(anchor=k,frequency=case['period'],trigger=trigger,first_eligible=initial,filled=got,
                        deferred_fill=late,refusals=[x for x in order_proof['attempts'] if x['refusal']],
                        signal_to_first_minutes=(initial-trigger)//MINUTE,first_to_fill_minutes=(got-initial)//MINUTE,
                        removed_exposure_minutes=len(holding),early_price=D(one['price']),late_price=D(zero['price']),
                        early_slippage=slip_early,late_slippage=slip_late,delta=delta,extra_fee=commission,
                        slippage_cash=slip_early*multiplier,
                        late_from_trigger=path_effect,first_from_trigger=first_shift,extra_delay_cost=retry_shift,
                        highest_mark_benefit=best,lowest_mark_benefit=worst))
    return out


def study(q=None):
    doc=(ROOT/'docs/research/subing-original-drawdown92.md').read_bytes()
    prefix,sep,_=doc.partition('\n## 结果\n'.encode())
    check(sep and sha256(prefix).hexdigest()==PLAN,'PROTOCOL')
    execution,_,_=q if q is not None else verifier.prev._prepared()
    check(len(execution.rank1_by_day)==783 and str(max(execution.rank1_by_day))=='2026-03-31','SCOPE')
    exchange=trial.chain.grid.retry.Market(execution)
    by_contract=defaultdict(list)
    for contract,stamp in exchange.rows:
        by_contract[contract].append(stamp)
    for values in by_contract.values():
        values.sort()
    result={}
    for t in (1,2):
        books=[trial.transfer.read_book(folder/'accounts',pin) for folder,pin in
               [(trial.prior.OUTPUT,trial.prior.PINS[t]),*((trial.OUTPUT,trial.PINS[t,k]) for k in trial.ARMS)]]
        accounts={k:x[0] for k,x in zip(ARMS,books,strict=True)}
        for arm in trial.ARMS:
            trial.validate_book(accounts['89'],accounts[arm],t,arm)
        check(all(x['terms']==execution.sources['snapshot'] for x in accounts.values()),'MARKET_ID')
        extremes={key:extrema(points(book,execution)) for key,book in accounts.items()}
        check(all(d['drawdown']==D(accounts[k]['minute_drawdown']) for k,d in extremes.items()),'NATIVE_MAX_DRAWDOWN')
        samples={v[field].at for v in extremes.values() for field in ('peak','trough')}
        snapshots={k:{p.at:p for p in points(book,execution) if p.at in samples} for k,book in accounts.items()}
        paths={k:b[3] for k,b in zip(ARMS,books,strict=True)}
        differences=[bridge(a,b,snapshots,extremes,paths,exchange) for a,b in (('89','zero'),('89','one'),('zero','one'))]
        early=early_cases(t,books,exchange,by_contract)
        check(sum(x['delta'] for x in early)==D(accounts['one']['settled_net'])-D(accounts['zero']['settled_net']),'REALIZED_NET_BRIDGE')
        result[t]=dict(accounts={k:payload_hash(b) for k,b in accounts.items()},
                       extremes={k:v | {p:asdict(v[p]) | {'equity':v[p].equity} for p in ('peak','trough')}
                                  for k,v in extremes.items()},differences=differences,early=early,
                       delays=Counter(len(e['refusals']) for e in early))
    samples=[{(*r['anchor'],r['frequency'],r['trigger']):r for r in result[t]['early']} for t in (1,2)]
    common=sorted(samples[0].keys() & samples[1].keys())
    cross_cost=dict(common=[dict(key=k,one_tick=samples[0][k]['delta'],two_ticks=samples[1][k]['delta']) for k in common],
                    differences=[sorted(s.keys()-set(common)) for s in samples])
    return _wire(dict(protocol=PLAN,results=result,cross_cost=cross_cost))


if __name__=='__main__':
    print(json.dumps(study(),sort_keys=True))

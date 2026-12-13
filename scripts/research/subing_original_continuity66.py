"""Can old execution witnesses be carried to a single later Original? Read-only audit."""
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json

from scripts.research import subing_original_clock_check as clock
from scripts.research import subing_original_separation62 as original

PLAN = 'c1001e3d24704cee06bb0fe89a186f1fcf8a8370852ae343dee20ab27d5b9841'
ROOT = original.grid.ROOT
OUTPUT = ROOT/'output/subing-original-66/continuity'
SNAPSHOTS = dict(training='38088912b2dd711a61d2913e887655aff06f50e4cce4d56cccc772de4f43000f',
                 development='838004c3e6b8f3b13a26d9f6748aca685aafb383483f3179f2d870189e687960',
                 shared='c2e568509617cb46a40a12515baf74c3424444df85ed63e95974c6beb93d71a0')
END = '2026-03-31'
CONTRACT = 'JM2605'
AT = datetime.fromisoformat
OHLCV = ('open','high','low','close','volume')


def require(ok,why):
    if not ok:
        raise ValueError('CONTINUITY66_'+why)


def archive(sample):
    path = ('subing-original-allocation-13/report.json' if sample=='shared' else
            f'subing-original-clock-08/verified-v2/{sample}-base.json')
    raw = (ROOT/'output'/path).read_bytes()
    require(sha256(raw).hexdigest()==SNAPSHOTS[sample],'ARCHIVE')
    return json.loads(raw)


def comparison(row):
    if row['action']=='DO_NOT_OPEN':
        return row['reason']
    require(row['action']=='WAIT_EVIDENCE' and row['reason']=='A24_SIGNED_GEOMETRY_UNPROVEN','UNKNOWN_RULE')
    if row['range_reason']=='P17_RANGE_EXIT_CONFIRMED':
        return 'GEOMETRY_ONLY'
    return 'GEOMETRY_AND_'+row['range_reason']


def inventory(sample,report,ex,tape):
    model,bars,start,finish,hashes,commands,days = clock.data(sample)
    require(report['model_sha256']==model.model_sha256 and report['contract']==CONTRACT and
            report['source_sha256']==hashes and (str(start),str(finish))==(report['since'],report['through']),
            'MODEL')
    # The already-opened historical development bundle extends to April 10.
    # Only March or earlier intersects the later research series.
    days = [d for d in days if d['day']<=END]
    scope = {d['day'] for d in days}
    require(len(scope)==len(days) and scope=={str(d) for d,k in ex.rank1_by_day.items()
            if k==CONTRACT and str(start)<=str(d)<=min(END,str(finish))},'TRADE_DAYS')
    minutes = {m.execution.bar.bar_end:m for m in ex.minutes
               if m.active_rank1 and str(m.execution.bar.trading_day) in scope}
    legacy_sources = {d['day']:d['source_sha256'] for d in days if d['status']=='VERIFIED' and d['rank1']}
    current_sources = {str(x.sessions[0].trading_day):x.sessions[0].source_identity for x in ex.calendar
                       if x.contract==CONTRACT and str(x.sessions[0].trading_day) in scope}
    seen = set()
    changed = 0
    example = None
    for event in commands:
        item, = event['value']['rows']
        row = item['execution']['bar']
        if row['trading_day']>END:
            continue
        at = AT(row['bar_end'])
        minute = minutes[at]
        m = minute.execution.bar
        prev,now = AT(item['facts_known_at']),minute.facts_known_at
        require(AT(item['received_at'])==minute.received_at==at==AT(row['confirmed_at'])==m.confirmed_at
                and max(prev,now)<at and item['active_rank1'] and
                all(item[k]==getattr(minute,k) for k in ('minimum_order','maximum_order')),'CLOCK')
        if prev!=now:
            changed+=1
            if example is None:
                example = dict(at=at,legacy=prev,current=now)
        old = item['execution']['facts']
        new = minute.execution.facts
        require(old['physical_contract']==new.physical_contract==CONTRACT and
                old['trading_day']==str(new.trading_day)==row['trading_day'] and
                all(D(old[k])==getattr(new,k) for k in ('tick_size','multiplier','prev_settlement',
                    'limit_up','limit_down','long_margin_ratio','short_margin_ratio')) and
                all(D(v)==getattr(new.fees,k) for k,v in old['fees'].items() if k!='source_id'),'TERMS')
        require(at not in seen and row['physical_contract']==m.physical_contract==CONTRACT and
                row['trading_day']==str(m.trading_day) and all(D(row[k])==getattr(m,k) for k in OHLCV),
                'MINUTES')
        require(row['source_identity']==legacy_sources[row['trading_day']]+':'+at.isoformat() and
                m.source_identity==current_sources[row['trading_day']]+':'+at.isoformat(),'ORIGINS')
        seen.add(at)
    require(seen==minutes.keys() and len(seen)==sum(d['count'] for d in days),'MINUTE_SET')
    for leg in report['fills']:
        if leg['trading_day']<=END:
            at = AT(leg['fill_at'])
            require(leg['bar_source']==legacy_sources[leg['trading_day']]+':'+at.isoformat() and
                    at in seen and minutes[at].execution.bar.low<=D(leg['price'])<=minutes[at].execution.bar.high,'OLD_FILL')
    stats = {}
    for freq in ('15m','30m','60m'):
        old = [b for b in bars[freq] if b['trading_day'] in scope]
        current = [b for b in tape.rows[freq] if b['trading_day'] in scope and b['phase']=='OWNED']
        drift = Counter()
        for a,b in zip(old,current,strict=True):
            require(AT(a['bar_end'])==AT(b['bar_end']) and a['trading_day']==b['trading_day'] and
                    all(D(a[k])==D(b[k]) for k in OHLCV),'FRAME_'+freq)
            for k in ('dif','dea','ema'):
                if D(str(a[k]))!=D(str(b[k])):
                    drift[k]+=1
        stats[freq]=dict(rows=len(old),factor_differences=drift)
    return dict(days=len(days),minutes=len(seen),frames=stats,start=str(start),through=min(END,str(finish)),
                known_at_changes=changed,first_change=example,
                daily_source_changes=sum(v!=current_sources[d] for d,v in legacy_sources.items()))


def key(row):
    return row['contract'],row['side'],AT(row['at'])


def history(report,current,account,attempts):
    cases = {AT(x['bar_end']):x for x in report['candidates'] if x['day']<=END}
    require(len(cases)==sum(x['day']<=END for x in report['candidates']),'DUPLICATE')
    subset = {at:x for (k,side,at),x in current.items() if k==CONTRACT and side=='LONG'
              and report['since']<=x['day']<=min(report['through'],END)}
    missing = sorted(set(cases)-set(subset))
    extra = sorted(set(subset)-set(cases))
    rows,used = [],set()
    for at,prior in cases.items():
        decision = report['run_id']+':SIMULATION_ONLY:'+at.isoformat()
        legs = [x for x in report['fills'] if x['trading_day']<=END and
                (x['decision_id']==decision or x['decision_id'].startswith(decision+':'))]
        action = prior['signal']['status']
        require(not prior['signal']['counterfactual'] and prior['signal']['model_sha256']==report['model_sha256'],
                'LEGACY_MODEL')
        if legs:
            require(action=='OPEN' and legs[0]['action']=='OPEN' and legs[-1]['action']=='CLEAR' and
                    legs[0]['quantity']==sum(x['quantity'] for x in legs[1:]) and
                    all(x['contract']==CONTRACT and x['side']=='LONG' and AT(x['fill_at'])>at for x in legs),
                    'HISTORICAL_CHAIN')
            used.update(x['fill_id'] for x in legs)
        row = dict(at=at,day=prior['day'],old=action,old_geometry=prior['signal']['near_zero'],
                   old_applied=prior['applied'],legs=legs)
        if at in subset:
            now = subset[at]
            ref = account[key(now)]
            attempt = attempts.get(key(now))
            require(prior['day']==now['day'] and now['source']==ref['source'] and
                    (ref['action']=='OPEN_LONG')==(attempt is not None),'SAME_SIGNAL')
            row.update(current=now,restriction=comparison(now),candidate=ref['action'],
                       candidate_status=attempt['status'] if attempt else None)
        else:
            row.update(restriction='NO_CURRENT_CROSS')
        rows.append(row)
    require(used=={f['fill_id'] for f in report['fills'] if f['trading_day']<=END},'LEG_COVERAGE')
    return dict(rows=rows,missing=missing,extra=extra,outside_scope=len(report['candidates'])-len(cases),
                old=Counter(x['old'] for x in rows),current=Counter(x['restriction'] for x in rows),
                opened=Counter(x['restriction'] for x in rows if x['old']=='OPEN'),
                filled=Counter(x['restriction'] for x in rows if x['legs']),
                reduced=Counter(x['restriction'] for x in rows if len(x['legs'])>2))


def setup():
    raw = (ROOT/'docs/research/subing-original-continuity66.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')
    prepared = original.h.prepare(market_only=True)
    require(original.seal(prepared)==original.SEALED,'ORIGINAL_RECOMPUTE')
    read = original.h.d.read
    rows = read(original.OUTPUT,original.SEALED)['rows']
    main = read(original.OUTPUT,original.SUMMARY)
    lane = main['accounts']['1']
    account = read(original.h.OUTPUT/'accounts',lane['account'])
    market = original.grid.retry.Market(prepared[0])
    actual = original.compare(rows,account,market,1)
    require(main['seal']==original.SEALED and original.h.c.short._wire(actual)==
            {k:v for k,v in lane.items() if k!='account'},'CANDIDATE')
    paths = original.grid.audit_rounds(account,market,D(1),1)
    return (prepared[0],original.e.Tape(prepared[1][CONTRACT].item),
            {key(x):x for x in rows},{key(x):x for x in account['signal_decisions']},
            {key(x):x for x in lane['requests']},paths)


def normalized(legs,*,economics_only=False):
    """Ignore run-local identifiers. Cross-version price parity does not prove rule identity."""
    fields = ('contract','side','action','trading_day','quantity','price','fee','fee_kind','gross')
    values = []
    for leg in legs:
        keys = fields if economics_only else sorted(leg.keys()-{'decision_id','fill_id','bar_end','fill_at'})
        values.append((AT(leg['bar_end']),AT(leg['fill_at']),tuple((k,leg[k]) for k in keys)))
    return values


def shared_check(training,current):
    data = archive('shared')
    entries = data['decisions']
    opened, = [x for x in entries if x['status']=='OPEN']
    require(len(entries)==83 and len(data['products'])==15 and data['model']==clock.c.MODEL_SHA and
            Counter(x['contract'] for x in entries)==data['products'] and
            data['counts']=={'WAIT_EVIDENCE':82,'OPEN_ORDER_PENDING_AFTER_SIGNAL':1},'SHARED_SCOPE')
    covers = [x for x in entries if x['contract']==CONTRACT and x['frequency']=='15m']
    comparable = []
    for x in covers:
        at = AT(x['bar_end'])
        signal = current[x['contract'],x['side'],at]
        comparable.append(dict(event=x['event_id'],old=x['status'],current=signal,
                               restriction=comparison(signal)))
    require(opened in covers,'NOT_JM')
    case, = [r for r in training['rows'] if r['at']==AT(opened['bar_end'])]
    legs = data['account']['fills']
    require(case['old']=='OPEN' and len(legs)==3 and
            normalized(legs)==normalized(case['legs']) and
            all(x['contract']==CONTRACT for x in legs),'SHARED_TRADE')
    return dict(total=len(entries),other_products=len(entries)-data['products'][CONTRACT],
                other_frequencies=data['products'][CONTRACT]-len(covers),comparable=comparable,
                shared_signal=case['at'],fills=legs,incremental_unique_trades=0)


def bridge(rows,paths):
    matched = []
    for row in rows:
        if not row['legs'] or not row.get('current'):
            continue
        path = paths.get(key(row['current']))
        require((path is not None)==(row['candidate_status']=='FILLED'),'ROUND_MATCH')
        if path is None:
            continue
        require(path.path.closed and all(leg['trading_day']<=END for leg in path.legs),'ROUND_SCOPE')
        differences = sorted({k for left,right in zip(row['legs'],path.legs) for k in left.keys()|right.keys()
                              if k not in ('fill_id','decision_id','fill_at','bar_end') and left.get(k)!=right.get(k)})
        matched.append(dict(at=row['at'],candidate_legs=path.legs,differences=differences,
            same_economics=normalized(row['legs'],economics_only=True)==normalized(path.legs,economics_only=True),
            same_sources=normalized(row['legs'])==normalized(path.legs),reduced=len(row['legs'])>2))
    return matched


def study():
    ex,tape,current,account,attempts,paths = setup()
    result = {}
    for sample in ('training','development'):
        legacy = archive(sample)['report']
        if sample=='training':
            index,early = clock.training_report()
            require(all(early[k]==legacy[k] for k in ('candidates','holding_trace','fills','source_sha256',
                        'model_sha256','account_projection_sha256')),'H7_E7_BRIDGE')
        comparison_rows = history(legacy,current,account,attempts)
        result[sample] = dict(inventory=inventory(sample,legacy,ex,tape),**comparison_rows,
                              candidate_matches=bridge(comparison_rows['rows'],paths))
    shared = shared_check(result['training'],current)
    return original.e.store(OUTPUT,dict(protocol=PLAN,clock=SNAPSHOTS,h7=index['report_sha256'],
        frozen_model=clock.c.MODEL_SHA,original=original.SEALED,candidate_comparison=original.SUMMARY,
        results=result,shared=shared,independent_score=None,original_profit=None))


if __name__=='__main__':
    print(study())

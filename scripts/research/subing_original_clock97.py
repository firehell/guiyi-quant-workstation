"""Original market-only, four-period same-close review on frozen physical segments."""
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date,timedelta
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.aggregation import expected_intraday_ends
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original_entry29 import review_period29
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import SequenceFact
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation
from scripts.research import subing_adaptive_inventory73 as inv
from scripts.research import subing_original_periods90 as periods
from scripts.research import subing_original_forward93 as forward
from scripts.research import subing_original_universe97 as universe

PLAN = '7ca1b27f77f2c767baa0a24f629a444636ad4883b0728aa58ed732377fac98da'
VERSION = 'subing_original97_physical_flat_clock_v1'
AT,DAY,chain,shared = periods.AT,date.fromisoformat,periods.chain,periods.shared
OUTPUT = chain.ROOT/'output/subing-original-97/clock'
FREQUENCIES = inv.profiles.FREQUENCIES
TICK = shared.TICK


def check(ok,reason):
    if not ok:
        raise ValueError('CLOCK97_'+reason)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-original-clock97.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')
    forward.check_plan()
    return inv.protocol()


def capture_product(market,product,members):
    start,end = min(DAY(r['first']) for r in members),max(DAY(r['last']) for r in members)
    civil = tuple(market.calendar_day_facts(symbol=product,since=start,through=end))
    check(tuple(d for d,_ in civil)==tuple(start+timedelta(days=n) for n in range((end-start).days+1))
          and all(type(o) is bool for _,o in civil),'CALENDAR_'+product)
    days = [d for d,o in civil if o]
    mapping = tuple(market.main_contracts(symbol=product,since=start,through=end))
    owners = {m.trade_date:m.contract for m in mapping}
    check(len(owners)==len(mapping) and sorted(owners)==days and all(m.symbol==product for m in mapping),
          'MAPPING_'+product)
    previous = market.previous_trading_day(product,start)
    check(type(previous) is date and previous<start,'PRIOR_'+product)
    seen,rows = set(),[]
    for d in days:
        member = [r for r in members if DAY(r['first'])<=d<=DAY(r['last'])]
        check(len(member)==1 and member[0]['contract']==owners[d],'PHYSICAL_'+product+'_'+str(d))
        seen.add(member[0]['receipt'])
        sessions = tuple(market.session_windows(symbol=product,trading_day=d))
        check(sessions and all(s.start.utcoffset() is not None and s.end.utcoffset() is not None
              and s.start<s.end for s in sessions) and all(a.end<=b.start for a,b in zip(sessions,sessions[1:]))
              and (not rows or rows[-1]['sessions'][-1]['end']<=sessions[0].start),'SESSION_'+product+'_'+str(d))
        rows.append(dict(product=product,day=d,prior=previous,contract=owners[d],
                         segment=member[0]['source_47'],sessions=[dict(start=s.start,end=s.end) for s in sessions]))
        previous = d
    check(len(seen)==len(members),'SEGMENTS')
    return rows


def capture():
    _,archive = protocol()
    rows = []
    with inv.universe.local_market() as market:
        for product in inv.profiles.PRODUCTS:
            members = [m for m in archive['segments'] if m['product']==product]
            rows.extend(capture_product(market,product,members))
            print(product,len(rows),flush=True)
    return chain.store(OUTPUT/'calendar',dict(protocol=PLAN,source=inv.profiles.SOURCE,rows=rows))


CALENDAR = '6f39a8d95afe650c1a89b190625087f02293708a785738dde431e810d570026c'
REFERENCE = '33ffb89a4382cff8466712a40c427d4a08ada333c9c457949ed9fa0b375e61b4'


def load_days():
    data = chain.read(OUTPUT/'calendar',CALENDAR)
    check(data['protocol']==PLAN and data['source']==inv.profiles.SOURCE and len(data['rows'])==4044,'SOURCE')
    result = defaultdict(dict)
    for row in data['rows']:
        k,d = row['segment'],DAY(row['day'])
        sessions = tuple(shared.Session(d,AT(s['start']),AT(s['end'])) for s in row['sessions'])
        check(d not in result[k] and sessions and DAY(row['prior'])<d,'SESSION_ALIAS')
        result[k][d] = (row['product'],row['contract'],DAY(row['prior']),sessions)
    check(len(result)==82,'DAY_COVERAGE')
    return result


def schedule(days,product,contract):
    by_end = defaultdict(dict)
    for day,(sym,owner,_,sessions) in days.items():
        check((sym,owner)==(product,contract),'OWNER_IDENTITY')
        for f in FREQUENCIES:
            ends = (sessions[-1].end,) if f=='1d' else expected_intraday_ends(sessions,f)
            for end in ends:
                check(f not in by_end[end],'OVERLAP')
                by_end[end][f] = str(day)
    return dict(sorted(by_end.items()))


def bind_segment(segment,days):
    """The stored crossing inventory is a check only, never the decision source."""
    tape = periods.adm.TAPE(segment)
    slots = schedule(days,tape.product,tape.contract)
    check(chain.digest(tuple(days))==segment['rank1_trading_days_sha256'],'RANK_DAYS')
    counts = Counter()
    targets = defaultdict(dict)
    for f in FREQUENCIES:
        stream = segment['frequencies'][f]
        inv.profiles._endpoint_metrics(segment,stream)
        owned = [(AT(r['bar_end']),r['trading_day']) for r in tape.rows[f] if r['phase']=='OWNED']
        check(owned==[(t,entries[f]) for t,entries in slots.items() if f in entries],'SESSION_BARS_'+f)
        counts[f] += len(owned)
        for i,r in enumerate(tape.rows[f]):
            if r['phase']!='OWNED':
                continue
            check(r['quality']=='VERIFIED' and r['completed'] is True and r['source'],'NOT_COMPLETE')
            if not r['factor_ready']:
                counts['warming'] += 1
                continue
            if not i:
                continue
            prev = tape.rows[f][i-1]
            if prev['epoch']!=r['epoch'] or not prev['factor_ready']:
                continue
            event = crossing(tape,f,AT(r['bar_end']))
            if event:
                targets[AT(r['bar_end'])][f] = event
        observed = [fs[f] for t,fs in sorted(targets.items()) if f in fs]
        frozen = segment['crossings'][f]
        check(len(observed)==len(frozen) and all(
            all(a[k]==b[k] for k in forward.FIELDS if k!='height') and
            D(a['height']).quantize(inv.rank.transfer.RESOLUTION)==D(b['height']).quantize(inv.rank.transfer.RESOLUTION)
            for a,b in zip(observed,frozen,strict=True)),'CROSS_SET_'+tape.contract+'_'+f)
    return tape,slots,targets,counts


def crossing(tape,f,when):
    pair = tape.pair(f,when)
    if not pair or not all(r['factor_ready'] for r in pair):
        return None
    previous,current = pair
    for row in pair:
        forward._complete(row,('close','volume','ema','dif','dea'))
        check(D(row['close'])>0 and D(row['volume'])>=0,'PRICE_VOLUME')
    check(current['phase']=='OWNED' and AT(previous['confirmed_at'])<when,'CROSS_CLOCK')
    point = cross_point((float(previous['dif']),float(previous['dea'])),float(current['dif']),float(current['dea']))
    side = {'GOLDEN':'LONG','DEATH':'SHORT'}.get(point.cross)
    if not side:
        return None
    check(D(current['ema'])-D(previous['ema'])==D(current['ema_slope']),'SLOPE')
    return dict(product=tape.product,physical_contract=tape.contract,direction=side,frequency=f,
                height=str(point.height),**{k:current[k] for k in
                    ('bar_end','confirmed_at','source','trading_day','volume','close','ema','ema_slope')})


def assess(tape,cross,sessions,prior):
    """Strict entry only. The source library has its actual availability timestamp."""
    f,side,when = cross['frequency'],cross['direction'],AT(cross['bar_end'])
    opening = shared.discipline.strict_opening(tape,cross,sessions)
    check(opening!=shared.discipline.UNPROVEN,'OPENING')
    row = dict(product=tape.product,contract=tape.contract,day=cross['trading_day'],at=when,
               confirmed_at=when+TICK,frequency=f,side=side,source=cross['source'],height=D(cross['height']),
               volume=D(cross['volume']),close=D(cross['close']),slope=D(cross['ema_slope']),
               range_reason=opening.reason,range_exit=opening.first_exit_at,geometry='UNPROVEN',
               action='WAIT_EVIDENCE',reason='REVIEWED_SCOPE_REQUIRED',intent=None)
    if (tape.product,f,side) not in shared.SUPPORTED:
        return row
    facts,adjacent,local,upper = periods.gate.inputs(tape,cross)
    check(local==opening and facts.market.confirmed_at==when+TICK,'ENTRY_BINDING')
    if f=='60m' and adjacent is not None:
        check(tape.pair('1d',when,earlier=True)[1]['trading_day']==str(prior),'PRIOR_DAY')
    chosen = periods.distance.selection(facts,forward._sealed_members(),periods.distance.LIVE)
    proof = periods.distance.calibrated(facts,adjacent,opening,chosen,periods.distance.LIVE)
    row.update(action=proof['action'],reason=proof['reason'],geometry=proof['geometry'],
               previous_source=facts.market.previous_source,previous_volume=facts.market.previous_volume,
               upper=upper,near=proof['near'],far=proof['far'],before_range=proof['before_range'])
    if tape.product=='sa':
        row['scope_note'] = 'A27_CROSS_PRODUCT_UNCONFIRMED'
    if row['action'].startswith('OPEN_'):
        check(row['action']=='OPEN_'+side and row['geometry']=='NEAR' and row['near'] and not row['far']
              and row['range_reason']==periods.adm.opening.P17 and row['slope']*(1 if side=='LONG' else -1)>0,
              'ADMISSION')
    return row


def same_close(tape,when,prior,sessions,cursor,previous_endpoint):
    """Read all co-completions. A held or pending account is never projected as flat here."""
    day = sessions[0].trading_day
    product,contract = tape.product,tape.contract
    check((product,contract)==(cursor.product,cursor.contract) and prior<day and
          all(s.trading_day==day and s.start<s.end for s in sessions),'ENDPOINT_SCOPE')
    ends = schedule({day:(product,contract,prior,sessions)},product,contract)
    check(when in ends,'ENDPOINT')
    expected = frozenset(ends[when])
    known = when+TICK
    for f in FREQUENCIES:
        elapsed = [t for t,registered in ends.items() if f in registered and t<when]
        if not elapsed:
            continue
        start = bisect_left(tape.ends[f],sessions[0].start)
        stop = bisect_left(tape.ends[f],when)
        check(list(tape.ends[f][start:stop])==elapsed and all(
            r['trading_day']==str(day) and r['phase']=='OWNED' and r['source'] and r['quality']=='VERIFIED'
            and r['completed'] is True and AT(r['confirmed_at'])==t+TICK<when
            for t,r in zip(elapsed,tape.rows[f][start:stop],strict=True)),'PREFIX_'+f)
    incoming,signals,unavailable = [],[],[]
    def push(role,side,source):
        # The canonical minute content of two short final slots can coincide.
        identity = chain.digest((VERSION,product,contract,f,when,role,source))
        fact = PeriodFact(product,contract,f,when,known,identity,side,role)
        incoming.append(SequenceFact(fact,day))
    for f in FREQUENCIES:
        if f not in expected:
            continue
        i = bisect_left(tape.ends[f],when)
        check(i<len(tape.ends[f]) and tape.ends[f][i]==when,'MISSING_SLOT_'+f)
        bar = tape.rows[f][i]
        check(bar['phase']=='OWNED' and bar['trading_day']==str(day) and bar['completed'] is True
              and bar['quality']=='VERIFIED' and bar['source'] and AT(bar['confirmed_at'])==known,'SLOT')
        pair = tape.pair(f,when)
        if not pair or not all(r['factor_ready'] for r in pair):
            unavailable.append(f)
            continue
        side = 'LONG' if D(bar['close'])>D(bar['ema']) else 'SHORT' if D(bar['close'])<D(bar['ema']) else None
        push('EMA_SIDE',side,(bar['source'],bar['close'],bar['ema']))
        cross = crossing(tape,f,when)
        if cross is None:
            continue
        row = assess(tape,cross,sessions,prior)
        push('MACD_CROSS',row['side'],(pair[0]['source'],cross))
        if row['action'].startswith('OPEN_') and not row.get('scope_note'):
            push('INDEPENDENT_ENTRY',row['side'],chain.digest((VERSION,row)))
        signals.append(row)
    check(signals,'NO_CROSS')
    record = dict(product=product,contract=contract,day=day,at=when,confirmed_at=known,
                  frequencies=sorted(expected),unavailable=unavailable,signals=signals,
                  relation='SINGLE' if len(signals)==1 else
                  'SAME_SIDE' if len({r['side'] for r in signals})==1 else 'OPPOSITE_SIDES')
    if unavailable:
        return dict(record,review='WAIT_INCOMPLETE_ENDPOINT',manager=None,qualified=()),cursor
    evidence = tuple(map(observation,incoming))
    receipt = EndpointFinalization(product,contract,cursor.segment,when,day,known,
                                   chain.digest((VERSION,cursor.segment,day,when,tuple(map(asdict,evidence)))),evidence)
    state = DecisionState(product,contract)
    def review(current,events):
        return review_period29(current,state,incoming=events,background=(),endpoint=when,
                 segment=cursor.segment,as_of=known,trading_day=day,expected_frequency=expected,
                 prior_trading_day=prior,expected_previous_endpoint=previous_endpoint,finalization=receipt)
    event,decision = review(cursor,tuple(incoming))
    if event.finalized.status=='REPLAY_NO_CHANGE':
        return dict(record,review=decision.action,manager=None,qualified=()),cursor
    check(event.finalized.status=='REVIEWED' and event.cross_relation==record['relation'],'FINALIZATION')
    updated = event.finalized.cursor
    repeat,ignored = review(updated,tuple(reversed(incoming)))
    check(ignored.action=='REPLAY_NO_CHANGE' and not ignored.openings and repeat.finalized.cursor==updated,'DUPLICATE')
    verified = event.independently_qualified
    check(not decision.openings or (decision.openings==1 and len(verified)>1
          and record['relation']=='SAME_SIDE' and decision.managing_frequency==
          max((x.frequency for x in verified),key=FREQUENCIES.index)),'A26')
    return dict(record,review=decision.action,manager=decision.managing_frequency,
                qualified=tuple(sorted(x.frequency for x in verified)),finalization=receipt.source_identity),updated


def scan(segment,days):
    tape,slots,targets,counts = bind_segment(segment,days)
    product,contract = tape.product,tape.contract
    # Only the already known beginning of this physical segment enters the cursor.
    cursor = PriorityCursor(product,contract,chain.digest((VERSION,product,contract,min(days))))
    previous = None
    records = []
    for when,items in sorted(targets.items()):
        day = DAY(next(iter(slots[when].values())))
        _,_,prior,sessions = days[day]
        record,updated = same_close(tape,when,prior,sessions,cursor,previous)
        check({r['frequency'] for r in record['signals']}==set(items),'COHORT')
        for x,r in zip(items.values(),record['signals'],strict=True):
            prefix = periods.prefix(tape,x)
            check(crossing(prefix,r['frequency'],when)==x and assess(prefix,x,sessions,prior)==r,'PREFIX')
        records.append(record)
        if updated is not cursor:
            previous = when
        cursor = updated
    return records,counts


def reference(rows):
    original = chain.read(periods.OUTPUT/'signals',REFERENCE)['rows']
    baseline = {(r['contract'],r['frequency'],AT(r['at'])):r for r in original if r['day']<='2024-03-31'}
    subset = {(r['contract'],r['frequency'],r['at']):r for e in rows if e['product']=='jm' for r in e['signals']}
    check(baseline.keys()==subset.keys(),'JM_INTERSECTION')
    for k,r in subset.items():
        b = baseline[k]
        check(all(r[f]==b[f] for f in ('day','side','range_reason','action','geometry','reason','source')) and
              r['confirmed_at']==AT(b['confirmed_at']) and
              (r['range_exit']==(AT(b['range_exit']) if b['range_exit'] else None)) and
              all(r[f]==D(b[f]) for f in ('height','volume','close','slope')),'JM_PARITY_'+str(k))
    return len(baseline)


def portfolio_clock(records):
    """Require identical clock, frequencies, rank-1 physical owner and source per signal."""
    by_clock = defaultdict(dict)
    for event in records:
        group = by_clock[event['confirmed_at']]
        check(event['product'] not in group,'REPEATED_OWNER')
        group[event['product']] = event
    batches,clocks,ready = 0,Counter(),Counter()
    for window in inv.profiles.WINDOWS:
        proof = universe.read_window(window)
        for day in sorted({d for _,d in proof['days']}):
            groups,_ = universe.shared_clock(proof,day)
            for known,bars in groups:
                batches += 1
                events = by_clock.pop(known,{})
                clocks[len(events)] += 1
                ready[sum(not e['unavailable'] for e in events.values())] += 1
                for product,e in events.items():
                    same = {f:b for p,contract,f,b in bars if p==product and contract==e['contract']}
                    check(e['day']==day and sorted(same)==e['frequencies'] and all(
                        same[r['frequency']]['source']==r['source'] and r['confirmed_at']==known
                        for r in e['signals']),'SHARED_SOURCE')
            del groups
        del proof
    check(not by_clock and batches==10924,'CLOCK_COVERAGE')
    return dict(batches=batches,products_with_cross=dict(clocks),complete_products_with_cross=dict(ready))


def study():
    index,_ = protocol()
    days = load_days()
    records = []
    counts = Counter()
    for window in inv.profiles.WINDOWS:
        for link in index['windows'][window]['receipts']:
            segment = inv.profiles._local_segment(window,link)
            rows,totals = scan(segment,days.pop(link['sha256']))
            counts.update(totals)
            records.extend(rows)
    records.sort(key=lambda r:(r['at'],r['product'],r['contract']))
    all_rows = [r for e in records for r in e['signals']]
    check(not days and sum(counts[f] for f in FREQUENCIES)==167192 and
          len({(e['product'],e['at']) for e in records})==len(records) and
          len(all_rows)==index['unique_crosses']==12734,'SCOPES')
    check(all(r['confirmed_at']<min(a.known_by for a in forward._sealed_members()) and
              r['intent'] is None and r['geometry']=='UNPROVEN' and not r['action'].startswith('OPEN_')
              for r in all_rows) and not any(e['qualified'] or e['manager'] for e in records),'ORIGINAL_CLOCK')
    summary = dict(bars=counts,signals=len(all_rows),cohorts=len(records),jm_parity=reference(records),
                   portfolio=portfolio_clock(records),
                   complete_relations=Counter(e['relation'] for e in records if not e['unavailable']),
                   by_period=Counter(r['frequency'] for r in all_rows),
                   by_product={p:Counter(r['action'] for r in all_rows if r['product']==p)
                               for p in inv.profiles.PRODUCTS},actions=Counter(r['action'] for r in all_rows),
                   relations=Counter(e['relation'] for e in records),reviews=Counter(e['review'] for e in records),
                   reasons=Counter(r['reason'] for r in all_rows))
    return chain.store(OUTPUT,dict(protocol=PLAN,version=VERSION,calendar=CALENDAR,
                  source=inv.profiles.SOURCE,library=forward.LIBRARY,reference=REFERENCE,summary=summary,records=records))


RESULT = '2f9179ed6affa299dcd876a648fe0d7453f5b745e9a0c20c51696ceff3899f47'


def explain():
    """Measure what the library could explain in hindsight after sealing the entire replay."""
    index,_ = protocol()
    sealed = chain.read(OUTPUT,RESULT)
    check(sealed['protocol']==PLAN and sealed['library']==forward.LIBRARY,'SEALED_STUDY')
    groups = [e for e in sealed['records'] if not e['unavailable'] and e['relation']=='SAME_SIDE'
              and all(r['reason']!='REVIEWED_SCOPE_REQUIRED' and not r.get('scope_note') for r in e['signals'])]
    check(len(groups)==13 and all(e['manager'] is None and not e['qualified'] for e in groups),'GROUPS')
    distance = periods.distance
    pending = {(e['contract'],AT(e['at'])):e for e in groups}
    diagnostics = []
    for window in inv.profiles.WINDOWS:
        for link in index['windows'][window]['receipts']:
            tape = periods.adm.TAPE(inv.profiles._local_segment(window,link))
            for key in list(pending):
                contract,when = key
                if contract!=tape.contract or when not in tape.ends['15m']:
                    continue
                if tape.rows['15m'][bisect_left(tape.ends['15m'],when)]['phase']!='OWNED':
                    continue
                row = pending.pop(key)
                items = []
                for r in row['signals']:
                    cross = crossing(tape,r['frequency'],when)
                    check(cross['source']==r['source'] and cross['direction']==r['side'],'DIAGNOSTIC_SOURCE')
                    facts = periods.gate.inputs(tape,cross)[0]
                    item = dict(frequency=r['frequency'],source=r['source'],reason=r['reason'],
                                range_reason=r['range_reason'],height=r['height'],side=r['side'])
                    for mode in (distance.EARLY,distance.OTHER,distance.DAY):
                        chosen = distance.selection(facts,forward._sealed_members(),mode)
                        item[mode] = distance.explain(facts,chosen)
                    items.append(item)
                diagnostics.append(dict(at=when,contract=contract,signals=items,
                    geometry_only=all(r['reason']=='A24_SIGNED_GEOMETRY_UNPROVEN'
                                      and r['range_reason']==periods.adm.opening.P17 for r in items)))
    check(not pending,'DIAGNOSTIC_COVERAGE')
    return chain.store(OUTPUT/'diagnostics',dict(purpose='RETROSPECTIVE_GEOMETRY_ONLY',source=RESULT,
                        cases=sorted(diagnostics,key=lambda d:d['at'])))


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture',action='store_true')
    if parser.parse_args().capture:
        check(capture().stem==CALENDAR,'MDS_DRIFT')
    result = study()
    check(result.stem==RESULT,'RESULT_DRIFT')
    print(result,explain())

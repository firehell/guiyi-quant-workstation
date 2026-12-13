"""Raw-minute audit of the two previously registered opening rechecks."""
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import timedelta
from hashlib import sha256

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.domain import CanonicalBar, SeriesKind
from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_discipline69 as prior

ROOT, AT, D = prior.ROOT, prior.AT, prior.D
OUTPUT = ROOT / 'output/subing-adaptive-70/recheck'
PLAN = 'db0ae9248292fbc1b2c496b0c48d7717405d37a870250aed55c9b5a58120dc64'
REFERENCE = '73ea545061d214469fdbf2123e396421c737abb86b0a91cd91546bd8f9b63ebc'
TICK, MINUTE = timedelta(microseconds=1), timedelta(minutes=1)
HISTORY = prior.stall.use.history
ENTRY = prior.discipline.entry


def require(ok, reason):
    if not ok:
        raise ValueError('RECHECK70_' + reason)


def signature(sessions, contract, rows, packet, day):
    query = dict(series_kind=SeriesKind.CONTRACT.value,symbol='jm',contract=contract,frequency='1m',
                 start=sessions[0].start.isoformat(),end=sessions[-1].end.isoformat())
    require(packet['day']==str(day) and payload_hash(query)==packet['query'], 'PACKET_QUERY')
    records = []
    for row, raw in zip(rows,packet['amounts'],strict=True):
        bar = row.execution.bar
        require(row.active_rank1 and bar.observation_eligible and row.received_at==bar.bar_end
                and row.facts_known_at<bar.bar_end and
                (bar.product,bar.physical_contract,bar.frequency,bar.trading_day) ==
                ('jm',contract,'1m',day), 'MINUTE_IDENTITY')
        records.append(CanonicalBar(bar.bar_end,day,bar.open,bar.high,bar.low,bar.close,bar.volume,
                                    D(raw) if raw is not None else None,bar.open_interest).as_record())
    require(payload_hash(records)==packet['physical'], 'PACKET_PHYSICAL')


def aggregate(sessions, rows, amounts, *, cut=None):
    """Build a day or a physically clipped prefix straight from one-minute input."""
    total, weight = D(0), D(0)
    gap, used, points = None, 0, {}
    ends = expected_intraday_ends(sessions,'15m')
    required = tuple(end for end in expected_intraday_ends(sessions,'1m') if cut is None or end<=cut)
    require(tuple(row.execution.bar.bar_end for row in rows)==required and len(amounts)==len(rows),
            'MINUTE_COVERAGE')
    lengths = iter(ends)
    end = next(lengths)
    group = []
    for row, raw in zip(rows,amounts,strict=True):
        bar = row.execution.bar
        current_weight = bar.volume * row.execution.facts.multiplier
        amount = D(raw) if raw is not None else None
        if amount is None or not amount.is_finite() or not bar.low*current_weight<=amount<=bar.high*current_weight:
            gap = gap or bar.bar_end
        if gap is None:
            total += amount
            weight += current_weight
        group.append(bar)
        used += 1
        if bar.bar_end == end:
            points[end] = dict(at=end, known_at=end+TICK, width=len(group), minutes=used,
                               open=group[0].open, high=max(x.high for x in group), low=min(x.low for x in group),
                               close=bar.close, volume=sum(x.volume for x in group),
                               turnover=total if gap is None else None, weight=weight if gap is None else None,
                               vwap=total/weight if gap is None and weight else None, gap=gap,
                               last_minute_source=bar.source_identity)
            group.clear()
            end = next(lengths,None)
    require(cut is None or cut in points, 'CUT_MUST_BE_COMPLETED')
    require(points and next(iter(points.values()))['width']==15 and not group, 'OPENING_WIDTH')
    return points


def opinion(prefix, side):
    anchor, *later = prefix
    low, high = anchor['low'], anchor['high']
    first = next((p for p in later if not low<=p['close']<=high),None)
    tests = None
    compare = None
    if first:
        p17 = 'P17_RANGE_EXIT_CONFIRMED'
    elif not later:
        p17 = 'P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE'
    elif low == high:
        p17 = 'P18_ZERO_WIDTH_UNPROVEN'
    elif side != 'LONG':
        p17 = 'P18_SCOPE_UNPROVEN'
    else:
        p17 = 'P18_UNPROVEN'
        if len(later)<2 or any(p['width']!=15 for p in later[-2:]):
            compare = 'TWO_FULL_LINES_UNPROVEN'
        elif any(p['vwap'] is None for p in later[-2:]):
            compare = 'VWAP_UNPROVEN'
        else:
            prev, cur = later[-2:]
            tests = dict(price_rises=cur['close']>prev['close'], prior_above_vwap=prev['close']>prev['vwap'],
                         current_above_vwap=cur['close']>cur['vwap'], vwap_rises=cur['vwap']>prev['vwap'])
            compare = ('BOTH_RECHECK' if all(tests.values()) else
                       'PRICE_ONLY_RECHECK' if tests['price_rises'] else 'BOTH_WAIT')
    return dict(range=(low,high), first_exit=first['at'] if first else None, p17=p17,
                comparison=compare, tests=tests, anchor=anchor)


def upper_point(rows, ends, at):
    i = bisect_left(ends, at)-1
    if i<1:
        return None
    prev, bar = rows[i-1:i+1]
    if prev['epoch']!=bar['epoch'] or any(
            b['quality']!='VERIFIED' or b['completed'] is not True or b['ema'] is None or not b['source']
            for b in (prev,bar)):
        return None
    if not AT(bar['confirmed_at'])<at:
        return None
    require(AT(prev['confirmed_at'])<AT(bar['bar_end']), 'UPPER_PRIOR')
    return dict(at=AT(bar['bar_end']),known=AT(bar['confirmed_at']),source=bar['source'],
                previous_at=AT(prev['bar_end']),previous_known=AT(prev['confirmed_at']),previous_source=prev['source'],
                slope=D(bar['ema'])-D(prev['ema']),close=D(bar['close']),ema=D(bar['ema']))


def technical(tape, cross, median):
    at, known, side = AT(cross['bar_end']), AT(cross['confirmed_at']), cross['direction']
    found = HISTORY.w.f.apply_rules(tape.judge(cross),cross,scale=median)
    return dict(at=at,known=known,side=side,bar_source=found['source'],technical=found)


def supporting_context(tape, cross, median):
    at, known = AT(cross['bar_end']),AT(cross['confirmed_at'])
    prev, curr = tape.pair('15m',at)
    uppers, facts, adjacent = {}, [], None
    for freq in ('30m','60m'):
        point = upper_point(tape.rows[freq],tape.ends[freq],at)
        require(point is not None, 'TECHNICAL_UPPER')
        uppers[freq] = point
        bar = ENTRY.PeriodFact('jm',tape.contract,freq,point['at'],point['known'],point['source'],None,'EMA_SIDE')
        upper = ENTRY.PriorAverage(bar,point['slope'],point['close']-point['ema'])
        facts.append(upper)
        if freq=='30m':
            adjacent = ENTRY.entry.AdjacentAverage(point['at'],upper)
    market = ENTRY.entry.ShortFacts('jm',tape.contract,'15m',ENTRY.DAY(cross['trading_day']),at,known,
                AT(prev['bar_end']),AT(prev['confirmed_at']),curr['source'],prev['source'],D(cross['height']),
                D(curr['close']),D(curr['ema']),D(prev['ema']),'UNKNOWN',D(curr['volume']),D(prev['volume']))
    context = ENTRY.entry.EntryFacts(market,'LONG','EMA21',tuple(facts))
    actual, equal = (ENTRY.entry.evaluate_entry(context,(),as_of=known,adjacent=adjacent,hypothetical_volume=size)
                     for size in (None,market.previous_volume))
    require((actual.action,actual.reason)==(equal.action,equal.reason)==
            ('WAIT_EVIDENCE','A24_SIGNED_GEOMETRY_UNPROVEN') and median['verdict']=='NEAR', 'INDEPENDENT_VETO')
    bars = [{k:x[k] for k in ('bar_end','confirmed_at','open','high','low','close','volume','source','ema','dif','dea')}
            for x in (prev,curr)]
    return dict(local_15m=bars, local_slope=market.slope, upper=uppers, median=median,
                real_volume_ratio=actual.volume_ratio, equal_volume_ratio=equal.volume_ratio,
                independent_reason=actual.reason)


def report(prepared):
    fixed, marker, _ = (ROOT/'docs/research/subing-adaptive-recheck70.md').read_bytes().partition('\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest()==PLAN,'PROTOCOL')
    ex, physical, _ = prepared
    schedule = {(s.contract,s.sessions[0].trading_day):s.sessions for s in ex.calendar}
    packets = {ENTRY.DAY(x['day']):x for x in ex.turnover_packets}
    minutes = defaultdict(list)
    for row in ex.minutes:
        if row.active_rank1:
            minutes[row.execution.bar.trading_day].append(row)
    require(set(minutes)==set(packets)==set(ex.rank1_by_day) and len(packets)==783,'DAYS')
    expectations = prior.context.physical61._coverage(prepared)
    cross_rows, focus = {}, []
    for contract, source in physical.items():
        prior.context.physical61._rows(source,contract,expectations)
        tape = ENTRY.Tape(source.item)
        model = HISTORY.rank.RankTape(tape.rows['15m'],contract=contract,frequency='15m')
        days = {}
        for cross in source.item['crossings']['15m']:
            day, at = ENTRY.DAY(cross['trading_day']),AT(cross['bar_end'])
            windows, rows, packet = schedule[contract,day],minutes[day],packets[day]
            require(ex.rank1_by_day[day]==contract,'RANK1')
            if day not in days:
                signature(windows,contract,rows,packet,day)
                days[day] = aggregate(windows,rows,packet['amounts'])
                observed = tape.days[str(day)]
                require(tuple(days[day])==tuple(AT(x['bar_end']) for x in observed),'BUCKET_COVERAGE')
                for bucket, raw in zip(days[day].values(),observed,strict=True):
                    require(bucket['known_at']==AT(raw['confirmed_at']) and
                            all(bucket[k]==D(raw[k]) for k in ('open','low','high','close','volume')), 'BUCKET_REBIND')
            prefix = [p for t,p in days[day].items() if t<=at]
            op = opinion(prefix,cross['direction'])
            median = model.evaluate(cross)
            entry = technical(tape,cross,median)
            ref = entry['technical']
            require(ref['range_reason']==op['p17'] and ref['range_exit']==op['first_exit'] and
                    entry['known']==prefix[-1]['known_at'] and at not in cross_rows,'ENTRY_BIND')
            price = ref['before_range']=='OPEN_LONG' and op['comparison'] in ('PRICE_ONLY_RECHECK','BOTH_RECHECK')
            double = price and op['comparison']=='BOTH_RECHECK'
            cross_rows[at] = dict(contract=contract,day=day,at=at,source=entry['bar_source'], baseline=ref['action'],
                                  before_range=ref['before_range'], p17=op['p17'], comparison=op['comparison'],
                                  vwap=prefix[-1]['vwap'], price=price, double=double)
            if not price:
                continue
            n = prefix[-1]['minutes']
            require(aggregate(windows,rows[:n],packet['amounts'][:n],cut=at)==
                    {x['at']:x for x in prefix}, 'RAW_MINUTE_PREFIX')
            cropped = {f:dict(bars=[r for r in stream if AT(r['bar_end'])<=at])
                       for f,stream in tape.rows.items()}
            short_tape = ENTRY.Tape(dict(physical_contract=contract,product='jm',frequencies=cropped))
            short_model = HISTORY.rank.RankTape(short_tape.rows['15m'],contract=contract,frequency='15m')
            require(short_model.evaluate(cross)==median and technical(short_tape,cross,median)==entry,'TECH_PREFIX')
            context = supporting_context(tape,cross,median)
            require(context==supporting_context(short_tape,cross,median),'UPPER_PREFIX')
            focus.append(dict(cross_rows[at], opening=op, previous=prefix[-2], current=prefix[-1],
                              context=context, physical_packet=packet['physical']))
    reference = prior.archive.read(prior.OUTPUT,REFERENCE)
    require(len(cross_rows)==len(reference['crossings'])==1379, 'CROSS_COVERAGE')
    for old in reference['crossings']:
        item = cross_rows[AT(old['at'])]
        require((old['contract'],old['trading_day'],old['source_bar'],old['p17_action'],old['p17_reason'],old['inside_comparison'],
                 old['p17_action']!=old['price_candidate'],old['p17_action']!=old['action']) ==
                (item['contract'],str(item['day']),item['source'],item['baseline'],item['p17'],item['comparison'],item['price'],
                 item['double']) and (D(old['vwap']) if old['vwap'] is not None else None)==item['vwap'],'BATCH69')
    counts = Counter('DUAL_AND_PRICE' if item['double'] else 'PRICE_ONLY' for item in focus)
    return _wire(dict(protocol=PLAN,reference=REFERENCE,snapshot=ex.sources,count=len(cross_rows),
                      counts=counts,points=sorted(focus,key=lambda x:x['at'])))


if __name__ == '__main__':
    result = report(HISTORY.prepare(market_only=True))
    print(prior.discipline.entry.store(OUTPUT,result))

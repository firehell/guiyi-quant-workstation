"""Explain where the native first-minute close-offset quote runs out of range."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D
from hashlib import sha256
from statistics import median

from app.market_data.research_inputs import _wire
from scripts.research import subing_adaptive_cohort74 as cohort

AT,ROOT = cohort.AT,cohort.ROOT
MINUTE = cohort.pressure.MINUTE
PLAN = 'a5c17f22464624384a74d605977bd6acaae71e63d20054fe518b1d24560eea84'
SOURCE = '0ca65fd40ffe0fb7b577f829f0a2cd1e12d302a4d21071a323a6794aeea7b254'
OUTPUT = ROOT/'output/subing-adaptive-75/slippage'
EARLY = date(2024,3,31)
LAST = date(2026,3,31)
NATIVE_ABANDONED = cohort.OUTSIDE


def check(ok, why):
    if not ok:
        raise ValueError('SLIPPAGE75_'+why)


def direction(value):
    return 'WITH' if value>0 else 'AGAINST' if value<0 else 'FLAT'


def close_geometry(row, side, quantity):
    """Price algebra on the fully observed physical minute, never an order signal."""
    bar,terms = row.execution.bar,row.execution.facts
    tick = terms.tick_size
    values = (bar.low,bar.open,bar.close,bar.high,terms.limit_down,terms.limit_up)
    check(side in ('LONG','SHORT') and tick>0 and
          terms.limit_down<=bar.low<=min(bar.open,bar.close)<=max(bar.open,bar.close)<=bar.high<=terms.limit_up and
          all(x%tick==0 for x in values),'PRICE_GRID')
    sign = 1 if side=='LONG' else -1
    direction_edge = bar.high if sign==1 else bar.low
    opening_room = sign*(direction_edge-bar.open)/tick
    movement = sign*(bar.close-bar.open)/tick
    closing_room = sign*(direction_edge-bar.close)/tick
    width = (bar.high-bar.low)/tick
    check(opening_room-movement==closing_room and 0<=opening_room<=width and 0<=closing_room<=width,'HEADROOM_IDENTITY')
    minimum,maximum = row.minimum_order,row.maximum_order
    check(minimum is not None and maximum is not None and minimum<=quantity<=min(maximum,bar.volume),'MARKET_SIZE')
    outcomes = []
    for n in (1,2):
        price = bar.close+sign*n*tick
        compatible = bar.low<=price<=bar.high and terms.limit_down<=price<=terms.limit_up
        check(compatible==(closing_room>=n),'QUOTE_INTERVAL')
        outcomes.append(dict(ticks=n,quote=price,decision='OPEN' if compatible else NATIVE_ABANDONED,
                             signed_to_open_ticks=sign*(price-bar.open)/tick,directional_room_ticks=closing_room-n))
    check([x['signed_to_open_ticks'] for x in outcomes]==[movement+1,movement+2],'QUOTE_OPEN_IDENTITY')
    volume_multiple = bar.volume/quantity
    return dict(open=bar.open,low=bar.low,close=bar.close,high=bar.high,volume=bar.volume,tick=tick,
                bar_source=bar.source_identity,terms_source=terms.source_id,bar_confirmed_at=bar.confirmed_at,
                signed_body_ticks=movement,opening_room_ticks=opening_room,closing_room_ticks=closing_room,
                width_ticks=width,open_room_at_least_two=opening_room>=2,directional_body=direction(movement),
                close_toward_edge_fraction=(width-closing_room)/width if width else None,
                width_bin='0_2' if width<=2 else '3_7' if width<=7 else '8_PLUS',
                minimum=minimum,maximum=maximum,quantity=quantity,observable_size_upper=min(maximum,bar.volume),
                volume_multiple=volume_multiple,volume_bin='LE4' if volume_multiple<=4 else 'GT4_LE16' if volume_multiple<=16 else 'GT16',
                price_quotes=outcomes,limit_down=terms.limit_down,limit_up=terms.limit_up)


def drift(market, contract, side, start, end, *, cutoff=None):
    """One predeclared five-minute price displacement, with a complete physical prefix."""
    check(end-start==5*MINUTE,'HORIZON')
    marks = []
    scope = None
    for i in range(6):
        stamp = start+i*MINUTE
        r = market.rows.get((contract,stamp))
        if r is None or not r.active_rank1:
            return dict(value=None,reason='MISSING_ACTIVE_MINUTE',at=stamp)
        b = r.execution.bar
        scope = scope or (b.trading_day,b.session_open_at)
        if (b.trading_day,b.session_open_at)!=scope:
            return dict(value=None,reason='SESSION_BOUNDARY',at=stamp)
        check(b.bar_end==stamp and b.physical_contract==contract and b.trading_day<=LAST,'PHYSICAL_DRIFT')
        known = max(r.received_at,r.facts_known_at,b.confirmed_at)
        if cutoff is not None and known>cutoff:
            return dict(value=None,reason='NOT_YET_KNOWN',at=stamp,known_at=known)
        marks.append(dict(at=stamp,close=b.close,confirmed_at=known,source=b.source_identity))
    size = market.rows[contract,end].execution.facts.tick_size
    value = (1 if side=='LONG' else -1)*(marks[-1]['close']-marks[0]['close'])/size
    return dict(value=value,direction=direction(value),marks=marks)


def describe(items):
    geometry = [x['geometry'] for x in items]
    distribution = dict(Counter(g['directional_body'] for g in geometry))
    pre = dict(Counter(x['prior_direction'].get('direction','UNKNOWN') for x in items))
    follow = dict(Counter(x['later_direction'].get('direction','UNKNOWN') for x in items))
    openings = dict(Counter('OPEN_ROOM_AT_LEAST_TWO' if g['open_room_at_least_two'] else
                            'OPEN_ROOM_BELOW_TWO' for g in geometry))
    summary = ('signed_body_ticks','width_ticks','opening_room_ticks','closing_room_ticks','volume_multiple',
               'close_toward_edge_fraction')
    mid = {}
    for k in summary:
        values = [g[k] for g in geometry if g[k] is not None]
        if values:
            mid[k] = median(values)
    return dict(count=len(items),direction=distribution,prior_five=pre,later_five=follow,
                opening_room=openings,medians=mid)


def table(rows):
    result = defaultdict(list)
    for x in rows:
        key = x['group']
        result['all/'+key].append(x)
        result[x['anchor'][1]+'/'+key].append(x)
        result[x['phase']+'/'+key].append(x)
        result[('same_session' if x['same_session_as_signal'] else 'later_session')+'/'+key].append(x)
        g = x['geometry']
        result['width_'+g['width_bin']+'/'+key].append(x)
        result['volume_'+g['volume_bin']+'/'+key].append(x)
    return {k:describe(v) for k,v in sorted(result.items())}


def analyze(baseline,pressure,source,market):
    books = [cohort.exits.group_book(r,market,cohort.exits.profile(r,None)) for r in (baseline,pressure)]
    for i,b in enumerate(books,1):
        check(b['cost']==(D(1),i,i),'COST')
        b['requests'] = cohort.exits.f.retry.attempts(b['report'])[2]
    check(baseline['signal_decisions']==pressure['signal_decisions'] and
          baseline['terms']==pressure['terms']==market.execution.sources['snapshot'],'SIGNALS')
    rows = source['rows']
    check(len(rows)==341 and all(b['snapshot'][0].keys()=={cohort.pressure.anchor(r['anchor']) for r in rows} for b in books),
          'COHORT')
    result = []
    for encoded in rows:
        if encoded['matched']!='PAIRED_FIRST':
            continue
        key = cohort.pressure.anchor(encoded['anchor'])
        contract,side,signal = key
        before,after = [cohort.request_at(b,key,market) for b in books]
        check(cohort.comparable(before,after)==encoded['matched'] and
              all(_wire(x)==encoded[k] for x,k in ((before,'low'),(after,'high'))),'PAIR_RECEIPTS')
        at, known = before['first'],AT(before['request']['confirmed_at'])
        check(signal<known<at and market.candidate_after(contract,known)==at,'FIRST_EXECUTION_MINUTE')
        minute = market.rows[contract,at]
        bar = minute.execution.bar
        observed = market.rows[contract,signal].execution.bar
        same_session = (observed.trading_day,observed.session_open_at)==(bar.trading_day,bar.session_open_at)
        geometry = close_geometry(minute,side,before['request']['quantity'])
        quotes = geometry['price_quotes']
        statuses = tuple(x['decision'] for x in quotes)
        terminals = tuple(p['terminal']['reason'] for p in (before,after))
        check(statuses==terminals and all(p['quote']==D(o['price']) for p,o in zip(quotes,encoded['quote']['quotes'],strict=True)),
              'NATIVE_RECOMPUTE')
        if terminals==('OPEN','OPEN'):
            group = 'BOTH_FILLED'
        elif terminals==('OPEN',NATIVE_ABANDONED):
            check(geometry['closing_room_ticks']==1 and (geometry['signed_body_ticks']>0)==geometry['open_room_at_least_two'],
                  'ONE_TICK_IDENTITY')
            group = 'TWO_TICK_REJECTED'
        elif terminals==(NATIVE_ABANDONED,NATIVE_ABANDONED):
            check(geometry['closing_room_ticks']==0 and (geometry['signed_body_ticks']>=2)==geometry['open_room_at_least_two'],
                  'ZERO_ROOM_IDENTITY')
            group = 'BOTH_REJECTED'
        else:
            raise ValueError('SLIPPAGE75_REVERSE_QUOTE')
        for i,label in enumerate(('low_fill','high_fill')):
            fill = encoded[label]
            check((fill is not None)==(statuses[i]=='OPEN') and
                  (fill is None or (fill['fill_at'],D(fill['price']))==(at.isoformat(),quotes[i]['quote'])), 'FILL_CORRESPONDENCE')
        prior = drift(market,contract,side,signal-5*MINUTE,signal,cutoff=known)
        # This is a fixed market observation, not an admissible subsequent order.
        follow = drift(market,contract,side,at,at+5*MINUTE)
        result.append(dict(anchor=key,known_at=known,at=at,trading_day=bar.trading_day,phase='early' if bar.trading_day<=EARLY else 'late',
                           group=group,same_session_as_signal=same_session,geometry=geometry,
                           prior_direction=prior,later_direction=follow))
    counts = Counter(x['group'] for x in result)
    check(counts==dict(BOTH_FILLED=171,TWO_TICK_REJECTED=59,BOTH_REJECTED=15),'FROZEN_COUNTS')
    return _wire(dict(cohort=counts,groups=table(result),rows=result))


def study():
    raw = (ROOT/'docs/research/subing-adaptive-slippage75.md').read_bytes()
    head,mark,_ = raw.partition('\n## 结果\n'.encode())
    check(mark and sha256(head).hexdigest()==PLAN,'PLAN')
    source = cohort.chain.read(cohort.OUTPUT,SOURCE)
    check(source['protocol']==cohort.PLAN and source['accounts']==[cohort.chain.PINS[cohort.chain.PROBE,t] for t in (1,2)],'SOURCE')
    prepared = cohort.chain.h.prepare(market_only=True)
    market = cohort.exits.f.retry.Market(prepared[0])
    check(len(market.execution.rank1_by_day)==783 and max(market.execution.rank1_by_day)==LAST,'WINDOW')
    books = [cohort.chain.read(cohort.chain.OUTPUT/'accounts',account) for account in source['accounts']]
    return cohort.chain.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,accounts=source['accounts'],
                                          **analyze(*books,source,market)))


if __name__=='__main__':
    print(study())

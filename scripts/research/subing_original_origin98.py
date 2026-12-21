"""Read the verified physical minute packages back into all 97 decision clocks."""
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction

from app.market_data.aggregation import aggregate_from_1m
from app.market_data.domain import canonical_bar_source_sha256
from scripts.research import subing_original_clock97 as clock
from scripts.research import subing_original_minutes98 as minutes

OUTPUT = clock.OUTPUT.parent.parent/'subing-original-98/origin'
PERIODS = ('15m','30m','60m')


def check(ok, why):
    if not ok:
        raise ValueError('ORIGIN98_'+why)


def receipt(body, days):
    target = body['target']
    contract = target['contract']
    result = {f:[] for f in PERIODS}
    check(target['role']=='rank1' and tuple(map(clock.DAY,target['days']))==tuple(days),'ACTIVE')
    for raw in body['days']:
        d = clock.DAY(raw['day'])
        product,owner,_,slots = days[d]
        record = minutes.typed_day(raw)
        sessions = record['sessions']
        check((owner,product)==(contract,target['product']) and
              [(r.start,r.end) for r in slots]==[(s.start,s.end) for s in sessions]
              and all(b.trading_day==d for b in record['bars']),'MINUTE_CLOCK')
        for f in PERIODS:
            result[f].extend(aggregate_from_1m(record['bars'],target_frequency=f,sessions=sessions))
    return result


def check_factor(f, archived, bars):
    """The official daily input and listing warm-up stay separate from derived intraday bars."""
    kernel = minutes.inv.factors.SubingThs15mKernel(frequency=f)
    state = kernel.initial_state()
    previous = None
    i = 0
    for r in archived:
        if r['phase']=='OWNED':
            check(r['quality']=='VERIFIED' and r['completed'],'OWNER')
            if f in PERIODS:
                check(i<len(bars),'MISSING_BAR')
                bar = bars[i]
                check(clock.AT(r['bar_end'])==bar.bar_end and clock.DAY(r['trading_day'])==bar.trading_day
                      and all(getattr(bar,k)==D(r[k]) for k in (*minutes.PRICE,'volume')),'OHLCV_'+f)
                check(canonical_bar_source_sha256(bar)==r['source'],'ORIGIN_'+f)
            i += 1
        else:
            check(i==0 and r['phase']=='LISTING_PREFIX','PHASE')
        if r['quality']!='VERIFIED':
            state,previous = kernel.initial_state(),None
            continue
        state,point = kernel.step(state,float(r['close']),bar_end=r['bar_end'])
        ema = D(str(point.ema21)) if point.ema21 is not None else None
        slope = ema-previous[0] if ema is not None and previous and previous[0] is not None else None
        volume = D(r['volume'])
        ratio = str(Fraction(volume)/Fraction(previous[1])) if previous and previous[1]>0 else None
        check(point.valid and (point.ready,point.formula_version,point.dif,point.dea,point.macd,ema,slope,ratio)==
              (r['factor_ready'],r['formula'],r['dif'],r['dea'],r['macd'],
               D(r['ema']) if r['ema'] is not None else None,
               D(r['ema_slope']) if r['ema_slope'] is not None else None,r['volume_ratio']),'FACTOR_'+f)
        previous = ema,volume
    check(i and (len(bars)==i if f in PERIODS else not bars),'EXCESS')
    return i


def study():
    index,_ = clock.protocol()
    days = clock.load_days()
    frozen = clock.chain.read(clock.OUTPUT,clock.RESULT)
    expected = {(r['contract'],r['frequency'],clock.AT(r['at'])):r
                for group in frozen['records'] for r in group['signals']}
    check(len(expected)==12734,'CROSSING_COUNT')
    metrics,proof = Counter(),[]
    for window,pin in minutes.PINS.items():
        data = minutes.inspect(pin)
        check(data['window']==window,'WINDOW')
        pending = {(r['target']['contract'],r['target']['days'][0]):r for r in data['entries']
                   if r['target']['role']=='rank1'}
        for link in index['windows'][window]['receipts']:
            segment = clock.inv.profiles._local_segment(window,link)
            contract = segment['physical_contract']
            daily = days.pop(link['sha256'])
            entry = pending.pop((contract,str(min(daily))))
            check(entry['status']=='CANONICAL_MATCH','MINUTE_RECEIPT')
            body = minutes.load(minutes.OUTPUT/'segments',entry['payload'],compressed=True)
            check(body['target']==entry['target'] and
                  all(entry[k]==v for k,v in minutes.validate(body).items()),'MINUTE_PROOF')
            derived = receipt(body,daily)
            totals = {f:check_factor(f,segment['frequencies'][f]['bars'],derived.get(f,()))
                      for f in clock.FREQUENCIES}
            _,_,targets,_ = clock.bind_segment(segment,daily)
            n = 0
            for stamp,group in targets.items():
                for f,cross in group.items():
                    row = expected.pop((contract,f,stamp))
                    check(cross['direction']==row['side'] and cross['source']==row['source'] and
                          D(cross['height'])==D(row['height']) and cross['trading_day']==row['day']
                          and cross['product']==row['product'] and cross['confirmed_at']==row['confirmed_at'],
                          'SIGNAL_ORIGIN')
                    n += 1
            counts = dict(minutes=entry['bars'],days=len(daily),crosses=n,**totals)
            metrics.update(counts)
            proof.append(dict(window=window,product=segment['product'],contract=contract,
                              minutes=entry['payload'],factors=link['sha256'],counts=counts))
        check(not pending,'UNMATCHED_SEGMENT')
    check(not days and not expected and len(proof)==82 and metrics['minutes']==1336500
          and metrics['days']==4044 and all(metrics[f]==frozen['summary']['bars'][f] for f in clock.FREQUENCIES),
          'SCOPE')
    return clock.chain.store(OUTPUT,dict(clock=clock.RESULT,inputs=minutes.PINS,summary=metrics,segments=proof))


if __name__=='__main__':
    print(study())

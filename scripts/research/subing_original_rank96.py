"""Independent Candidate. Strictly earlier same-side crossings, no fitted labels."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from fractions import Fraction as F
from functools import lru_cache
from hashlib import sha256
from math import comb

from scripts.research import subing_adaptive_quartile56 as physical
from scripts.research import subing_original_noise92 as noise

local,io,at = noise.local,noise.io,noise.at
OUTPUT = local.ROOT/'output/subing-adaptive-96/rank'
PLAN = '3adaff7aa1e66b7703472c36e6886eafca5f08af41b65af8250db6de651141d2'
POLICY = 'candidate96_signed_physical_dominance_v1'


def check(ok,why):
    if not ok:
        raise ValueError('RANK96_'+why)


def protocol():
    raw = (local.ROOT/'docs/research/subing-original-rank96.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')


@lru_cache(maxsize=1024)
def required(n):
    if n < 20:
        return None
    total = 0
    for k in range(n, n//2, -1):
        total += comb(n,k)
        if 20*total > (1 << n):
            return k+1
    raise ValueError('RANK96_TAIL')


def coordinates(h,price):
    check(h.is_finite() and price.is_finite() and price>0,'DISTANCE')
    return abs(F(h)),abs(F(h))/F(price)


def classify(height,close,refs):
    x,y = coordinates(height,close)
    larger = smaller = 0
    for h,p in refs:
        check(h.is_signed()==height.is_signed() and h!=0,'SIGN')
        a,b = coordinates(h,p)
        if (a,b)==(x,y):
            continue
        if a>=x and b>=y:
            larger += 1
        elif a<=x and b<=y:
            smaller += 1
    n = len(refs)
    cutoff = required(n)
    verdict,reason = 'UNPROVEN','BETWEEN'
    if not height:
        reason = 'AXIS'
    elif cutoff is None:
        reason = 'SPARSE'
    elif larger>=cutoff:
        verdict,reason = 'NEAR','INSIDE'
    elif smaller>=cutoff:
        verdict,reason = 'FAR','OUTSIDE'
    return dict(verdict=verdict,reason='SIGNED96_'+reason,height=height,close=close,
                count=n,required=cutoff,larger=larger,smaller=smaller,other=n-larger-smaller)


class Prefix:
    """Process each quality segment in order. Emit a decision before appending its point."""

    def __init__(self,bars,contract,frequency):
        self.contract,self.frequency = contract,frequency
        self.bars = bars
        self.index = noise.index(bars)
        tape = physical.CrossTape(bars,contract=contract,frequency=frequency)
        self.points = {}
        for events in tape.crosses.values():
            history = defaultdict(list)
            tails = {}
            for event in events:
                t,h = event['at'],event['height']
                b = bars[self.index[t]]
                close = D(str(b['close']))
                group = event['direction'],(h>0)-(h<0)
                prior = history[group]
                last,digest = tails.get(group,(None,None))
                check(t not in self.points and (last is None or last<t),'PREFIX_ORDER')
                result = classify(h,close,prior)
                self.points[t] = dict(result,last=last,prefix=digest,side=group[0],
                    day=str(b['trading_day']),source=event['source'],previous_source=event['previous_source'],
                    known_at=event['known_at'])
                if h:
                    prior.append((h,close))
                    tails[group] = event['known_at'],local.payload_hash((POLICY,contract,frequency,digest,event,close))

    def bind(self,r,*,truncate=False):
        t = at(r['at'])
        p = self.points[t]
        check((self.contract,self.frequency)==(r['contract'],r['frequency']) and
              all(p[k]==r[k] for k in ('source','previous_source','day','side')) and
              p['height']==D(r['height']) and p['known_at']==at(r['confirmed_at'])>=t and
              ('close' not in r or p['close']==D(r['close'])),'TARGET')
        if truncate:
            chopped = Prefix(self.bars[:self.index[t]+1],self.contract,self.frequency)
            check(p==chopped.points[t],'TRUNCATION')
        return p


def cases():
    base = io.read(local.OUTPUT/'market',noise.CASES)
    keys = [tuple(r['key']) for r in base['rows']]
    check(base['protocol']==local.PLAN and base['features']==local.FEATURES74 and
          len(keys)==len(set(keys))==54 and all(k[3]<='2026-03-31' for k in keys),'CASES')
    catalog = local.rank59.transfer._features_catalog(keys)
    cache,rows = {},[]
    for row,key in zip(base['rows'],keys,strict=True):
        _,contract,freq,day,stamp,side = key
        identity = row['market'],contract,freq
        if identity not in cache:
            bars, = (b for pin,b in catalog[key[:3]] if pin==row['market'])
            cache[identity] = Prefix(bars,contract,freq)
        old = row['decision']
        target = dict(at=stamp,contract=contract,frequency=freq,day=day,side=side,height=old['height'],
                      source=row['source'],previous_source=old['previous_source'],confirmed_at=old['known_at'])
        rows.append(dict(row,decision=cache[identity].bind(target,truncate=True)))
    return rows


def market(parts):
    periods = noise.periods
    source = periods.chain.read(periods.OUTPUT/'signals',noise.SIGNALS)['rows']
    check(Counter(r['frequency'] for r in source)==periods.COUNTS and
          all('2023-01-03'<=r['day']<='2026-03-31' and r['intent'] is None for r in source),'SCOPE')
    groups = defaultdict(list)
    for r in source:
        groups[r['contract'],r['frequency']].append(r)
    results = []
    for (contract,freq),targets in sorted(groups.items()):
        tape = Prefix(parts[contract].data[freq],contract,freq)
        for i,r in enumerate(targets):
            proof = tape.bind(r,truncate=i in (0,len(targets)//2,len(targets)-1))
            results.append(dict(r,decision=proof))
    return results


def score(pin):
    sealed = io.read(OUTPUT/'inputs',pin)
    check((sealed['protocol'],sealed['policy'],sealed['archive'],sealed['signals'])==
          (PLAN,POLICY,noise.CASES,noise.SIGNALS),'SEAL')
    bank = io.read(io.bounds57.OUTPUT,io.ANSWER57)
    labels = {tuple(r['key']):r for r in bank['cases']}
    rows = []
    for r in sealed['cases']:
        label = labels[tuple(r['key'])]
        rows.append(dict(r,human=label['human'],case_ids=label['case_ids'],verdict=r['decision']['verdict']))
    groups = {'all':rows}
    for row in rows:
        k = row['key']
        groups.setdefault('/'.join((k[0],k[2],k[-1])),[]).append(row)
    stats = {k:local.comparisons(v) for k,v in groups.items()}
    counts = Counter((r['frequency'],r['side'],r['decision']['reason']) for r in sealed['market'] if r['gap']=='D3')
    return io.store(OUTPUT,dict(protocol=PLAN,policy=POLICY,inputs=pin,answers=io.ANSWER57,
                     action_source=local.CASES79,rows=rows,stats=stats,actions=local._actions(rows),
                     d3=[(*k,n) for k,n in sorted(counts.items())],independent_score=None))


if __name__=='__main__':
    protocol()
    rows = cases()
    q = noise.periods.chain.h.prepare(market_only=True)
    pin = io.store(OUTPUT/'inputs',dict(protocol=PLAN,policy=POLICY,archive=noise.CASES,signals=noise.SIGNALS,
                   cases=rows,market=market(q[1]))).stem
    print(pin,flush=True)
    print(score(pin))

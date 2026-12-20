"""Offline Candidate only. Scale each MACD crossing with the pre-bar RMS of closes."""
from collections import Counter
from decimal import Decimal
from fractions import Fraction as F
from hashlib import sha256
from itertools import pairwise

from app.market_data.research_inputs import payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_local85 as local
from scripts.research import subing_original_periods90 as periods

PLAN = '225287dfe794ac40f8faa2fba2af04d169aaa76b43156a081b24125fc0d121ae'
CASES = '367b4d4ba0bfa2936837b98f6423cc691da628703d585a89f132c427e9f43759'
SIGNALS = '33ffb89a4382cff8466712a40c427d4a08ada333c9c457949ed9fa0b375e61b4'
POLICY = 'candidate_dif_interpolated_rms26_92_v1'
OUTPUT = local.ROOT/'output/subing-adaptive-92/noise'
io, at, view = local.archive.anchor67, local.AT, local.rank59.view
s, f = F(25, 27), F(11, 13)
V = s**2/(1-s**2) + f**2/(1-f**2) - 2*s*f/(1-s*f)
C = s**3/(1-s**2) + f**3/(1-f**2) - (s+f)*s*f/(1-s*f)


def check(ok, reason):
    if not ok:
        raise ValueError('NOISE92_' + reason)


def energy(u):
    check(0 <= u <= 1, 'FRACTION')
    return ((1-u)**2 + u**2)*V + 2*u*(1-u)*C


def measure(rows, i, contract, frequency, side, height):
    """The crossing uses the completed target. The volatility window excludes it."""
    check(0 < i < len(rows), 'INDEX')
    prefix = rows[max(0, i-27):i]
    cur, prev = rows[i], prefix[-1]
    window = [*prefix, cur]
    check(all((b.get('contract', contract), b.get('frequency', frequency)) == (contract, frequency)
              for b in window), 'PHYSICAL')
    check(all(view._quality(b) and view._lines(b) and at(b['bar_end']) <= at(b['confirmed_at'])
              for b in (prev, cur)) and at(prev['confirmed_at']) < at(cur['bar_end']), 'TARGET')
    point = cross_point(tuple(map(float, view._lines(prev))), *map(float, view._lines(cur)))
    check({'GOLDEN':'LONG','DEATH':'SHORT'}.get(point.cross) == side and
          Decimal(str(point.height)) == Decimal(str(height)), 'CROSS')
    result = dict(height=str(point.height), fraction=str(point.fraction), count=len(prefix),
                  window=payload_hash([(b['source'], b['close'], b['bar_end'], b['confirmed_at'],
                                        b['epoch']) for b in prefix]),
                  first=prefix[0]['bar_end'], last=prev['confirmed_at'], verdict='UNPROVEN')
    if len(prefix) < 27:
        return dict(result, reason='SHORT_HISTORY')
    if not (cur['epoch'] is not None and all(view._quality(b) and b['epoch']==cur['epoch']
            and at(b['bar_end']) <= at(b['confirmed_at']) < at(n['bar_end'])
            for b,n in pairwise(window))):
        return dict(result, reason='BROKEN_PREFIX')
    closes = [F(str(b['close'])) for b in prefix]
    squared = sum((b-a)**2 for a,b in pairwise(closes))/26
    if not squared:
        return dict(result, reason='ZERO_VARIATION')
    variance = squared*energy(F(str(point.fraction)))
    near = F(str(point.height))**2 <= variance
    return dict(result, mean_square=str(squared), variance=str(variance),
                verdict='NEAR' if near else 'FAR', reason='WITHIN_RMS' if near else 'OUTSIDE_RMS')


def index(bars):
    result = {at(b['bar_end']):i for i,b in enumerate(bars)}
    check(len(result)==len(bars) and list(result)==sorted(result), 'ORDER')
    return result


def bind(bars, i, r):
    check(bars[i]['source']==r['source'] and i>0 and bars[i-1]['source']==r['previous_source']
          and at(bars[i]['confirmed_at'])==at(r['confirmed_at'])
          and str(bars[i]['trading_day'])==r['day'], 'SOURCE')
    args = r['contract'], r['frequency'], r['side'], r['height']
    decision = measure(bars, i, *args)
    start = max(0, i-27)
    check(decision == measure(bars[start:i+1], i-start, *args), 'PREFIX')
    return decision


def cases():
    base = io.read(local.OUTPUT/'market', CASES)
    keys = [tuple(r['key']) for r in base['rows']]
    check(base['protocol']==local.PLAN and base['features']==local.FEATURES74 and
          len(keys)==len(set(keys))==54 and all(k[3]<='2026-03-31' for k in keys), 'CASES')
    catalog = local.rank59.transfer._features_catalog(keys)
    cache, rows = {}, []
    for row, key in zip(base['rows'], keys, strict=True):
        _, contract, freq, day, stamp, side = key
        cache_key = (row['market'],contract,freq)
        if cache_key not in cache:
            bars, = (raw for pin,raw in catalog[key[:3]] if pin==row['market'])
            cache[cache_key] = bars,index(bars)
        bars, pos = cache[cache_key]
        ref = row['decision']
        target = dict(contract=contract, frequency=freq, day=day, side=side, height=ref['height'],
                      source=row['source'], previous_source=ref['previous_source'], confirmed_at=ref['known_at'])
        rows.append(dict(row,decision=bind(bars,pos[at(stamp)],target)))
    return rows


def market():
    source = periods.chain.read(periods.OUTPUT/'signals', SIGNALS)['rows']
    check(Counter(r['frequency'] for r in source)==periods.COUNTS and
          all('2023-01-03'<=r['day']<='2026-03-31' and r['intent'] is None for r in source), 'SCOPE')
    _, parts, *_ = periods.chain.h.prepare(market_only=True)
    cache, rows = {}, []
    for r in source:
        key = r['contract'],r['frequency']
        bars = parts[key[0]].data[key[1]]
        if key not in cache:
            cache[key] = index(bars)
        decision = bind(bars, cache[key][at(r['at'])], r)
        action = r['action']
        if r['gap']=='D3':
            check(r['range_reason']==periods.adm.opening.P17, 'OPENING')
            action = {'NEAR':'OPEN_'+r['side'], 'FAR':'DO_NOT_OPEN', 'UNPROVEN':action}[decision['verdict']]
        rows.append(dict(r, decision=decision, conditional=action))
    return rows


def report(pin):
    sealed = io.read(OUTPUT/'inputs',pin)
    check((sealed['protocol'], sealed['archive'], sealed['signals'])==(PLAN, CASES, SIGNALS), 'INPUTS')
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
    market_counts = Counter((r['frequency'],r['side'],r['decision']['verdict'],r['conditional'])
                            for r in sealed['market'] if r['gap']=='D3')
    actions = local._actions(rows)
    return io.store(OUTPUT,dict(protocol=PLAN,policy=POLICY,inputs=pin,answers=io.ANSWER57,
                     action_source=local.CASES79,rows=rows,stats=stats,actions=actions,
                     d3=[(*k,n) for k,n in sorted(market_counts.items())],independent_score=None))


def study():
    raw = (local.ROOT/'docs/research/subing-original-noise92.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN, 'PLAN')
    pin = io.store(OUTPUT/'inputs',dict(protocol=PLAN,policy=POLICY,archive=CASES,signals=SIGNALS,
                   cases=cases(),market=market())).stem
    return report(pin)


if __name__=='__main__':
    print(study())

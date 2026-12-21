"""Retrospective order sensitivity only. Leave observations out of the scale, never edit candles."""
from fractions import Fraction
from hashlib import sha256

from scripts.research import subing_adaptive_visible70 as v

SOURCE = '8ff4b289d0afedad90aea39a06f10c26540a7c90686e33e40b15826342347ffb'
PLAN = 'f950a5fa01033978bf25e13fac3465a7e22007d2adb800bc5064a1ed5255ff5c'
OUTPUT = v.OUTPUT.parent / 'margin'


def ratios(contract, prior, height, column):
    # The same physical event/day must be removed from both prefixes if common.
    ordered = sorted((abs(x['height']), x['at'], x['day']) for x in prior)
    result = {}
    for excluded in [None, *sorted({x[column] for x in prior})]:
        values = [value for value, at, day in ordered if (at if column == 'at' else day) != excluded]
        median = v.rank._median(values)
        key = (contract, excluded) if excluded is not None else None
        result[key] = (Fraction(abs(height)) / Fraction(median)
                       if len(values) >= v.rank.MINIMUM and median and median > 0 else None)
    return result


def margin(near, far):
    keys = sorted((near.keys() | far.keys()) - {None})
    gaps = {}
    for key in keys:
        a, b = near.get(key, near[None]), far.get(key, far[None])
        if a is not None and b is not None:
            gaps[key] = b - a
    worst = min(gaps, key=gaps.get) if gaps else None
    # A single fixed boundary would need to work for *every* omission.
    # This is a stronger question than pairwise order in each synchronous replay.
    fixed = None if None in near.values() or None in far.values() else str(min(far.values()) - max(near.values()))
    return dict(total=len(keys), unproven=len(keys)-len(gaps), inversions=sum(d <= 0 for d in gaps.values()),
                shared_boundary_margin=fixed,
                worst=worst, minimum=str(gaps[worst]) if worst else None, original=str(far[None] - near[None]))


def leave_month(target, rows, *, earlier_market=False):
    donors = [r for r in rows if r['contract'] != target['contract'] and
              (r['direction'],r['sign']) == (target['direction'],target['sign']) and
              (not earlier_market or v.AT(r['visible']['known']) < v.AT(target['key'][4]))]
    near = [r for r in donors if r['human']=='NEAR']
    far = [r for r in donors if r['human']=='FAR']
    answer = 'UNPROVEN'
    if near and far:
        lower = max(Fraction(r['rank_ratio']) for r in near)
        upper = min(Fraction(r['rank_ratio']) for r in far)
        score = Fraction(target['rank_ratio'])
        if lower < upper:
            answer = 'NEAR' if score <= lower else 'FAR' if score >= upper else 'UNPROVEN'
    return dict(near=[r['name'] for r in near], far=[r['name'] for r in far], covered=answer)


def study():
    raw = (v.ROOT/'docs/research/subing-adaptive-opening70.md').read_bytes()
    addition = raw.split('## 追加诊断约定'.encode(), 1)[1].split('## 诊断结果'.encode(), 1)[0]
    v.require(sha256(addition).hexdigest() == PLAN, 'MARGIN_PROTOCOL')
    fixed = v.history.d.read(v.OUTPUT, SOURCE)
    cases = fixed['rows']
    raw_rows = v.history.d.read(v.owned.OUTPUT, v.GEOMETRY69)['rows']
    refs = {tuple(r['key']): r for r in raw_rows}
    catalog = v.rank.transfer._features_catalog([tuple(x['key']) for x in cases])
    series, points, donor_coverage = {}, {}, {}
    for x in cases:
        key = tuple(x['key'])
        ref = refs[key]
        name, contract, at = x['name'], key[1], v.AT(key[4])
        if ref['market'] not in series:
            rows, = (bs for pin,bs in catalog[key[:3]] if pin==ref['market'])
            series[ref['market']] = (v.rank.RankTape(rows,contract=contract,frequency='15m'),
                                     {v.AT(r['bar_end']): r['trading_day'] for r in rows})
        tape, days = series[ref['market']]
        epoch, event = tape.targets[at]
        prior = [dict(r, day=days[r['at']]) for r in tape.crosses[epoch] if r['at'] < at]
        v.require(event['source']==ref['rank59_view']['target_source'] and
                  len(prior)==ref['rank59_view']['count'] and all(r['known_at']<at for r in prior), 'DONORS')
        samples = {field: ratios(contract, prior, event['height'], field) for field in ('at', 'day')}
        v.require(all(group[None] == Fraction(x['rank_ratio']) for group in samples.values()), 'BASE_RATIO')
        points[name] = samples
        donor_coverage[name] = dict(retrospective=leave_month(x, cases),
                                    market_prior=leave_month(x, cases, earlier_market=True))
    pairs = []
    for a in cases:
        for b in cases:
            if (a['human'],b['human'])!=('NEAR','FAR') or (a['direction'],a['sign'])!=(b['direction'],b['sign']):
                continue
            x, y = a['name'], b['name']
            pairs.append(dict(near=x, far=y, **{k:margin(points[x][k], points[y][k]) for k in ('at','day')}))
    v.require(len(pairs)==fixed['bounds']['rank_ratio']['pooled_months']['pairs']['pairs'], 'PAIR_COUNT')
    return v.history.base.entry.store(OUTPUT,dict(protocol=PLAN, source=SOURCE, pairs=pairs,
                                                 other_month=donor_coverage, blind_score=None))


if __name__ == '__main__':
    print(study())

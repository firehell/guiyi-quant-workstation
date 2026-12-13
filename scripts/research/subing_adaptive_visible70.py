"""Test what the exact answered JM15 chart windows can order without fitting a boundary."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
import json

from scripts.research import subing_adaptive_owned69 as owned
from scripts.research import subing_adaptive_quartile56 as q75
from scripts.research import subing_original_entry24 as opened

PLAN = '401eda9fd11805056d6a5745231e39bf3418728dcfb532c27d983b335c1d26c5'
ROOT = owned.ROOT
OUTPUT = ROOT/'output/subing-adaptive-70/visible'
GEOMETRY69 = 'e146b3657c6489f8a5bd7c32ad574fc85d1bff292e24e47af938bb0b0e7465e8'
ANSWERS69 = 'a6a9be4c603ec5fc9a54d89ae24992e698119fd691ba3dccf727ab812174ca06'
AT = owned.clock
rank, history = owned.rank, owned.history
SOURCES = (
    ('output/subing-original-batch6/entry/facts.json',
     'd8c3c0e85b79c65b274e60ba90f997cda14764af10166773134ee21be25b49f5','cases',('A1','A2')),
    ('output/subing-original-jm-entry-v4/questions-model-lock.json',
     'c97f48cd428bea0b5baa8aa00113cb785544ceecaba6937e3a343e4d6816aa74','cases',('A3','A4','A5')),
    ('output/subing-original-owner-review/02/a/question-lock.json',
     'b79ebd813bee72d2a8a3b5ee35f33cfe1aceadd19fcc54bb8b3fdb7bc668bb36','facts',('A7a','A7b','A8','A9')),
    ('output/subing-original-owner-review/03/question-lock.json',
     '81cfe31ba6290d127c6462b52de3ca15ee33b916a2e35c8f770173ab96c8cf2c','charts',
     ('A12a','A12b','A12c','A13a','A13b','A14')),
)
RENDERERS = (
    ('scripts/research/subing_original_examples29.py',
     '7adba0ebd8d419c598fba93e28423bb3b530378f7f1733253ba296debde24a5d',('A28','A29','A30','A31')),
    ('scripts/research/subing_original_review15.py',
     '45d9b1f69f30236fc769a77c7f2d68c6c20425b8be426b7e7feb9fb8629c7249',('A33','A34')),
)
PNG = (
    ('ZERO-A','2025-12-17T11:30:00+08:00','3e20b2dd13f611cb1bd25ffeb6eff885910dddb40fa17153e3395eb8142c43c4'),
    ('ZERO-B','2026-01-06T10:00:00+08:00','a3ad416f6b4d1774c04ccc3d7ef21d1d213ac22d01561eaf2f0e29e82a719f23'),
)


def require(ok, reason):
    if not ok:
        raise ValueError('VISIBLE70_'+reason)


def pinned(path, digest):
    raw = (ROOT/path).read_bytes()
    require(sha256(raw).hexdigest()==digest,'EVIDENCE_PIN')
    return raw


def _plan():
    raw = (ROOT/'docs/research/subing-adaptive-visible70.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')


def charts():
    found = {}
    def recorded(name, rows, digest, path):
        require(name not in found and rows,'CHART_METADATA')
        found[name] = dict(rows=rows,width=len(rows),first=AT(rows[0]['bar_end']),source=digest,label=path)
    for path,digest,field,names in SOURCES:
        lock = json.loads(pinned(path,digest))[field]
        if isinstance(lock,list):
            lock = {r['id'].removeprefix('S6-'):r for r in lock}
        for name in names:
            recorded(name,lock[name]['context'],digest,path)
    path = 'output/subing-original-full-blind/case-2026-03-02.json'
    digest = '5fedc93fb5ce682bc3e86a680eb28fc7cca77654853662962adcea68c1d44787'
    recorded('MAR02',json.loads(pinned(path,digest))['context'],digest,path)
    # The historical reader selects only the three exact answered endpoints.
    for name,(chart,source) in opened._j_charts().items():
        require(name in ('J1','J2','J3') and len(chart['context'])==28,'J_CHARTS')
        recorded(name,chart['context'],source['15m.json'],'historical_opened_07_selected_context')
    for path,digest,names in RENDERERS:
        pinned(path,digest)
        for name in names:
            found[name] = dict(rows=None,width=32,first=None,source=digest,label=path)
    for code,first,digest in PNG:
        path = 'output/subing-original-four-chart-review/'+code.lower()+'.png'
        pinned(path,digest)
        found[code] = dict(rows=None,width=28,first=AT(first),source=digest,label=path)
    require(len(found)==27,'CHART_COHORT')
    return found


def _pair_identity(left, right):
    return (AT(left['bar_end'])==AT(right['bar_end']) and
            all(D(str(left[k]))==D(str(right[k])) for k in ('open','high','low','close','volume')) and
            all(D(str(left[k])).quantize(rank.transfer.RESOLUTION)==D(str(right[k])).quantize(rank.transfer.RESOLUTION)
                for k in ('dif','dea')))


def visible(rows, contract, at, known, height, direction, chart):
    shown = [x for x in rows if AT(x['bar_end'])<=at][-chart['width']:]
    require(len(shown)==chart['width'] and AT(shown[-1]['bar_end'])==at and
            all(q75.view._quality(x) and x['epoch']==shown[-1]['epoch'] for x in shown) and
            all(AT(x['bar_end'])<=AT(x['confirmed_at'])<at for x in shown[:-1]) and
            AT(shown[-1]['confirmed_at'])==known,'VISIBLE_PREFIX')
    require(chart['first'] is None or AT(shown[0]['bar_end'])==chart['first'],'CHART_FIRST')
    if chart['rows'] is not None:
        require(all(_pair_identity(x,y) for x,y in zip(chart['rows'],shown,strict=True)),'CHART_VALUES')
    tape = q75.CrossTape(shown,contract=contract,frequency='15m')
    part, target = tape.targets[at]
    require(target['height']==height and target['direction']==direction and all(
            x['known_at']<at for x in tape.crosses[part][:-1]),'TARGET_CROSS')
    donors = tape.crosses[part][:-1]
    groups = dict(all=donors,same=[x for x in donors if x['direction']==direction],
                  opposite=[x for x in donors if x['direction']!=direction])
    result = {}
    for name,xs in groups.items():
        selected = max(xs,key=lambda x:abs(x['height']),default=None)
        denom = abs(selected['height']) if selected else D(0)
        result[name] = dict(count=len(xs),reference=selected,ratio=str(Fraction(abs(height))/Fraction(denom)) if denom else None)
    return dict(first=AT(shown[0]['bar_end']),last=at,known=known,width=len(shown),source=chart['source'],
                chart_source=chart['label'],target=target,metrics=result)


def market(output=OUTPUT):
    _plan()
    old = history.d.read(owned.OUTPUT,GEOMETRY69)
    require(old['protocol']==owned.PLAN and len(old['rows'])==54,'ANCHOR_MARKET')
    points = [r for r in old['rows'] if (r['key'][0],r['key'][2])==('jm','15m')]
    keys = [tuple(r['key']) for r in points]
    require(len(keys)==len(set(keys))==27 and all(k[3]<=rank.transfer.SCOPE_END for k in keys),'SCOPE')
    catalog = rank.transfer._features_catalog(keys)
    named = charts()
    result = []
    # Historical market rows do not contain labels. Match authorized chart identities by cutoff.
    by_end = {}
    for name,chart in named.items():
        if chart['rows'] is not None:
            last = AT(chart['rows'][-1]['bar_end'])
            require(last not in by_end,'CHART_CUTOFF')
            by_end[last] = name
    selected_cards = {
        '2023-08-23T02:45:00+00:00':'A33', '2025-07-24T13:15:00+00:00':'A34',
        '2025-07-22T05:45:00+00:00':'A28', '2025-07-24T06:30:00+00:00':'A29',
        '2025-12-11T05:45:00+00:00':'A30', '2025-12-17T06:45:00+00:00':'A31',
        '2025-12-18T06:30:00+00:00':'ZERO-A', '2026-01-07T03:15:00+00:00':'ZERO-B',
    }
    for key,row in zip(keys,points,strict=True):
        contract, stamp, direction = key[1],key[4],key[5]
        at = AT(stamp)
        name = by_end.get(at,selected_cards.get(stamp))
        require(name in named,'CHART_IDENTITY')
        ref = row['rank59_view']
        bars, = (bs for source,bs in catalog[key[:3]] if source==row['market'])
        value = visible(bars,contract,at,AT(ref['known_at']),D(ref['height']),direction,named[name])
        require(value['target']['source']==ref['target_source'],'MARKET_SOURCE')
        result.append(dict(key=key,name=name,contract=contract,direction=direction,sign=int(D(ref['height']).compare(0)),
                           rank_ratio=ref['ratio'],absolute=str(abs(D(ref['height']))),rank59=ref['verdict'],visible=value))
    require(len({row['name'] for row in result})==27,'CHART_SCOPE')
    return history.base.entry.store(output,dict(protocol=PLAN,parent=GEOMETRY69,rows=result))


def _values(row, metric):
    if metric in ('absolute','rank_ratio'):
        return (Fraction(row[metric]),) if row[metric] is not None else None
    names = ('same','opposite') if metric=='both' else (metric,)
    values = [row['visible']['metrics'][name]['ratio'] for name in names]
    return tuple(Fraction(x) for x in values) if all(x is not None for x in values) else None


def _matching(edges):
    matched = {}

    def extend(near, seen):
        for far in edges[near]:
            if far not in seen:
                seen.add(far)
                if far not in matched or extend(matched[far],seen):
                    matched[far] = near
                    return True
        return False

    for near in sorted(edges):
        extend(near,set())
    return sorted((near,far) for far,near in matched.items())


def upper(rows, metric, *, same_month):
    known = {r['name']:(r,_values(r,metric)) for r in rows if _values(r,metric) is not None}
    groups = defaultdict(list)
    for row,values in known.values():
        scope = (row['direction'],row['sign'])
        if same_month:
            scope = (row['contract'],*scope)
        groups[scope].append((row,values))
    edges, compared, conflict = defaultdict(list),set(),[]
    pair_counts = Counter()
    for cases in groups.values():
        near = [(x,v) for x,v in cases if x['human']=='NEAR']
        far = [(x,v) for x,v in cases if x['human']=='FAR']
        for x,u in near:
            for y,v in far:
                names = x['name'],y['name']
                compared.update(names)
                pair_counts['pairs'] += 1
                if all(a>=b for a,b in zip(u,v,strict=True)):
                    edges[names[0]].append(names[1])
                    pair_counts['conflicts'] += 1
                    conflict.append(dict(near=names[0],far=names[1],near_value=list(map(str,u)),far_value=list(map(str,v)),
                                         near_contract=x['contract'],far_contract=y['contract'],
                                         tie=u==v,far_market_before_near=AT(y['key'][4])<AT(x['key'][4])))
    witness = _matching(edges)
    return dict(supported=len(known),two_class_cases=len(compared),max_correct=len(known)-len(witness),
                min_errors=len(witness),pairs=pair_counts,conflicts=conflict,disjoint=witness,paired_cases=sorted(compared),
                absent=[r['name'] for r in rows if r['name'] not in known])


def review(pin, output=OUTPUT):
    _plan()
    sealed = history.d.read(output,pin)
    original = history.d.read(owned.OUTPUT,ANSWERS69)
    require(sealed['protocol']==PLAN and sealed['parent']==GEOMETRY69 and original['protocol']==owned.PLAN and
            original['case_market']==GEOMETRY69,'SEALED')
    by_key = {tuple(r['key']):r for r in original['cases'] if (r['key'][0],r['key'][2])==('jm','15m')}
    rows = []
    for point in sealed['rows']:
        answer = by_key[tuple(point['key'])]
        require(point['name'] in answer['case_ids'] and point['rank59']==answer['rank59_view']['verdict'],'ANSWER_BINDING')
        rows.append(dict(point,human=answer['human']))
    require(len(rows)==len(by_key)==27 and sum(r['human']=='FAR' for r in rows)==5,'ANSWER_COHORT')
    metrics = ('absolute','rank_ratio','all','same','opposite','both')
    bounds = {m:{scope:upper(rows,m,same_month=scope=='physical_month') for scope in
                 ('physical_month','pooled_months')} for m in metrics}
    misses = [r for r in rows if r['rank59']!=r['human']]
    require(len(misses)==11,'MISSED_CASES')
    return history.base.entry.store(output,dict(protocol=PLAN,market=pin,answers=ANSWERS69,rows=rows,
                                  mistaken=misses,bounds=bounds,independent_score=None))


if __name__=='__main__':
    pin = market()
    print(pin,flush=True)
    print(review(pin.stem),flush=True)

"""Reconcile the fixed unanimous false-far cases without changing the models."""

from collections import Counter
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
from math import comb
from statistics import median

from scripts.research import subing_adaptive_rank59 as rank59
from scripts.research import subing_original_ceiling79 as ceiling
from scripts.research import subing_original_vote98 as vote


ROOT, at, io = vote.local.ROOT,vote.at,vote.io
OUTPUT = ROOT/'output/subing-original-99/misses'
PLAN = '09ac4c48f44ab0bec6c75adcbd78271ebdc28857ba3d58ad0dba48ed9b96d1ed'
CASES98 = 'ea95b9ae6d48cc54ec6e41324d8ec5eef8d9a7e63e9ab1ce6ca348a15d768496'
SCORE98 = '18f6808333d11eb77f932c9aebd903fc6c3170bb9d6b6c23c8333066d383d385'
MARKET98 = 'f9a9beb3fb692df4b16131108bdc526106201d44145c182c996aa17630305da6'
AXES = ('median_ratio','rms_squared_ratio','signed_far_rank')


def check(ok,reason):
    if not ok:
        raise ValueError('MISSES99_'+reason)


def _protocol():
    raw = (ROOT/'docs/research/subing-original-misses99.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')


def exact_cross(a,b):
    fast0,slow0,fast1,slow1 = map(F,(str(a['dif']),str(a['dea']),str(b['dif']),str(b['dea'])))
    x,y = fast0-slow0,fast1-slow1
    check(x<=0<y or y<0<=x,'NOT_CROSS')
    u = x/(x-y)
    return fast0+u*(fast1-fast0),u,'LONG' if x<y else 'SHORT'


def _tail(n,k):
    return F(sum(comb(n,i) for i in range(k,n+1)),2**n)


def _dominance(points,x,y):
    close = far = 0
    for a,b in points:
        if (a,b)==(x,y):
            continue
        close += a<=x and b<=y
        far += a>=x and b>=y
    return close,far


def _rms(prefix,u):
    """Independent rational sum of the filters' geometric impulse covariances."""
    slow,fast = F(25,27),F(11,13)
    mean_square = sum((F(b['close'])-F(a['close']))**2 for a,b in zip(prefix,prefix[1:]))/26
    instant = sum(s*t/(1-s*t)*i*j for s,i in ((slow,1),(fast,-1)) for t,j in ((slow,1),(fast,-1)))
    lag = sum(s*t**2/(1-s*t)*i*j for s,i in ((slow,1),(fast,-1)) for t,j in ((slow,1),(fast,-1)))
    return mean_square*((1-u)**2*instant+u**2*instant+2*u*(1-u)*lag)


def _verdict(value,cut):
    return 'UNPROVEN' if cut is None or cut<=0 else 'NEAR' if value<=cut else 'FAR'


def _fraction_decimal(x):
    return D(x.numerator)/D(x.denominator)


def _trace(saved,reader,proof92,proof96):
    _,contract,f,day,stamp,side = saved['key']
    bars,tape = reader
    i = tape.index[at(stamp)]
    previous,current = bars[i-1:i+1]
    stamp,known = at(stamp),at(saved['confirmed_at'])
    h,u,direction = exact_cross(previous,current)
    check(f=='15m' and previous['source']==saved['previous_source'] and current['source']==saved['source']
          and current['trading_day']==day and at(previous['confirmed_at'])<stamp<known
          and at(current['confirmed_at'])==known and direction==side
          and (_fraction_decimal(h)-D(saved['height'])).copy_abs()<rank59.transfer.RESOLUTION,'TARGET')
    part,target = tape.median.targets[stamp]
    earlier = [r for r in tape.median.crosses[part] if r['at']<stamp]
    check(all(r['known_at']<stamp for r in earlier) and target['source']==current['source'],'PREFIX')
    x = abs(F(saved['height']))
    price = F(saved['close'])
    median_points = [abs(F(r['height'])) for r in earlier]
    center = median(median_points) if len(median_points)>=20 else None
    grouped = [r for r in earlier if r['direction']==side and r['height']*D(saved['height'])>0]
    same = [abs(F(r['height'])) for r in grouped]
    grouped_center = median(same) if len(same)>=20 else None
    points = [(abs(F(r['height'])),abs(F(r['height']))/F(bars[tape.index[r['at']]]['close'])) for r in grouped]
    smaller,larger = _dominance(points,x,x/price)
    n = len(grouped)
    small_tail,large_tail = _tail(n,smaller),_tail(n,larger)
    rank_label = 'UNPROVEN'
    if n>=20:
        rank_label = 'FAR' if small_tail<=F(1,20) else 'NEAR' if large_tail<=F(1,20) else 'UNPROVEN'
        mark = proof96['required']
        check(_tail(n,mark)<=F(1,20)<_tail(n,mark-1),'SIGNED_TAIL')
    check((n,smaller,larger)==tuple(proof96[k] for k in ('count','smaller','larger'))
          and rank_label==saved['votes']['rank96'],'SIGNED_GROUP')
    prefix = bars[i-27:i]
    check(len(prefix)==27 and all(
        at(a['bar_end'])<=at(a['confirmed_at'])<at(b['bar_end'])
        and a['quality']=='VERIFIED' and a['completed'] is True and a['epoch']==current['epoch']
        for a,b in zip(prefix,[*prefix[1:],current],strict=True)), 'RMS_PREFIX')
    variance = _rms(prefix,u)
    check(variance>0 and (x*x<=variance)==(saved['votes']['rms92']=='NEAR')
          and _rms(prefix,F(proof92['fraction']))==F(proof92['variance'])
          and abs(_fraction_decimal(u)-D(proof92['fraction']))<rank59.transfer.RESOLUTION
          and _verdict(x,center)==saved['votes']['rank59'],'FORMULA_PARITY')
    top = sorted(grouped,key=lambda r:(abs(r['height']),r['at']),reverse=True)[:3]
    support = dict(total=len(earlier),signed_count=n,smaller=smaller,larger=larger,
                   cutoff96=proof96['required'],tail_96=str(small_tail),
                   last_signed=grouped[-1] if grouped else None,largest_signed=top,
                   center59=str(center) if center is not None else None,
                   signed_center59=str(grouped_center) if grouped_center is not None else None,
                   signed_only59=_verdict(x,grouped_center),rms_variance=str(variance),
                   rank59=saved['votes']['rank59'],rms92=saved['votes']['rms92'],rank96=rank_label)
    return dict(saved,history=support,metrics=dict(
        median_ratio=str(x/center) if center else None,
        rms_squared_ratio=str(x*x/variance),signed_far_rank=str(1-small_tail) if n>=20 else None))


def _market():
    cases = io.read(vote.OUTPUT/'cases',CASES98)
    rms,signed = vote._input_pair()
    chosen = [r for r in cases['rows'] if r['key'][0]=='jm' and r['key'][2]=='15m']
    r92,r96 = ({tuple(r['key']):r['decision'] for r in part['cases']} for part in (rms,signed))
    keys = [tuple(r['key']) for r in chosen]
    check(cases['protocol']==vote.PLAN and cases['policy']==vote.POLICY and cases['inputs']==vote.INPUTS
          and len(chosen)==len(set(keys))==27 and all(k[3]<='2026-03-31' for k in keys),'SCOPE')
    catalog = rank59.transfer._features_catalog(keys)
    cache, rows = {}, []
    for row,key in zip(chosen,keys,strict=True):
        identity = row['market'],key[1],key[2]
        if identity not in cache:
            bars, = (rows for pin,rows in catalog[key[:3]] if pin==identity[0])
            cache[identity] = bars,vote.Tape(bars,key[1],key[2])
        rows.append(_trace(row,cache[identity],r92[key],r96[key]))
    return rows


def dominates(near,far):
    """If True, every jointly monotone far score orders this near no closer."""
    return all(near[k] is not None and far[k] is not None and F(near[k])>=F(far[k]) for k in AXES)


def _group(r):
    return r['key'][0],r['key'][2],r['key'][-1],D(r['height'])>0


def _gate(row,auth,chart):
    check(all(row[k]==auth[k] for k in ('source','contract','side','day','confirmed_at'))
          and all(D(row[k])==D(auth[k]) for k in ('close','volume','previous_volume','height')),
          'SIGNAL_SCOPE')
    check(all(at(upper['end'])<at(upper['known'])<at(row['at']) for upper in auth['upper'].values()),
          'UPPER_CLOCK')
    gap = auth['gap']
    near = ('OPEN_'+row['side'] if gap=='D3' else 'WAIT_OPENING_RANGE' if gap=='D3_AND_OPENING' else auth['action'])
    hard = None if gap in ('D3','D3_AND_OPENING') else auth['reason']
    lanes = None
    if chart:
        check(chart['source']==row['source'] and chart['geometry_options']['NEAR']==near
              and chart['first']==auth['reason'],'ACTION_SCOPE')
        lanes = [dict(r,geometry_far=chart['geometry_options']['FAR'],geometry_near=near)
                 for r in chart['lanes']]
    return dict(gap=gap,range_reason=auth['range_reason'],action=auth['action'],if_near=near,hard=hard,
                 slope=auth['slope'],upper=auth['upper'],check_actions=lanes)


def _review(seal):
    stored = io.read(vote.OUTPUT,SCORE98)
    ceiling_rows = io.read(ceiling.OUTPUT,vote.local.CASES79)
    strict = io.read(vote.rms92.periods.OUTPUT/'signals',vote.rms92.SIGNALS)
    charts = {tuple(r['key']):r for r in ceiling_rows['rows']}
    auth = {(r['contract'],r['at']):r for r in strict['rows'] if r['frequency']=='15m'}
    labels = {tuple(r['key']):r for r in stored['rows']}
    check(stored['protocol']==vote.PLAN and stored['cases']==CASES98 and stored['market']==MARKET98
          and ceiling_rows['protocol']==ceiling.PLAN and len(charts)==35 and len(labels)==54 and len(auth)==1379,
          'REVIEW_SCOPE')
    rows = []
    for row in seal['rows']:
        label = labels[tuple(row['key'])]
        check(all(row[k]==label[k] for k in ('source','height','votes','confirmed_at')),'LABEL_IDENTITY')
        rows.append(dict(row,case_ids=label['case_ids'],human=label['human'],
                         gates=_gate(row,auth[row['contract'],row['at']],charts.get(tuple(row['key'])))))
    misses = [r for r in rows if r['human']=='NEAR' and all(x=='FAR' for x in r['votes'].values())]
    check(len(rows)==27 and len(misses)==7,'MISSES')
    opposite = [r for r in rows if r['human']=='FAR']
    witnesses = []
    for near in misses:
        for far in opposite:
            if _group(near)!=_group(far):
                continue
            witnesses.append(dict(near=near['case_ids'],far=far['case_ids'],
                far_also_unanimous=all(x=='FAR' for x in far['votes'].values()),
                same_month=near['contract']==far['contract'],same_trend=(
                    D(near['gates']['slope'])*D(far['gates']['slope'])>0),
                reversed_axes=[k for k in AXES if near['metrics'][k] is not None and far['metrics'][k] is not None
                               and F(near['metrics'][k])>=F(far['metrics'][k])],
                dominates_all=dominates(near['metrics'],far['metrics'])))
    return dict(rows=rows,misses=[r['case_ids'] for r in misses],witnesses=witnesses,
                same_group_median=Counter(r['history']['signed_only59'] for r in misses),
                hard=Counter(r['gates']['hard'] or r['gates']['gap'] for r in misses))


def study():
    _protocol()
    market = io.store(OUTPUT/'market',dict(protocol=PLAN,source=CASES98,rows=_market())).stem
    reviewed = _review(io.read(OUTPUT/'market',market))
    return io.store(OUTPUT,dict(protocol=PLAN,market=market,source=SCORE98,**reviewed)).stem


if __name__=='__main__':
    print(study())

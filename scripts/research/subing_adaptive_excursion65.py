"""Classify crossover heights against DIF peaks in earlier closed excursions."""
from bisect import bisect_right, insort
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_box61 as coverage
from scripts.research import subing_adaptive_history60 as history
from scripts.research import subing_adaptive_percentile63 as p63
from scripts.research import subing_adaptive_quartile56 as q75
from scripts.research import subing_adaptive_rank59 as rank

PLAN = 'e8718144c02693a81940e3398ea98f1dc505b841a8d2775f7cf92594075fba96'
POLICY = 'subing_adaptive65_closed_cross_excursion_dif_abs_peak_median_v1'
ROOT = p63.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-65/excursion'
MARKET63 = '4e7948f9582bd9029d697a20443226c77123ab6a1733fec99fd3366fcbe7169c'
ANSWER63 = 'b217c6ab65530ec7aeccc2eedc47b0e0cc46f93310c141da36abeb52cf17e485'
MINIMUM = 20
entry = history.base.entry
clock = rank.transfer._at


def require(ok, why):
    if not ok:
        raise ValueError('EXCURSION65_' + why)


def _interval(left, right, bars):
    """Peak of two completed endpoint bars and all verified bars between them."""
    points = [(abs(D(str(bar['dif']))),clock(bar['bar_end']),bar['source'],clock(bar['confirmed_at']))
              for bar in bars]
    require(len(points)>=2 and points[0][1:3]==(left['at'],left['source']) and
            points[-1][1:3]==(right['at'],right['source']) and all(v.is_finite() and end<=known<=right['known_at']
                 for v,end,_,known in points),'WAVE_CLOCK')
    peak, at, source, known = max(points,key=lambda x:x[0])
    return dict(start=left['at'],started_at=left['known_at'],start_source=left['source'],
                end=right['at'],known_at=right['known_at'],end_source=right['source'],
                peak=peak,peak_at=at,peak_known_at=known,peak_source=source)


class ExcursionTape(q75.CrossTape):
    """Use only same-epoch excursions that ended before the examined cross."""

    def __init__(self, rows, *, contract, frequency):
        bars = list(rows)
        super().__init__(bars,contract=contract,frequency=frequency)
        indices = {clock(row['bar_end']):index for index,row in enumerate(bars)}
        self.prefix = {}
        for events in self.crosses.values():
            peaks = []
            previous, chain, first, last, highest = None,None,None,None,None
            for event in events:
                at = event['at']
                require(last is None or last['known_at']<at,'REFERENCE_CLOCK')
                self.prefix[at] = dict(count=len(peaks),scale=rank._median(peaks) if len(peaks)>=MINIMUM else None,
                    first_reference_at=first['end'] if first else None,
                    last_reference=last['known_at'] if last else None,
                    references_sha256=chain,max_reference=highest)
                # Form the span ending now only after freezing this target's prefix.
                if previous is not None:
                    left, right = indices[previous['at']],indices[at]
                    last = _interval(previous,event,bars[left:right+1])
                    first = first if first else last
                    if highest is None or last['peak']>highest['peak']:
                        highest = last
                    insort(peaks,last['peak'])
                    chain = payload_hash((POLICY,chain,last))
                previous = event

    def evaluate(self, cross, *, as_of=None):
        binding = super().evaluate(cross,as_of=as_of)
        at = binding['bar_end']
        active = binding['previous_source'] is not None
        if active:
            prefix = self.prefix[at]
            height = self.targets[at][1]['height']
            require(prefix['last_reference'] is None or prefix['last_reference']==binding['last_reference'], 'REFERENCE_CLOCK')
        else:
            height = binding['height']
            prefix = dict(count=0,scale=None,first_reference_at=None,last_reference=None,
                          references_sha256=None,max_reference=None)
        scale = prefix['scale']
        verdict, ratio = 'UNPROVEN', None
        if not active:
            reason = binding['reason'].removeprefix('QUARTILE56_')
        elif scale is None:
            reason = 'FEWER_THAN_20_CLOSED_EXCURSIONS'
        elif scale <= 0:
            reason = 'ZERO_EXCURSION_MEDIAN'
        else:
            ratio = str(Fraction(abs(height))/Fraction(scale))
            verdict,reason = ('NEAR','AT_OR_BELOW_EXCURSION_MEDIAN') if abs(height)<=scale else ('FAR','ABOVE_EXCURSION_MEDIAN')
        result = {key:binding[key] for key in ('contract','frequency','bar_end','known_at','direction',
                                               'target_source','previous_source')}
        result.update(prefix,policy=POLICY,reason='EXCURSION65_'+reason,verdict=verdict,ratio=ratio,height=height)
        result['source'] = payload_hash(result)
        return result


def _check_plan():
    raw = (ROOT/'docs/research/subing-adaptive-excursion65.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')


def _summary(rows):
    return dict(count=len(rows), p17=Counter(r['technical']['range_reason'] for r in rows),
                geometry=Counter(r['scale']['verdict'] for r in rows), action=Counter(r['technical']['action'] for r in rows),
                compare={name:dict(geometry=Counter(r[name]['geometry']+'/'+r['scale']['verdict'] for r in rows),
                                   action=Counter(r[name]['action']+'/'+r['technical']['action'] for r in rows))
                         for name in ('rank59','percentile63')})


def market(prepared):
    """Run the geometry replacement with the frozen 63A market-only comparison."""
    expected = coverage._coverage(prepared)
    execution, physical, seam = prepared
    archive_hash = payload_hash({k:tape.identity for k,tape in physical.items()})
    prior = history.d.read(p63.OUTPUT,MARKET63)
    require((prior['protocol'],prior['archives'],prior['snapshot'])==(p63.PLAN,coverage.PHYSICAL,execution.sources) and
            archive_hash==coverage.PHYSICAL,'ARCHIVES')
    lookup = {r['technical']['source']:r for r in prior['rows']}
    rows, cuts = {}, []
    for contract, evidence in physical.items():
        coverage._rows(evidence,contract,expected)
        owned = {at for at,_,_ in coverage._targets(evidence)}
        tape = entry.Tape(evidence.item)
        data = tape.rows['15m']
        model = ExcursionTape(data,contract=contract,frequency='15m')
        crosses = evidence.item['crossings']['15m']
        require(len(owned)==len(crosses),'CROSS_COUNT')
        checks = {0,len(crosses)//2,len(crosses)-1}
        for index,cross in enumerate(crosses):
            ref = tape.judge(cross)
            at = ref['at']
            scale = model.evaluate(cross)
            row = history.w.f.apply_rules(ref,cross,scale=scale)
            old = lookup[cross['source']]
            immutable = ('at','contract','source','side','confirmed_at','range_reason','range_exit','higher')
            require(at in owned and at not in rows and scale['previous_source'] is not None and
                    scale['count']==old['scale']['count']-1 and
                    all(history.c.short._wire(row[k])==old['technical'][k] for k in immutable),'SIGNAL_BINDING')
            require(not row['action'].startswith('OPEN_') or (row['action']=='OPEN_'+row['side'] and
                    row['range_reason']=='P17_RANGE_EXIT_CONFIRMED' and row['geometry']=='NEAR'),'OPEN_GATE')
            if index in checks:
                cropped = data[:bisect_right(tape.ends['15m'],at)]
                require(scale==ExcursionTape(cropped,contract=contract,frequency='15m').evaluate(cross),'MARKET_PREFIX')
                cuts.append(at)
            rows[at] = dict(scale=scale,technical=row,day=cross['trading_day'],
                            rank59=dict(geometry=old['rank_geometry'],action=old['rank_action']),
                            percentile63=dict(geometry=old['scale']['verdict'],action=old['technical']['action']))
    result = [rows[at] for at in sorted(rows)]
    require(len(result)==len(lookup)==1379 and sum(at<seam for at in rows)==573,'SCOPE')
    keyed = sorted((row['scale']['contract'],at) for at,row in rows.items())
    return dict(protocol=PLAN,policy=POLICY,model63=MARKET63,snapshot=execution.sources,archives=archive_hash,
                signal_hash=payload_hash([x['technical'] for x in result]),
                scale_hash=payload_hash([rows[at]['scale'] for _,at in keyed]), cuts=sorted(cuts),
                summary=_summary(result),rows=result)


def seal_market(output=OUTPUT):
    _check_plan()
    return entry.store(output,market(history.prepare(market_only=True)))


def _cases(prior):
    targets = [tuple(row['key']) for row in prior]
    require(len(set(targets))==len(targets)==54 and all(k[3]<=rank.transfer.SCOPE_END for k in targets),'CASE_COHORT')
    catalog = rank.transfer._features_catalog(targets)
    models, result = {}, []
    for case,key in zip(prior,targets,strict=True):
        _,contract,freq,_,at,side = key
        view, digest = case['view'], case['market']
        bars, = (frames for sha,frames in catalog[key[:3]] if sha==digest)
        store_key = digest,contract,freq
        if store_key not in models:
            models[store_key] = ExcursionTape(bars,contract=contract,frequency=freq)
        cross = dict(physical_contract=contract,frequency=freq,bar_end=at,direction=side,
                     confirmed_at=view['known_at'],source=view['target_source'],height=view['height'])
        found = models[store_key].evaluate(cross)
        prefix = [r for r in bars if entry.AT(r['bar_end'])<=found['bar_end']]
        require(found['previous_source']==view['previous_source'] and found['count']==view['count']-1 and
                found==ExcursionTape(prefix,contract=contract,frequency=freq).evaluate(cross),'CASE_PREFIX')
        result.append(dict(key=key,case_ids=case['case_ids'],market=digest,view=found))
    return result


def _scores(cases):
    jm15 = [r for r in cases if (r['key'][0],r['key'][2])==('jm','15m')]
    far = [r for r in jm15 if r['human']=='FAR']
    require(len(jm15)==27 and len(far)==5, 'JM15_COHORT')
    groups = dict(all=cases,jm15=jm15)
    result = {key:{name:Counter(x['human']+'/'+x[name] for x in group) for name in ('excursion65','rank59','percentile63')}
              for key,group in groups.items()}
    return dict(result,jm15_far=far)


def _actions(cases,frozen,market_rows):
    decision = p63.decisions
    by_key = {tuple(row['key']):row for row in cases}
    live = {row['scale']['target_source']:row for row in market_rows}
    rows = []
    for original in frozen:
        key = tuple(original['key'])
        case, facts = by_key[key],original['facts']
        require(case['view']['target_source']==facts['source'] and case['human']==original['human_geometry'],'ACTION_SOURCE')
        new = decision.project(facts,key[-1],case['view']['verdict'])
        if (key[0],key[2])==('jm','15m'):
            witness = live[facts['source']]
            require(history.c.short._wire(case['view'])==witness['scale'] and
                    new['before']==witness['technical']['before_range'] and new['action']==witness['technical']['action'],
                    'MARKET_ACTION')
        rows.append(dict(key=key,cases=case['case_ids'],facts=facts,human_geometry=case['human'],answers=original['answers'],
                         excursion65=new,rank59=original['rank59'],percentile63=original['percentile63']))
    require(len(rows)==35 and sum(r['answers']['original']['equal'] is not None for r in rows)==32,'ACTION_COHORT')
    groups = {'all':rows,'jm15':[r for r in rows if (r['key'][0],r['key'][2])==('jm','15m')]}
    scores = {key:{era:{lane:{model:decision.score([dict(r,**r['answers'][era]) for r in group],model,lane)
                              for model in ('excursion65','rank59','percentile63')} for lane in ('actual','equal')}
                   for era in ('original','revised')} for key,group in groups.items()}
    return dict(rows=rows,scores=scores)


def review(market_sha, output=OUTPUT):
    _check_plan()
    read = history.d.read
    sealed = read(output,market_sha)
    require(sealed['protocol']==PLAN and sealed['archives']==coverage.PHYSICAL and sealed['summary']['count']==1379,'SEAL')
    parent = read(p63.OUTPUT,ANSWER63)
    require(parent['protocol']==p63.PLAN and parent['market']==MARKET63 and parent['independent_score'] is None,'PARENT')
    private = _cases(parent['cases'])
    case_seal = entry.store(output,dict(protocol=PLAN,market=market_sha,rows=private)).stem
    cases = [dict(row,human=answer['human'],rank59=answer['rank59'],percentile63=answer['view']['verdict'],
                  excursion65=row['view']['verdict']) for row,answer in zip(private,parent['cases'],strict=True)]
    ruled = read(rank.OUTPUT,p63.decisions.SOURCE)
    a33, = (r for r in cases if 'A33' in r['case_ids'])
    require(a33['view']['target_source']==ruled['a33']['target']['target_source'],'A33_SOURCE')
    return entry.store(output,dict(protocol=PLAN,market=market_sha,answer63=ANSWER63,case_market=case_seal,
                                  geometry=_scores(cases),cases=cases,actions=_actions(cases,parent['actions']['rows'],sealed['rows']),
                                  a33=dict(target=a33['view'],comparison=ruled['a33']),
                                  historical_volume=rank.view._volume_lanes(cases), independent_score=None))


if __name__ == '__main__':
    pin = seal_market()
    print(pin,flush=True)
    print(review(pin.stem),flush=True)

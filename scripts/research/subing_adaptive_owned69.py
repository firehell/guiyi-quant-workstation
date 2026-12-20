"""Isolate verified rank1 ownership from MACD warm-up in the historical reference."""
from bisect import bisect_right, insort
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
from statistics import median

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_level68 as level
from scripts.research import subing_adaptive_quartile56 as q75

PLAN = '2399e48a95925cb8c1c4a117510c6fc79f3538e858e98c5001efd215c938a224'
POLICY = 'subing_adaptive69_verified_rank1_cross_median_v1'
ROOT = level.ROOT
OUTPUT = ROOT/'output/subing-adaptive-69/owned'
MARKET68 = '3556aff14b46393cc483b79a76047a978010440400cce440b2bdff90a76c9905'
ANSWERS68 = '6d40fae888a664b02c204c6dc26d0ea5b90e82386a8141199b07548979d00df7'
rank, history, entry, coverage = level.rank, level.history, level.entry, level.coverage
clock, wire = level.clock, level.wire


def require(ok, why):
    if not ok:
        raise ValueError('OWNED69_'+why)


class OwnedTape(q75.CrossTape):
    """Filter only the reference crossovers. The supplied indicator tape stays intact."""

    def __init__(self, rows, *, contract, frequency):
        bars = list(rows)
        super().__init__(bars,contract=contract,frequency=frequency)
        self.bars = {clock(bar['bar_end']):bar for bar in bars}
        self.prefix = {}
        for events in self.crosses.values():
            values, excluded = [],[]
            first, previous, chain, maximum, outside_max = None,None,None,None,None
            for event in events:
                at = event['at']
                require(previous is None or previous['known_at']<at,'REFERENCE_CLOCK')
                self.prefix[at] = dict(count=len(values),scale=rank._median(values) if len(values)>=rank.MINIMUM else None,
                    first_reference_at=first, last_reference=previous['known_at'] if previous else None,
                    references_sha256=chain,max_reference=maximum,excluded_count=len(excluded),
                    excluded_median=rank._median(excluded),excluded_max=outside_max)
                row = self.bars[at]
                value = abs(event['height'])
                witness = dict(event,phase=row.get('phase'),trading_day=row.get('trading_day'))
                # Only the completed crossing endpoint decides reference ownership.
                if row.get('phase')=='OWNED':
                    insort(values,value)
                    first = first if first is not None else at
                    previous = witness
                    if maximum is None or value>abs(maximum['height']):
                        maximum = witness
                    chain = payload_hash((POLICY,chain,witness))
                else:
                    insort(excluded,value)
                    if outside_max is None or value>abs(outside_max['height']):
                        outside_max = witness

    def evaluate(self, cross, *, as_of=None):
        binding = super().evaluate(cross,as_of=as_of)
        at = binding['bar_end']
        active = binding['previous_source'] is not None
        if active:
            prefix, height = self.prefix[at],self.targets[at][1]['height']
            require(prefix['last_reference'] is None or prefix['last_reference']<at,'REFERENCE_CLOCK')
        else:
            height = binding['height']
            prefix = dict(count=0,scale=None,first_reference_at=None,last_reference=None,references_sha256=None,
                          max_reference=None,excluded_count=0,excluded_median=None,excluded_max=None)
        scale = prefix['scale']
        verdict, ratio = 'UNPROVEN',None
        if not active:
            reason = binding['reason'].removeprefix('QUARTILE56_')
        elif scale is None:
            reason = 'FEWER_THAN_20_RANK1_CROSSES'
        elif scale<=0:
            reason = 'ZERO_RANK1_MEDIAN'
        else:
            ratio = str(Fraction(abs(height))/Fraction(scale))
            verdict,reason = ('NEAR','AT_OR_BELOW_RANK1_MEDIAN') if abs(height)<=scale else ('FAR','ABOVE_RANK1_MEDIAN')
        result = {k:binding[k] for k in ('contract','frequency','bar_end','known_at','direction',
                                         'target_source','previous_source')}
        result.update(prefix,policy=POLICY,height=height,verdict=verdict,reason='OWNED69_'+reason,ratio=ratio)
        result['source'] = payload_hash(result)
        return result


def _check_plan():
    path = ROOT/'docs/research/subing-adaptive-owned69.md'
    require(sha256(path.read_bytes().split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')


def _verify_prefix(model, scale, owns):
    at = scale['bar_end']
    part,event = model.targets[at]
    prior = [x for x in model.crosses[part] if x['at']<at]
    require(all(x['known_at']<at for x in prior) and event['source']==scale['target_source'],'PREFIX_CLOCK')
    accepted = [x for x in prior if owns(model.bars[x['at']])]
    excluded = [x for x in prior if not owns(model.bars[x['at']])]
    expected = median(abs(x['height']) for x in accepted) if len(accepted)>=rank.MINIMUM else None
    outside = median(abs(x['height']) for x in excluded) if excluded else None
    require((len(accepted),len(excluded),expected,outside)==
            (scale['count'],scale['excluded_count'],scale['scale'],scale['excluded_median']) and
            scale['first_reference_at']==(accepted[0]['at'] if accepted else None) and
            scale['last_reference']==(accepted[-1]['known_at'] if accepted else None),'PREFIX_SCALE')


def _summary(rows):
    return dict(count=len(rows),geometry=Counter(x['scale']['verdict'] for x in rows),
                actions=Counter(x['technical']['action'] for x in rows),
                reasons=Counter(x['scale']['reason'] for x in rows),
                transition=Counter(x['rank59']['geometry']+'/'+x['scale']['verdict'] for x in rows),
                action_transition=Counter(x['rank59']['action']+'/'+x['technical']['action'] for x in rows))


def market(prepared):
    execution, physical, seam = prepared
    expected = coverage._coverage(prepared)
    old = history.d.read(level.OUTPUT,MARKET68)
    archives = payload_hash({k:tape.identity for k,tape in physical.items()})
    require((old['protocol'],old['archives'],old['snapshot'],archives)==
            (level.PLAN,coverage.PHYSICAL,execution.sources,coverage.PHYSICAL),'MARKET_68')
    by_source = {r['technical']['source']:r for r in old['rows']}
    rows, scales, cuts = {},{},[]
    for contract,evidence in physical.items():
        coverage._rows(evidence,contract,expected)
        tape = entry.Tape(evidence.item)
        data = tape.rows['15m']
        model = OwnedTape(data,contract=contract,frequency='15m')
        marked = {r['source'] for r in data if r['phase']=='OWNED'}
        verified = {r['source'] for r in data if execution.rank1_by_day.get(entry.DAY(r['trading_day']))==contract}
        require(marked==verified,'RANK1_OWNERSHIP')
        crosses = evidence.item['crossings']['15m']
        owned_targets = {at for at,_,_ in coverage._targets(evidence)}
        require(len(owned_targets)==len(crosses),'CROSS_COUNT')
        sample = {0,len(crosses)//2,len(crosses)-1}
        for index,cross in enumerate(crosses):
            ref = tape.judge(cross)
            at = ref['at']
            scale = model.evaluate(cross)
            _verify_prefix(model,scale,lambda bar:bar['source'] in verified)
            decision = history.w.f.apply_rules(ref,cross,scale=scale)
            prior = by_source[ref['source']]
            clocks = ('at','confirmed_at','contract','frequency','source','side','range_reason','range_exit','higher')
            require(at in owned_targets and at not in rows and all(wire(decision[k])==prior['technical'][k] for k in clocks),
                    'TARGET_BINDING')
            if index in sample:
                prefix = data[:bisect_right(tape.ends['15m'],at)]
                require(scale==OwnedTape(prefix,contract=contract,frequency='15m').evaluate(cross),'CROPPED_PREFIX')
                cuts.append(at)
            rows[at] = dict(scale=scale,technical=decision,rank59=prior['rank59'],axis=prior['axis'],day=cross['trading_day'])
            scales[contract,'15m',at] = scale
    ordered = [rows[at] for at in sorted(rows)]
    require(len(ordered)==len(by_source)==1379 and sum(at<seam for at in rows)==573,'MARKET_SCOPE')
    return dict(protocol=PLAN,policy=POLICY,source68=MARKET68,archives=archives,snapshot=execution.sources,
                signal_hash=payload_hash([r['technical'] for r in ordered]),
                scale_hash=payload_hash([scales[k] for k in sorted(scales)]),cuts=sorted(cuts),summary=_summary(ordered),
                by_axis={axis:_summary([r for r in ordered if r['axis']==axis]) for axis in ('POS','NEG','ZERO')},rows=ordered)


def seal_market(output=OUTPUT):
    _check_plan()
    return entry.store(output,market(history.prepare(market_only=True)))


def _cases(previous):
    keys = [tuple(r['key']) for r in previous]
    require(len(keys)==len(set(keys))==54 and all(key[3]<=rank.transfer.SCOPE_END for key in keys),'CASE_SCOPE')
    catalog = rank.transfer._features_catalog(keys)
    models, result = {},[]
    for case,key in zip(previous,keys,strict=True):
        _,contract,freq,_,stamp,side = key
        digest, ref = case['market'],case['view']
        bars, = (rows for sha,rows in catalog[key[:3]] if sha==digest)
        identity = digest,contract,freq
        if identity not in models:
            models[identity] = OwnedTape(bars,contract=contract,frequency=freq),rank.RankTape(
                bars,contract=contract,frequency=freq)
        model,baseline = models[identity]
        cross = dict(physical_contract=contract,frequency=freq,bar_end=stamp,direction=side,
                     confirmed_at=ref['known_at'],source=ref['target_source'],height=ref['height'])
        scale = model.evaluate(cross)
        old = baseline.evaluate(cross)
        prefix = [r for r in bars if clock(r['bar_end'])<=scale['bar_end']]
        require(scale['previous_source']==ref['previous_source'] and old['verdict']==case['rank59'] and
                scale['count']+scale['excluded_count']==old['count'] and
                scale==OwnedTape(prefix,contract=contract,frequency=freq).evaluate(cross),'CASE_PREFIX')
        _verify_prefix(model,scale,lambda row:row['phase']=='OWNED')
        result.append(dict(key=key,market=digest,view=scale,rank59_view=old,target_phase=prefix[-1]['phase']))
    return result


def _scores(cases):
    jm = [r for r in cases if (r['key'][0],r['key'][2])==('jm','15m')]
    far = [r for r in jm if r['human']=='FAR']
    require(len(jm)==27 and len(far)==5,'JM15_COHORT')
    counts = {}
    for name,items in (('all',cases),('jm15',jm)):
        covered = [r for r in items if r['view']['verdict']!='UNPROVEN']
        counts[name] = dict(new=Counter(r['human']+'/'+r['view']['verdict'] for r in items),
                            rank59=Counter(r['human']+'/'+r['rank59_view']['verdict'] for r in items),
                            rank59_same_coverage=Counter(r['human']+'/'+r['rank59_view']['verdict'] for r in covered),
                            reasons=Counter(r['view']['reason'] for r in items),
                            phase=Counter(r['target_phase'] for r in items))
    return dict(counts=counts,jm15_far=far)


def _case_parity(chart, market_scale):
    chart = wire(chart)
    if chart==market_scale:
        return False
    a,b = chart['excluded_max'],market_scale['excluded_max']
    # Fold readers and the continuous reader name the same excluded rows differently.
    require(a is not None and b is not None and {a['phase'],b['phase']}=={'LISTING_PREFIX','WARMUP'} and
            all(a[k]==b[k] for k in a if k!='phase') and
            all(chart[k]==market_scale[k] for k in chart if k not in ('excluded_max','source')),
            'CASE_RANK1_PARITY')
    return True


def review(pin,output=OUTPUT):
    _check_plan()
    frozen = history.d.read(output,pin)
    previous = history.d.read(level.OUTPUT,ANSWERS68)
    require(frozen['protocol']==PLAN and frozen['source68']==MARKET68 and len(frozen['rows'])==1379 and
            previous['protocol']==level.PLAN and previous['market']==MARKET68 and previous['independent_score'] is None,
            'SEALS')
    pure = _cases(previous['cases'])
    cases_pin = entry.store(output,dict(protocol=PLAN,market=pin,rows=pure)).stem
    cases = [dict(row,case_ids=answer['case_ids'],human=answer['human']) for row,answer in
             zip(pure,previous['cases'],strict=True)]
    live = {r['technical']['source']:r for r in frozen['rows']}
    aliases = []
    for row in cases:
        if (row['key'][0],row['key'][2])==('jm','15m'):
            market_scale = live[row['view']['target_source']]['scale']
            if _case_parity(row['view'],market_scale):
                aliases.append(row['key'])
    a33, = (r for r in cases if 'A33' in r['case_ids'])
    view = a33['view']
    first,at = clock(view['first_reference_at']),clock(view['bar_end'])
    measured = [r['scale'] for r in frozen['rows'] if r['scale']['contract']==view['contract'] and
                first<=clock(r['scale']['bar_end']) and clock(r['scale']['known_at'])<at]
    require(view['target_source']==previous['a33']['target']['target_source'] and len(measured)==view['count'],'A33_SOURCE')
    return entry.store(output,dict(protocol=PLAN,market=pin,case_market=cases_pin,answers68=ANSWERS68,
                                  a33=dict(a33,prior_dif_peak=previous['a33']['target']['max_reference'],
                                           observed_owned_median=median(abs(D(r['height'])) for r in measured)),
                                  nonowned_phase_aliases=aliases,scores=_scores(cases),cases=cases,independent_score=None))


if __name__ == '__main__':
    pin = seal_market()
    print(pin,flush=True)
    print(review(pin.stem),flush=True)

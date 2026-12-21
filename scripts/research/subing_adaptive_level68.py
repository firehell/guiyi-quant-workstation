"""Near-zero geometry against every earlier completed DIF in the physical segment."""
from bisect import bisect_right, insort
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
from statistics import median

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_excursion65 as e65
from scripts.research import subing_adaptive_quartile56 as q75

PLAN = '3af356f2d5c54f48d6f25afc1c6a582677d4e2d8a0425b8b50d97ebce6a27abd'
POLICY = 'subing_adaptive68_physical_completed_abs_dif_median_v1'
ROOT = e65.ROOT
OUTPUT = ROOT/'output/subing-adaptive-68/level'
MARKET65 = 'fab8c42404623b0854f160e7e581457cc83dc3eeed36a8951ddd6b3a847894e4'
ANSWER65 = 'ad6e9e37ad62a9ff50827d21b3c2225ecd97e2d5d790ed7ac1533b77458ee014'
MINIMUM = 20
rank, history, entry = e65.rank, e65.history, e65.entry
clock, coverage = e65.clock, e65.coverage
wire = history.c.short._wire


def require(ok, why):
    if not ok:
        raise ValueError('LEVEL68_'+why)


def _candle(row):
    lines = q75.view._lines(row)
    if (lines is None or not q75.view._quality(row) or row.get('epoch') is None or not row.get('confirmed_at')):
        return None
    at, known = clock(row['bar_end']),clock(row['confirmed_at'])
    if at>known:
        return None
    return dict(at=at,known_at=known,source=row['source'],epoch=row['epoch'],abs_dif=abs(lines[0]))


def _continues(previous, current):
    return (previous is not None and current is not None and previous['epoch']==current['epoch'] and
            previous['known_at']<current['at'])


class LevelTape(q75.CrossTape):
    """Use a median of strictly preceding complete candles within the trusted crossover segment."""

    def __init__(self, rows, *, contract, frequency):
        bars = list(rows)
        super().__init__(bars,contract=contract,frequency=frequency)
        self.prefix = {}
        values = []
        previous, first, highest, chain = None,None,None,None
        for row in bars:
            candle = _candle(row)
            if not _continues(previous,candle):
                values.clear()
                previous, first, highest, chain = None,None,None,None
            if candle is None:
                continue
            at = candle['at']
            if at in self.targets:
                event = self.targets[at][1]
                require(previous is not None and previous['source']==event['previous_source'] and
                        candle['source']==event['source'],'CROSS_SEGMENT')
                self.prefix[at] = dict(count=len(values),scale=rank._median(values) if len(values)>=MINIMUM else None,
                                       first_reference_at=first['at'] if first else None,
                                       last_reference=previous['known_at'],references_sha256=chain,max_reference=highest)
            if first is None:
                first = candle
            if highest is None or candle['abs_dif']>highest['abs_dif']:
                highest = candle
            insort(values,candle['abs_dif'])
            chain = payload_hash((POLICY,chain,candle))
            previous = candle

    def evaluate(self, cross, *, as_of=None):
        binding = super().evaluate(cross,as_of=as_of)
        at = binding['bar_end']
        active = binding['previous_source'] is not None
        if active:
            prefix, height = self.prefix[at],self.targets[at][1]['height']
            require(prefix['last_reference']<at,'REFERENCE_CLOCK')
        else:
            height = binding['height']
            prefix = dict(count=0,scale=None,first_reference_at=None,last_reference=None,
                          references_sha256=None,max_reference=None)
        scale = prefix['scale']
        verdict, ratio = 'UNPROVEN',None
        if not active:
            reason = binding['reason'].removeprefix('QUARTILE56_')
        elif scale is None:
            reason = 'FEWER_THAN_20_PRIOR_CANDLES'
        elif scale <= 0:
            reason = 'ZERO_DIF_MEDIAN'
        else:
            ratio = str(Fraction(abs(height))/Fraction(scale))
            verdict,reason = ('NEAR','AT_OR_BELOW_DIF_MEDIAN') if abs(height)<=scale else ('FAR','ABOVE_DIF_MEDIAN')
        result = {k:binding[k] for k in ('contract','frequency','bar_end','known_at','direction',
                                         'target_source','previous_source')}
        result.update(prefix,policy=POLICY,reason='LEVEL68_'+reason,verdict=verdict,ratio=ratio,height=height)
        result['source'] = payload_hash(result)
        return result


def _check_plan():
    raw = (ROOT/'docs/research/subing-adaptive-level68.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')


def _verify_prefix(candles, index, actual):
    start = index
    while start>0 and _continues(candles[start-1],candles[start]):
        start -= 1
    prior = candles[start:index]
    expected = median(r['abs_dif'] for r in prior) if len(prior)>=MINIMUM else None
    require(prior and (actual['count'],actual['scale'],actual['first_reference_at'],actual['last_reference'])==
            (len(prior),expected,prior[0]['at'],prior[-1]['known_at']) and
            actual['max_reference']==max(prior,key=lambda x:x['abs_dif']),'INDEPENDENT_PREFIX')


def _axis(height):
    return 'POS' if height>0 else 'NEG' if height<0 else 'ZERO'


def _summary(rows):
    return dict(count=len(rows),geometry=Counter(x['scale']['verdict'] for x in rows),
                action=Counter(x['technical']['action'] for x in rows),
                comparison={m:dict(geometry=Counter(r[m]['geometry']+'/'+r['scale']['verdict'] for r in rows),
                                   action=Counter(r[m]['action']+'/'+r['technical']['action'] for r in rows))
                            for m in ('rank59','percentile63','excursion65')})


def market(prepared):
    expected = coverage._coverage(prepared)
    execution, physical, seam = prepared
    prior = history.d.read(e65.OUTPUT,MARKET65)
    archives = payload_hash({k:tape.identity for k,tape in physical.items()})
    require((prior['protocol'],prior['archives'],prior['snapshot'],archives)==
            (e65.PLAN,coverage.PHYSICAL,execution.sources,coverage.PHYSICAL),'MARKET_65')
    by_source = {x['technical']['source']:x for x in prior['rows']}
    rows, scales, cuts = {},{},[]
    for contract,evidence in physical.items():
        coverage._rows(evidence,contract,expected)
        owned = {at for at,_,_ in coverage._targets(evidence)}
        tape = entry.Tape(evidence.item)
        data = tape.rows['15m']
        model = LevelTape(data,contract=contract,frequency='15m')
        candles = [_candle(x) for x in data]
        offsets = {at:index for index,at in enumerate(tape.ends['15m'])}
        crosses = evidence.item['crossings']['15m']
        sample = {0,len(crosses)//2,len(crosses)-1}
        require(len(crosses)==len(owned),'CROSS_COUNT')
        for index,cross in enumerate(crosses):
            ref = tape.judge(cross)
            at = ref['at']
            scale = model.evaluate(cross)
            _verify_prefix(candles,offsets[at],scale)
            decision = history.w.f.apply_rules(ref,cross,scale=scale)
            old = by_source[cross['source']]
            stable = ('at','confirmed_at','contract','frequency','source','side','range_reason','range_exit','higher')
            require(at in owned and at not in rows and all(wire(decision[k])==old['technical'][k] for k in stable),
                    'SOURCE_BINDING')
            if decision['action'].startswith('OPEN_'):
                require(decision['range_reason']=='P17_RANGE_EXIT_CONFIRMED' and decision['geometry']=='NEAR',
                        'P17_ENTRY')
            if index in sample:
                cropped = data[:bisect_right(tape.ends['15m'],at)]
                require(scale==LevelTape(cropped,contract=contract,frequency='15m').evaluate(cross),'CROPPED_PREFIX')
                cuts.append(at)
            rows[at] = dict(scale=scale,technical=decision,day=cross['trading_day'],axis=_axis(scale['height']),
                            rank59=old['rank59'],percentile63=old['percentile63'],
                            excursion65=dict(geometry=old['scale']['verdict'],action=old['technical']['action']))
            scales[contract,'15m',at] = scale
    result = [rows[at] for at in sorted(rows)]
    require(len(result)==len(by_source)==1379 and sum(at<seam for at in rows)==573,'MARKET_SCOPE')
    return dict(protocol=PLAN,policy=POLICY,source65=MARKET65,archives=archives,snapshot=execution.sources,
                signal_hash=payload_hash([r['technical'] for r in result]),
                scale_hash=payload_hash([scales[k] for k in sorted(scales)]), cuts=sorted(cuts),
                summary=_summary(result),by_axis={axis:_summary([r for r in result if r['axis']==axis])
                                               for axis in ('POS','NEG','ZERO')},rows=result)


def seal_market(output=OUTPUT):
    _check_plan()
    return entry.store(output,market(history.prepare(market_only=True)))


def _cases(previous):
    keys = [tuple(row['key']) for row in previous]
    require(len(set(keys))==len(keys)==54 and all(key[3]<=rank.transfer.SCOPE_END for key in keys),'CASE_SCOPE')
    catalog = rank.transfer._features_catalog(keys)
    models, result = {},[]
    for key,case in zip(keys,previous,strict=True):
        _,contract,freq,_,stamp,side = key
        digest, view = case['market'],case['view']
        bars, = (data for sha,data in catalog[key[:3]] if sha==digest)
        identity = digest,contract,freq
        if identity not in models:
            models[identity] = LevelTape(bars,contract=contract,frequency=freq)
        cross = dict(physical_contract=contract,frequency=freq,bar_end=stamp,direction=side,
                     confirmed_at=view['known_at'],source=view['target_source'],height=view['height'])
        decision = models[identity].evaluate(cross)
        prefix = [r for r in bars if clock(r['bar_end'])<=decision['bar_end']]
        require(decision['previous_source']==view['previous_source'] and decision['count']>view['count'] and
                decision==LevelTape(prefix,contract=contract,frequency=freq).evaluate(cross),'CASE_PREFIX')
        _verify_prefix([_candle(row) for row in prefix],len(prefix)-1,decision)
        result.append(dict(key=key,market=digest,view=decision,axis=_axis(decision['height'])))
    return result


def _scores(cases):
    jm = [r for r in cases if (r['key'][0],r['key'][2])==('jm','15m')]
    far = [r for r in jm if r['human']=='FAR']
    require(len(jm)==27 and len(far)==5,'JM15_SCOPE')
    groups = {'all':cases,'jm15':jm}
    groups.update({f'{g}_{s}':[x for x in y if x['axis']==s] for g,y in list(groups.items()) for s in ('POS','NEG','ZERO')})
    return dict(groups={g:{name:Counter(x['human']+'/'+x[name] for x in rs)
                           for name in ('level68','rank59','percentile63','excursion65')} for g,rs in groups.items()},
                jm15_far=far)


def _actions(cases, frozen, market_rows):
    decision = e65.p63.decisions
    case_by_key = {tuple(x['key']):x for x in cases}
    by_source = {r['technical']['source']:r for r in market_rows}
    rows = []
    for row in frozen:
        key = tuple(row['key'])
        case, facts = case_by_key[key],row['facts']
        require(case['view']['target_source']==facts['source'] and case['human']==row['human_geometry'],'ACTION_BINDING')
        answer = decision.project(facts,key[-1],case['view']['verdict'])
        if (key[0],key[2])==('jm','15m'):
            found = by_source[facts['source']]
            require(wire(case['view'])==found['scale'] and
                    (answer['before'],answer['action'])==(found['technical']['before_range'],found['technical']['action']),
                    'CASE_MARKET_ACTION')
        rows.append(dict(row,level68=answer))
    require(len(rows)==35 and sum(row['answers']['original']['equal'] is not None for row in rows)==32,'ACTION_SCOPE')
    groups = {'all':rows,'jm15':[x for x in rows if (x['key'][0],x['key'][2])==('jm','15m')]}
    scores = {k:{era:{lane:{method:decision.score([dict(x,**x['answers'][era]) for x in group],method,lane)
                             for method in ('level68','excursion65','rank59','percentile63')} for lane in ('actual','equal')}
                 for era in ('original','revised')} for k,group in groups.items()}
    return dict(rows=rows,scores=scores)


def review(pin, output=OUTPUT):
    _check_plan()
    market_frozen = history.d.read(output,pin)
    previous = history.d.read(e65.OUTPUT,ANSWER65)
    require(market_frozen['protocol']==PLAN and market_frozen['source65']==MARKET65 and
            market_frozen['summary']['count']==1379 and previous['protocol']==e65.PLAN and
            previous['market']==MARKET65 and previous['independent_score'] is None,'SEALS')
    certified = _cases(previous['cases'])
    case_seal = entry.store(output,dict(protocol=PLAN,market=pin,rows=certified)).stem
    cases = [dict(row,human=prior['human'],case_ids=prior['case_ids'],rank59=prior['rank59'],
                  percentile63=prior['percentile63'],excursion65=prior['excursion65'],level68=row['view']['verdict'])
             for row,prior in zip(certified,previous['cases'],strict=True)]
    a33, = (x for x in cases if 'A33' in x['case_ids'])
    require(a33['view']['target_source']==previous['a33']['target']['target_source'],'A33')
    return entry.store(output,dict(protocol=PLAN,market=pin,case_market=case_seal,answers=ANSWER65,cases=cases,
                                  a33=dict(target=a33['view'],comparison=previous['a33']),
                                  geometry=_scores(cases),actions=_actions(cases,previous['actions']['rows'],
                                                                           market_frozen['rows']),
                                  independent_score=None))


if __name__=='__main__':
    pin = seal_market()
    print(pin,flush=True)
    print(review(pin.stem),flush=True)

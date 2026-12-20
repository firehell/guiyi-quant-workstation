"""Causal same-contract distributions of crossover height over pre-cross DIF peaks."""
from bisect import bisect_right, insort
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from statistics import median

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_contrast72 as contrast
from scripts.research import subing_original_gate71 as gate

chain, e, q75 = contrast.chain, gate.e, contrast.q75
AT = q75.transfer._at
PLAN = '169b6994db81c6979cdc7b0fbf6a6fc380b88e22808efa172a6c7ff2434c93c3'
ARM = 'candidate_contraction75'
POLICY = 'subing_adaptive75_physical_prior_wave_contraction_median_v1'
MINIMUM = 20
OUTPUT = chain.ROOT/'output/subing-adaptive-75/contraction'


def require(ok, reason):
    if not ok:
        raise ValueError('CONTRACTION75_'+reason)


def wave(previous, target, rows, epoch):
    """Measure only the completed roots in [previous cross, current cross)."""
    require(rows and rows[0]['source']==previous['source'] and
            AT(rows[0]['bar_end'])==previous['at'], 'WAVE_START')
    peak = peak_row = None
    for row in rows:
        at, known = AT(row['bar_end']), AT(row['confirmed_at'])
        if (row['epoch']!=epoch or not q75.view._quality(row) or row['dif'] is None
                or not at<=known<target['at']):
            return None
        height = abs(gate.D(str(row['dif'])))
        if not height.is_finite():
            return None
        if peak is None or height>peak:
            peak,peak_row = height,row
    return dict(start=previous['at'],start_known_at=previous['known_at'],start_source=previous['source'],
                last_bar=AT(rows[-1]['bar_end']),last_known_at=AT(rows[-1]['confirmed_at']),
                count=len(rows),peak=peak,peak_at=AT(peak_row['bar_end']),
                peak_known_at=AT(peak_row['confirmed_at']),peak_source=peak_row['source'])


class ContractionTape(q75.CrossTape):
    """Cache exact ratio distributions in causal crossover order, resetting at every gap."""
    def __init__(self, rows, *, contract, frequency):
        bars = tuple(rows)
        super().__init__(bars, contract=contract, frequency=frequency)
        positions = {AT(row['bar_end']): i for i,row in enumerate(bars)}
        self.choices = {}
        for events in self.crosses.values():
            values = []
            previous = first_valid = last_valid = lineage = None
            for event in events:
                at = event['at']
                require(last_valid is None or last_valid['known_at']<at,'REFERENCE_CLOCK')
                scale = median(values) if len(values)>=MINIMUM else None
                span = ratio = None
                if previous is None:
                    reason = 'NO_PREVIOUS_CROSS_IN_SEGMENT'
                else:
                    left,right = positions[previous['at']],positions[at]
                    span = wave(previous,event,bars[left:right],bars[right]['epoch'])
                    if span is None:
                        reason = 'WAVE_EVIDENCE_UNPROVEN'
                    elif span['peak']<=0:
                        reason = 'ZERO_WAVE_PEAK'
                    else:
                        ratio = abs(Fraction(event['height']))/Fraction(span['peak'])
                        if scale is None:
                            reason = 'FEWER_THAN_20_PRIOR_WAVE_RATIOS'
                        elif scale<=0:
                            reason = 'ZERO_PRIOR_RATIO_MEDIAN'
                        else:
                            reason = 'AT_OR_BELOW_RATIO_MEDIAN' if ratio<=scale else 'ABOVE_RATIO_MEDIAN'
                verdict = {'AT_OR_BELOW_RATIO_MEDIAN':'NEAR','ABOVE_RATIO_MEDIAN':'FAR'}.get(reason,'UNPROVEN')
                self.choices[at] = dict(verdict=verdict, reason='CONTRACTION75_'+reason, wave=span,
                    ratio=str(ratio) if ratio is not None else None, scale=str(scale) if scale is not None else None,
                    relative_to_median=str(ratio/scale) if ratio is not None and scale else None,
                    count=len(values),first_reference_at=first_valid['at'] if first_valid else None,
                    last_reference=last_valid['known_at'] if last_valid else None,references_sha256=lineage)
                if ratio is not None:
                    insort(values,ratio)
                    first_valid = first_valid or event
                    last_valid = event
                    lineage = payload_hash((POLICY,lineage,event,str(ratio),span))
                previous = event

    def evaluate(self,cross,*,as_of=None):
        base = super().evaluate(cross,as_of=as_of)
        at = base['bar_end']
        result = {k:base[k] for k in ('contract','frequency','bar_end','known_at','direction',
                                    'target_source','previous_source')}
        if result['previous_source'] is None:
            result.update(verdict='UNPROVEN',reason='CONTRACTION75_'+base['reason'].removeprefix('QUARTILE56_'),
                          height=base['height'],wave=None,ratio=None,scale=None,relative_to_median=None,
                          count=0,first_reference_at=None,last_reference=None,references_sha256=None)
        else:
            result.update(self.choices[at],height=self.targets[at][1]['height'])
        result['policy'] = POLICY
        result['source'] = payload_hash(result)
        return result


def check_plan():
    raw = (chain.ROOT/'docs/research/subing-adaptive-contraction75.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')


def scan(prepared, output=OUTPUT):
    """Seal the label-free market tape and the original 71-format signal bundle."""
    check_plan()
    ex,physical,_ = prepared
    expected = gate.separation.validation._coverage(prepared)
    require(payload_hash({k:t.identity for k,t in physical.items()})==gate.separation.validation.PHYSICAL,
            'PHYSICAL_ARCHIVES')
    detail,rows,scales = {},{},{}
    for contract,part in physical.items():
        gate.separation.validation._rows(part,contract,expected)
        verified = {at:(raw,side) for at,raw,side in gate.separation.validation._targets(part)}
        tape = e.Tape(part.item)
        market_rows = tape.rows['15m']
        model = ContractionTape(market_rows,contract=contract,frequency='15m')
        crosses = part.item['crossings']['15m']
        clips = {0,len(crosses)//2,len(crosses)-1}
        for index,cross in enumerate(crosses):
            at = e.AT(cross['bar_end'])
            raw,side = verified[at]
            require(at not in rows and raw['source']==cross['source'] and cross['direction']==side
                    and ex.rank1_by_day[e.DAY(raw['trading_day'])]==contract, 'SIGNAL_IDENTITY')
            scale = model.evaluate(cross)
            if index in clips:
                stop = bisect_right(tape.ends['15m'],at)
                truncated = ContractionTape(market_rows[:stop],contract=contract,frequency='15m')
                require(scale==truncated.evaluate(cross),'CONTRACT_PREFIX')
            facts,adjacent,opening,witness = gate.inputs(tape,cross)
            require((facts,adjacent,opening,witness)==gate.inputs(gate.cropped(tape,cross),cross),
                    'DIRECTION_RANGE_PREFIX')
            finding = gate.lanes(facts,adjacent,opening,scale)
            candidate = gate.h.w.f.apply_rules(tape.judge(cross),cross,scale=scale)
            chain.bind_gate(chain.original.original(tape,at),candidate,cross['trading_day'])
            require((candidate['action'],candidate['reason'],candidate['before_range'])==
                    tuple(finding['actual']['median'][k] for k in ('action','reason','before')),
                    'CANDIDATE_APPLICATION')
            rows[at],scales[contract,'15m',at] = candidate,scale
            detail[at] = dict(key=(contract,'15m',at),scale=scale,lanes=contrast.candidate_lanes(finding),
                              range_reason=opening.reason,source=raw['source'])
    ordered = dict(sorted(rows.items()))
    require(len(ordered)==1379,'COVERAGE')
    scale_hash = payload_hash([scales[k] for k in sorted(scales)])
    identity = e.store(output/'signals',dict(protocol=PLAN,arm=ARM,original=chain.original.SEALED,
                geometry=POLICY,scale=scale_hash,rows=list(ordered.values()))).stem
    market = e.store(output/'market',dict(protocol=PLAN,original=chain.original.SEALED,signals=identity,
                scale=scale_hash,snapshot=ex.sources,rows=[detail[t] for t in ordered])).stem
    return (ordered,scale_hash,identity),market


def signals(prepared):
    return scan(prepared)[0]


def review_actions(market):
    prior = chain.read(gate.OUTPUT,contrast.GATE_REVIEW)
    require(prior['protocol']==gate.PLAN and prior['market']==contrast.GATE_MARKET,'GATE71_ANSWERS')
    target_inputs,_,catalog,_,_ = gate.dec.inputs()
    historical,old = prior['historical_volume'],{tuple(r['key']):r for r in prior['cases']}
    base_models, estimators, rows, legacy = {},{},[],[]
    for target in target_inputs:
        key = tuple(target['key'])
        p,c,f,_,stamp,side = key
        archived = old[key]
        facts,adjacent,opening,rank,_ = gate.case_inputs(target,catalog,base_models)
        market_facts = facts.market
        ident = p,c,f,target['market_sha256']
        tape = base_models[ident][0]
        if ident not in estimators:
            estimators[ident] = ContractionTape(tape.rows[f],contract=c,frequency=f)
        cross = dict(bar_end=stamp, confirmed_at=market_facts.confirmed_at.isoformat(),physical_contract=c,
                     frequency=f,source=market_facts.source,direction=side,height=market_facts.height)
        scale = estimators[ident].evaluate(cross)
        prefix = tape.rows[f][:bisect_right(tape.ends[f],e.AT(stamp))]
        require(scale==ContractionTape(prefix,contract=c,frequency=f).evaluate(cross),'ANSWERED_PREFIX')
        volume_cases = [(item,'old:'+item['lane']) for item in historical if item['case'] in archived['names']]
        alternate = [(lane,gate.D(item['lane'])) for item,lane in volume_cases if item['lane']!='actual']
        projected = contrast.candidate_lanes(gate.lanes(facts,adjacent,opening,scale,alternate))
        for lane in ('actual','equal'):
            require(projected[lane]['original']==archived['lanes'][lane]['original']
                    and projected[lane]['volume_ratio']==archived['lanes'][lane]['volume_ratio'],
                    'ANSWERED_COMMON_GATES')
        if archived['history60_source']:
            same = market[c,f,stamp]
            require(same['scale']==_wire(scale) and same['source']==market_facts.source
                    and all(same['lanes'][lane]==_wire(projected[lane]) for lane in ('actual','equal')),
                    'ANSWERED_CONTINUOUS')
        rows.append(dict(key=key,names=archived['names'],source=market_facts.source,range_reason=opening.reason,
                         scale=scale,lanes=projected,answers=archived['answers'],rank59=rank['verdict'],
                         rank59_actions={lane:archived['lanes'][lane]['median']['action'] for lane in ('actual','equal')}))
        for item,lane in volume_cases:
            selected = projected['actual' if item['lane']=='actual' else lane]['contrast']
            legacy.append(dict(case=item['case'],lane=item['lane'],contraction=selected,
                               original=item['original'],revised=item['revised'],quantity=item['quantity']))
    require(len(rows)==35 and sum(r['answers']['original']['equal'] is not None for r in rows)==32
            and len(legacy)==23,'ANSWERED_COHORT')
    score = {f'{era}/{lane}':Counter(gate.grade(row['lanes'][lane]['contrast']['action'],row['answers'][era][lane])
                    for row in rows if row['answers'][era][lane] is not None)
                    for era in ('original','revised') for lane in ('actual','equal')}
    score['23_lanes'] = {era:Counter(gate.grade(row['contraction']['action'],row[era]) for row in legacy)
                         for era in ('original','revised')}
    return dict(rows=rows,legacy=legacy,scores=score)


def review(market_id,output=OUTPUT):
    market = chain.read(output/'market',market_id)
    require(market['protocol']==PLAN and market['original']==chain.original.SEALED,'MARKET')
    indexed,transitions = contrast.compare_history(market)
    return e.store(output,dict(protocol=PLAN,market=market_id,signals=market['signals'],scale=market['scale'],
                  geometry=contrast.geometry_review(indexed),actions=review_actions(indexed),transitions=transitions,
                  independent_score=None))


def study(output=OUTPUT):
    _, market_id = scan(gate.h.prepare(market_only=True),output)
    return review(market_id,output)


if __name__ == '__main__':
    print(study())

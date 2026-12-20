"""Normalize each crossover by the latest independently completed DIF/DEA swing."""
from bisect import bisect_right, insort
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from statistics import median

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_bracket74 as bracket
from scripts.research import subing_adaptive_contraction75 as contraction

contrast, gate, chain = contraction.contrast, contraction.gate, contraction.chain
q75, e, AT = contraction.q75, contraction.e, contraction.AT
PLAN = '58981552dee89304ba64ec977ca28f373fcfc84b5d13bd403885e5c3f1c35a08'
POLICY = 'subing_adaptive78_last_closed_dif_swing_ratio_median_v1'
MINIMUM = 20
OUTPUT = chain.ROOT/'output/subing-adaptive-78/swing'
REVIEW75 = '1d34c7d7a5284eea70513724694767480fe419ee20e7c9fb07b5719c3c0c7a79'


def require(ok, reason):
    if not ok:
        raise ValueError('SWING78_'+reason)


class SwingTape(q75.CrossTape):
    """Keep the current wave separate from the last two completed endpoints."""
    def __init__(self,rows,*,contract,frequency):
        bars = tuple(rows)
        super().__init__(bars,contract=contract,frequency=frequency)
        positions = {AT(row['bar_end']):i for i,row in enumerate(bars)}
        self.choices = {}
        for events in self.crosses.values():
            ratios = []
            left = right = first = last = lineage = None
            for event in events:
                at = event['at']
                require(last is None or last['known_at']<at,'REFERENCE_CLOCK')
                scale = median(ratios) if len(ratios)>=MINIMUM else None
                ratio = span = None
                if left is None:
                    reason = 'NO_PRECEDING_CLOSED_SWING'
                else:
                    a,b = positions[left['at']],positions[right['at']]
                    require(a<b<positions[at] and right['known_at']<at and bars[b]['source']==right['source'],
                            'PRECEDING_SWING_IDENTITY')
                    span = contraction.wave(left,event,bars[a:b+1],bars[positions[at]]['epoch'])
                    if span is None:
                        reason = 'SWING_EVIDENCE_UNPROVEN'
                    elif span['peak']<=0:
                        reason = 'ZERO_SWING_PEAK'
                    else:
                        ratio = abs(Fraction(event['height']))/Fraction(span['peak'])
                        if scale is None:
                            reason = 'FEWER_THAN_20_PRIOR_SWING_RATIOS'
                        elif scale<=0:
                            reason = 'ZERO_PRIOR_RATIO_MEDIAN'
                        else:
                            reason = 'AT_OR_BELOW_RATIO_MEDIAN' if ratio<=scale else 'ABOVE_RATIO_MEDIAN'
                verdict = {'AT_OR_BELOW_RATIO_MEDIAN':'NEAR','ABOVE_RATIO_MEDIAN':'FAR'}.get(reason,'UNPROVEN')
                self.choices[at] = dict(verdict=verdict,reason='SWING78_'+reason,wave=span,
                    closing_cross=right['at'] if span else None,closing_cross_known=right['known_at'] if span else None,
                    closing_cross_source=right['source'] if span else None,ratio=str(ratio) if ratio is not None else None,
                    scale=str(scale) if scale is not None else None,
                    relative_to_median=str(ratio/scale) if ratio is not None and scale else None,
                    count=len(ratios),first_reference_at=first['at'] if first else None,
                    last_reference=last['known_at'] if last else None,references_sha256=lineage)
                if ratio is not None:
                    insort(ratios,ratio)
                    first = first or event
                    last = event
                    lineage = payload_hash((POLICY,lineage,event,str(ratio),span))
                left,right = right,event

    def evaluate(self,cross,*,as_of=None):
        base = super().evaluate(cross,as_of=as_of)
        at = base['bar_end']
        result = {k:base[k] for k in ('contract','frequency','bar_end','known_at','direction',
                                    'target_source','previous_source')}
        if result['previous_source'] is None:
            result.update(verdict='UNPROVEN',reason='SWING78_'+base['reason'].removeprefix('QUARTILE56_'),
                          height=base['height'],wave=None,ratio=None,scale=None,relative_to_median=None,
                          closing_cross=None,closing_cross_known=None,closing_cross_source=None,
                          count=0,first_reference_at=None,last_reference=None,references_sha256=None)
        else:
            result.update(self.choices[at],height=self.targets[at][1]['height'])
        result['policy'] = POLICY
        result['source'] = payload_hash(result)
        return result


def check_plan():
    raw = (chain.ROOT/'docs/research/subing-adaptive-swing78.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')


def market(prepared,output=OUTPUT):
    """Seal a market and technical diagnostic without opening any answer archive."""
    check_plan()
    ex,physical,_ = prepared
    coverage = gate.separation.validation._coverage(prepared)
    require(payload_hash({k:t.identity for k,t in physical.items()})==gate.separation.validation.PHYSICAL,
            'PHYSICAL_ARCHIVES')
    details = {}
    for contract,part in physical.items():
        gate.separation.validation._rows(part,contract,coverage)
        expected = {at:(raw,side) for at,raw,side in gate.separation.validation._targets(part)}
        tape = e.Tape(part.item)
        bars,crosses = tape.rows['15m'],part.item['crossings']['15m']
        model = SwingTape(bars,contract=contract,frequency='15m')
        clips = {0,len(crosses)//2,len(crosses)-1}
        for index,cross in enumerate(crosses):
            at = AT(cross['bar_end'])
            raw,side = expected[at]
            require(at not in details and raw['source']==cross['source'] and cross['direction']==side
                    and ex.rank1_by_day[e.DAY(raw['trading_day'])]==contract,'SIGNAL_IDENTITY')
            scale = model.evaluate(cross)
            if index in clips:
                stop = bisect_right(tape.ends['15m'],at)
                require(scale==SwingTape(bars[:stop],contract=contract,frequency='15m').evaluate(cross),'SCALE_PREFIX')
            facts,adjacent,opening,witness = gate.inputs(tape,cross)
            require((facts,adjacent,opening,witness)==gate.inputs(gate.cropped(tape,cross),cross),'GATE_PREFIX')
            findings = contrast.candidate_lanes(gate.lanes(facts,adjacent,opening,scale))
            details[at] = dict(key=(contract,'15m',at),scale=scale,lanes=findings,range_reason=opening.reason,
                               source=raw['source'])
    require(len(details)==1379,'COVERAGE')
    return e.store(output/'market',dict(protocol=PLAN,policy=POLICY,original=chain.original.SEALED,
                    snapshot=ex.sources,rows=[details[t] for t in sorted(details)])).stem


def action_review(indexed):
    source = chain.read(gate.OUTPUT,contrast.GATE_REVIEW)
    require(source['protocol']==gate.PLAN and source['market']==contrast.GATE_MARKET,'GATE71_ANSWERS')
    targets,_,catalog,_,_ = gate.dec.inputs()
    old = {tuple(r['key']):r for r in source['cases']}
    models,estimators,rows,legacy = {},{},[],[]
    for target in targets:
        key = tuple(target['key'])
        archived = old[key]
        p,c,f,day,stamp,side = key
        cohort = '2026q1' if day>='2026-01-01' else 'through2025'
        item = dict(key=key,names=archived['names'],answers=archived['answers'],cohort=cohort,
                    rank59={lane:archived['lanes'][lane]['median']['action'] for lane in ('actual','equal')})
        if (p,f)!=('jm','15m'):
            rows.append(dict(item,lanes=None,scope='OUTSIDE_JM15'))
            continue
        facts,adjacent,opening,_,_ = gate.case_inputs(target,catalog,models)
        m = facts.market
        identity = p,c,f,target['market_sha256']
        tape = models[identity][0]
        if identity not in estimators:
            estimators[identity] = SwingTape(tape.rows[f],contract=c,frequency=f)
        cross = dict(bar_end=stamp,confirmed_at=m.confirmed_at.isoformat(),physical_contract=c,
                     frequency=f,source=m.source,direction=side,height=m.height)
        scale = estimators[identity].evaluate(cross)
        partial = tape.rows[f][:bisect_right(tape.ends[f],AT(stamp))]
        require(scale==SwingTape(partial,contract=c,frequency=f).evaluate(cross),'ANSWERED_SCALE_PREFIX')
        volume_cases = [(x,'old:'+x['lane']) for x in source['historical_volume'] if x['case'] in archived['names']]
        additional = [(lane,gate.D(x['lane'])) for x,lane in volume_cases if x['lane']!='actual']
        projected = contrast.candidate_lanes(gate.lanes(facts,adjacent,opening,scale,additional))
        bound = indexed[c,f,stamp]
        require(bound['scale']==_wire(scale) and bound['source']==m.source==archived['source']
                and all(bound['lanes'][lane]==_wire(projected[lane]) and
                        projected[lane]['original']==archived['lanes'][lane]['original'] for lane in ('actual','equal')),
                'ANSWERED_MARKET_BINDING')
        rows.append(dict(item,lanes=projected,scope='JM15',scale=scale,range_reason=opening.reason))
        for x, lane in volume_cases:
            result = projected['actual' if x['lane']=='actual' else lane]['contrast']
            legacy.append(dict(case=x['case'],lane=x['lane'],action=result['action'],
                               original=x['original'],revised=x['revised'],quantity=x['quantity']))
    comparable = [r for r in rows if r['scope']=='JM15']
    require(len(rows)==35 and sum(r['answers']['original']['equal'] is not None for r in rows)==32
            and len(comparable)==14 and sum(r['answers']['original']['equal'] is not None for r in comparable)==12
            and len(legacy)==23,'ANSWERED_SCOPE')
    scores = {cohort:{f'{era}/{lane}/{policy}':Counter(
        gate.grade(r['rank59'][lane] if policy=='rank59' else r['lanes'][lane]['contrast']['action'],
                   r['answers'][era][lane])
        for r in comparable if (cohort=='all' or r['cohort']==cohort) and r['answers'][era][lane] is not None)
        for era in ('original','revised') for lane in ('actual','equal') for policy in ('rank59','swing78')}
        for cohort in ('all','through2025','2026q1')}
    scores['23_lanes'] = {era:Counter(gate.grade(r['action'],r[era]) for r in legacy)
                         for era in ('original','revised')}
    return dict(rows=rows,legacy=legacy,scores=scores)


def feasible_ceiling(held,low,high):
    """Post-hoc accuracy ceiling under one unknown threshold inside the donor bracket."""
    require(low<high and all(y in bracket.LABELS for _,y in held),'CEILING_DOMAIN')
    breakpoints = {low}|{x for x,_ in held if low<x<high}
    return max(sum(('NEAR' if x<=threshold else 'FAR')==y for x,y in held) for threshold in breakpoints)


def leave_month(geometry):
    calibration = chain.read(bracket.anchor67.bounds57.OUTPUT,bracket.anchor67.ANSWER57)
    require(calibration['protocol']==bracket.anchor67.bounds57.PLAN and
            calibration['lifecycle_sha256']==payload_hash(calibration['lifecycle']),'CALIBRATION')
    answers = {tuple(r['key']):r for r in calibration['cases']}
    coords,anchors = {},[]
    for row in geometry['rows']:
        key, = (k for k in answers if (k[1],k[2],k[4])==tuple(row['key']))
        label = answers[key]
        require(label['human']==row['human'] and row['name'] in label['case_ids'],'ANSWERED_COHORT')
        scale = row['scale']
        point = bracket.Point(key,AT(scale['known_at']),row['axis'],abs(Fraction(scale['height'])),
                              None)
        recorded = AT(label['recorded_at']) if label['recorded_at'] else None
        require(recorded is None or point.known_at<recorded,'ANSWER_CLOCK')
        anchors.append(bracket.anchor67.Anchor(point,tuple(label['case_ids']),label['human'],
                       bracket.anchor67._retired(point,calibration['lifecycle']),recorded,label['answer_clock']))
        coords[key] = {k:Fraction(scale[k]) if scale[k] is not None else None
                       for k in ('ratio','relative_to_median')}
    decisions,ceiling_slots = [],{}
    for anchor in anchors:
        point = anchor.point
        output = dict(key=point.key,cases=anchor.ids,human=anchor.label,group=point.group,modes={})
        for mode in bracket.MODES:
            donors = bracket.eligible(point,anchors,mode)
            result = {}
            for name,target in coords[point.key].items():
                matched = [(coords[x.point.key][name],x) for x in donors if coords[x.point.key][name] is not None]
                near,far = [[(value,x.ids) for value,x in matched if x.label==label] for label in bracket.LABELS]
                outcome = bracket.bracket(target,near,far)
                result[name] = dict(outcome,coordinate=str(target) if target is not None else None,
                    donors=[dict(case=x.ids,contract=x.point.contract,known_at=x.point.known_at,
                                 retirement=x.retired,answer_clock=x.receipt,received=x.recorded,value=str(value))
                            for value,x in matched])
                if mode=='leave_month' and target is not None and near and far and outcome['feasible']:
                    k = name,point.contract,point.group
                    low,high = (Fraction(outcome['feasible'][field]) for field in ('low','high'))
                    bucket = ceiling_slots.setdefault(k,dict(low=low,high=high,held=[]))
                    require((bucket['low'],bucket['high'])==(low,high),'MONTH_THRESHOLD')
                    bucket['held'].append((target,anchor.label))
            output['modes'][mode] = result
        decisions.append(output)
    reports = {mode:{name:dict(counts=Counter(
                    r['human']+'/'+r['modes'][mode][name]['verdict'] for r in decisions),
                    reasons=Counter(r['modes'][mode][name]['reason'] for r in decisions))
                    for name in ('ratio','relative_to_median')} for mode in bracket.MODES}
    ceilings = [dict(scale=k[0],contract=k[1],group=k[2],total=len(s['held']),
                     best_possible=feasible_ceiling(s['held'],s['low'],s['high']))
                for k,s in sorted(ceiling_slots.items())]
    return dict(rows=decisions,summary=reports,leave_month_ceilings=ceilings)


def review(market_id,output=OUTPUT):
    sealed = chain.read(output/'market',market_id)
    require(sealed['protocol']==PLAN and sealed['policy']==POLICY and sealed['original']==chain.original.SEALED,'MARKET_SEAL')
    indexed,transitions = contrast.compare_history(sealed)
    geometry = contrast.geometry_review(indexed)
    previous = chain.read(contraction.OUTPUT,REVIEW75)
    known = {row['name']:row for row in previous['geometry']['rows']}
    require(previous['protocol']==contraction.PLAN and len(known)==len(geometry['rows'])==27,'CONTRACTION75_PARITY')
    for row in geometry['rows']:
        old = known[row['name']]
        require((tuple(row['key']),row['human'],row['scale']['target_source'])==
                (tuple(old['key']),old['human'],old['scale']['target_source']),'GEOMETRY_PARITY')
        row['baselines']['contraction75'] = old['scale']['verdict']
    geometry['eras'] = {cohort:Counter(row['human']+'/'+row['scale']['verdict'] for row in geometry['rows']
                       if (row['key'][-1]>='2026-01-01')==(cohort=='2026q1'))
                       for cohort in ('through2025','2026q1')}
    return e.store(output,dict(protocol=PLAN,market=market_id,contrast75=REVIEW75,geometry=geometry,
        actions=action_review(indexed),transitions=transitions,independent_month=leave_month(geometry),
        independent_score=None))


def study(output=OUTPUT):
    return review(market(gate.h.prepare(market_only=True),output),output)


if __name__ == '__main__':
    print(study())

"""Leave an entire physical month out of the monotone near/far calibration."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_anchor67 as anchor67
from scripts.research import subing_adaptive_visible70 as visible

rank, AT = visible.rank, visible.AT
PLAN = 'd2d1d78a70a524bfe4f1458859a070cef9362efc5371c6bdc9cf69ee1a6994ab'
OUTPUT = visible.ROOT/'output/subing-adaptive-74/bracket'
MODES = ('leave_month','retired_prior','received_prior')
SCALES = ('absolute','rank59_ratio')
LABELS = ('NEAR','FAR')


@dataclass(frozen=True, slots=True)
class Point:
    key: tuple
    known_at: datetime
    sign: int
    absolute: Fraction
    rank59_ratio: Fraction | None

    @property
    def at(self):
        return AT(self.key[4])

    @property
    def group(self):
        return self.key[0],self.key[2],self.key[-1],self.sign

    @property
    def contract(self):
        return self.key[1]


def require(ok, reason):
    if not ok:
        raise ValueError('BRACKET74_'+reason)


def _wire_fraction(value):
    return str(value) if value is not None else None


def interval(low, high):
    """Feasible threshold interval, with a closed lower and open upper endpoint."""
    return dict(low=str(low), high=_wire_fraction(high), low_closed=True, high_closed=False)


def bracket(value, near, far):
    """Compare all feasible thresholds. Near/far are (coordinate, witness) pairs."""
    n = max((x for x,_ in near),default=None)
    f = min((x for x,_ in far),default=None)
    lower = n if n is not None else Fraction(0)
    ordered = f is None or lower < f
    verdict, possible = 'UNPROVEN', {}
    minimum = dict.fromkeys(LABELS)
    if value is not None and ordered:
        if f is None or value < f:
            possible['NEAR'] = interval(max(value,lower),f)
        if value > lower:
            possible['FAR'] = interval(lower,min(value,f) if f is not None else value)
        if 'NEAR' in possible:
            minimum['NEAR'] = int(n is None or value > lower) + int(f is None)
        if 'FAR' in possible:
            minimum['FAR'] = int(n is None) + int(f is None or value < f)
    if value is None:
        reason = 'TARGET_SCALE_MISSING'
    elif not ordered:
        reason = 'INFEASIBLE_THRESHOLDS'
    elif not near and not far:
        reason = 'NO_SCALED_DONORS'
    elif not near:
        reason = 'MISSING_NEAR_CLASS'
    elif not far:
        reason = 'MISSING_FAR_CLASS'
    elif len(possible)==1:
        verdict, = possible
        reason = 'ALL_THRESHOLDS_AGREE'
    else:
        reason = 'SENSITIVE_TO_THRESHOLD'
    return dict(verdict=verdict,reason=reason,feasible=interval(lower,f) if ordered else None,
                possible=possible,minimum_compatible_anchors=minimum,
                near_edge=_wire_fraction(n),far_edge=_wire_fraction(f),
                width=_wire_fraction(f-n) if n is not None and f is not None and ordered else None,
                target_position=_wire_fraction((value-n)/(f-n)) if reason=='SENSITIVE_TO_THRESHOLD' else None,
                near_witnesses=[label for x,label in near if x==n],far_witnesses=[label for x,label in far if x==f])


def market(output=OUTPUT):
    doc = (visible.ROOT/'docs/research/subing-adaptive-bracket74.md').read_bytes()
    require(sha256(doc.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN, 'PROTOCOL')
    source = anchor67.read(visible.owned.OUTPUT,visible.GEOMETRY69)
    keys = [tuple(x['key']) for x in source['rows']]
    require(source['protocol']==visible.owned.PLAN and len(keys)==len(set(keys))==54
            and all(k[3]<=rank.transfer.SCOPE_END for k in keys), 'MARKET_COHORT')
    catalog = rank.transfer._features_catalog(keys)
    models, result = {}, []
    for record,key in zip(source['rows'],keys,strict=True):
        frozen = record['rank59_view']
        contract,freq,stamp,side = key[1],key[2],key[4],key[-1]
        identity = record['market'],contract,freq
        bars, = (bars for digest,bars in catalog[key[:3]] if digest==identity[0])
        if identity not in models:
            models[identity] = rank.RankTape(bars,contract=contract,frequency=freq)
        at = AT(stamp)
        cross = dict(physical_contract=contract,frequency=freq,bar_end=stamp,confirmed_at=frozen['known_at'],
                     direction=side,source=frozen['target_source'],height=frozen['height'])
        value = models[identity].evaluate(cross)
        cropped = rank.RankTape([b for b in bars if AT(b['bar_end'])<=at],contract=contract,frequency=freq)
        require(value==cropped.evaluate(cross) and _wire(value)==frozen and value['previous_source']
                and value['known_at']>=at and (value['last_reference'] is None or value['last_reference']<at),
                'MARKET_PREFIX')
        height = value['height']
        result.append(dict(key=key,known_at=value['known_at'],market=identity[0],source=value['target_source'],
                           height=height,absolute=str(abs(Fraction(height))),rank59_ratio=value['ratio'],
                           sign=int(height.compare(Decimal(0))),scale=value['scale'],
                           count=value['count'],last_reference=value['last_reference']))
    return anchor67.store(output/'market',dict(protocol=PLAN,source69=visible.GEOMETRY69,rows=result)).stem


def eligible(point, anchors, mode):
    require(mode in MODES, 'MODE')
    result = []
    for item in anchors:
        donor = item.point
        if donor.contract==point.contract or donor.group!=point.group:
            continue
        if mode!='leave_month' and (donor.known_at>=point.at or item.retired is None
                                    or item.retired+timedelta(days=1)>=point.at):
            continue
        if mode=='received_prior' and (item.receipt!='CALIBRATION_RECEIPT_CLOCK'
                                       or item.recorded is None or item.recorded>=point.at):
            continue
        result.append(item)
    return result


def evaluate(point, donors, scale):
    require(scale in SCALES and all(x.point.group==point.group and x.point.contract!=point.contract
                                   for x in donors), 'DONOR_SCOPE')
    classified = {label:[] for label in LABELS}
    witnesses = []
    for x in donors:
        value = getattr(x.point,scale)
        identity = dict(case=x.ids,contract=x.point.contract,known_at=x.point.known_at,
                        expiry_date=x.retired.date() if x.retired else None,answer_clock=x.receipt,received=x.recorded,
                        label=x.label,value=_wire_fraction(value))
        witnesses.append(identity)
        if value is not None:
            classified[x.label].append((value,x.ids))
    return dict(bracket(getattr(point,scale),classified['NEAR'],classified['FAR']),
                donor_counts={label:len(items) for label,items in classified.items()},donors=witnesses)


def summary(rows):
    result = {}
    for mode in MODES:
        result[mode] = {}
        for scale in SCALES:
            verdicts, reasons, theoretical = Counter(),Counter(),Counter()
            errors, sensitive = [],[]
            for row in rows:
                item = row['modes'][mode][scale]
                verdicts[row['human']+'/'+item['verdict']]+=1
                reasons[item['reason']]+=1
                if item['verdict'] in LABELS and item['verdict']!=row['human']:
                    errors.append(row['case_ids'])
                if item['reason']=='SENSITIVE_TO_THRESHOLD':
                    sensitive.append(row['case_ids'])
                if item['reason'] in ('MISSING_NEAR_CLASS','MISSING_FAR_CLASS') and len(item['possible'])==1:
                    theoretical[row['human']+'/'+next(iter(item['possible']))]+=1
            result[mode][scale] = dict(verdicts=verdicts,reasons=reasons,errors=errors,sensitive=sensitive,
                                       one_class_theoretical=theoretical,total=len(rows))
    return result


def label_support(anchors):
    groups = defaultdict(lambda:defaultdict(Counter))
    for x in anchors:
        groups[x.point.group][x.point.contract][x.label]+=1
    return [dict(group=g,contracts=months) for g,months in sorted(groups.items())]


def study(output=OUTPUT):
    pin = market(output)
    sealed = anchor67.read(output/'market',pin)
    calibration = anchor67.read(anchor67.bounds57.OUTPUT,anchor67.ANSWER57)
    require(calibration['protocol']==anchor67.bounds57.PLAN and
            calibration['lifecycle_sha256']==payload_hash(calibration['lifecycle']), 'CALIBRATION')
    answers = {tuple(r['key']):r for r in calibration['cases']}
    anchors = []
    for row in sealed['rows']:
        key = tuple(row['key'])
        a = answers[key]
        point = Point(key,AT(row['known_at']),row['sign'],Fraction(row['absolute']),
                      Fraction(row['rank59_ratio']) if row['rank59_ratio'] is not None else None)
        recorded = AT(a['recorded_at']) if a['recorded_at'] is not None else None
        require(a['human'] in LABELS and (recorded is None or point.known_at<recorded)
                and row['sign']==int(Decimal(row['height']).compare(Decimal(0))), 'ANSWER_IDENTITY')
        anchors.append(anchor67.Anchor(point,tuple(a['case_ids']),a['human'],
                        anchor67._retired(point,calibration['lifecycle']),recorded,a['answer_clock']))
    require(len(answers)==len(anchors)==54, 'CALIBRATION_SCOPE')
    rows = []
    for a in anchors:
        point = a.point
        modes = {}
        for mode in MODES:
            others = eligible(point,anchors,mode)
            modes[mode] = {scale:evaluate(point,others,scale) for scale in SCALES}
        rows.append(dict(key=point.key,case_ids=a.ids,axis=point.sign,human=a.label,modes=modes))
    jm15 = [r for r in rows if (r['key'][0],r['key'][2])==('jm','15m')]
    require(len(jm15)==27 and sum(r['human']=='FAR' for r in jm15)==5, 'JM15_SCOPE')
    return anchor67.store(output,dict(protocol=PLAN,market=pin,answers=anchor67.ANSWER57,rows=rows,
                       cohorts={'all':summary(rows),'jm15':summary(jm15)},label_support=label_support(anchors),
                       independent_score=None))


def supply_bounds(events, low, high):
    require(0 < low < high, 'EDGE_ORDER')
    inside = [r for r in events if low <= r[0] <= high]
    below = max((v for v, *_ in events if v < low), default=None)
    above = min((v for v, *_ in events if v > high), default=None)
    return dict(low=str(low), high=str(high), count=len(events),
                below=_wire_fraction(below), above=_wire_fraction(above),
                distinct=len({v for v, *_ in inside}), inside=[(str(v), k, t) for v,k,t in inside])


def supply(pin):
    """Relax donor eligibility to test a necessary condition without assigning new labels."""
    from scripts.research import subing_original_chain71 as chain

    study74 = anchor67.read(OUTPUT,pin)
    require(study74['protocol']==PLAN,'SOURCE')
    grid = anchor67.read(OUTPUT/'market',study74['market'])
    targets = {}
    for case, row in zip(study74['rows'],grid['rows'],strict=True):
        require(case['key']==row['key'],'JOIN')
        for name in ('A34','A29'):
            if name in case['case_ids']:
                require(case['human']==('NEAR' if name=='A34' else 'FAR') and row['sign']==1
                        and row['key'][0:3]==['jm','JM2509','15m'] and row['key'][-1]=='LONG','EDGE')
                targets[name] = row
    cutoff = min(AT(targets[k]['key'][4]) for k in ('A34','A29'))
    _, physical, _ = chain.h.prepare(market_only=True)
    sealed = chain.read(chain.original.OUTPUT,chain.original.SEALED)
    pool, seen = [], set()
    for contract, part in physical.items():
        tape = rank.RankTape(part.item['frequencies']['15m']['bars'], contract=contract, frequency='15m')
        for cross in part.item['crossings']['15m']:
            view = tape.evaluate(cross)
            at = AT(cross['bar_end'])
            key = contract,at,cross['source'],cross['direction']
            require(key not in seen and view['target_source']==cross['source'] and
                    view['last_reference']<at<=view['known_at'] and view['ratio'] is not None,'PREFIX')
            seen.add(key)
            if cross['direction']=='LONG' and view['height']>0:
                pool.append(dict(contract=contract,at=at,known=view['known_at'],
                                 absolute=Fraction(view['height']),rank59_ratio=Fraction(view['ratio'])))
    require(len(seen)==len(sealed['rows'])==1379 and seen=={
        (r['contract'],AT(r['at']),r['source'],r['side']) for r in sealed['rows']},'MASTER_COHORT')
    output = {}
    for scale in SCALES:
        edges = []
        for name in ('A34','A29'):
            target = targets[name]
            local, = (x for x in pool if x['contract']=='JM2509' and x['at']==AT(target['key'][4]))
            require(local[scale]==Fraction(target[scale]),'TARGET_SCALE')
            edges.append(local[scale])
        for scope in ('prior','all'):
            events = [(x[scale],x['contract'],x['at']) for x in pool
                      if x['contract']!='JM2509' and (scope=='all' or x['known']<cutoff)]
            output[scale+'_'+scope] = supply_bounds(events,*edges)
    return anchor67.store(OUTPUT/'supply',dict(source=pin,market=chain.original.SEALED,
                          origin='EARLIER_OTHER_MONTH_NECESSARY_ONLY',cutoff=cutoff,coverage=output))


if __name__ == '__main__':
    result = study()
    print(result, supply(result.stem))

"""Two-coordinate source-month bounds on already answered physical charts."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_bounds57 as bounds57
from scripts.research import subing_adaptive_ceiling63 as ceiling
from scripts.research import subing_adaptive_excursion65 as excursion
from scripts.research import subing_adaptive_percentile63 as percentile

PLAN = '8a55a7d4f4d26d4ef3a284282560c337d367f7f4aea1cba40828e79522b12b87'
CASE63 = '92f1638ffffbdea0617333ce585a11ad7c3a9b587d6461e49e6854fd32a45864'
CASE65 = '887b8b9f48457ff04db6b0bc03daa49ae6a6cfcbbb3e8f02dbad09d3de4c0ac6'
ANSWER57 = '1e8f31b1c51b36a2b56adf07c7a33bc688c56635526a72046abc40b3168514d7'
ANSWER65 = 'ad6e9e37ad62a9ff50827d21b3c2225ecd97e2d5d790ed7ac1533b77458ee014'
OUTPUT = percentile.ROOT/'output/subing-adaptive-67/anchor'
MODES = ('other_month','retired_before','received_before')
AT = percentile.rank.transfer._at
read = percentile.historical.d.read
store = percentile.historical.base.entry.store


@dataclass(frozen=True)
class Point:
    key: tuple
    at: datetime
    known: datetime
    sign: int
    coords: tuple[Fraction, Fraction] | None

    @property
    def group(self):
        return self.key[0], self.key[2], self.key[-1], self.sign

    @property
    def contract(self):
        return self.key[1]


@dataclass(frozen=True)
class Anchor:
    point: Point
    ids: tuple[str, ...]
    label: str
    retired: datetime | None
    recorded: datetime | None
    receipt: str


def require(ok, why):
    if not ok:
        raise ValueError('ANCHOR67_'+why)


def _below(left, right, *, strict=False):
    if strict:
        return all(a<b for a,b in zip(left,right,strict=True))
    return all(a<=b for a,b in zip(left,right,strict=True))


def eligible(target, anchors, mode):
    require(mode in MODES, 'MODE')
    result = []
    for item in anchors:
        point = item.point
        if point.group!=target.group or point.contract==target.contract:
            continue
        # Catalog proves the expiry date only. Require that date to have ended.
        if mode!='other_month' and (point.known>=target.at or item.retired is None or
                                    item.retired+timedelta(days=1)>=target.at):
            continue
        if mode=='received_before' and (item.receipt!='CALIBRATION_RECEIPT_CLOCK' or item.recorded is None or
                                        item.recorded>=target.at):
            continue
        result.append(item)
    return result


def _anchor_row(item):
    coords = item.point.coords
    return dict(key=item.point.key,ids=item.ids,label=item.label,coords=[str(v) for v in coords] if coords else None,
                market_known=item.point.known,expires=item.retired,recorded=item.recorded,clock=item.receipt)


def decide(target, anchors):
    """Cast only coordinate-concordant votes from months with a two-class boundary."""
    groups = defaultdict(list)
    for item in anchors:
        require(item.point.group==target.group and item.point.contract!=target.contract,'DONOR_SCOPE')
        if item.point.coords is not None:
            groups[item.point.contract].append(item)
    months, votes = {}, {'NEAR':[],'FAR':[]}
    for contract, items in sorted(groups.items()):
        near = [x for x in items if x.label=='NEAR']
        far = [x for x in items if x.label=='FAR']
        near_edge = tuple(max(x.point.coords[i] for x in near) for i in range(2)) if near else None
        far_edge = tuple(min(x.point.coords[i] for x in far) for i in range(2)) if far else None
        selected = {'NEAR':[],'FAR':[]}
        if not near or not far:
            status = 'ONE_CLASS'
        elif not _below(near_edge,far_edge,strict=True):
            status = 'INTERNAL_ORDER_CONFLICT'
        else:
            status = 'TWO_CLASS_ORDERED'
            if target.coords is not None:
                selected['NEAR'] = [x.ids for x in near if _below(target.coords,x.point.coords)]
                selected['FAR'] = [x.ids for x in far if _below(x.point.coords,target.coords)]
                for label, matches in selected.items():
                    if matches:
                        votes[label].append(contract)
        months[contract] = dict(status=status,near=len(near),far=len(far),witnesses=selected,
                                near_edge=list(map(str,near_edge)) if near_edge is not None else None,
                                far_edge=list(map(str,far_edge)) if far_edge is not None else None)
    verdict = 'UNPROVEN'
    if target.coords is None:
        reason = 'TARGET_SCALE_UNPROVEN'
    elif votes['NEAR'] and votes['FAR']:
        reason = 'CROSS_MONTH_CONFLICT'
    elif votes['NEAR'] or votes['FAR']:
        verdict = 'NEAR' if votes['NEAR'] else 'FAR'
        reason = 'CERTIFIED_MONTH_SUPPORT'
    elif any(m['status']=='TWO_CLASS_ORDERED' for m in months.values()):
        reason = 'OUTSIDE_SUPPORTED_ANCHORS'
    elif groups:
        reason = 'NO_ORDERED_TWO_CLASS_MONTH'
    else:
        reason = 'NO_ELIGIBLE_ANCHOR'
    return dict(verdict=verdict,reason=reason,months=months,votes=votes,donors=[_anchor_row(x) for x in anchors])


def _check_plan():
    raw = (percentile.ROOT/'docs/research/subing-adaptive-anchor67.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')


def market(output=OUTPUT):
    """Seal the two numeric coordinates without loading any answer archive."""
    _check_plan()
    cross = read(percentile.OUTPUT,CASE63)
    wave = read(excursion.OUTPUT,CASE65)
    require(cross['protocol']==percentile.PLAN and wave['protocol']==excursion.PLAN,'COORDINATE_PROTOCOLS')
    ranks = ceiling.ranks(cross['rows'])
    peaks = {tuple(r['key']):r for r in wave['rows']}
    require(len(cross['rows'])==len(peaks)==len(ranks)==54 and ranks.keys()==peaks.keys(),'COHORT')
    result = []
    for case in cross['rows']:
        key = tuple(case['key'])
        first,second = case['view'],peaks[key]['view']
        ref = ranks[key]
        at,known = AT(key[-2]),AT(first['known_at'])
        require(at<=known==AT(second['known_at']) and AT(first['last_reference'])<at and AT(second['last_reference'])<at and
                case['market']==peaks[key]['market'] and first['target_source']==second['target_source'] and
                first['height']==second['height'] and second['count']==first['count']-1,'PHYSICAL_BINDING')
        result.append(dict(key=key,at=at,known=known,rank=ref['rank'],below=ref['below'],sign=ref['sign'],
                           wave=second['ratio'],market=case['market'],source=first['target_source'],
                           rank_source=first['source'],wave_source=second['source']))
    return store(output,dict(protocol=PLAN,source63=CASE63,source65=CASE65,rows=result))


def _retired(point, lifecycle):
    item = lifecycle[point.contract]
    if item['status']!='CATALOG_CONFIRMED':
        return None
    require((item['symbol'],item['contract'],item['provider'])==(point.key[0],point.contract,'rqdata'),'LIFECYCLE')
    listed,expired = (date.fromisoformat(item[key]) for key in ('listed_date','expired_date'))
    require(listed<=date.fromisoformat(point.key[3])<expired,'LIFECYCLE_WINDOW')
    return datetime.combine(expired,time.min,bounds57.LOCAL)


def _cohort(features, calibration, comparison):
    receipt = {tuple(x['key']):x for x in calibration['cases']}
    scored = {tuple(x['key']):x for x in comparison['cases']}
    anchors = []
    for row in features:
        key = tuple(row['key'])
        a,b = receipt[key],scored[key]
        at,known = AT(row['at']), AT(row['known'])
        clock = AT(a['recorded_at']) if a['recorded_at'] is not None else None
        view = b['view']
        require(a['human']==b['human'] in ('NEAR','FAR') and a['case_ids']==b['case_ids'] and key[3]<='2026-03-31' and
                at<=known and (clock is None or known<clock) and row['source']==view['target_source'] and
                row['wave_source']==view['source'] and row['wave']==view['ratio'],'ANSWER_BINDING')
        coords = (Fraction(row['rank']),Fraction(row['wave'])) if row['rank'] is not None and row['wave'] is not None else None
        require(coords is None or (0<=coords[0]<=1 and coords[1]>=0),'COORDINATE_DOMAIN')
        require(row['sign']==int(Decimal(view['height']).compare(0)),'SIGN')
        point = Point(key,at,known,row['sign'],coords)
        anchors.append(Anchor(point,tuple(a['case_ids']),a['human'],_retired(point,calibration['lifecycle']),
                              clock,a['answer_clock']))
    require(len(anchors)==len(receipt)==len(scored)==54,'ANSWER_COHORT')
    return anchors,scored


def _scores(cases):
    jm15 = [row for row in cases if (row['key'][0],row['key'][2])==('jm','15m')]
    require(len(jm15)==27 and sum(r['human']=='FAR' for r in jm15)==5,'JM15_COHORT')
    groups = {'all':cases,'jm15':jm15}
    tables = {}
    for name,rows in groups.items():
        summary = {}
        for mode in MODES:
            reached = [row for row in rows if row['modes'][mode]['verdict']!='UNPROVEN']
            summary[mode] = dict(geometry=Counter(row['human']+'/'+row['modes'][mode]['verdict'] for row in rows),
                                 reasons=Counter(row['modes'][mode]['reason'] for row in rows),
                                 source_month_status=Counter(x['status'] for row in rows for x in row['modes'][mode]['months'].values()),
                                 historical_benchmarks={m:Counter(row['human']+'/'+row['baseline'][m] for row in reached)
                                                        for m in ('rank59','percentile63','excursion65')})
        tables[name] = summary
    return tables


def review(pin, output=OUTPUT):
    _check_plan()
    sealed = read(output,pin)
    require((sealed['protocol'],sealed['source63'],sealed['source65'])==(PLAN,CASE63,CASE65),'MARKET_SEAL')
    calibration = read(bounds57.OUTPUT,ANSWER57)
    comparison = read(excursion.OUTPUT,ANSWER65)
    require((calibration['protocol'],comparison['protocol'],comparison['case_market'])==
            (bounds57.PLAN,excursion.PLAN,CASE65) and calibration['lifecycle_sha256']==payload_hash(calibration['lifecycle']),
            'CALIBRATION_SEALS')
    anchors,scored = _cohort(sealed['rows'],calibration,comparison)
    rows, receipt_status = [], Counter()
    for anchor in anchors:
        point = anchor.point
        modes = {mode:decide(point,eligible(point,anchors,mode)) for mode in MODES}
        for donor in eligible(point,anchors,'retired_before'):
            when = 'UNPROVEN' if donor.recorded is None else 'LATE' if donor.recorded>=point.at else 'EARLY'
            receipt_status[donor.receipt+'/'+when] += 1
        row = scored[point.key]
        rows.append(dict(key=point.key,case_ids=anchor.ids,human=anchor.label,axis=point.sign,
                         coordinates=list(map(str,point.coords)) if point.coords is not None else None,
                         market_known=point.known,recorded_at=anchor.recorded,answer_clock=anchor.receipt,
                         baseline={name:row[name] for name in ('rank59','percentile63','excursion65')},modes=modes))
    return store(output,dict(protocol=PLAN,market=pin,calibration=ANSWER57,comparison=ANSWER65,rows=rows,
                              receipt_counts=Counter(x.receipt for x in anchors),early_market_receipts=receipt_status,
                              scores=_scores(rows),independent_score=None))


if __name__ == '__main__':
    pin = market()
    print(pin,flush=True)
    print(review(pin.stem),flush=True)

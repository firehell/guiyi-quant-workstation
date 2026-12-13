"""Strictly connected price ranges on the latest three observed JM swing pairs."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from hashlib import sha256
from itertools import combinations

from app.market_data.research_inputs import _wire
from scripts.research import subing_adaptive_range63 as old

box, history, previous, structure = old.box, old.history, old.previous, old.structure
AT, D, WAIT, PENDING, B3 = old.AT, old.D, old.WAIT, old.PENDING, old.B3
SOURCE = '72950346ec2666e44e6f88989c59d10f872904fec056c8ae812905f326f0fe1e'
PLAN = '00aea4d7a481357794d8d4421d3a7f26f48ef9eed9ac649601564f7ec19c28e6'
OUTPUT = box.ROOT/'output/subing-adaptive-64/merge'
WAIT_STATES = frozenset((WAIT,PENDING))


@dataclass(frozen=True)
class Segment:
    lower: D
    upper: D
    first: structure.Pivot
    second: structure.Pivot


@dataclass(frozen=True)
class Range:
    contract: str
    known: datetime
    lower: D
    upper: D
    pivots: tuple[structure.Pivot, ...]
    segments: tuple[Segment, ...]
    overlaps: tuple[tuple[int,int,D,D], ...]


@dataclass(frozen=True)
class State:
    swing: structure.State
    interval: Range | None = None
    side: str | None = None
    closes: tuple[old.earlier.Close, ...] = ()


@dataclass(frozen=True)
class Point:
    end: datetime
    known: datetime
    close: D
    source: str
    owned: bool
    reason: str
    active: Range | None = None
    previous: Range | None = None
    side: str | None = None
    closes: tuple[old.earlier.Close, ...] = ()
    tested_pivots: tuple[structure.Pivot, ...] = ()


def envelope(contract, pivots, known):
    found = old.recent_pivots(pivots)
    if not found:
        return None,'SWING_PREFIX_UNPROVEN'
    previous.require(all(p.at<p.confirmed_at<=known for p in found) and
                     all(a.at<b.at and a.side!=b.side for a,b in zip(found,found[1:])), 'MERGE_PIVOT_CLOCK')
    highs,lows = ([p.price for p in found if p.side==side] for side in ('HIGH','LOW'))
    moves = tuple((a,b) for series in (highs,lows) for a,b in zip(series,series[1:]))
    if all(a<b for a,b in moves) or all(a>b for a,b in moves):
        return None,'COMMON_DIRECTION'
    segments = []
    for first,second in zip(found[::2],found[1::2],strict=True):
        low = first if first.side=='LOW' else second
        high = first if first.side=='HIGH' else second
        if low.price>=high.price:
            return None,'INVALID_SWING_PAIR'
        segments.append(Segment(low.price,high.price,first,second))
    overlaps = []
    for i,j in combinations(range(3),2):
        a,b = segments[i],segments[j]
        lower,upper = max(a.lower,b.lower),min(a.upper,b.upper)
        if lower<upper:
            overlaps.append((i+1,j+1,lower,upper))
    # There are exactly three vertices. Two distinct non-loop edges suffice
    # to connect them without importing an older already-merged hull.
    if len(overlaps)<2:
        return None,'DISCONNECTED_SWING_SEGMENTS'
    return Range(contract,known,min(lows),max(highs),found,tuple(segments),tuple(overlaps)),'MERGED_SWING_EVIDENCE'


def advance(state, row, *, continuous):
    end,known = AT(row['bar_end']),AT(row['confirmed_at'])
    previous.require(end.utcoffset() is not None and end+box.TICK==known<=box.STOP and
                     row['completed'] is True and row['source'] and
                     (state.swing.last_at is None or state.swing.last_at<end), 'MERGE_BAR')
    price = D(row['close'])
    base = Point(end,known,price,row['source'],row['phase']=='OWNED','')
    contract = state.swing.contract
    empty = State(structure.State(contract,last_at=end))
    interval = state.interval
    if row['quality']!='VERIFIED' or not row['factor_ready']:
        return empty,replace(base,reason='EVIDENCE_GAP',previous=interval)
    bar = structure.Bar(end,D(row['high']),D(row['low']),price)
    if not continuous:
        fresh,_ = structure.step(structure.State(contract),bar,contract=contract)
        return State(fresh),replace(base,reason='EVIDENCE_GAP',previous=interval)
    latest,_ = structure.step(state.swing,bar,contract=contract)
    pivots = structure.State(contract,bars=latest.bars,pivots=latest.pivots,last_at=end)
    if interval:
        direction = old.earlier.side(price,interval.lower,interval.upper)
        if state.side and direction!=state.side:
            abandoned = replace(base,side=state.side,closes=state.closes)
            if direction is None:
                return State(pivots,interval),replace(abandoned,reason='RETURN_BEFORE_B3',active=interval)
            return empty,replace(abandoned,reason='OPPOSITE_EDGE_INVALIDATED',previous=interval)
        if direction:
            closes = (*state.closes,old.earlier.Close(end,known,price,row['source']))
            edge = replace(base,side=direction,closes=closes)
            if len(closes)==4:
                return empty,replace(edge,reason=B3,previous=interval)
            return State(pivots,interval,direction,closes),replace(edge,reason=PENDING,active=interval)
    proposed,reason = envelope(contract,pivots.pivots,known)
    if interval and proposed and proposed.pivots==interval.pivots:
        return State(pivots,interval),replace(base,reason='FOLLOWING_SUPPORTED_RANGE',active=interval)
    if proposed and proposed.lower<=price<=proposed.upper:
        return State(pivots,proposed),replace(base,reason='RANGE_REBUILT' if interval else 'RANGE_FORMED',
                                              active=proposed,previous=interval)
    return (empty if interval else State(pivots)),replace(
        base,reason='CLOSE_OUTSIDE_PROPOSED_RANGE' if proposed else reason,previous=interval,
        tested_pivots=old.recent_pivots(pivots.pivots) or pivots.pivots[-6:])


def drive(contract, rows):
    state = State(structure.State(contract))
    epoch = None
    result = []
    for row in rows:
        state,point = advance(state,row,continuous=epoch is None or epoch==row['epoch'])
        epoch = row['epoch']
        result.append(point)
    return result


def following(frame, old_interval, row, stale):
    """Report a verified immediately following 30m close, never undo retirement."""
    if stale or row['phase']!='OWNED' or row['quality']!='VERIFIED' or not row['factor_ready']:
        return None
    previous.require(AT(row['bar_end'])>AT(frame['known']),'MERGE_AFTER_B3_CLOCK')
    close = D(row['close'])
    return dict(end=row['bar_end'], known=row['confirmed_at'], close=close, source=row['source'],
                reentered=D(old_interval['lower'])<=close<=D(old_interval['upper']))


def next_after_retirement(events, raw):
    indices = {name:{row['bar_end']:i for i,row in enumerate(rows)} for name,rows in raw.items()}
    witnesses = []
    for event in events:
        if event['reason']!=B3:
            continue
        contract = event['contract']
        i = indices[contract][event['end']]
        rows = raw[contract]
        later = following(event,event['previous'],rows[i+1],rows[i]['epoch']!=rows[i+1]['epoch']) if i+1<len(rows) else None
        witnesses.append(dict(contract=contract,retired=event['end'],previous=event['previous'],next=later))
    return witnesses


def cases(frozen, raw, points):
    result = {}
    checks = 0
    for name,case in frozen['cases']['points'].items():
        contract,at = case['contract'],AT(case['end'])
        trace = points[contract]
        end, = (i for i,real in enumerate(trace) if real.end==at)
        start = end+1-len(case['visible'])
        previous.require(start>=0 and trace[end].source==case['completed_bar']['source'],'MERGE_CASE_SOURCE')
        for i in range(start,end+1):
            previous.require(drive(contract,raw[contract][:i+1])[-1]==trace[i],'MERGE_CASE_PREFIX')
            checks += 1
        result[name] = dict(contract=contract,end=at,native=case['native'],prior63=case['candidate'],
                            prior_structure=case['prior_structure'],candidate=asdict(trace[end]),
                            visible=[asdict(t) for t in trace[start:end+1]])
    c04 = result['C04']
    preserved = tuple(structure.Pivot(p['side'],D(p['price']),AT(p['at']),AT(p['confirmed_at']))
                      for p in c04['prior63']['tested_pivots'])
    conditional, reason = envelope(c04['contract'],preserved,AT(c04['prior63']['known']))
    return dict(points=result,c01_owner=frozen['cases']['c01_owner'],c04=frozen['cases']['c04_comparison'],
                c04_geometry_only=dict(reason=reason,proof=asdict(conditional) if conditional else None),
                cold=checks)


def report(prepared):
    defined = (box.ROOT/'docs/research/subing-adaptive-merge64.md').read_bytes()
    body,marker,_ = defined.partition('\n## 结果\n'.encode())
    previous.require(marker and sha256(body).hexdigest()==PLAN,'MERGE_PROTOCOL')
    _,physical,seam = prepared
    witnesses = previous._scan(prepared)
    previous.compare_late(witnesses,seam)
    frozen = box.holding.read(old.OUTPUT,SOURCE)
    previous.require((frozen['protocol'],frozen['physical'],frozen['seam'])==
                     (old.PLAN,previous.PHYSICAL,seam.isoformat()),'MERGE_SOURCE')
    before = {AT(r['at']):r for r in frozen['targets']}
    previous.require(len(before)==len(witnesses)==1379 and before.keys()==witnesses.keys(),'MERGE_TARGETS')
    raw = {name:tape.data[box.FREQUENCY] for name,tape in physical.items()}
    points = {name:drive(name,seq) for name,seq in raw.items()}
    clocks = {name:[p.known for p in trace] for name,trace in points.items()}
    cursors = defaultdict(lambda:-1)
    summary,checks,rows = Counter(),defaultdict(list),[]
    changes = []
    for at,market in witnesses.items():
        contract = market['contract']
        old_row = before[at]
        previous.require(all(_wire(value)==old_row[k] for k,value in market.items()),'MERGE_MARKET_LINK')
        cursor = cursors[contract]
        while cursor+1<len(clocks[contract]) and clocks[contract][cursor+1]<at:
            cursor += 1
        cursors[contract] = cursor
        index = box.clock_scope(clocks[contract],at)
        previous.require(index==(cursor if cursor>=0 else None),'MERGE_STREAM_CLOCK')
        point = points[contract][index] if index is not None else None
        kind = old.classify(point,market['close'])
        old_kind = old_row['range63']
        move = ('UNCHANGED_WAIT' if old_kind in WAIT_STATES else 'NEW_WAIT') if kind in WAIT_STATES else (
                'REMOVED_WAIT' if old_kind in WAIT_STATES else 'UNCHANGED_NO_WAIT')
        impact = old_row['baseline']
        summary[at<seam,impact,move] += 1
        if index is not None and point.owned:
            checks[contract].append(index)
            if move in ('NEW_WAIT','REMOVED_WAIT'):
                changes.append((contract,index))
        rows.append(dict(**market,before=old_kind,after=kind,reason=move,baseline=impact,p17=old_row['p17'],
                         prior_63=old_row['range63_30'],prior_64=asdict(point) if point else None))
    probes = set(changes)
    for contract, indices in checks.items():
        probes.update((contract,i) for i in (indices[0],indices[len(indices)//2],indices[-1]))
    for contract,index in sorted(probes):
        previous.require(drive(contract,raw[contract][:index+1])[-1]==points[contract][index],'MERGE_COLD_PREFIX')
    events = [dict(contract=name,**asdict(x)) for name,seq in points.items() for x in seq if x.owned and
              (x.previous or x.reason in ('RANGE_FORMED',PENDING,'RETURN_BEFORE_B3'))]
    events.sort(key=lambda x:(x['end'],x['contract']))
    events = _wire(events)
    return _wire(dict(protocol=PLAN,source=SOURCE,physical=previous.PHYSICAL,seam=seam,targets=rows,
                      events=events,cases=cases(frozen,raw,points),independent_cold=len(probes),
                      retirees_63=next_after_retirement(frozen['events'],raw),
                      retirees_64=next_after_retirement(events,raw),
                      counts=[dict(early=k[0],action=k[1],change=k[2],count=n) for k,n in sorted(summary.items())]))


if __name__=='__main__':
    print(history.base.entry.store(OUTPUT,report(history.prepare())))

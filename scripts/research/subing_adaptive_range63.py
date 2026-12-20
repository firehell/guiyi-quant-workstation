"""Causal overlapping swing envelopes on the opened JM development tape."""

from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from hashlib import sha256

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_recent_structure as structure
from scripts.research import subing_adaptive_recovery62 as earlier

box, previous, history = earlier.box, earlier.previous, earlier.history
AT, D = box.AT, box.D
PLAN = '4abf5a3ae1743dc32f53ae974110122259d46b1f166ba285fb47b314fb761d80'
OUTPUT = box.ROOT/'output/subing-adaptive-63/range'
WAIT = 'WAIT_INSIDE_SWING_RANGE'
PENDING = 'WAIT_B0_B2'
B3 = 'RETIRED_ON_B3'


@dataclass(frozen=True)
class Range:
    contract: str
    known: datetime
    lower: D
    upper: D
    common_lower: D
    common_upper: D
    pivots: tuple[structure.Pivot, ...]


@dataclass(frozen=True)
class State:
    swing: structure.State
    interval: Range | None = None
    side: str | None = None
    closes: tuple[earlier.Close, ...] = ()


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
    closes: tuple[earlier.Close, ...] = ()
    tested_pivots: tuple[structure.Pivot, ...] = ()


def recent_pivots(pivots):
    highs = [p for p in pivots if p.side=='HIGH'][-3:]
    lows = [p for p in pivots if p.side=='LOW'][-3:]
    if len(highs)<3 or len(lows)<3:
        return ()
    return tuple(sorted((*highs,*lows),key=lambda p:p.at))


def envelope(contract, pivots, known):
    found = recent_pivots(pivots)
    if not found:
        return None,'SWING_PREFIX_UNPROVEN'
    previous.require(all(p.at<p.confirmed_at<=known for p in found),'PIVOT_CLOCK')
    h,l = ([p.price for p in found if p.side==side] for side in ('HIGH','LOW'))
    shared_low,shared_high = max(l),min(h)
    if shared_low>=shared_high:
        return None,'NO_COMMON_SWING_INTERIOR'
    comparisons = tuple((a,b) for group in (h,l) for a,b in zip(group,group[1:]))
    if all(a<b for a,b in comparisons) or all(a>b for a,b in comparisons):
        return None,'COMMON_DIRECTION'
    return Range(contract,known,min(l),max(h),shared_low,shared_high,found),'SWING_EVIDENCE'


def advance(state, row, *, continuous):
    end,known = AT(row['bar_end']),AT(row['confirmed_at'])
    previous.require(end.utcoffset() is not None and end+box.TICK==known<=box.STOP
                     and row['completed'] is True and row['source'] and
                     (state.swing.last_at is None or state.swing.last_at<end), 'RANGE63_BAR')
    price = D(row['close'])
    base = Point(end,known,price,row['source'],row['phase']=='OWNED','')
    contract = state.swing.contract
    interval = state.interval
    if row['quality']!='VERIFIED' or not row['factor_ready']:
        return State(structure.State(contract,last_at=end)), replace(base,reason='EVIDENCE_GAP',previous=interval)
    bar = structure.Bar(end,D(row['high']),D(row['low']),price)
    if not continuous:
        fresh,_ = structure.step(structure.State(contract),bar,contract=contract)
        return State(fresh),replace(base,reason='EVIDENCE_GAP',previous=interval)
    roots,_ = structure.step(state.swing,bar,contract=contract)
    # Reuse the historical pivot detector and keep this experiment's interval
    # lifecycle independent from the old envelope returned by that detector.
    roots = structure.State(contract,bars=roots.bars,pivots=roots.pivots,last_at=roots.last_at)
    fresh = State(roots)
    if interval:
        side = earlier.side(price,interval.lower,interval.upper)
        candle = earlier.Close(end,known,price,row['source'])
        if state.side is not None:
            if side is None:
                return State(roots,interval), replace(base,reason='RETURN_BEFORE_B3',active=interval,
                                                       side=state.side,closes=state.closes)
            if side!=state.side:
                return State(structure.State(contract,last_at=end)), replace(base,reason='OPPOSITE_EDGE_INVALIDATED',
                                                      previous=interval,side=state.side,closes=state.closes)
        if side:
            closes = (*state.closes,candle)
            if len(closes)==4:
                return State(structure.State(contract,last_at=end)), replace(base,reason=B3,previous=interval,
                                                                             side=side,closes=closes)
            return State(roots,interval,side,closes), replace(base,reason=PENDING,active=interval,
                                                              side=side,closes=closes)
    proposed,reason = envelope(contract,roots.pivots,known)
    if interval and proposed and proposed.pivots==interval.pivots:
        return State(roots,interval),replace(base,reason='FOLLOWING_SUPPORTED_RANGE',active=interval)
    if proposed and proposed.lower<=price<=proposed.upper:
        return State(roots,proposed),replace(base,reason='RANGE_REBUILT' if interval else 'RANGE_FORMED',
                                             active=proposed,previous=interval)
    if interval:
        fresh = State(structure.State(contract,last_at=end))
    return fresh,replace(base,reason='CLOSE_OUTSIDE_PROPOSED_RANGE' if proposed else reason,previous=interval,
                         tested_pivots=recent_pivots(roots.pivots))


def drive(contract, rows):
    state = State(structure.State(contract))
    epoch = None
    result = []
    for row in rows:
        state,point = advance(state,row,continuous=epoch is None or row['epoch']==epoch)
        epoch = row['epoch']
        result.append(point)
    return result


def classify(point, price):
    if point is None or not point.owned:
        return 'NO_OWNED_30M_WITNESS'
    if point.reason==PENDING:
        return PENDING
    if point.active is not None:
        return WAIT if point.active.lower<=price<=point.active.upper else 'SIGNAL_CLOSE_OUTSIDE_SWING_RANGE'
    return point.reason


def legacy_swings(contract, bars):
    state = structure.State(contract)
    epoch = None
    for row in bars:
        if epoch is not None and epoch!=row['epoch']:
            state = structure.State(contract)
        epoch = row['epoch']
        bar = structure.Bar(AT(row['bar_end']),D(row['high']),D(row['low']),D(row['close']))
        state,point = structure.step(state,bar,contract=contract,valid=row['quality']=='VERIFIED' and row['factor_ready'])
    return point


def cases(raw, legacy, points):
    # These four clocks are confirmed anchors in the written owner calibration.
    # The mixed card export also contains a later case and is never opened here.
    cases = dict(C01=('JM2501','2024-11-20T03:30:00+00:00',64),
                 C04=('JM2601','2025-09-11T02:15:00+00:00',64),
                 B8_RANGE=('JM2605','2026-01-15T03:00:00+00:00',8),
                 B8_EXIT=('JM2605','2026-01-15T03:30:00+00:00',8),
                 B9_TOP=('JM2605','2025-12-22T15:00:00+00:00',8),
                 B9_CROSS=('JM2605','2025-12-23T03:00:00+00:00',8))
    prior = earlier.read_cases({k:(v,legacy[k]) for k,v in raw.items()})
    evidence = {}
    for name,(contract,clock,count) in cases.items():
        at = AT(clock)
        trace = points[contract]
        end, = (i for i,x in enumerate(trace) if x.end==at)
        start = end+1-count
        previous.require(start>=0,'CASE_SCOPE')
        for i in range(start,end+1):
            previous.require(drive(contract,raw[contract][:i+1])[-1]==trace[i],'CASE_COLD_PREFIX')
        evidence[name] = dict(contract=contract,end=at,native=box.describe(legacy[contract][end]),
                              candidate=asdict(trace[end]),completed_bar=raw[contract][end],
                              prior_structure=legacy_swings(contract,raw[contract][:end+1]),
                              visible=[asdict(x) for x in trace[start:end+1]])
    b8, breach = evidence['B8_RANGE'],evidence['B8_EXIT']
    native = b8['native']['current_box']
    previous.require((native['lower'],native['upper'],native['revision'],breach['native']['close'])==
                     (D('1180'),D('1222'),1,D('1173.5')),'B8_CALIBRATION')
    return dict(points=evidence,c01_owner=prior['c01']['answer'],
                c04_comparison={k:prior['c04'][k] for k in
                                ('closes','owner_case_upper_approx','example_narrow_upper','latest')})


def report(prepared):
    defined = (box.ROOT/'docs/research/subing-adaptive-range63.md').read_bytes()
    body,marker,_ = defined.partition('\n## 结果\n'.encode())
    previous.require(marker and sha256(body).hexdigest()==PLAN,'RANGE63_PROTOCOL')
    ex,physical,seam = prepared
    witnesses = previous._scan(prepared)
    previous.compare_late(witnesses,seam)
    raw = {name:tape.data[box.FREQUENCY] for name,tape in physical.items()}
    legacy = {name:box.replay_native(name,rows) for name,rows in raw.items()}
    points = {name:drive(name,rows) for name,rows in raw.items()}
    known = {name:[p.known for p in trace] for name,trace in points.items()}
    archive = box.holding.read(history.OUTPUT/'accounts',earlier.RANK_BASE)
    previous.require((archive['protocol'],archive['arm'],archive['costs'],archive['terms'])==
                     (history.PLAN,'rank59','base',ex.sources['snapshot']),'RANGE63_ACTION_SOURCE')
    actions = {AT(x['at']):x for x in archive['signal_decisions']}
    previous.require(actions.keys()==witnesses.keys(),'RANGE63_SIGNALS')
    directions,targets,checks = Counter(),[],{}
    for at,row in witnesses.items():
        contract = row['contract']
        action = actions[at]
        index = box.clock_scope(known[contract],at)
        point = points[contract][index] if index is not None else None
        kind = classify(point,row['close'])
        previous.require((action['contract'],action['side'],action['source'])==
                         (contract,row['side'],row['source']),'RANGE63_SIGNAL_LINK')
        directions[at<seam,action['action'],kind] += 1
        targets.append(dict(**row,range63=kind,range63_30=asdict(point) if point else None,
                            baseline=action['action'],p17=action['range_reason']))
        if point and point.owned and kind in (WAIT,PENDING):
            checks.setdefault(contract,[]).append(index)
    check_count = 0
    for contract,indices in checks.items():
        for i in sorted({indices[0],indices[len(indices)//2],indices[-1]}):
            previous.require(drive(contract,raw[contract][:i+1])[-1]==points[contract][i],'RANGE63_TARGET_PREFIX')
            check_count += 1
    events = [dict(contract=name,**asdict(x)) for name,trace in points.items() for x in trace if x.owned and
              (x.previous or x.reason in ('RANGE_FORMED',PENDING,'RETURN_BEFORE_B3'))]
    events.sort(key=lambda x:(x['end'],x['contract']))
    case_evidence = cases(raw,legacy,points)
    return _wire(dict(protocol=PLAN,source=earlier.RANK_BASE,physical=previous.PHYSICAL,preceding_box=previous.SOURCE,
                      seam=seam,events=events,cases=case_evidence,targets=targets,independent_cold=check_count,
                      counts=[dict(early=k[0],action=k[1],status=k[2],count=n) for k,n in sorted(directions.items())]))


if __name__=='__main__':
    print(history.base.entry.store(OUTPUT,report(history.prepare())))

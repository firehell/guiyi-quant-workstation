"""Carry only unused, verified pivots across a semantic termination of a box."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_merge64 as merge

box, history, previous, structure = merge.box, merge.history, merge.previous, merge.structure
AT, D = merge.AT, merge.D
SOURCE = '5ac3b56b51911c4eba837d30d1e5d09ef7020e328855bea7fd9528b6704db790'
PLAN = '7ede4139bf3b370413e6619c25c9cd9e86587e91284fec293c93b2c03d047425'


@dataclass(frozen=True)
class Carry:
    retired_id: str
    at: datetime
    last_used_center: datetime
    unused: tuple[structure.Pivot, ...]
    left_context: tuple[datetime, ...]


@dataclass(frozen=True)
class State:
    core: merge.State
    carry: Carry | None = None


def identity(interval):
    if interval is None:
        return None
    return payload_hash((interval.contract,interval.known,tuple(asdict(p) for p in interval.pivots)))


def after_termination(swing, row, point, inherited):
    end = point.end
    previous.require(point.previous is not None and point.active is None and
                     point.reason!='EVIDENCE_GAP', 'RETIREMENT_CONTEXT')
    latest,_ = structure.step(swing,structure.Bar(end,D(row['high']),D(row['low']),D(row['close'])),
                              contract=swing.contract)
    consumed = max(p.at for p in point.previous.pivots)
    if inherited:
        previous.require(consumed>inherited.last_used_center,'OLD_PIVOT_REUSED')
    unused = tuple(p for p in latest.pivots if p.at>consumed)
    context = latest.bars[-4:]
    kept = structure.State(swing.contract,bars=context,pivots=unused,last_at=end)
    carry = Carry(identity(point.previous),point.known,consumed,unused,tuple(b.at for b in context))
    previous.require(all(p.at<p.confirmed_at<=end for p in unused),'UNCONFIRMED_CARRY')
    return State(merge.State(kept),carry)


def advance(state, row, *, continuous):
    core,point = merge.advance(state.core,row,continuous=continuous)
    if point.reason=='EVIDENCE_GAP':
        return State(core),point
    if point.previous is not None and point.active is None:
        return after_termination(state.core.swing,row,point,state.carry),point
    inherited = state.carry
    if inherited:
        previous.require(all(p.at>inherited.last_used_center for p in core.swing.pivots),'REUSED_PIVOT')
        if point.active:
            previous.require(point.active.known>inherited.at and identity(point.active)!=inherited.retired_id
                             and all(p.at>inherited.last_used_center for p in point.active.pivots), 'REVIVED_RANGE')
    return State(core,inherited),point


def drive(contract, bars):
    state = State(merge.State(structure.State(contract)))
    epoch = None
    trace = []
    for row in bars:
        state,point = advance(state,row,continuous=epoch is None or epoch==row['epoch'])
        trace.append((point,state.carry))
        epoch = row['epoch']
    return trace


def describe(point, carry):
    return dict(**asdict(point),range_id=identity(point.active),prior_range_id=identity(point.previous),
                carry=asdict(carry) if carry else None)


def review_cases(frozen, bars, traces):
    result = {}
    replayed = 0
    for name,case in frozen['cases']['points'].items():
        contract,at = case['contract'],AT(case['end'])
        trace = traces[contract]
        end, = (i for i,(p,_) in enumerate(trace) if p.end==at)
        start = end+1-len(case['visible'])
        previous.require(start>=0 and trace[end][0].source==case['candidate']['source'],'PIVOT_CASE_SOURCE')
        for i in range(start,end+1):
            previous.require(drive(contract,bars[contract][:i+1])[-1]==trace[i],'PIVOT_CASE_PREFIX')
            replayed += 1
        result[name] = dict(contract=contract,end=at,before=case['candidate'],after=describe(*trace[end]),
                            native=case['native'],visible=[describe(*p) for p in trace[start:end+1]])
    return dict(cases=result,owner_c04=frozen['cases']['c04'],owner_c01=frozen['cases']['c01_owner'],
                independent_cold=replayed)


def report(prepared):
    docs = (box.ROOT/'docs/research/subing-adaptive-pivot65.md').read_bytes()
    head,marker,_ = docs.partition('\n## 结果\n'.encode())
    previous.require(marker and sha256(head).hexdigest()==PLAN,'PIVOT_PROTOCOL')
    _,physical,seam = prepared
    witnesses = previous._scan(prepared)
    previous.compare_late(witnesses,seam)
    frozen = box.holding.read(merge.OUTPUT,SOURCE)
    previous.require((frozen['protocol'],frozen['physical'],frozen['seam'])==
                     (merge.PLAN,previous.PHYSICAL,seam.isoformat()),'PIVOT_REFERENCE')
    before = {AT(row['at']):row for row in frozen['targets']}
    previous.require(len(before)==len(witnesses)==1379 and before.keys()==witnesses.keys(),'PIVOT_TARGETS')
    bars = {name:tape.data[box.FREQUENCY] for name,tape in physical.items()}
    traces = {name:drive(name,seq) for name,seq in bars.items()}
    times = {name:[point.known for point,_ in seq] for name,seq in traces.items()}
    cursors = defaultdict(lambda:-1)
    checks,targets,counts = set(),[],Counter()
    for at,witness in witnesses.items():
        old = before[at]
        previous.require(all(_wire(value)==old[k] for k,value in witness.items()),'PIVOT_MARKET_LINK')
        name = witness['contract']
        cursor = cursors[name]
        while cursor+1<len(times[name]) and times[name][cursor+1]<at:
            cursor += 1
        cursors[name] = cursor
        index = box.clock_scope(times[name],at)
        previous.require(index==(cursor if cursor>=0 else None),'PIVOT_STREAM_CLOCK')
        point,carry = traces[name][index] if index is not None else (None,None)
        before_status = old['after']
        status = merge.old.classify(point,witness['close'])
        was_wait,wait = before_status in merge.WAIT_STATES,status in merge.WAIT_STATES
        transition = ('KEEP_WAIT' if was_wait else 'NEW_WAIT') if wait else (
                     'REMOVED_WAIT' if was_wait else 'KEEP_NO_WAIT')
        old_point = old['prior_64']
        old_range = old_point['active'] if old_point else None
        current_range = point.active if point else None
        changed_formation = _wire(asdict(current_range) if current_range else None)!=old_range
        if index is not None and (was_wait!=wait or changed_formation):
            checks.add((name,index))
        counts[at<seam,transition,old['baseline']] += 1
        targets.append(dict(**witness,before=before_status,after=status,movement=transition,
                            formation_differs=changed_formation,baseline=old['baseline'],p17=old['p17'],
                            prior_64=old_point,prior_65=describe(point,carry) if point else None))
    for name,index in sorted(checks):
        previous.require(drive(name,bars[name][:index+1])[-1]==traces[name][index],'PIVOT_TARGET_PREFIX')
    events = [dict(contract=name,**describe(point,carry)) for name,seq in traces.items() for point,carry in seq
              if point.owned and (point.previous or point.reason in ('RANGE_FORMED',merge.PENDING,'RETURN_BEFORE_B3'))]
    events.sort(key=lambda r:(r['end'],r['contract']))
    return _wire(dict(protocol=PLAN,source=SOURCE,physical=previous.PHYSICAL,seam=seam,
                      targets=targets,independent_cold=len(checks),cases=review_cases(frozen,bars,traces),
                      events=events,counts=[dict(early=k[0],movement=k[1],action=k[2],count=n)
                                            for k,n in sorted(counts.items())]))


if __name__=='__main__':
    result = report(history.prepare())
    print(payload_hash(result),result['counts'])

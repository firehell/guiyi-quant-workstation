"""Require two observed EMA21 crossing directions before using the 65B box."""

from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_pivot65 as pivot

box, history, previous, merge = pivot.box, pivot.history, pivot.previous, pivot.merge
AT, D = pivot.AT, pivot.D
PLAN = 'ceb53bd2f07d86c778445f0bdea18eadaf5bde59e5774253b603ddeb3479987f'
SOURCE = 'a0f9e0b7ae2f8c6507e198ef8965772686bf1a86b6c7f67f123e801c8d9a9bc8'
RANGE_WAIT = 'WAIT_EMA_ROUND_TRIP_IN_BOX'
BREAK_WAIT = 'WAIT_B0_B2_FROM_PROVEN_BOX'
WAITS = frozenset((RANGE_WAIT,BREAK_WAIT))


@dataclass(frozen=True)
class Line:
    end: datetime
    known: datetime
    source: str
    close: D
    ema: D | None
    epoch: int
    valid: bool

    @classmethod
    def read(cls, raw):
        end,known = AT(raw['bar_end']),AT(raw['confirmed_at'])
        previous.require(end.utcoffset() is not None and known==end+box.TICK<=box.STOP
                         and raw['completed'] is True and raw['source'],'USE66_CLOCK')
        ema = D(raw['ema']) if raw['ema'] is not None else None
        valid = (raw['quality']=='VERIFIED' and raw['factor_ready'] and
                 ema is not None and ema.is_finite() and ema>0)
        return cls(end,known,raw['source'],D(raw['close']),ema,raw['epoch'],valid)


def crossings(lines, lower, upper):
    """Return actual strict flips; zero does not supply a side."""
    if not lines or any(not x.valid or x.epoch!=lines[0].epoch for x in lines):
        return None
    moves, last, last_sign = [],None,None
    for line in lines:
        if not lower<=line.close<=upper:
            last = last_sign = None
            continue
        diff = line.close-line.ema
        if not diff:
            continue
        positive = diff>0
        if last is not None and positive!=last_sign:
            moves.append(dict(direction='UP' if positive else 'DOWN', before=asdict(last), after=asdict(line)))
        last,last_sign = line,positive
    return moves


class Context:
    def __init__(self, rows, trace):
        self.lines = tuple(Line.read(r) for r in rows)
        self.points = tuple(p for p,_ in trace)
        previous.require(len(self.lines)==len(self.points) and all(
            (p.end,p.known,p.source)==(r.end,r.known,r.source) for p,r in zip(self.points,self.lines,strict=True)),
            'USE66_TRACE_IDENTITY')
        self.ends = [line.end for line in self.lines]
        self.known = [line.known for line in self.lines]
        previous.require(self.ends==sorted(set(self.ends)),'USE66_TRACE_ORDER')
        self.cache = {}

    def support(self, interval, index):
        key = interval,index
        if key in self.cache:
            return self.cache[key]
        root = min(p.at for p in interval.pivots)
        start = bisect_left(self.ends,root)
        finish = self.lines[index]
        previous.require(start<=index and self.ends[start]==root and interval.known<=finish.known and
                         all(p.confirmed_at<interval.known for p in interval.pivots),'USE66_BOX_PREFIX')
        moves = crossings(self.lines[start:index+1],interval.lower,interval.upper)
        directions = Counter(move['direction'] for move in moves or ())
        outcome = dict(range_id=pivot.identity(interval),start=root,end=finish.end,
                       known_at=finish.known,box_known_at=interval.known,source=finish.source,
                       evaluated=index+1-start,covered=moves is not None,counts=dict(directions),
                       first={k:next(x for x in moves if x['direction']==k) for k in directions},
                       dual=bool(directions['UP'] and directions['DOWN']))
        self.cache[key] = outcome
        return outcome

    def view(self, index, price):
        point = self.points[index] if index is not None else None
        source = merge.old.classify(point,price)
        result = dict(before=source,after=source,at=point.end if point else None,
                      known=point.known if point else None,range_id=None,support=None)
        if source not in merge.WAIT_STATES:
            return result
        interval = point.active
        support_index = index
        pending = source==merge.PENDING
        if pending:
            b0 = point.closes[0]
            support_index = bisect_left(self.ends,b0.end)-1
            previous.require(support_index>=0 and self.points[support_index].active==interval
                             and self.known[support_index]<b0.end,'USE66_PENDING_PREIMAGE')
        support = self.support(interval,support_index)
        if support['dual']:
            label = BREAK_WAIT if pending else RANGE_WAIT
        elif not support['covered']:
            label = 'EMA_PREFIX_UNPROVEN'
        else:
            label = 'BREAK_BOX_BACKGROUND' if pending else 'BOX_BACKGROUND'
        return dict(result,after=label,range_id=pivot.identity(interval),support=support)


def closures(contract, raw, ctx):
    """Terminal comparisons are observations, independent of future opening decisions."""
    for i,point in enumerate(ctx.points):
        if not point.owned or point.reason not in (merge.B3,'RETURN_BEFORE_B3'):
            continue
        b0 = point.closes[0].end
        before = ctx.view(i-1,point.close)
        completed = ctx.view(i,point.close)
        previous.require(ctx.known[i-1]<point.end<ctx.known[i] and before['before']==merge.PENDING,
                         'USE66_COMPLETION_ORDER')
        next_point = None
        if i+1<len(raw) and raw[i]['epoch']==raw[i+1]['epoch'] and ctx.lines[i+1].valid and ctx.points[i+1].owned:
            future = ctx.points[i+1]
            interval = point.previous or point.active
            next_point = dict(close=future.close,end=future.end,known_at=future.known,
                              inside_retired_bounds=interval.lower<=future.close<=interval.upper)
        yield dict(contract=contract,end=point.end,b0=b0,reason=point.reason,before=before,
                   completed=completed,closes=tuple(asdict(x) for x in point.closes),next=next_point)


def review_cases(reference, contexts):
    holding = dict(C01='FLAT_WAIT',C04='HOLD_PAUSE_ADDS_KEEP_PROTECTION',B8_RANGE='KNOWN_EXIT_REFERENCE',
                   B8_EXIT='EXISTING_EXIT_INDEPENDENT',B9_TOP='OBSERVE_DIVERGENCE',B9_CROSS='EXISTING_REDUCE_INDEPENDENT')
    result = {}
    for name,r in reference['cases']['cases'].items():
        ctx = contexts[r['contract']]
        at = AT(r['end'])
        index = bisect_left(ctx.ends,at)
        previous.require(ctx.ends[index]==at and ctx.points[index].source==r['after']['source'],'USE66_CASE')
        current = ctx.lines[index]
        strict = box.clock_scope(ctx.known,at)
        completed = box.clock_scope(ctx.known,current.known+box.TICK)
        previous.require(strict==index-1 and completed==index,'USE66_CASE_CLOCK')
        result[name] = dict(contract=r['contract'],at=at,completed_at=current.known,
                            price=current.close,ema=current.ema,holding=holding[name],
                            strict=ctx.view(strict,current.close),completed=ctx.view(completed,current.close),
                            bounds_strict=asdict(ctx.points[strict].active) if ctx.points[strict].active else None,
                            bounds_completed=asdict(ctx.points[completed].active) if ctx.points[completed].active else None,
                            prior_reference=r['native'])
    return result


def report(prepared):
    raw = (box.ROOT/'docs/research/subing-adaptive-use66.md').read_bytes()
    fixed,marker,_ = raw.partition('\n## 结果\n'.encode())
    previous.require(marker and sha256(fixed).hexdigest()==PLAN,'USE66_PROTOCOL')
    _,physical,seam = prepared
    reference = pivot.report(prepared)
    previous.require(payload_hash(reference)==SOURCE and len(reference['targets'])==1379,'USE66_REFERENCE')
    market = {name:tape.data[box.FREQUENCY] for name,tape in physical.items()}
    traces = {n:pivot.drive(n,bars) for n,bars in market.items()}
    contexts = {n:Context(bars,traces[n]) for n,bars in market.items()}
    checks = defaultdict(list)
    count, baseline, joint = Counter(),Counter(),Counter()
    targets = []
    for r in reference['targets']:
        ctx = contexts[r['contract']]
        at = AT(r['at'])
        i = box.clock_scope(ctx.known,at)
        aligned = ctx.points[i] if i is not None else None
        previous.require(i is None or (ctx.known[i]<at and aligned.source==r['prior_65']['source']
                         and pivot.identity(aligned.active)==r['prior_65']['range_id']),'USE66_TARGET_CLOCK')
        price = D(r['close'])
        result = ctx.view(i,price)
        previous.require(result['before']==r['after'],'USE66_PRIOR_ACTION')
        keep = result['after'] in WAITS
        was_wait = r['after'] in merge.WAIT_STATES
        native_wait = r['verdict']==box.WAIT
        previous.require(not keep or was_wait,'USE66_ONLY_RESTRICT')
        stage = 'WAIT_KEPT' if keep else 'WAIT_TO_BACKGROUND' if was_wait else 'UNCHANGED_NONWAIT'
        early = at<seam
        count[early,stage] += 1
        baseline[early,stage,r['baseline']] += 1
        joint[keep,native_wait] += 1
        if i is not None and was_wait:
            checks[r['contract']].append((i,price))
        targets.append(dict(contract=r['contract'],at=at,price=price,side=r['side'],original=r['baseline'],
                            stage=stage,p17=r['p17'],native_wait=native_wait,view=result))
    cold = 0
    for name, checks_at in checks.items():
        for i,price in (checks_at[0],checks_at[len(checks_at)//2],checks_at[-1]):
            prefix = market[name][:i+1]
            recomputed = Context(prefix,pivot.drive(name,prefix))
            previous.require(recomputed.view(i,price)==contexts[name].view(i,price),'USE66_COLD_PREFIX')
            cold += 1
    transitions = sorted((x for name,ctx in contexts.items() for x in closures(name,market[name],ctx)),
                         key=lambda r:(r['end'],r['contract']))
    return _wire(dict(protocol=PLAN,source=SOURCE,targets=targets,cases=review_cases(reference,contexts),
                      transitions=transitions,cold=cold,
                      market=[dict(early=k[0],stage=k[1],count=v) for k,v in sorted(count.items())],
                      baseline=[dict(early=k[0],stage=k[1],action=k[2],count=v) for k,v in sorted(baseline.items())],
                      native=[dict(wait=k[0],native=k[1],count=v) for k,v in sorted(joint.items())]))


if __name__=='__main__':
    result = report(history.prepare(market_only=True))
    print(payload_hash(result),result['market'],result['baseline'])

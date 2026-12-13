"""Keep the user's close-only B0–B3 evidence separate from v2 and P7."""

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_box61 as previous
from scripts.research import subing_adaptive_streak57 as streak

box, history = previous.box, previous.history
AT, D = box.AT, box.D
PLAN = 'ca75fd314e2689eff3a2c55afad236f14dba585d0de721d0f551b00a3b550e56'
RANK_BASE = '6f69a8264f03b2ae4447985f6b381ade958e53630a132cb74f190fa0c3a28ce0'
PENDING = 'B0_B2_WAIT'
READY = 'B3_REVIEW_FRESH_SIGNAL'


@dataclass(frozen=True)
class Close:
    end: datetime
    known: datetime
    close: D
    source: str


@dataclass(frozen=True)
class Chain:
    box: box.subing_range.Box
    side: str
    seed: Close
    sequence: tuple[Close, ...]

    @property
    def ready(self):
        return len(self.sequence)==4


@dataclass(frozen=True)
class Step:
    kind: str
    known: datetime
    chain: Chain | None = None


def side(close, lower, upper):
    if close > upper:
        return 'LONG'
    if close < lower:
        return 'SHORT'
    return None


def supported(frame):
    return frame is not None and box.evaluate_box(frame,frame.close)==box.WAIT


def advance(chain, prior, frame, *, continuous):
    """Expose current evidence and the next state without rewriting previous steps."""
    candle = Close(frame.end,frame.known,frame.close,frame.source)
    if not continuous or not frame.owned:
        return None, Step('COVERAGE_OR_OWNERSHIP_RESET',frame.known,chain)
    previous.require(prior is None or prior.known<frame.end, 'RECOVERY_CLOCK')
    if chain is not None:
        if chain.ready and supported(frame) and frame.current_box.box_id!=chain.box.box_id:
            return None, Step('NEW_CONFIRMED_BOX',frame.known,chain)
        direction = side(frame.close,chain.box.lower,chain.box.upper)
        if direction!=chain.side:
            kind = 'POST_B3_RETURN_UNPROVEN' if chain.ready else 'C04_CHAIN_FAILED'
            return None, Step(kind,frame.known,chain)
        if chain.ready:
            return chain, Step('C04_ALREADY_CONFIRMED',frame.known,chain)
        sequence = (*chain.sequence,candle)
        latest = Chain(chain.box,chain.side,chain.seed,sequence)
        return latest, Step('C04_B3_CONFIRMED' if latest.ready else PENDING,frame.known,latest)
    if supported(prior):
        seed = prior.current_box
        direction = side(frame.close,seed.lower,seed.upper)
        if direction:
            origin = Close(prior.end,prior.known,prior.close,prior.source)
            latest = Chain(seed,direction,origin,(candle,))
            return latest, Step(PENDING,frame.known,latest)
    return None, Step('NO_ACTIVE_C04_CHAIN',frame.known)


def drive(raw, frames):
    state = last = epoch = None
    outputs = []
    for row, frame in zip(raw,frames,strict=True):
        same_epoch = epoch is None or epoch==row['epoch']
        current_good = row['quality']=='VERIFIED' and row['factor_ready']
        state, point = advance(state,last,frame,continuous=bool(same_epoch and current_good))
        outputs.append(point)
        last = frame if current_good else None
        epoch = row['epoch']
    return outputs


def classify(row, point, technical):
    if row['verdict']==box.WAIT:
        return 'WAIT_CONFIRMED_BOX'
    if point and point.kind==PENDING:
        return 'WAIT_C04_B0_B2'
    if point and point.kind in ('C04_B3_CONFIRMED','C04_ALREADY_CONFIRMED'):
        chain = point.chain
        if side(row['close'],chain.box.lower,chain.box.upper)!=chain.side:
            return 'POST_B3_TARGET_CLOSE_BACK_OR_OTHER_SIDE'
        if row['side']!=chain.side:
            return 'POST_B3_OPPOSITE_CROSS'
        if not technical['action'].startswith('OPEN_'):
            return 'POST_B3_INDEPENDENT_TECHNICAL_SIGNAL_UNPROVEN'
        previous.require(technical['range_reason']=='P17_RANGE_EXIT_CONFIRMED','RECOVERY_P17')
        return READY
    if point and point.kind in ('C04_CHAIN_FAILED','POST_B3_RETURN_UNPROVEN'):
        return point.kind
    if row['prior_30'] and row['prior_30']['retired']:
        return 'NATIVE_RETIREMENT_C04_UNPROVEN'
    return 'NO_COVERED_R5_CONCLUSION'


def read_cases(traces):
    # Use the C01-only replay and the C04 anchors published in the trading-demands
    # document. The original mixed card export also contains an April case.
    c01 = box.holding.read(box.OUTPUT,previous.SOURCE)['cases']
    _, original = traces['JM2501']
    c01_at = AT(c01['end'])
    end = next(i for i,frame in enumerate(original) if frame.end==c01_at)
    previous.require(c01['contract']=='JM2501' and len(c01['visible'])==64
                     and [_wire(box.describe(f)) for f in original[end-63:end+1]]==c01['visible'], 'C01_VISIBLE')
    contract, at = 'JM2601',AT('2025-09-11T02:15:00+00:00')
    raw, frames = traces[contract]
    clock = {frame.end:i for i,frame in enumerate(frames)}
    index = clock[at]
    visible = raw[index-63:index+1]
    closes = [D(r['close']) for r in visible[-4:]]
    previous.require(len(visible)==64 and closes==list(map(D,('1139','1142.5','1140','1141'))),
                     'C04_OWNER_CASE')
    return dict(c01=c01,c04=dict(contract=contract,at=at,visible_tail=visible[-4:],
                known_box=box.describe(frames[index]),native_track=asdict(drive(raw[:index+1],frames[:index+1])[-1]),
                closes=closes,example_narrow_upper=D('1131.5'),owner_case_upper_approx=D('1150'),
                narrow_would_pass=all(c>D('1131.5') for c in closes),
                owner_case_would_pass=all(c>D('1150') for c in closes),
                owner_source='docs/research/subing-trading-demands.md',
                latest='HOLD_PAUSE_ADDS_KEEP_EXISTING_PROTECTION'))


def read_account(ex):
    account = box.holding.read(history.OUTPUT/'accounts',RANK_BASE)
    previous.require((account['protocol'],account['arm'],account['costs'],account['terms'])==
                     (history.PLAN,'rank59','base',ex.sources['snapshot']), 'ACCOUNT')
    market = streak.Market(ex)
    audit = streak.audit_account(account,market)
    signals = {AT(row['at']):row for row in account['signal_decisions']}
    return signals, audit, market


def p7_completion(row, market):
    minute,_ = market.active[row['at']]
    bar = minute.execution.bar
    session, = (s for s in market.sessions[bar.physical_contract,bar.trading_day] if
                s.start<row['at']<=s.end)
    previous.require((bar.physical_contract,str(bar.trading_day))==(row['contract'],row['trading_day'])
                     and minute.active_rank1,'P7_COMPLETION_IDENTITY')
    at,known = row['at'],row['confirmed_at']
    return dict(session_end=session.end,session_source=session.source_identity,
                eligible_clock=known<=session.end and minute.facts_known_at<at and session.known_at<=at
                and (at-session.start)%timedelta(minutes=15)==timedelta(0))


def report(prepared):
    raw = (box.ROOT/'docs/research/subing-adaptive-recovery62.md').read_bytes()
    fixed, marker, _ = raw.partition('\n## 结果\n'.encode())
    previous.require(marker and sha256(fixed).hexdigest()==PLAN, 'RECOVERY_PLAN')
    ex, physical, seam = prepared
    witnesses = previous._scan(prepared)
    previous.compare_late(witnesses,seam)
    signals,audit,market = read_account(ex)
    previous.require(signals.keys()==witnesses.keys(),'SIGNALS')
    traces, tracks, timeline = {},{},[]
    for contract,tape in physical.items():
        bars = tape.data[box.FREQUENCY]
        frames = box.replay_native(contract,bars)
        steps = drive(bars,frames)
        traces[contract] = bars,frames
        tracks[contract] = [frame.known for frame in frames],steps
        timeline.extend(dict(contract=contract,frame=box.describe(frame),state=asdict(point)) for frame,point in
                        zip(frames,steps,strict=True) if frame.owned and (
                            point.kind in (PENDING,'C04_CHAIN_FAILED','C04_B3_CONFIRMED','POST_B3_RETURN_UNPROVEN',
                                           'NEW_CONFIRMED_BOX') or frame.retired))
    p7 = {AT(x['signal']['at']):x for x in audit['recoveries']}
    targets, probe, recovery_first = [], {}, set()
    for at,r in witnesses.items():
        signal = signals[at]
        previous.require((signal['contract'],signal['side'],signal['source'],AT(signal['confirmed_at']))==
                         (r['contract'],r['side'],r['source'],r['confirmed_at']), 'SIGNAL_LINK')
        clocks, points = tracks[r['contract']]
        index = box.clock_scope(clocks,at)
        step = points[index] if index is not None else None
        kind = classify(r,step,signal)
        if step and kind!='NO_COVERED_R5_CONCLUSION':
            probe.setdefault(r['contract'],[]).append(index)
        actual = p7.get(at)
        completion = p7_completion(r,market)
        previous.require(not actual or completion['eligible_clock'],'P7_CLOCK')
        first = False
        if kind==READY:
            chain_key = r['contract'],step.chain.sequence[0].known
            first = chain_key not in recovery_first
            recovery_first.add(chain_key)
        targets.append(dict(**r,r5=kind,state=asdict(step) if step else None,
                            original_action=signal['action'],p17=signal['range_reason'],p7=actual,
                            first_qualified_after_b3=first,p7_completion=completion))
    cold = 0
    for contract, indices in probe.items():
        for index in sorted({min(indices),max(indices)}):
            bars, frames = traces[contract]
            prefix = box.replay_native(contract,bars[:index+1])
            previous.require(prefix[-1]==frames[index] and drive(bars[:index+1],prefix)[-1]==tracks[contract][1][index],
                             'RECOVERY_PREFIX')
            cold += 1
    counts = Counter(r['r5'] for r in targets)
    opens = Counter(r['r5'] for r in targets if r['original_action'].startswith('OPEN_'))
    p7_by_status = Counter(r['r5'] for r in targets if r['p7'])
    return _wire(dict(protocol=PLAN,source=RANK_BASE,seam=seam,targets=targets,timeline=timeline,
                      counts=counts,source_opens=opens,p7=p7_by_status,cold_prefixes=cold,
                      chains_with_qualified_signal=len(recovery_first),
                      cards=read_cases(traces)))


if __name__=='__main__':
    result = report(history.prepare())
    print(payload_hash(result),result['counts'],result['source_opens'],result['p7'])

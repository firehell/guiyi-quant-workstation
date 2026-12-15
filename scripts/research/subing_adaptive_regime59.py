"""Causal R5 evidence on the opened C01 chart and the frozen 806 JM intersections."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire
from guiyi_quant.indicators import subing_range, subing_trend
from scripts.research import subing_adaptive_audit55 as answered
from scripts.research import subing_adaptive_continuous56 as continuous
from scripts.research import subing_adaptive_holding53 as holding
from scripts.research import subing_adaptive_whipsaw58 as whipsaw


w = continuous.w
AT, TICK = continuous.AT, continuous.base.p9.TICK
ROOT = w.f.ROOT
PLAN = 'bbcad6bb346ac3a6271594bcf2cb7a4d031433b4d49552d5f7bddda90dd98c2b'
SOURCE = '212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4'
CARDS = ROOT/'output/subing-demand-review-20261103-final/cards.json'
CARDS_SHA = '9f7e693e4fe05cbc188ed3ce6508b13940f38ecefc5b3f2864e3263194e545b9'
ANSWERS = ROOT/'output/subing-demand-owner-20261103-10e9f571/owner-answers.json'
ANSWERS_SHA = '10e9f571e1680b22c39d7bff4dae246c33362d69fa7baa37bbd4762428154415'
V2_ARCHIVE = ROOT/'output/subing-regime-add-20261103-001/JM2501-environment.json'
V2_SHA = '0cc8c959c546320d4d0a632807e0fb7427dd607254e0d97e4749aeee9fb515a4'
C01 = AT('2024-11-20T03:30:00+00:00')
STOP = AT('2026-03-31T07:00:00.000001+00:00')
WINDOW = subing_range.PROFILES['bounded_confirmed'].window
WAIT = frozenset(('RANGE', 'BREAK_PENDING', 'BREAK_FAILED', 'VOLUME_WAIT', 'VOLUME_UNPROVEN'))


def check(ok, label):
    if not ok:
        raise ValueError('REGIME59_' + label)


def protocol():
    raw = (ROOT/'docs/research/subing-adaptive-regime59.md').read_bytes()
    fixed, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(fixed).hexdigest() == PLAN and WINDOW == 20, 'PROTOCOL')


def wire_json(path, digest):
    raw = path.read_bytes()
    check(sha256(raw).hexdigest() == digest, 'ARCHIVE_DIGEST')
    return json.loads(raw)


@dataclass(frozen=True)
class Bar:
    end: datetime
    known: datetime
    source: str
    epoch: int
    high: D
    low: D
    close: D
    ema: D | None
    volume: D | None
    ready: bool

    @classmethod
    def read(cls, row, *, stop=STOP):
        end, known = AT(row['bar_end']), AT(row['confirmed_at'])
        check(end.utcoffset() is not None and known == end+TICK <= stop and row['completed'] is True and row['source'],
              'BAR_CLOCK')
        hi, lo, close = (D(row[k]) for k in ('high','low','close'))
        ema = D(row['ema']) if row.get('ema') is not None else None
        qty = D(row['volume']) if row.get('volume') is not None else None
        check(all(value.is_finite() for value in (lo,hi,close)) and 0 < lo <= close <= hi
              and (ema is None or ema.is_finite() and ema > 0)
              and (qty is None or qty.is_finite() and qty >= 0), 'PHYSICAL_BAR')
        ready = row['factor_ready'] is True and row['quality'] == 'VERIFIED' and ema is not None
        return cls(end,known,row['source'],row['epoch'],hi,lo,close,ema,qty,ready)


@dataclass(frozen=True)
class Box:
    lower: D
    upper: D
    formed: datetime


@dataclass(frozen=True)
class State:
    samples: tuple[Bar,...] = ()
    box: Box | None = None
    side: str | None = None
    count: int = 0
    b0: datetime | None = None
    age: int = 0
    last: Bar | None = None


def shape(samples):
    displacements = [bar.close-bar.ema for bar in samples]
    signs = [price > 0 for price in displacements if price]
    pairs = tuple(zip(samples,samples[1:]))
    flips = sum(a!=b for a,b in zip(signs,signs[1:]))
    overlaps = sum(min(a.high,b.high)>max(a.low,b.low) for a,b in pairs)
    return flips, overlaps


def step(state, bar):
    check(state.last is None or state.last.known < bar.end, 'NONMONOTONIC_PREFIX')
    if not bar.ready:
        return State(last=bar), {'kind':'UNKNOWN_FACTOR_OR_QUALITY'}
    if state.last is not None and bar.epoch != state.last.epoch:
        state = State()
    samples = (*state.samples, bar)[-WINDOW:]
    current = replace(state,samples=samples,last=bar)
    if not state.box:
        if len(samples)<WINDOW:
            return current, {'kind':'UNKNOWN_PREFIX','n':len(samples)}
        flips, overlaps = shape(samples)
        measured = dict(flips20=flips,overlap20=overlaps)
        if flips<2 or overlaps*2 <= WINDOW-1:
            return current, dict(kind='NO_COMBINED_RANGE_EVIDENCE',**measured)
        box = Box(min(x.low for x in samples),max(x.high for x in samples),bar.known)
        return replace(current,box=box,age=1), dict(kind='RANGE',formed=True,box=asdict(box),age=1,**measured)

    box = state.box
    age = state.age+1
    direction = 'UP' if bar.close>box.upper else 'DOWN' if bar.close<box.lower else None
    details = dict(box=asdict(box),age=age)
    if state.side:
        details.update(break_side=state.side,b0=state.b0)
        if direction != state.side:
            return replace(current,side=None,count=0,b0=None,age=age), dict(kind='BREAK_FAILED',**details)
        count = state.count+1
        if count==4:
            return replace(current,box=None,side=None,count=0,b0=None,age=0), dict(kind='RECOVERY_RECHECK',count=count,**details)
        return replace(current,count=count,age=age), dict(kind='BREAK_PENDING',count=count,**details)
    if direction is None:
        return replace(current,age=age), dict(kind='RANGE',formed=False,**details)
    previous = state.last
    if previous is None or previous.volume is None or bar.volume is None:
        return replace(current,age=age), dict(kind='VOLUME_UNPROVEN',break_side=direction,**details)
    if bar.volume <= previous.volume:
        return replace(current,age=age), dict(kind='VOLUME_WAIT',break_side=direction,volume=bar.volume,
                                             previous_volume=previous.volume,**details)
    return replace(current,side=direction,count=1,b0=bar.known,age=age), dict(
        kind='BREAK_PENDING',break_side=direction,b0=bar.known,count=1,volume=bar.volume,previous_volume=previous.volume,**details)


def scan(bars, initial=State()):
    state = initial
    points = []
    for bar in bars:
        state, point = step(state,bar)
        points.append(point)
    return state, points


def diagnostic(frozen_action, phase):
    if not frozen_action.startswith('OPEN_'):
        return frozen_action
    if phase in WAIT:
        return 'WAIT_R5_RANGE'
    return 'WAIT_R5_MISSING' if phase.startswith('UNKNOWN_') else frozen_action


def checkpoints(bars, points, cutoffs):
    state, first = State(), 0
    for end in sorted(cutoffs):
        state, prefix = scan(bars[first:end+1],state)
        check(prefix[-1] == points[end], 'PREFIX_CHECKPOINT')
        first = end+1


def evidence_inputs():
    index = holding.read(continuous.OUTPUT,SOURCE)
    check((index['protocol'],index['version'],tuple(index['folds']),tuple(index['terms'])) ==
          (continuous.PLAN,continuous.VERSION,tuple(w.FOLDS.values()),tuple(w.TERMS.values()))
          and tuple(w.FOLDS) == tuple(range(2,10)), 'CONTINUOUS_SCOPE')
    feeds = defaultdict(list)
    fold_by_clock = {}
    for number in range(2,10):
        ex, factors = w.prepare(number)
        for key, tape in factors.items():
            feeds[key].append(tape)
        for m in ex.minutes:
            at = m.execution.bar.bar_end
            if m.active_rank1:
                check(at not in fold_by_clock and at+TICK <= STOP, 'FOLD_CLOCK')
                fold_by_clock[at] = number
    physical = {key:continuous.join_contract(tapes) for key,tapes in feeds.items()}
    archive = {row['arm']:holding.read(continuous.OUTPUT/'accounts',row['account']) for row in index['groups']
               if (row['mode'],row['cost']) == ('short','base')}
    check(set(archive) == set(continuous.ARMS) and all(
        (a['arm'],a['mode'],a['costs'],a['protocol']) == (name,'short','base',continuous.PLAN)
        and a['factors'] == {k:tape.identity for k,tape in physical.items()}
        and len(a['signal_decisions']) == 806
        for name,a in archive.items()), 'SIGNAL_ARCHIVE')
    return physical, archive, fold_by_clock


def evaluate_intersections(physical, archive, fold_by_clock):
    signals = {name:{AT(row['at']):row for row in a['signal_decisions']} for name,a in archive.items()}
    by_contract = defaultdict(list)
    targets = signals['ref']
    check(all(rows.keys() == targets.keys() for rows in signals.values()), 'SIGNAL_TIMES')
    for at, row in targets.items():
        by_contract[row['contract']].append(at)
    found, prefix_trials, rechecks = [], 0, 0
    material = {}
    for contract, clocks in by_contract.items():
        tape = physical[contract]
        bars = [Bar.read(row) for row in tape.data['15m']]
        _, points = scan(bars)
        tape_rows = {bar.end:i for i,bar in enumerate(bars)}
        cutoffs = [tape_rows[t] for t in clocks]
        checkpoints(bars,points,cutoffs)
        for i in (cutoffs[0],cutoffs[len(cutoffs)//2],cutoffs[-1]):
            check(scan(bars[:i+1])[1][-1] == points[i], 'COLD_PREFIX')
            prefix_trials += 1
        rechecks += sum(point['kind']=='RECOVERY_RECHECK' and raw['phase']=='OWNED' for point,raw in zip(points,tape.data['15m'],strict=True))
        material[contract] = bars,points,tape_rows
        crosses = {AT(cross['bar_end']):cross for cross in tape.item['crossings']['15m']}
        opening = w.base.entry.Tape(tape.item)
        for index in cutoffs:
            bar, reading = bars[index], points[index]
            at = bar.end
            reference = targets[at]
            raw = tape.data['15m'][index]
            p17 = opening.opening(crosses[at]).reason
            check(raw['phase']=='OWNED' and reference['frequency']=='15m' and reference['source']==bar.source and
                  reference['range_reason']==p17 and AT(reference['confirmed_at'])==bar.known, 'SIGNAL_P17')
            legacy = whipsaw.observe(tape,'15m',at)
            actions = {}
            for name, cohort in signals.items():
                item = cohort[at]
                check((item['contract'],item['side'],item['source'],item['range_reason'],item['confirmed_at']) ==
                      (contract,reference['side'],bar.source,p17,reference['confirmed_at']), 'COHORT_LINK')
                action = item['action']
                actions[name] = dict(before=action, after=diagnostic(action,reading['kind']),
                                     after58='WAIT_WHIPSAW58' if action.startswith('OPEN_') and not legacy['allowed'] else action)
            found.append(dict(contract=contract,at=at,known_at=bar.known,source=bar.source,
                              side=reference['side'],fold=fold_by_clock[at], trading_day=raw['trading_day'],
                              p17=p17,changes58=legacy['changes'],action=actions,**reading))
    check(len(found) == len({row['at'] for row in found}) == 806, 'INTERSECTION_COVERAGE')
    return sorted(found,key=lambda row:row['at']),material,prefix_trials,rechecks


def evaluate_card(physical):
    dataset, responses = wire_json(CARDS,CARDS_SHA), wire_json(ANSWERS,ANSWERS_SHA)
    card, = (row for row in dataset['cards'] if row['id']=='C01')
    check(dataset['dataset_id']==responses['dataset_id'] and (card['contract'],AT(card['at']),len(card['bars'])) ==
          ('JM2501',C01,64) and card['position']['side'] is None and card['position']['quantity']==0, 'C01_SCOPE')
    tape = physical[card['contract']]
    upto = tape.ends['30m'].index(C01)+1
    source  = tape.data['30m'][:upto]
    all_bars = [Bar.read(row) for row in source]
    visible = all_bars[-64:]
    for raw, converted in zip(card['bars'],source[-64:],strict=True):
        check(AT(raw['time'])==AT(converted['bar_end']) and all(D(str(raw[k]))==D(converted[k])
              for k in ('open','high','low','close','ema')), 'C01_PHYSICAL_CHART')
    _, replay = scan(all_bars)
    _, displayed = scan(visible)
    for i in range(1,65):
        check(scan(visible[:i])[1][-1] == displayed[i-1], 'C01_VISIBLE_PREFIX')
    for i in (upto-64,upto-32,upto-1):
        check(scan(all_bars[:i+1])[1][-1] == replay[i], 'C01_CONTRACT_PREFIX')
    last6 = [bar.close-bar.ema for bar in visible[-6:]]
    flips, overlaps = shape(visible)
    archived, = (r['range_factor'] for r in wire_json(V2_ARCHIVE,V2_SHA) if r['frequency']=='30m' and AT(r['time'])==C01)
    check(archived['regime'] == card['facts']['m30']['regime'], 'OLD_V2_CARD')
    old_v2 = replay_v2(card['contract'], source)
    in_v2 = {name:archived[name] for name in ('regime','phase','box','er','chop')}
    check(_wire(old_v2)==in_v2, 'OLD_V2_PHYSICAL_REPLAY')
    return dict(card=card['id'],at=C01,answer=responses['answers']['C01'],original_regime=card['facts']['m30']['regime'],
                archived_v2=in_v2, replayed_v2=old_v2,
                visible_bars=64,visible_ema_changes=flips,visible_overlap=overlaps,changes58=whipsaw.transitions(last6),
                trace=[dict(end=bar.end,known_at=bar.known,source=bar.source,close=bar.close,ema=bar.ema,volume=bar.volume,
                            visible=own,physical=full) for bar,own,full in zip(visible,displayed,replay[-64:],strict=True)])


def replay_v2(contract, source):
    trend = regime = None
    epoch = None
    value = None
    for raw in source:
        at = AT(raw['bar_end'])
        check(at <= C01, 'V2_C01_CUTOFF')
        if epoch != raw['epoch'] or trend is None:
            epoch = raw['epoch']
            trend = subing_trend.initial_state(contract,'30m')
            regime = subing_range.initial_state(contract,'30m')
        if raw['quality'] != 'VERIFIED':
            trend = None
            continue
        high, low, close = (D(raw[k]) for k in ('high','low','close'))
        trend, point = subing_trend.step(trend,contract=contract,frequency='30m',bar_end=at,
                                        high=float(high),low=float(low),close=float(close))
        regime, value = subing_range.step(regime,contract=contract,frequency='30m',bar_end=at,
                                          high=high,low=low,close=close,
                                          atr=D(str(point.atr14)) if point.atr14 is not None else None,
                                          trend_direction=point.direction)
    check(value is not None and value.at == C01, 'V2_C01_ENDPOINT')
    captured = asdict(value)
    return {name:captured[name] for name in ('regime','phase','box','er','chop')}


def action_class(value):
    return 'WAIT' if value.startswith('WAIT_R5_') or value=='WAIT_WHIPSAW58' else answered.actions.action_class(value)


def compare_actions(found, material):
    bound = {row['at']:row for row in found}
    rows, counts = [], defaultdict(Counter)
    for label in answered.cases()['rows']:
        _,contract,frequency,day,at,side = label['key']
        reading = bound[AT(at)]
        check((frequency,contract,day,side) == ('15m',reading['contract'],reading['trading_day'],reading['side']), 'ANSWER_BOUND')
        bars, points, indices = material[contract]
        position = indices[AT(at)]
        check(scan(bars[:position+1])[1][-1] == points[position], 'ANSWER_COLD_PREFIX')
        prediction = {arm:{name:action_class(value) for name,value in actions.items()}
                      for arm,actions in reading['action'].items()}
        for arm, variants in prediction.items():
            for key, action in variants.items():
                check(action is not None, 'ANSWER_PREDICTION')
                counts[arm][key] += action==label['human']
        rows.append(dict(label,phase=reading['kind'],prediction=prediction,p17=reading['p17']))
    check(len(rows)==14, 'ANSWER_COVERAGE')
    return dict(rows=rows,agree=dict(counts))


def report():
    protocol()
    physical, archive, clocks = evidence_inputs()
    points, material, prefix_trials, rechecks = evaluate_intersections(physical,archive,clocks)
    card = evaluate_card(physical)
    labels = compare_actions(points,material)
    statuses = Counter(row['kind'] for row in points)
    joint = Counter((('R5_WAIT' if r['kind'] in WAIT else r['kind']),
                     r['changes58']>=2,r['p17']=='P17_RANGE_EXIT_CONFIRMED') for r in points)
    actual = {arm:dict(source_opens=sum(r['action'][arm]['before'].startswith('OPEN_') for r in points),
                       withheld59=sum(r['action'][arm]['after']!=r['action'][arm]['before'] for r in points),
                       withheld58=sum(r['action'][arm]['after58']!=r['action'][arm]['before'] for r in points),
                       withheld_both=sum(r['action'][arm]['after']!=r['action'][arm]['before'] and
                                         r['action'][arm]['after58']!=r['action'][arm]['before'] for r in points))
              for arm in archive}
    return _wire(dict(protocol=PLAN,source=SOURCE,c01=card,intersections=points,labels=labels,gate_table=actual,
                      statuses=statuses,joint_table=[dict(r5=k[0],whipsaw58=k[1],p17_exit=k[2],count=n) for k,n in sorted(joint.items())],
                      prefix=dict(checkpoints=len(points),cold_checks=prefix_trials+14,c01_visible=64,c01_full=3),
                      all_owned_recoveries=rechecks))


if __name__=='__main__':
    print(json.dumps(report(),ensure_ascii=False,sort_keys=True,separators=(',', ':')))

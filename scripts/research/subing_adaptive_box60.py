"""Read-only evidence from native 30m v2 boxes, observed strictly before 15m intersections."""

from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators import subing_range, subing_trend
from scripts.research import subing_adaptive_account59 as rank59
from scripts.research import subing_adaptive_regime59 as prior


ROOT, AT, TICK, STOP = prior.ROOT, prior.AT, prior.TICK, prior.STOP
continuous, w, holding = prior.continuous, prior.w, prior.holding
OUTPUT = ROOT/'output/subing-adaptive-60/box'
PLAN = 'd7e5d2c7b1ec12a61cc6d383ce3d5fcd60f05b26183cbeb10f1eac0ae18b475a'
RANK = 'dbbcaa7bbb33b0d85d2925fd1753c32b088ade038eab8ab1cd672629dacbc11a'
FREQUENCY = '30m'
PROFILE = 'bounded_confirmed'
ACTIVE = frozenset(('RANGE_ACTIVE','RANGE_EXPANDING'))
WAIT = 'WAIT_NATIVE_CONFIRMED_BOX'
CFG = subing_range.PROFILES[PROFILE]


def check(ok, detail):
    if not ok:
        raise ValueError('BOX60_' + detail)


def protocol():
    raw = (ROOT/'docs/research/subing-adaptive-box60.md').read_bytes()
    body, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(body).hexdigest() == PLAN and subing_range.VERSION == 'subing_dynamic_range_v2', 'PROTOCOL')


@dataclass(frozen=True)
class Observation:
    end: datetime
    known: datetime
    source: str
    trading_day: str
    owned: bool
    close: D
    point: subing_range.Point
    current_box: subing_range.Box | None = None
    retired: bool = False


def replay_native(contract, bars):
    epoch = None
    trend = state = None
    previous = None
    observed = []
    for raw in bars:
        end, known = AT(raw['bar_end']), AT(raw['confirmed_at'])
        check(end.utcoffset() is not None and end+TICK == known <= STOP and raw['completed'] is True and
              raw['source'] and (previous is None or previous < end), 'COMPLETED_PREFIX')
        previous = known
        close = D(raw['close'])
        if raw['quality'] != 'VERIFIED':
            point = subing_range.Point(end,reason='COVERAGE_INVALID')
            trend = state = None
        else:
            next_epoch = raw['epoch']
            if state is None or epoch != next_epoch:
                trend = subing_trend.initial_state(contract,FREQUENCY)
                state = subing_range.initial_state(contract,FREQUENCY,profile=PROFILE)
            epoch = next_epoch
            high,low = D(raw['high']),D(raw['low'])
            trend, tp = subing_trend.step(trend,contract=contract,frequency=FREQUENCY,bar_end=end,
                                        high=float(high),low=float(low),close=float(close))
            state, point = subing_range.step(state,contract=contract,frequency=FREQUENCY,bar_end=end,
                                             high=high,low=low,close=close,
                                             atr=D(str(tp.atr14)) if tp.atr14 is not None else None,
                                             trend_direction=tp.direction)
        observed.append(Observation(end,known,raw['source'],raw['trading_day'],raw['phase']=='OWNED',close,point,
                                    state.box if state else None,state.retired if state else False))
    return observed


def clock_scope(known_at, cutoff):
    """Select the immediate in-time witness. Missing evidence cannot skip back."""
    index = bisect_left(known_at,cutoff)-1
    return index if index >= 0 else None


def evaluate_box(witness, price):
    if witness is None:
        return 'NO_PRIOR_30M'
    if not witness.owned:
        return 'PRIOR_30M_NOT_OWNED'
    point, box = witness.point,witness.current_box
    if point.regime=='UNKNOWN':
        return 'PRIOR_30M_UNPROVEN'
    if witness.retired:
        check(point.phase=='BREAK_CONFIRMED','NATIVE_RETIREMENT')
        return 'BOX_RETIRED_TREND_SUPPORT' if point.trend_candidate else 'BOX_RETIRED_NO_TREND_SUPPORT'
    if box is None:
        return 'RANGE_WITHOUT_BOX' if point.regime=='RANGE' else 'NO_CURRENT_BOX'
    if point.phase not in ACTIVE:
        return 'BOX_' + point.phase
    check(point.box==box and box.confirmed_at+TICK<=witness.known and box.lower<=box.upper,'ACTIVE_BOX_IDENTITY')
    if point.regime!='RANGE':
        return 'ACTIVE_BOX_DIRECTIONAL_REGIME'
    if point.er is None or point.chop is None or point.er>CFG.range_er or point.chop<CFG.chop_min:
        return 'ACTIVE_BOX_LOW_SUPPORT'
    check(box.lower<=witness.close<=box.upper,'NATIVE_CLOSE_INCONSISTENT')
    return WAIT if box.lower<=price<=box.upper else 'SIGNAL_CLOSE_OUTSIDE_BOX'


def describe(witness):
    if witness is None:
        return None
    box = asdict(witness.current_box) if witness.current_box else None
    return dict(end=witness.end,known_at=witness.known,source=witness.source,trading_day=witness.trading_day,
                owned=witness.owned,close=witness.close,current_box=box,retired=witness.retired,**asdict(witness.point))


def coverage_30m(physical):
    expected = defaultdict(list)
    width = timedelta(minutes=30)
    for number in range(2,10):
        ex = w.execution.read_fold(w.TERMS[number])
        for item in ex.calendar:
            for session in item.sessions:
                if ex.rank1_by_day[session.trading_day] != item.contract:
                    continue
                end = session.start
                while end < session.end:
                    end = min(end+width,session.end)
                    check(end+TICK<=STOP,'AUTHORIZED_CLOCK')
                    expected[item.contract].append((end,str(session.trading_day)))
    check(set(expected)==set(physical),'CALENDAR_CONTRACTS')
    for contract,tape in physical.items():
        actual = [(AT(row['bar_end']),row['trading_day']) for row in tape.data[FREQUENCY] if row['phase']=='OWNED']
        check(actual==sorted(set(expected[contract])),'SESSION_30M_ENDPOINTS')
    return sum(map(len,expected.values()))


def load_rank(archive):
    matrix = holding.read(rank59.OUTPUT,RANK)
    check((matrix['protocol'],matrix['parent'],matrix['model'])==(rank59.PLAN,prior.SOURCE,rank59.rank.PLAN),'RANK_INDEX')
    base, = (row for row in matrix['results'] if row['cost']=='base')
    report = holding.read(rank59.OUTPUT/'accounts',base['account'])
    check((report['arm'],report['mode'],report['costs'],report['protocol'],report['parent'],report['model']) ==
          ('rank59','short','base',rank59.PLAN,base['parent'],rank59.rank.PLAN) and
          all(report[k]==archive['Q'][k] for k in ('terms','factors','minute_count')) and
          len(report['signal_decisions'])==806 and report['signals']==payload_hash(report['signal_decisions']),'RANK_ACCOUNT')
    return report


def diagnostic(before, verdict):
    if verdict==WAIT and before.startswith('OPEN_'):
        return 'WAIT_R5_V2_BOX'
    return before


def lifecycle(contract, observations):
    events = []
    for item in observations:
        if not item.owned:
            continue
        point = item.point
        if item.current_box is not None and item.current_box.confirmed_at == item.end:
            kind = 'BOX_FORMED'
        elif point.reason=='BOX_WIDTH_EXCEEDED':
            kind = 'BOX_WIDTH_EXCEEDED'
        elif point.phase in ('RANGE_EXPANDING','BOUNDARY_TEST','BREAK_PENDING','BREAK_FAILED','BREAK_CONFIRMED'):
            kind = point.phase
        else:
            continue
        events.append(dict(contract=contract,kind=kind,**describe(item)))
    return events


def intersections(physical, archive, folds):
    signals = {name:{AT(row['at']):row for row in report['signal_decisions']} for name,report in archive.items()}
    ref = signals['ref']
    check(len(ref)==806 and all(rows.keys()==ref.keys() for rows in signals.values()),'TARGET_KEYS')
    by_contract = defaultdict(list)
    for at,row in ref.items():
        by_contract[row['contract']].append(at)
    result, traces, boxes = [],{},[]
    for contract,clocks in by_contract.items():
        tape = physical[contract]
        raw = tape.data[FREQUENCY]
        points = replay_native(contract,raw)
        traces[contract] = raw,points
        boxes.extend(lifecycle(contract,points))
        known = [p.known for p in points]
        native15 = {AT(row['bar_end']):row for row in tape.data['15m']}
        crosses = {AT(row['bar_end']):row for row in tape.item['crossings']['15m']}
        reader = w.base.entry.Tape(tape.item)
        pointer = -1
        for at in sorted(clocks):
            index = clock_scope(known,at)
            # Reproduce selection with a separate strictly streaming clock walk.
            while pointer+1 < len(known) and known[pointer+1] < at:
                pointer += 1
            check(index==(pointer if pointer>=0 else None),'AS_OF_STREAM_PARITY')
            selected = points[index] if index is not None else None
            bar = native15[at]
            p17 = reader.opening(crosses[at]).reason
            source = ref[at]
            check(AT(bar['confirmed_at'])==at+TICK and bar['phase']=='OWNED' and bar['quality']=='VERIFIED' and
                  source['source']==bar['source'] and source['range_reason']==p17,'TARGET_SOURCE')
            verdict = evaluate_box(selected,D(bar['close']))
            decisions = {}
            for arm,all_rows in signals.items():
                row = all_rows[at]
                check((row['contract'],row['side'],row['source'],row['confirmed_at'],row['range_reason']) ==
                      (contract,source['side'],bar['source'],bar['confirmed_at'],p17),'SIGNAL_PAIR')
                decisions[arm] = dict(before=row['action'],after=diagnostic(row['action'],verdict))
            result.append(dict(contract=contract,at=at,confirmed_at=AT(bar['confirmed_at']),trading_day=bar['trading_day'],
                               close=D(bar['close']),side=source['side'],source=bar['source'],fold=folds[at],p17=p17,
                               prior_30=describe(selected),verdict=verdict,decisions=decisions))
    check(len(result)==len({x['at'] for x in result})==806,'ALL_TARGETS')
    result.sort(key=lambda item:item['at'])
    return result,traces,boxes


def validate_prefix(row,traces):
    witnessed = row['prior_30']
    raw, _ = traces[row['contract']]
    sliced = [r for r in raw if AT(r['confirmed_at']) < row['at']]
    replay = replay_native(row['contract'],sliced)
    selected = replay[-1] if replay else None
    check(describe(selected)==witnessed and evaluate_box(selected,row['close'])==row['verdict'],'COLD_SIGNAL_PREFIX')


def c01(traces):
    data = prior.wire_json(prior.CARDS,prior.CARDS_SHA)
    answers = prior.wire_json(prior.ANSWERS,prior.ANSWERS_SHA)
    card, = (row for row in data['cards'] if row['id']=='C01')
    check(data['dataset_id']==answers['dataset_id'] and (card['contract'],AT(card['at']),len(card['bars'])) ==
          ('JM2501',prior.C01,64) and card['position']['quantity']==0,'C01_SCOPE')
    raw, joined = traces['JM2501']
    ends = [o.end for o in joined]
    i = bisect_left(ends,prior.C01)
    check(i>=63 and ends[i]==prior.C01,'C01_END')
    segment = raw[i-63:i+1]
    visible = joined[i-63:i+1]
    for chart,row in zip(card['bars'],segment,strict=True):
        check(AT(chart['time'])==AT(row['bar_end']) and all(D(str(chart[k]))==D(row[k])
              for k in ('open','high','low','close','ema')),'C01_64_CHART')
    # Recover the known state at each displayed point from its own full physical prefix.
    for end,point in enumerate(visible,start=i-63):
        check(replay_native('JM2501',raw[:end+1])[-1]==point,'C01_COLD_PREFIX')
    archive, = (x['range_factor'] for x in prior.wire_json(prior.V2_ARCHIVE,prior.V2_SHA)
                if x['frequency']==FREQUENCY and AT(x['time'])==prior.C01)
    native = asdict(joined[i].point)
    check(all(_wire(native[k])==archive[k] for k in ('regime','phase','box','er','chop')) and
          native['regime']==card['facts']['m30']['regime'],'C01_LEGACY_BOX')
    earlier = clock_scope([o.known for o in visible],prior.C01)
    earlier_frame = visible[earlier] if earlier is not None else None
    return dict(contract='JM2501',end=prior.C01,answer=answers['answers']['C01'],v2_archive=archive,
                visible=[describe(p) for p in visible],observed_last=describe(joined[i]),
                chart_box_evidence=evaluate_box(joined[i],joined[i].close),prior_30_for_15=describe(earlier_frame),
                prior_30_box_evidence=evaluate_box(earlier_frame,joined[i].close))


def labels(rows,traces):
    indexed = {row['at']:row for row in rows}
    items = []
    agreement = defaultdict(Counter)
    for label in prior.answered.cases()['rows']:
        _,contract,frequency,day,at,side = label['key']
        gate = indexed[AT(at)]
        check((contract,frequency,day,side)==(gate['contract'],'15m',gate['trading_day'],gate['side']),'ANSWER_LINK')
        validate_prefix(gate,traces)
        predictions = {}
        for arm,actions in gate['decisions'].items():
            before,after = (('WAIT' if action=='WAIT_R5_V2_BOX' else prior.action_class(action))
                            for action in (actions['before'],actions['after']))
            check(before is not None and after is not None,'ANSWER_ACTION')
            agreement[arm].update(before=int(before==label['human']),after=int(after==label['human']))
            predictions[arm] = dict(before=before,after=after)
        items.append(dict(label,verdict=gate['verdict'],predictions=predictions))
    check(len(items)==14,'ALL_ANSWERS')
    return dict(items=items,agreement=dict(agreement))


def report():
    protocol()
    physical,archive,folds = prior.evidence_inputs()
    archive['rank59'] = load_rank(archive)
    coverage = coverage_30m(physical)
    rows,traces,events = intersections(physical,archive,folds)
    cold = 0
    for contract in traces:
        points = [r for r in rows if r['contract']==contract]
        for row in (points[0],points[len(points)//2],points[-1]):
            validate_prefix(row,traces)
            cold += 1
    witness = c01(traces)
    actual = labels(rows,traces)
    summary = {name:dict(source_opens=sum(r['decisions'][name]['before'].startswith('OPEN_') for r in rows),
                         evidence_waits=sum(r['decisions'][name]['after']!=r['decisions'][name]['before'] for r in rows))
               for name in archive}
    evidence = Counter(row['verdict'] for row in rows)
    joint = Counter((r['verdict'],r['p17']=='P17_RANGE_EXIT_CONFIRMED') for r in rows)
    case_evidence = [row for row in rows if row['verdict']==WAIT]
    output = dict(protocol=PLAN,source_56=prior.SOURCE,source_rank59=RANK,native=subing_range.VERSION,profile=asdict(CFG),
                  inputs={name:report['signals'] for name,report in archive.items()},owned_30m=coverage,
                  tests=dict(strict_stream_targets=len(rows),cold_targets=cold+14,c01_prefixes=64),
                  native_event_counts=Counter(r['kind'] for r in events),native_events=events,
                  evidence=evidence,p17_cross_tab=[dict(verdict=k[0],p17_exit=k[1],count=n) for k,n in sorted(joint.items())],
                  cases=witness,actions=summary,labels=actual,supported_waits=case_evidence,targets=rows)
    return _wire(output)


if __name__=='__main__':
    print(w.base.entry.store(OUTPUT,report()))

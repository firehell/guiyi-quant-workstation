"""Rebuild the shared Original entry tape from its fixed physical market only."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, date, timedelta
from hashlib import sha256
from types import SimpleNamespace

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original_entry28 import _SCOPES
from scripts.research import subing_original_discipline80 as discipline
from scripts.research import subing_original_gate71 as gate
from scripts.research import subing_original_shared_inputs as inputs
from scripts.research import subing_original_shared_signals as clock

ROOT = clock.ROOT
OUTPUT = ROOT/'output/subing-original-84/shared'
PLAN = '739b4f3b30f06fe06bd5f03331f0650fe8108998cf10ef52ff1d5f2256856ed3'
POLICY = 'subing_original84_shared_strict_entry_v1'
MARKET = inputs.MARKET_SHA
PAYLOAD = '8e0732d13e403f8d5ff16f45465b98e63e0c8ac4b7525cf94484fbe345e68a3c'
FREQUENCIES = inputs.FREQUENCIES
PRODUCTS = clock.PRODUCTS
TICK = timedelta(microseconds=1)
UPPER = gate.UPPER | {'1d': ()}
SUPPORTED = _SCOPES | {('jm', '15m', 'SHORT')}
ENTRY = gate.e.entry
D = gate.D
DT = clock.DT


@dataclass(frozen=True, slots=True)
class Session:
    trading_day: date
    start: datetime
    end: datetime


def require(ok, reason):
    if not ok:
        raise ValueError('SHARED84_' + reason)


def check_plan():
    raw = (ROOT/'docs/research/subing-original-shared84.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')


def load_market():
    """Return the existing shared physical market payload, without a signal or account loader."""
    return inputs.load(expected_sha256=MARKET)


def _view(data, until):
    clock._check_until(until)
    if data is None:
        data = load_market()
    if payload_hash(data) == PAYLOAD:
        return data if until is None else clock.prefix(data, until)
    if until is not None:
        frozen = clock.prefix(load_market(), until)
        if payload_hash(data) == payload_hash(frozen):
            return data
    raise ValueError('SHARED84_FIXED_MARKET_OR_EXACT_PREFIX_REQUIRED')


def _bar(raw, product, contract, frequency):
    at = clock.c.end(raw)
    return dict(raw, bar_end=at.isoformat(), confirmed_at=(at+TICK).isoformat(),
                trading_day=str(raw['trading_day']), source=clock._ref(product,contract,frequency,raw),
                phase='OWNED', quality='VERIFIED', completed=True)


def _upper(states, product, contract, frequency, at):
    """Capture the available upper feeds before advancing any series for this endpoint."""
    witnesses, facts, adjacent = {}, [], None
    for upper in UPPER[frequency]:
        series = states.get((product, contract, upper))
        if series is None or len(series.bars) < 2:
            continue
        previous, latest = tuple(series.bars)[-2:]
        old_at, end = map(clock.c.end, (previous, latest))
        known = end+TICK
        require(old_at+TICK < end <= known < at, 'STRICT_UPPER_CLOCK')
        close, ema, prior_ema = map(clock._decimal, (latest['close'],latest['ema'],previous['ema']))
        if ema is None or prior_ema is None:
            continue
        source = clock._ref(product,contract,upper,latest)
        previous_source = clock._ref(product,contract,upper,previous)
        mark = gate.e.PeriodFact(product,contract,upper,end,known,source,None,'EMA_SIDE')
        proof = gate.e.PriorAverage(mark,ema-prior_ema,close-ema)
        witnesses[upper] = dict(end=end,known=known,source=source,previous=previous_source,
                               previous_at=old_at,previous_known=old_at+TICK,ema=ema,close=close,
                               trading_day=str(latest['trading_day']),
                               slope=proof.slope,close_minus_average=proof.close_minus_average,
                               prefix_sha256=series.source)
        facts.append(proof)
        if upper == UPPER[frequency][0]:
            adjacent = ENTRY.AdjacentAverage(end,proof)
    return witnesses, tuple(facts), adjacent


def _event(product, contract, frequency, at, current, previous, cross, prior, opening_rows, prior_day, sessions, day_source,
           indicator_source):
    signal, height = cross
    side = 'LONG' if signal == 'GOLDEN' else 'SHORT'
    prefix, facts_upper, adjacent = prior
    previous_at = clock.c.end(previous)
    known = at+TICK
    day = date.fromisoformat(current['trading_day'])
    require(previous_at+TICK < at and DT(current['bar_end']) == at and
            DT(current['confirmed_at']) == known, 'COMPLETED_LOCAL_PREFIX')
    scope = product, frequency, side
    # A prior daily fact must belong to the immediately previous exchange trading day.
    if frequency == '60m' and adjacent is not None and prior_day is not None:
        if prior_day != prefix['1d']['trading_day']:
            adjacent = None
            facts_upper = tuple(f for f in facts_upper if f.bar.frequency != '1d')
    m = ENTRY.ShortFacts(product,contract,frequency,day,at,known,previous_at,previous_at+TICK,
                         current['source'],clock._ref(product,contract,frequency,previous),height,D(current['close']),
                         clock._decimal(current['ema']),clock._decimal(previous['ema']),'UNKNOWN',
                         D(current['volume']),D(previous['volume']))
    facts = ENTRY.EntryFacts(m,side,'EMA21',facts_upper)
    kernel = ENTRY.evaluate_entry(facts, (), as_of=known, adjacent=adjacent)
    require(kernel.intent is None and not kernel.counterfactual and kernel.geometry=='UNPROVEN'
            and not kernel.action.startswith('OPEN_'), 'NO_ADMISSION')
    action, reason = (kernel.action,kernel.reason) if scope in SUPPORTED else ('WAIT_EVIDENCE','REVIEWED_SCOPE_REQUIRED')
    cross_facts = dict(current,product=product,physical_contract=contract,frequency=frequency,direction=side)
    range_tape = SimpleNamespace(product=product,contract=contract,days={current['trading_day']:opening_rows})
    opening = discipline.strict_opening(range_tape,cross_facts,sessions)
    final = gate.e.opening.qualify_entry(action, opening)
    return dict(event_id=m.source,source=m.source,product=product,contract=contract,frequency=frequency,side=side,
                trading_day=day,bar_end=at,confirmed_at=known,previous_at=previous_at,
                previous_confirmed_at=m.previous_confirmed_at,previous_source=m.previous_source,
                height=height,close=m.close,ema=m.local_ema,local_slope=m.slope,actual_volume=m.volume,
                previous_volume=m.previous_volume,dif=clock._decimal(current['dif']),dea=clock._decimal(current['dea']),
                geometry=kernel.geometry,action=final,reason=reason,before_range=action,
                kernel_action=kernel.action,kernel_reason=kernel.reason,
                range_reason=opening.reason,range_exit=opening.first_exit_at,upper=prefix,
                opening_anchor=opening_rows[0]['source'] if opening_rows else None,
                opening_count=len(opening_rows),session_source=day_source,indicator_prefix_source=indicator_source,
                intent=None)


def build(data=None, *, until=None):
    """Replay on the strictly ordered two-day market or an exact confirmation-prefix cutoff."""
    check_plan()
    view = _view(data, until)
    proofs,timeline,grouped,coverage,states = clock._market(view,until)
    sessions = {}
    for product, days in proofs.items():
        for day, (raw, windows) in days.items():
            sessions[product,day] = tuple(Session(day,w.start,w.end) for w in windows),raw
    opening_rows = defaultdict(list)
    rows = []
    for at in timeline:
        active = sorted(grouped.get(at, ()), key=lambda part:(part[0],FREQUENCIES.index(part[1])))
        before = {(p,r['contract'],f):_upper(states,p,r['contract'],f,at) for p,f,r in active}
        pending = []
        for product, frequency, raw in active:
            contract = raw['contract']
            series = states[product,contract,frequency]
            series.structure = None
            series.step(clock.clock._raw(raw))
            current = _bar(series.bars[-1],product,contract,frequency)
            day = date.fromisoformat(current['trading_day'])
            if frequency=='15m':
                opening_rows[product,contract,day].append(current)
            if len(series.bars)<2 or until is not None and at+TICK>until:
                continue
            previous = series.bars[-2]
            crossed = clock._cross(previous,current)
            if crossed:
                pending.append((product,contract,frequency,current,previous,crossed,series.source))
        for product,contract,frequency,current,previous,crossed,indicator_source in pending:
            day = date.fromisoformat(current['trading_day'])
            windows, proof = sessions[product,day]
            rows.append(_event(product,contract,frequency,at,current,previous,crossed,before[product,contract,frequency],
                               opening_rows[product,contract,day],proof['prior_trading_day'],windows,
                               proof['source_sha256'],indicator_source))
    summary = dict(products=len(PRODUCTS),minutes=len(timeline),minute_rows=sum(len(x['value']['rows']) for x in view['minutes']),
                   cross_clocks=len({r['bar_end'] for r in rows}),crosses=len(rows),frequencies=Counter(r['frequency'] for r in rows),
                   actions=Counter(r['action'] for r in rows),reasons=Counter(r['reason'] for r in rows),
                   opening=Counter(r['range_reason'] for r in rows),
                   scope_overrides=sum(r['kernel_reason']!=r['reason'] for r in rows))
    require(len({r['event_id'] for r in rows})==len(rows), 'CROSS_IDENTITY')
    if until is None:
        require((summary['products'], summary['minutes'], summary['minute_rows'],
                 summary['cross_clocks'],summary['crosses'])==(15,1110,9810,29,83), 'SHARED_SCOPE')
    return _wire(dict(protocol=PLAN,policy=POLICY,input=MARKET,market_prefix=payload_hash(view),entry=ENTRY.POLICY,
                      opening=gate.e.opening.POLICY,clock='HISTORICAL_COMPLETED_ENDPOINT_PLUS_ONE_MICROSECOND',
                      timeline=timeline,through=until,coverage=coverage,rows=rows,summary=summary,executable=False))


def study(output=OUTPUT):
    return gate.e.store(output, build())


if __name__=='__main__':
    print(study())

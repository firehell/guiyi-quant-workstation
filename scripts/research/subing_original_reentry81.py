"""Completed-line state and a frozen-market audit for the opening box reentry study."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_discipline80 as old

AT, DAY, D = old.AT, old.DAY, old.D
MINUTES = old.minutes70
ROOT = MINUTES.ROOT
PLAN = 'e546faae25037d7255693be66744a492c83ba8ae31c91de9e0bd248751eba8b0'
ARCHIVE = '0759e986a72fe16150acba2701259896670abd9bd007642ac5c5b493d37600dd'
VOLUME_REVIEW = '1a71942201500b83fe8ecca5d55fbcd4a6dc76ccb9ffd8a5dc419ba5af64ba5c'
OWNER_QUOTE = 'aa87927137beee02e8dfacddbbf55965d51750d58a42288ef2dd2648e07a14ce'
COURSE_VOLUME = '1c129259111d8f9d07f352e19bea15ee9a91cb385b7059c660415ba44dd23d21'
OUTPUT = ROOT/'output/subing-original-81/reentry'
OUTSIDE = old.OUTSIDE


def require(ok, reason):
    if not ok:
        raise ValueError('REENTRY81_' + reason)


@dataclass(frozen=True, slots=True)
class Bar:
    contract: str
    day: date
    at: datetime
    known: datetime
    source: str
    low: Decimal
    high: Decimal
    close: Decimal
    volume: Decimal | None

    @classmethod
    def read(cls, contract, row):
        return cls(contract, DAY(row['trading_day']), AT(row['bar_end']), AT(row['confirmed_at']),
                   row['source'], D(row['low']), D(row['high']), D(row['close']),
                   None if row['volume'] is None else D(row['volume']))

    def __post_init__(self):
        require(self.contract and self.source and self.at.utcoffset() is not None
                and self.known.utcoffset() is not None and self.at < self.known, 'BAR_CLOCK_OR_IDENTITY')
        require(all(x.is_finite() for x in (self.low, self.high, self.close))
                and 0 < self.low <= self.close <= self.high, 'BAR_PRICE')
        require(self.volume is None or self.volume.is_finite() and self.volume >= 0, 'BAR_VOLUME')


@dataclass(frozen=True, slots=True)
class State:
    opening: Bar
    current: Bar
    previous: Bar | None
    area: str
    first_exit: datetime | None = None
    last_return: datetime | None = None
    last_reexit: datetime | None = None
    last_switch: datetime | None = None
    inside_run: int = 0
    event: str | None = None

    @property
    def reentered(self):
        return self.first_exit is not None and self.area not in OUTSIDE

    @property
    def volume_relation(self):
        previous = self.previous.volume if self.previous else None
        current = self.current.volume
        if current is None or previous is None:
            return 'UNPROVEN'
        return 'LESS' if current < previous else 'MORE' if current > previous else 'EQUAL'


def advance(state, line, *, expected_at, prior=None):
    """Apply the next verified calendar end. Pass the same-contract predecessor on day initialization."""
    require(line.at == expected_at, 'SCHEDULE')
    if state is None:
        require(prior is None or (prior.contract == line.contract and prior.day <= line.day
                                   and prior.known < line.at), 'PREDECESSOR')
        return State(line, line, prior, old.area(line.close, line.low, line.high))
    require(prior is None and (line.contract, line.day) == (state.current.contract, state.current.day)
            and state.current.known < line.at, 'STATE_SCOPE_OR_CLOCK')
    location = old.area(line.close, state.opening.low, state.opening.high)
    outside, was_outside = location in OUTSIDE, state.area in OUTSIDE
    first, returned, reexit, switch = state.first_exit, state.last_return, state.last_reexit, state.last_switch
    event = None
    if outside and first is None:
        first, event = line.at, 'FIRST_EXIT'
    elif was_outside and not outside:
        returned = line.at
        event = 'RETURN_INTERIOR' if location == 'INTERIOR' else 'RETURN_EDGE'
    elif outside and not was_outside:
        reexit, event = line.at, 'REEXIT'
    elif outside and location != state.area:
        switch, event = line.at, 'DIRECT_SIDE_SWITCH'
    inside_run = state.inside_run + 1 if first is not None and not outside else 0
    return State(state.opening, line, state.current, location, first, returned, reexit, switch, inside_run, event)


def checkpoint(state):
    return _wire(asdict(state))


def restore(saved):
    def read_bar(data):
        if data is None:
            return None
        return Bar.read(data['contract'], dict(trading_day=data['day'], bar_end=data['at'],
            confirmed_at=data['known'], source=data['source'], low=data['low'], high=data['high'],
            close=data['close'], volume=data['volume']))

    fields = {k: read_bar(saved[k]) for k in ('opening','current','previous')}
    for key in ('first_exit','last_return','last_reexit','last_switch'):
        fields[key] = AT(saved[key]) if saved[key] is not None else None
    return State(**fields, area=saved['area'], event=saved['event'], inside_run=saved['inside_run'])


def scan(lines, expected, *, prior=None):
    """Consume a complete trading day, or a verified calendar prefix of it."""
    state = None
    for line, end in zip(lines, expected, strict=True):
        state = advance(state, line, expected_at=end, prior=prior if state is None else None)
        yield state


def movement(state, point):
    return dict(event=state.event, at=state.current.at, known=state.current.known, area=state.area,
                close=state.current.close, vwap=point['vwap'], gap=point['gap'], source=point['last_minute_source'])


def witness(state, point):
    previous = state.previous
    return dict(at=state.current.at, known=state.current.known, day=state.current.day,
                contract=state.current.contract, source=state.current.source, close=state.current.close,
                volume=state.current.volume, previous_at=previous.at if previous else None,
                previous_known=previous.known if previous else None, previous_source=previous.source if previous else None,
                previous_volume=previous.volume if previous else None, volume_relation=state.volume_relation,
                area=state.area, reentered=state.reentered, inside_run=state.inside_run, first_exit=state.first_exit,
                last_return=state.last_return, last_reexit=state.last_reexit, last_switch=state.last_switch,
                event=state.event, vwap=point['vwap'], vwap_gap=point['gap'])


def check_trace(state, before):
    require(state.area == before['area'] and state.reentered == (before['phase']=='INSIDE_AFTER_RETURN')
            and all(getattr(state,k) == (before[k]['at'] if before[k] else None)
                    for k in ('first_exit','last_return','last_reexit','last_switch')), 'OLD_TRACE')


def market_report(prepared):
    prefix = (ROOT/'docs/research/subing-original-reentry81.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(prefix).hexdigest() == PLAN, 'PROTOCOL')
    reference = old.gate71.h.d.read(old.OUTPUT, ARCHIVE)
    ex, markets, _ = prepared
    opening = {DAY(d['day']):d for d in reference['days']}
    targets = {AT(r['at']):r for r in reference['rows']}
    c01_at = AT(reference['c01']['point']['at'])
    calendar = {(p.contract,p.sessions[0].trading_day):p.sessions for p in ex.calendar}
    packets = {DAY(d['day']):d for d in ex.turnover_packets}
    minute_rows = defaultdict(list)
    for row in ex.minutes:
        if row.active_rank1:
            minute_rows[row.execution.bar.trading_day].append(row)
    require(reference['protocol'] == old.PLAN and reference['snapshot'] == ex.sources
            and set(minute_rows) == set(packets) == set(opening) == set(ex.rank1_by_day)
            and len(packets) == len(ex.turnover_packets), 'ARCHIVE')
    expected = old.SCOPE._coverage(prepared)
    require(payload_hash({k:v.identity for k,v in markets.items()}) == old.SCOPE.PHYSICAL, 'PHYSICAL_SET')
    lines, crossings, phases, clusters, vol, c01 = [], {}, Counter(), Counter(), Counter(), None
    for contract, physical in markets.items():
        old.SCOPE._rows(physical, contract, expected)
        tape = old.ENTRY.Tape(physical.item)
        all_ends = {at:i for i,at in enumerate(tape.ends['15m'])}
        for day, owner in ex.rank1_by_day.items():
            if owner != contract:
                continue
            sessions = calendar[contract, day]
            ends = expected_intraday_ends(sessions,'15m')
            packet = packets[day]
            MINUTES.signature(sessions, contract, minute_rows[day], packet, day)
            points = MINUTES.aggregate(sessions, minute_rows[day], packet['amounts'])
            raw = tape.days[str(day)]
            anchor = opening[day]
            require(anchor['contract'] == contract and _wire(next(iter(points.values()))) == anchor['opening']
                    and tuple(points) == ends, 'OPENING')
            old_trace, previous_events = old.trace(points.values())
            require(_wire(previous_events) == anchor['events'], 'OLD_DAY_EVENTS')
            start = all_ends[ends[0]]
            previous = tape.rows['15m'][start-1] if start else None
            prior = (Bar.read(contract, previous) if previous and previous['quality']=='VERIFIED'
                     and previous['completed'] is True and previous['source'] else None)
            sequence = [Bar.read(contract, row) for row in raw]
            batch = tuple(scan(sequence, ends, prior=prior))
            restarted, events = None, []
            for state, row, point in zip(batch, raw, points.values(), strict=True):
                line = state.current
                require(point['known_at'] == line.known
                        and all(point[k] == D(row[k]) for k in ('open','high','low','close','volume')), '15M_BIND')
                resume = restore(json.loads(json.dumps(checkpoint(restarted)))) if restarted is not None else None
                restarted = advance(resume, line, expected_at=point['at'], prior=prior if resume is None else None)
                require(restarted == state, 'RESTART_PARITY')
                check_trace(state, old_trace[line.at])
                found = witness(state, point)
                lines.append(found)
                if state.event:
                    events.append(movement(state, point))
                if state.reentered:
                    phases['ALL'] += 1
                    phases['FIRST_IN_STREAK' if state.inside_run==1 else 'CONTINUING_IN_BOX'] += 1
                    phases['EDGE' if state.area!='INTERIOR' else 'INTERIOR'] += 1
                    vol[state.volume_relation] += 1
                    clusters[state.inside_run] += 1
                if line.at == c01_at:
                    c01 = found
                if line.at in targets:
                    cross = targets[line.at]
                    require((cross['contract'], cross['day'], cross['source'], cross['clock'], cross['vwap']) ==
                            (contract, str(day), line.source, _wire(line.known), _wire(point['vwap'])), 'CROSS')
                    require(_wire(old_trace[line.at]) == cross['state'], 'FROZEN_CROSS_TRACE')
                    crossings[line.at] = dict(found, side=cross['side'], rank59=cross['rank59'])
            require(_wire(events) == anchor['events'], 'EVENTS')
    require(len(lines) == 17841 and len(crossings) == len(targets) == 1379 and c01 is not None
            and c01['contract'] == reference['c01']['contract'], 'SCOPE')
    selected = [r for r in crossings.values() if r['reentered']]
    admits = [r for r in selected if r['rank59']['action'] in old.risk.OPEN_ACTIONS]
    return dict(protocol=PLAN, reference=ARCHIVE, snapshot=ex.sources, n_days=len(opening),
                summary=dict(reentry_lines=phases, reentry_volume=vol, inside_run=clusters,
                             reentry_cross=Counter(r['volume_relation'] for r in selected),
                             rank59_reentry=Counter(r['volume_relation'] for r in admits)),
                c01=c01, lines=sorted(lines,key=lambda r:r['at']),
                signals={at:crossings[at] for at in sorted(crossings)})


def signals(prepared):
    """Return the 1,379 aware-clock keyed market witnesses without applying any decision."""
    return market_report(prepared)['signals']


def answered(market):
    """Bind the already-answered evidence after the market state has been sealed."""
    read = old.gate71.h.d.read
    rates = read(ROOT/'output/subing-original-79/ceiling', VOLUME_REVIEW)
    volume61 = read(ROOT/'output/subing-adaptive-61/volume', OWNER_QUOTE)
    policy, selected, contradictions = MINUTES.prior.source_answers(), [], []
    volume_course = (MINUTES.prior.COURSE/'courses/001.md').read_bytes()
    require(sha256(volume_course).hexdigest()==COURSE_VOLUME and
            '放量是和同周期上一根K线比吗？对呀' in volume_course.decode(), 'COURSE_VOLUME')
    for case in rates['rows']:
        product, contract, frequency, day, end, side = case['key']
        line = market.get(AT(end))
        if (product, frequency) != ('jm', '15m') or line is None:
            continue
        require((contract, day, side, case['source'], case['known']) ==
                (line['contract'], str(line['day']), line['side'], line['source'], _wire(line['known'])),
                'ANSWERED_SOURCE')
        lanes = {r['group']:r for r in case['lanes'] if r['group'] in ('actual','equal')}
        require(D(lanes['actual']['quantity']) == line['volume'] and
                ('equal' not in lanes or D(lanes['equal']['quantity']) == line['previous_volume']), 'ANSWERED_VOLUME')
        legacy = [r for r in case['lanes'] if r['group']=='legacy']
        for r in legacy:
            quantity, previous = D(r['quantity']), line['previous_volume']
            require(previous > 0 and Fraction(r['quantity_evidence']['raw_ratio']) ==
                    Fraction(quantity)/Fraction(previous), 'ANSWERED_LEGACY_VOLUME')
            if line['reentered'] and quantity < previous and r['revised'] in old.risk.OPEN_ACTIONS:
                contradictions.append(dict(cases=case['names'], source=line['source'], inside_run=line['inside_run'],
                                           previous_volume=previous, quote=r))
        selected.append(dict(cases=case['names'], market=line, lanes=lanes, legacy=legacy, source=case['answer_sources']))
    a12b, = (x for x in selected if 'A12b' in x['cases'])
    quote = volume61['box_a12b']
    require(len(selected)==14 and (D(quote['volume']),D(quote['previous_volume'])) ==
            (a12b['market']['volume'],a12b['market']['previous_volume'])
            and a12b['lanes']['actual']['revised']=='OBSERVE' and a12b['lanes']['equal']['revised']=='OPEN_LONG',
            'A12B_OWNER')
    return dict(policy=policy, course=MINUTES.prior.TRANSCRIPTS, volume_review=VOLUME_REVIEW,
                volume_course=COURSE_VOLUME, owner_quote=OWNER_QUOTE, a12b_quote=quote['original_quote'],
                a12b_followup=quote['approved_followup']['response'], cases=selected,
                smaller_quantity_open_counterexamples=contradictions)


def report(prepared):
    data = market_report(prepared)
    data['answered'] = answered(data['signals'])
    return data


if __name__ == '__main__':
    audited = report(MINUTES.HISTORY.prepare(market_only=True))
    audited['signals'] = list(audited['signals'].values())
    print(old.ENTRY.store(OUTPUT, audited))

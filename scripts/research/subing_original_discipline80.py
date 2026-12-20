"""Audit P17 with a calendar-proven prefix and describe post-break closes."""
from collections import Counter, defaultdict
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
import sys

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk31 as risk
from scripts.research import subing_adaptive_recheck70 as minutes70
from scripts.research import subing_original_gate71 as gate71

ENTRY = minutes70.ENTRY
AT, DAY, D = ENTRY.AT, ENTRY.DAY, minutes70.D
SCOPE = gate71.separation.validation
PLAN = 'e252e753ab7d6ce7852d57981603864a7e8a7c622e0226f7fc930b499cea31f0'
GATE71 = '9b1d0257aadadb3aec05761ba17961f2caa3a1de5b4d36e8cbbb6b6c6458ac50'
OUTPUT = minutes70.ROOT/'output/subing-original-80/discipline'
UNPROVEN = risk.RangeDecision('P17_COMPLETED_15M_PREFIX_UNPROVEN')
OUTSIDE = frozenset(('ABOVE', 'BELOW'))


def strict_opening(tape, cross, sessions):
    """Use the full verified calendar for the cross's physical contract and trading day."""
    day, at, known = DAY(cross['trading_day']), AT(cross['bar_end']), AT(cross['confirmed_at'])
    if (not sessions or any(s.trading_day != day for s in sessions)
            or (cross['product'], cross['physical_contract']) != (tape.product, tape.contract)
            or at.utcoffset() is None or known.utcoffset() is None
            or not sessions[0].start < at <= known):
        return UNPROVEN
    expected = tuple(end for end in expected_intraday_ends(sessions, '15m') if end <= at)
    if not expected:
        return risk.RangeDecision('OPENING_RANGE_NOT_YET_KNOWN')
    rows = [r for r in tape.days.get(str(day), ()) if AT(r['bar_end']) <= at]
    if (expected[0] - sessions[0].start != timedelta(minutes=15)
            or tuple(AT(r['bar_end']) for r in rows) != expected
            or any(r['quality'] != 'VERIFIED' or r['completed'] is not True or not r['source']
                   or not AT(r['bar_end']) < AT(r['confirmed_at']) <= known for r in rows)):
        return UNPROVEN
    if (cross['frequency'] == '15m' and
            (expected[-1] != at or AT(rows[-1]['confirmed_at']) != known
             or rows[-1]['source'] != cross.get('source'))):
        return UNPROVEN
    first, *rest = rows
    anchor = risk.OpeningRange(tape.product, tape.contract, day, D(first['low']), D(first['high']),
                               AT(first['confirmed_at']), first['source'], expected[1:])
    closes = tuple(risk.RangeClose(tape.contract, day, '15m', AT(r['bar_end']), AT(r['confirmed_at']),
                                   D(r['close']), r['source']) for r in rest)
    return risk.review_opening_range(anchor, closes, (), side=cross['direction'],
                signal_frequency=cross['frequency'], as_of=known, calibration_at=known)


def area(price, low, high):
    if price < low:
        return 'BELOW'
    if price > high:
        return 'ABOVE'
    if low == high:
        return 'BOTH_EDGES'
    if price == low:
        return 'LOWER_EDGE'
    if price == high:
        return 'UPPER_EDGE'
    return 'INTERIOR'


def trace(points):
    """One session-day from the opening line. Keep the latest known event of each kind."""
    opening, *rest = points
    low, high = opening['low'], opening['high']
    previous = area(opening['close'], low, high)
    events, first_exit, last_return, last_reexit, last_switch = [], None, None, None, None
    seen = {opening['at']: dict(phase='OPENING', area=previous, first_exit=None, last_return=None,
                               last_reexit=None, last_switch=None)}
    for p in rest:
        where = area(p['close'], low, high)
        outside, was_outside = where in OUTSIDE, previous in OUTSIDE
        event = None
        if outside and first_exit is None:
            event = 'FIRST_EXIT'
        elif was_outside and not outside:
            event = 'RETURN_INTERIOR' if where == 'INTERIOR' else 'RETURN_EDGE'
        elif outside and not was_outside:
            event = 'REEXIT'
        elif outside and where != previous:
            event = 'DIRECT_SIDE_SWITCH'
        if event:
            record = dict(event=event, at=p['at'], known=p['known_at'], area=where, close=p['close'],
                          vwap=p['vwap'], gap=p['gap'], source=p['last_minute_source'])
            events.append(record)
            if event == 'FIRST_EXIT':
                first_exit = record
            elif event.startswith('RETURN_'):
                last_return = record
            elif event == 'REEXIT':
                last_reexit = record
            else:
                last_switch = record
        if first_exit is None:
            phase = 'NEVER_EXITED'
        elif outside:
            phase = 'OUTSIDE_AFTER_RETURN' if last_return else 'OUTSIDE_NO_RETURN'
        else:
            phase = 'INSIDE_AFTER_RETURN'
        seen[p['at']] = dict(phase=phase, area=where, first_exit=first_exit, last_return=last_return,
                             last_reexit=last_reexit, last_switch=last_switch)
        previous = where
    return seen, events


def require(ok, reason):
    if not ok:
        raise ValueError('DISCIPLINE80_' + reason)


def report(prepared):
    documentation = (minutes70.ROOT/'docs/research/subing-original-discipline80.md').read_bytes()
    require(sha256(documentation.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PROTOCOL')
    ex, markets, seam = prepared
    coverage = SCOPE._coverage(prepared)
    require(payload_hash({c:m.identity for c,m in markets.items()}) == SCOPE.PHYSICAL, 'PHYSICAL_SET')
    gate = gate71.h.d.read(gate71.OUTPUT/'market', GATE71)
    prior = minutes70.prior.archive.read(minutes70.prior.OUTPUT, minutes70.REFERENCE)
    require(gate['snapshot'] == prior['snapshot'] == ex.sources and gate['archives'] == SCOPE.PHYSICAL,
            'FROZEN_SNAPSHOT')
    reference = {AT(r['at']):r for r in prior['crossings']}
    gate_rows = {AT(r['at']):r for r in gate['rows']}
    windows = {(i.contract,i.sessions[0].trading_day):i.sessions for i in ex.calendar}
    packets = {DAY(p['day']):p for p in ex.turnover_packets}
    raw = defaultdict(list)
    for row in ex.minutes:
        if row.active_rank1:
            raw[row.execution.bar.trading_day].append(row)
    require(set(raw) == set(packets) == set(ex.rank1_by_day) and len(packets) == len(ex.turnover_packets), 'DAYS')
    markets_by_day, days, crossings, counters = {}, [], {}, Counter()
    c01_at = AT(prior['c01']['chart']['at'])
    c01 = None
    for contract, physical in markets.items():
        SCOPE._rows(physical, contract, coverage)
        tape = ENTRY.Tape(physical.item)
        for day, owner in sorted(ex.rank1_by_day.items()):
            if owner != contract:
                continue
            sessions, packet = windows[contract, day], packets[day]
            minutes70.signature(sessions, contract, raw[day], packet, day)
            bars = minutes70.aggregate(sessions, raw[day], packet['amounts'])
            observed = tape.days[str(day)]
            require(tuple(bars) == tuple(AT(r['bar_end']) for r in observed), 'DAY_ENDPOINTS')
            for point, row in zip(bars.values(), observed, strict=True):
                require(point['known_at'] == AT(row['confirmed_at'])
                        and all(point[k] == D(row[k]) for k in ('open','high','low','close','volume')), 'BUCKET_REBIND')
            states, events = trace(bars.values())
            first = next(iter(bars.values()))
            days.append(dict(day=day, contract=contract, opening=first, events=events))
            markets_by_day[day] = bars, states
            counters.update(e['event'] for e in events)
            counters['DAYS_WITH_RETURN'] += any(e['event'].startswith('RETURN_') for e in events)
            counters['DAYS_WITH_REEXIT'] += any(e['event']=='REEXIT' for e in events)
            counters['COMPLETED_15M'] += len(bars)
            counters['COMPLETED_15M_VWAP_UNPROVEN'] += sum(p['vwap'] is None for p in bars.values())
            if c01_at in bars:
                c01 = dict(contract=contract, day=day, point=bars[c01_at], state=states[c01_at])
        for cross in physical.item['crossings']['15m']:
            at, day = AT(cross['bar_end']), DAY(cross['trading_day'])
            bars, states = markets_by_day[day]
            point, state, ref, g = bars[at], states[at], reference[at], gate_rows[at]
            sessions = windows[contract, day]
            final = strict_opening(tape, cross, sessions)
            legacy = tape.opening(cross)
            rank59 = g['lanes']['actual']['median']
            original = g['lanes']['actual']['original']
            first = state['first_exit']
            require(final == legacy and final.reason == g['range_reason'] == ref['p17_reason']
                    and _wire(final.first_exit_at) == g['range_exit']
                    and final.first_exit_at == (first['at'] if first else None), 'P17_PARITY')
            require((contract, cross['direction'], cross['source'], cross['confirmed_at']) ==
                    (g['contract'], g['side'], g['source'], g['known'])
                    and ref['source_bar'] == g['source'] and rank59['action'] == ref['p17_action']
                    and D(cross['close']) == point['close']
                    and (D(ref['vwap']) if ref['vwap'] is not None else None) == point['vwap'], 'SIGNAL_REBIND')
            prefix = [r for r in tape.days[str(day)] if AT(r['bar_end']) <= at]
            thin = ENTRY.Tape(dict(product='jm', physical_contract=contract, frequencies={'15m':dict(bars=prefix)}))
            require(strict_opening(thin, cross, sessions) == final, 'TAPE_PREFIX')
            n = point['minutes']
            p = packets[day]
            clipped = minutes70.aggregate(sessions, raw[day][:n], p['amounts'][:n], cut=at)
            require(trace(clipped.values())[0][at] == state and clipped[at] == point, 'MINUTE_PREFIX')
            vwap = point['vwap']
            relation = None if vwap is None else 'ABOVE' if point['close'] > vwap else 'BELOW' if point['close'] < vwap else 'EQUAL'
            crossings[at] = dict(at=at, day=day, contract=contract, source=g['source'], side=g['side'],
                                 early=at<seam, original=original, rank59=rank59, p17=final.reason,
                                 clock=point['known_at'], close=point['close'], vwap=vwap, vwap_relation=relation,
                                 state=state)
    require(crossings.keys() == reference.keys() == gate_rows.keys() and len(crossings)==1379
            and c01 and c01['contract'] == prior['c01']['chart']['contract'], 'SCOPE')
    cases = [dict(label=r['label'], crossing=crossings[AT(r['decision']['at'])]) for r in prior['cases']]
    p18 = [dict(answer=r['answer'], crossing=crossings[AT(r['decision']['at'])]) for r in prior['p18']]
    reentered = [x for x in crossings.values() if x['state']['phase']=='INSIDE_AFTER_RETURN']
    qualified = [x for x in reentered if x['rank59']['action'] in risk.OPEN_ACTIONS]
    summary = dict(events=counters, signals=Counter(x['state']['phase'] for x in crossings.values()),
                   rank59=Counter(x['rank59']['action'] for x in crossings.values()),
                   rank59_wait_reasons=Counter(x['p17'] for x in crossings.values()
                                               if x['rank59']['action']=='WAIT_OPENING_RANGE'),
                   rank59_reentered=Counter(x['rank59']['action'] for x in reentered),
                   qualified_reentry_area=Counter(x['state']['area'] for x in qualified),
                   qualified_reentry_vwap=Counter(x['vwap_relation'] or 'UNPROVEN' for x in qualified),
                   original=Counter(x['original']['action'] for x in crossings.values()))
    return _wire(dict(protocol=PLAN, gate71=GATE71, reference69=minutes70.REFERENCE, snapshot=ex.sources,
                      summary=summary, days=sorted(days,key=lambda d:d['day']), c01=c01, p18=p18, cases=cases,
                      rows=[crossings[at] for at in sorted(crossings)]))


if __name__ == '__main__':
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and
                           not Path(sys.argv[1]).resolve().is_relative_to(Path('/tmp').resolve())):
        raise SystemExit('Optionally pass one local output directory under /tmp')
    print(ENTRY.store(Path(sys.argv[1]) if len(sys.argv) == 2 else OUTPUT,
                      report(minutes70.HISTORY.prepare(market_only=True))))

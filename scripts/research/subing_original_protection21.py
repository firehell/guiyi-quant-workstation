"""Independent same-contract cross-frequency and prior-high checks for opened JM tapes."""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D
from itertools import groupby
import json

from scripts.research import subing_original_five21 as five
from scripts.research import subing_original_thirty21 as thirty
from scripts.research.subing_original_chain_check import ROOT, read

OUT = ROOT / 'output/subing-original-evidence-21/protection'
REPORT = OUT / 'report.json'
PLAN = ROOT / 'docs/research/subing-original-protection21-protocol.md'
PLAN_SHA = '8da64b942458ae40d306232f3c06bd48c10cfac55fc280014914d2b08a2b2bbf'
SLOW_SHA = '941a2bae5b4097c3f73ad02c90fed57fece8a8ddd33b694992fc8ff62566e48f'
FIVE_REPORT = '3e7da2afc8fdc2529a81a83c465c8669533380c7ed876055a1aa83dd7d679529'
THIRTY_REPORT = 'd123a0b136e02be54e4ab76fafcbc1f1e09911aec7380992cf91d3674e075d44'
DT = datetime.fromisoformat
wire = five.inputs.source._wire


def _by_day(fast, slow):
    rank = [(day, s['contract']) for s in fast['segments'] for day in s['days']]
    if rank != list(map(tuple, slow['rank1'])) or len(dict(rank)) != len(rank):
        raise ValueError('PROTECTION21_RANK')
    result = {(d, c): {} for d, c in rank}

    def install(contract, block):
        for day, items in groupby(block['rows'], key=lambda r: r[1]):
            if (day, contract) in result:
                target = result[day, contract]
                if block['frequency'] in target:
                    raise ValueError('PROTECTION21_DUPLICATE')
                target[block['frequency']] = list(items)

    for s in fast['segments']:
        for block in s['series']:
            install(s['contract'], block)
    for block in slow['blocks']:
        if block['frequency'] == '30m':
            install(block['contract'], block)
    return result


def _reconcile(small, larger):
    """Compare to authoritative bars, consuming each physical 5m once per frequency."""
    offset = 0
    for bar in larger:
        stop = DT(bar[0])
        start = offset
        while offset < len(small) and DT(small[offset][0]) <= stop:
            offset += 1
        group = small[start:offset]
        if not group or DT(group[-1][0]) != stop or any(row[1] != bar[1] for row in group):
            raise ValueError('PROTECTION21_ENDPOINT')
        actual = (D(group[0][2]), max(D(row[3]) for row in group), min(D(row[4]) for row in group),
                  D(group[-1][5]), sum(D(row[6]) for row in group))
        if actual != tuple(map(D, bar[2:])):
            raise ValueError('PROTECTION21_OHLCV')
    if offset != len(small) or not offset:
        raise ValueError('PROTECTION21_UNUSED')


def _snapshot(bars, previous):
    """Search backward for the newest *confirmed* pivot and never revive a replaced one."""
    current = bars[-1]
    pivot = known = None
    for i in range(len(bars)-3, 0, -1):
        if bars[i].high > max(bars[i-1].high, bars[i+1].high):
            if bars[i].high > max(x.high for x in bars[i+2:]):
                pivot, known = bars[i].high, bars[i+1].known
            break
    return dict(contract=current.contract, frequency=current.frequency, day=current.trading_day,
                signal=current.end, previous_high=previous.high, previous_end=previous.end,
                local_high=pivot, local_known=known, day_high=max(row.high for row in bars))


def _trace(snapshot, signal, bars):
    if not snapshot['local_high'] or snapshot['local_known'] >= signal.end:
        raise ValueError('PROTECTION21_HIGH_UNPROVEN')
    prior = signal
    first, rows = {}, []
    for b in bars:
        if ((b.contract, b.frequency, b.trading_day) != (signal.contract, signal.frequency, signal.trading_day)
                or b.previous_end != prior.end or b.end <= prior.end or b.known != b.end):
            raise ValueError('PROTECTION21_TAPE')
        levels = dict(adjacent=prior.high, average=b.average, local=snapshot['local_high'], day=snapshot['day_high'])
        states = {}
        for name, price in levels.items():
            state = ('ABOVE' if b.close > price else 'EQUAL' if b.close == price
                     else 'ABOVE_THEN_BELOW' if b.high > price else 'BELOW')
            if state == 'ABOVE':
                first.setdefault(name, b.end)
            states[name] = state
        rows.append(dict(end=b.end, high=b.high, close=b.close, levels=levels, states=states))
        prior = b
    return dict(status='OBSERVED' if rows else 'NO_LATER_BAR', first=first, rows=rows)


def _audit_bars(frames, events, exclude, result, observed):
    by_day = defaultdict(list)
    previous = None
    for b, owned in frames:
        if owned:
            by_day[b.trading_day].append((previous, b))
        previous = b
    for day, pairs in by_day.items():
        bars = [b for _, b in pairs]
        for i, (previous, b) in enumerate(pairs):
            if previous is None or b.previous_end != previous.end or previous.known >= b.end:
                raise ValueError('PROTECTION21_PREVIOUS')
            if previous.dif < previous.dea or b.dif >= b.dea or exclude(b):
                continue
            key = b.contract, b.end
            observed[key].add(b.frequency)
            if b.frequency == '15m':
                continue
            verdict = events.pop(key)
            snap = _snapshot(bars[:i+1], previous)
            if verdict['prior_high'] is not None and (
                    snap['local_high'] != D(verdict['prior_high'])
                    or snap['local_known'] != DT(verdict['prior_high_known'])):
                raise ValueError('PROTECTION21_WRONG_PIVOT')
            if verdict['research'] == 'OPEN_SHORT':
                if (verdict['strict'] != 'WAIT_EVIDENCE' or verdict['prior_high'] is None
                        or b.close >= b.average or b.volume < previous.volume or previous.volume <= 0):
                    raise ValueError('PROTECTION21_OPEN')
                trace = _trace(snap, b, bars[i+1:])
                for n in range(1, len(trace['rows']) + 1):
                    prefix = _trace(snap, b, bars[i+1:i+1+n])
                    if prefix['rows'] != trace['rows'][:n]:
                        raise ValueError('PROTECTION21_FORWARD')
                result['paths'].append(dict(**snap, trace=trace))
            result['snapshots'].append(snap)


def _old_answer(bars, market, paths):
    """Do not merge a historical candidate lot with an Original signal, even for identical input."""
    cards = json.loads(read(ROOT / 'output/subing-demand-review-20261103-final/cards.json',
                            '9f7e693e4fe05cbc188ed3ce6508b13940f38ecefc5b3f2864e3263194e545b9'))
    answers = json.loads(read(ROOT / 'output/subing-demand-owner-20261103-10e9f571/owner-answers.json',
                              '10e9f571e1680b22c39d7bff4dae246c33362d69fa7baa37bbd4762428154415'))
    card, = [x for x in cards['cards'] if x['id'] == 'C05']
    answer = answers['answers']['C05']
    position = card['position']
    if (answers['dataset_id'] != cards['dataset_id'] or card['contract'] != 'JM2605'
            or len(card['bars']) != 64 or position['side'] != 'SHORT' or position['quantity'] != 1
            or answer['action'] != '申请全清'):
        raise ValueError('PROTECTION21_C05')
    end, opened = DT(card['at']), DT(position['layers'][0]['at'])
    index = {DT(r[0]): r for (d, c), scopes in market.items() if c == card['contract'] for r in scopes['30m']}
    window = [b for b in bars if b.end <= end][-64:]
    for original, calc in zip(card['bars'], window, strict=True):
        prices = index[calc.end]
        if (DT(original['time']) != calc.end or D(original['ema']) != calc.average
                or tuple(map(D, prices[2:6])) != tuple(D(str(original[f])) for f in ('open', 'high', 'low', 'close'))):
            raise ValueError('PROTECTION21_CARD_PRICE')
    path, = [p for p in paths if p['contract'] == card['contract'] and p['frequency'] == '30m'
             and p['signal'] == max(b.end for b in window if b.end < opened)]
    trail = [r for r in path['trace']['rows'] if opened < r['end'] <= end]
    if not trail or trail[-1]['end'] != end:
        raise ValueError('PROTECTION21_CARD_CUTOFF')
    return dict(card='C05', matching_bars=len(window), old_scenario_at=opened, signal=path['signal'],
                reviewed_at=end, owner=answer, comparison=trail, independent_score=None, entry_confirmed=False)


def _reports():
    return json.loads(read(five.REPORT, FIVE_REPORT)), json.loads(read(thirty.REPORT, THIRTY_REPORT))


def replay():
    read(PLAN, PLAN_SHA)
    five_report, thirty_report = _reports()
    fast = five.load()
    slow, seal = thirty.capture.load()
    if seal != SLOW_SHA:
        raise ValueError('PROTECTION21_SEAL')
    days = _by_day(fast, slow)
    for day in days.values():
        for frequency in ('15m', '30m'):
            _reconcile(day['5m'], day[frequency])
    result = dict(protocol=PLAN_SHA, days=len(days), checks={f: sum(len(d[f]) for d in days.values())
                  for f in ('5m', '15m', '30m')}, paths=[], snapshots=[], orders=[], independent_score=None)
    observed = defaultdict(set)
    overlap = five._public_overlap()
    charts, pending, _ = thirty.exclusions()
    fast_events = {(r['contract'], DT(r['end'])): r['action'] for r in five_report['events']}
    slow_events = {(r['identity'][0], DT(r['identity'][1])): r['verdict'] for r in thirty_report['death_events']
                   if not r['exclusion']}
    expected = {(freq, *identity) for freq, events in [('5m', fast_events), ('30m', slow_events)]
                for identity, verdict in events.items() if verdict['research'] == 'OPEN_SHORT'}
    if (len(fast_events) != len(five_report['events']) or len(slow_events) != sum(
            not r['exclusion'] for r in thirty_report['death_events'])):
        raise ValueError('PROTECTION21_DUPLICATE_EVENT')
    for _, quick, upper in five.cohorts(fast):
        for tape in (quick, upper):
            _audit_bars(tape, fast_events, lambda b: five._excluded(b, overlap), result, observed)
    reviewed = []
    for _, tape, _ in thirty.cohorts(slow, seal):
        _audit_bars(tape, slow_events, lambda b: thirty._excluded(b, charts, pending), result, observed)
        reviewed.extend(b for b, owned in tape if owned and b.contract == 'JM2605')
    actual = {(p['frequency'], p['contract'], p['signal']) for p in result['paths']}
    if fast_events or slow_events or len(actual) != len(result['paths']) or actual != expected:
        raise ValueError('PROTECTION21_UNMATCHED')
    result['c05'] = _old_answer(reviewed, days, result['paths'])
    result['groups'] = Counter('+'.join(sorted(v, key=lambda s: int(s[:-1]))) for v in observed.values())
    result['counts'] = Counter(row['frequency'] for row in result['snapshots'])
    result['live_pivots'] = Counter(row['frequency'] for row in result['snapshots'] if row['local_high'])
    return wire(result)


if __name__ == '__main__':
    facts = replay()
    thirty.capture.sealed_write(REPORT, thirty.capture.encode(facts))
    print({k: facts[k] for k in ('days', 'checks', 'groups', 'counts', 'live_pivots')})
    for row in facts['paths']:
        print(row['contract'], row['frequency'], row['signal'], row['trace']['status'], row['trace']['first'])

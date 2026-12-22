"""One completed-bar decision stream. No account or answer labels."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal as D

from scripts.research import subing_course_signals as base
from scripts.research.subing_course_market import check
from scripts.research.subing_structure import analyze

AT = datetime.fromisoformat
STAGES = ('structure', 'wait', 'protect', 'timing', 'stage', 'daily', 'focus', 'portfolio')


def enabled(variant, stage):
    return STAGES.index(variant) >= STAGES.index(stage)


def structures(physical):
    return {key: {freq: {AT(x['bar_end']): x for x in analyze(rows)}
                  for freq, rows in part.data.items()} for key, part in physical.items()}


def gate(event, point, bar, timing):
    if not point['ready']:
        return 'UNKNOWN_STRUCTURE'
    if point['false_break'] or point['break_status'] == 'OPPOSITE':
        return 'FAILED_BREAK'
    if point['in_box']:
        return 'RANGE'
    if event['reason'] != 'PASS' or not timing:
        return event['reason']
    if point['stage'] == 'LATE' and point['trend'] == event['side']:
        return 'LATE_TREND'
    distance = point['space_' + event['side'].lower()]
    if distance is not None and D(distance) < abs(D(bar['close']) - D(bar['ema'])) + 15:
        return 'SPACE'
    return 'PASS'


def follow(tape, freq, i, seed):
    rows, side = tape.rows[freq], seed['side']
    bar, prev = rows[i], rows[i-1]
    at = AT(bar['bar_end'])
    env = base.environment(rows[i-4:i+1], side)
    upper, prior = base.support(tape, freq, at, side)
    box = tape.opening(dict(bar, direction=side, frequency=freq)).reason
    extreme = D(bar['close']) > D(prev['high']) if side == 'LONG' else D(bar['close']) < D(prev['low'])
    reason = next((name for ok, name in (
        (env['aligned'], 'LOCAL_EMA'), (upper, 'UPPER_EMA'),
        (box == 'P17_RANGE_EXIT_CONFIRMED', 'OPENING_BOX'),
        (env['turns'] < 3 or env['impulse'], 'CHOP'),
        (env['impulse'] or (seed['reason'] == 'UPPER_EMA' and extreme), 'NOT_CONFIRMED')
    ) if not ok), 'PASS')
    return dict(seed, at=bar['bar_end'], source=bar['source'], kind='BREAK',
                reason=reason, prior=prior, opening=box, **env)


def stream(tape, freq, original, points, labels, variant):
    """A cross replaces any prior watch. No scanning forward for the best later bar."""
    timed, delayed = enabled(variant, 'timing'), enabled(variant, 'wait')
    live = None
    for i, bar in enumerate(tape.rows[freq]):
        stamp = bar['bar_end']
        event = original.get(stamp)
        if event and event['kind'] == 'CROSS':
            live = None
        elif not delayed:
            if not event or event['confirmation_only'] or not live or event['cross_at'] != live[0]['at']:
                continue
        elif live:
            seed, epoch, idx = live
            sign = 1 if seed['side'] == 'LONG' else -1
            if (bar['phase'] != 'OWNED' or bar['epoch'] != epoch or i - idx > 3
                    or bar['trading_day'] != seed['trading_day'] or not bar['factor_ready']
                    or sign * (D(str(bar['dif'])) - D(str(bar['dea']))) <= 0):
                live = None
                continue
            event = follow(tape, freq, i, seed)
        else:
            continue
        at = AT(stamp)
        point = points[at]
        check(event['source'] == point['source'] == bar['source'] and event['trading_day'] == bar['trading_day']
              and AT(point['confirmed_at']) == AT(bar['confirmed_at']), 'STRUCTURE_JOIN')
        label = labels[event['trading_day']] if labels is not None else None
        if label:
            check((label['active'] is None or label['known_at']) and
                  (not label['known_at'] or AT(label['known_at']) < at), 'FOCUS_TIME')
        why = gate(event, point, bar, timed)
        if enabled(variant, 'focus') and not (label and label['active'] is True):
            why = 'NOT_IN_FOCUS'
        age = i - live[2] if live else 0
        watch = event['near'] == 'NEAR' and why not in (
            'PASS', 'FAILED_BREAK', 'LATE_TREND', 'NOT_IN_FOCUS', 'UNKNOWN_STRUCTURE')
        if delayed:
            if not watch or age >= 3:
                live, watch = None, False
            elif not live:
                live = event, bar['epoch'], i
        else:
            watch = watch and event['kind'] == 'CROSS' and event['reason'] != 'PASS'
            live = (event, bar['epoch'], i) if watch else None
        yield dict(event, reason=why, initial_reason=event['reason'], age=age, structure=point,
                   attention=label, action='OPEN' if why == 'PASS' else 'OBSERVE' if watch else 'SKIP')


def observations(physical, rank, points, labels, variant):
    owners = {r['trading_day']: r['contract'] for r in rank}
    check(len(owners) == len(rank) and set(owners.values()) == set(physical), 'RANK')
    events = []
    for key, part in physical.items():
        tape = base.Tape(part.item)
        for freq in base.UPPER:
            raw = {r['at']: r for r in base.decisions(part, tape, freq, owners, None)}
            events.extend(stream(tape, freq, raw, points[key][freq], labels, variant))
    return sorted(events, key=lambda r: (AT(r['at']), r['frequency']))


def schedule(events, variant):
    chosen, groups = {}, defaultdict(list)
    for event in events:
        if event['reason'] == 'PASS':
            groups[AT(event['at'])].append(event)
    for at, rows in sorted(groups.items()):
        check(len({r['contract'] for r in rows}) == 1 and len({r['frequency'] for r in rows}) == len(rows),
              'MULTIPLE')
        if len({r['side'] for r in rows}) != 1:
            continue

        def priority(r):
            size = int(r['frequency'][:-1])
            if not enabled(variant, 'timing'):
                return (size,)
            return (r['structure']['trend'] == r['side'], r['impulse'], size)

        best = max(rows, key=priority)
        keys = ('contract', 'frequency', 'side', 'at', 'source', 'kind', 'cross_at', 'scale', 'structure')
        chosen[at] = dict({k: best[k] for k in keys}, origin=best['at'], wait=0)
    return chosen

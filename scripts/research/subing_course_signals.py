"""Causal, single-contract entry observations for the offline course study."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D

from scripts.research.subing_adaptive_entry47 import Tape
from scripts.research.subing_adaptive_rank59 import RankTape

AT = datetime.fromisoformat
UPPER = {'15m': '30m', '30m': '60m', '60m': '1d'}


def check(ok, reason):
    if not ok:
        raise ValueError('COURSE_ENTRY_' + reason)


def environment(rows, side):
    prev, bar = rows[-2:]
    at = AT(bar['bar_end'])
    ends = [AT(r['bar_end']) for r in rows]
    check(len(rows) == 5 and ends == sorted(set(ends)) and all(
        r['source'] and r['completed'] and r['quality'] == 'VERIFIED' and r['factor_ready']
        and r['epoch'] == bar['epoch'] and end <= AT(r['confirmed_at']) <= at + timedelta(seconds=2)
        for r, end in zip(rows, ends, strict=True))
        and all(AT(r['confirmed_at']) < at for r in rows[:-1]), 'PREFIX')
    high, low = max(D(r['high']) for r in rows[:-1]), min(D(r['low']) for r in rows[:-1])
    close = D(bar['close'])
    vol, previous = D(bar['volume']), D(prev['volume'])
    check(0 < low <= high and close > 0 and min(vol, previous) >= 0, 'PRICE_VOLUME')
    gaps = [D(r['close']) - D(r['ema']) for r in rows]
    turns = sum(a * b < 0 for a, b in zip(gaps, gaps[1:]))
    sign = 1 if side == 'LONG' else -1
    aligned = sign * gaps[-1] > 0 and sign * (D(bar['ema']) - D(prev['ema'])) > 0
    beyond = close > high if sign == 1 else close < low
    return dict(turns=turns, aligned=aligned, impulse=beyond and vol >= previous * 3 > 0,
                range_high=str(high), range_low=str(low), volume=str(vol), previous=str(previous))


def support(tape, freq, at, side):
    facts = []
    for upper in (('30m', '60m') if side == 'LONG' and freq == '15m' else (UPPER[freq],)):
        pair = tape.pair(upper, at, earlier=True)
        if not pair or not all(r['factor_ready'] for r in pair):
            return False, facts
        a, b = pair
        facts.append(dict(frequency=upper, known=b['confirmed_at'], source=b['source'],
                          gap=str(D(b['close']) - D(b['ema'])), slope=str(D(b['ema']) - D(a['ema']))))
    ok = D(facts[0]['gap']) * (1 if side == 'LONG' else -1) > 0
    if len(facts) == 2:
        ok = ok and D(facts[0]['slope']) * D(facts[1]['slope']) > 0
    return ok, facts


def decisions(part, tape, freq, owners, attention):
    rows = tape.rows[freq]
    estimator = RankTape(rows, contract=part.contract, frequency=freq)
    crosses = {AT(x['bar_end']): x for x in part.item['crossings'][freq]}
    check(len(crosses) == len(part.item['crossings'][freq]), 'DUPLICATE')
    pending = None
    for i, bar in enumerate(rows):
        at, day = AT(bar['bar_end']), bar['trading_day']
        if bar['phase'] != 'OWNED':
            pending = None
            continue
        cross = crosses.pop(at, None)
        if not cross and not pending:
            continue
        check(owners[day] == part.contract and tape.pair(freq, at), 'RANK_PAIR')
        if cross:
            scale = estimator.evaluate(cross)
            check(cross['source'] == bar['source'] and cross['confirmed_at'] == bar['confirmed_at'], 'SOURCE')
            side = cross['direction']
            pending, extra = None, False
        else:
            cross, epoch, scale, extra = pending
            side = cross['direction']
            if day != cross['trading_day'] or bar['epoch'] != epoch or (
                    D(str(bar['dif'])) - D(str(bar['dea']))) * (1 if side == 'LONG' else -1) <= 0:
                pending = None
                continue
        delayed = at != AT(cross['bar_end'])
        env = environment(rows[i-4:i+1], side)
        if delayed and not env['impulse']:
            continue
        upper, prior = support(tape, freq, at, side)
        box = tape.opening(dict(bar, direction=side, frequency=freq)).reason
        reason = next((why for ok, why in (
            (scale['verdict'] == 'NEAR', scale['verdict']),
            (env['aligned'], 'LOCAL_EMA'), (upper, 'UPPER_EMA'),
            (box == 'P17_RANGE_EXIT_CONFIRMED', 'OPENING_BOX'),
            (env['turns'] < 3 or env['impulse'], 'CHOP')) if not ok), 'PASS')
        # Only the retrospective JM control can keep watching after a first
        # failed impulse or an already eligible crossover.
        extra_next = delayed or reason == 'PASS'
        watch = scale['verdict'] == 'NEAR' and not (delayed and reason == 'PASS')
        pending = (cross, bar['epoch'], scale, extra_next) if watch and (not extra_next or attention is None) else None
        label = attention[day] if attention is not None else None
        if attention is not None:
            check(label and (label['known_at'] and AT(label['known_at']) < at or
                             label['known_at'] is None and label['active'] is None), 'SELECTION_TIME')
        yield dict(contract=part.contract, trading_day=day, at=at.isoformat(), source=bar['source'],
                   side=side, frequency=freq, kind='BREAK' if delayed else 'CROSS', cross_at=cross['bar_end'],
                   confirmation_only=extra, near=scale['verdict'],
                   references=scale['count'], scale=scale['source'], reason=reason,
                   opening=box, prior=prior, attention=label, **env)
    check(not crosses, 'MISSING_CROSS')


def observations(physical, rank, attention):
    owners = {r['trading_day']: r['contract'] for r in rank}
    check(len(rank) == len(owners) and set(owners.values()) == set(physical), 'SCOPE')
    if attention is not None:
        check(list(owners) == list(attention), 'DAYS')
    events = []
    for part in physical.values():
        tape = Tape(part.item)
        for freq in UPPER:
            events.extend(decisions(part, tape, freq, owners, attention))
    return sorted(events, key=lambda r: (AT(r['at']), r['frequency']))


def schedule(events, variant):
    check(variant in ('course', 'immediate', 'fixed15', 'attention', 'confirmed'), 'VARIANT')
    grouped = defaultdict(list)
    for r in events:
        if r['reason'] != 'PASS' or variant == 'immediate' and r['kind'] != 'CROSS':
            continue
        if variant == 'confirmed' and r['kind'] != 'BREAK':
            continue
        if variant != 'confirmed' and r.get('confirmation_only'):
            continue
        if variant == 'fixed15' and r['frequency'] != '15m':
            continue
        if variant == 'attention' and r['attention']['active'] is not True:
            continue
        grouped[AT(r['at'])].append(r)
    chosen = {}
    for at, rows in sorted(grouped.items()):
        check(len({r['contract'] for r in rows}) == 1 and len({r['frequency'] for r in rows}) == len(rows),
              'COLLISION')
        if len({r['side'] for r in rows}) > 1:
            continue
        winner = max(rows, key=lambda r: int(r['frequency'][:-1]))
        chosen[at] = dict({k: winner[k] for k in ('contract', 'frequency', 'side', 'at', 'source', 'kind',
                                                  'cross_at', 'scale')}, origin=winner['at'], wait=0)
    return chosen

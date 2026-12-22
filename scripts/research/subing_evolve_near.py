"""A single volatility-normalized crossing hypothesis, before observation and scheduling."""
from collections import defaultdict
from decimal import Decimal as D

from app.backtest_center.codec import digest
from scripts.research import subing_relearn_signals as common
from scripts.research.subing_course_market import check

AT = common.AT


def classify(height, mean_tr, rank):
    check(rank in ('NEAR', 'FAR', 'UNPROVEN') and height is not None and D(str(height)).is_finite(), 'HEIGHT')
    if rank == 'UNPROVEN' or mean_tr is None:
        return 'UNPROVEN'
    scale = D(mean_tr)
    check(scale.is_finite() and scale > 0, 'RANGE')
    return 'NEAR' if abs(D(str(height))) * 2 <= scale else 'FAR'


def seed(event, tape, part):
    row = common.seed(event, tape, 'rules')
    freq, at = row['frequency'], AT(row['at'])
    a, b = tape.pair(freq, at)
    cross = common.cross_point((float(a['dif']), float(a['dea'])), float(b['dif']), float(b['dea']))
    band = common.breadth.width(part, row)
    near = classify(cross.height, band['mean_tr'], row['near'])
    upper, _ = common.base.support(tape, freq, at, row['side'])
    reason = next((why for ok, why in (
        (row['aligned'], 'LOCAL_EMA'), (near == 'NEAR', near), (upper, 'UPPER_EMA'),
        (row['opening'] == 'P17_RANGE_EXIT_CONFIRMED', 'OPENING_BOX'),
        (row['turns'] < 3 or row['impulse'], 'CHOP')) if not ok), 'PASS')
    evidence = dict(height=str(cross.height), at=row['at'], sources=[a['source'], b['source']], band=band)
    return dict(row, reason=reason, near=near, geometry=evidence, scale=digest([row['scale'], evidence, near]))


def derive(physical, raw, points, labels):
    grouped = defaultdict(list)
    for event in raw:
        if event['kind'] == 'CROSS':
            grouped[event['contract'], event['frequency']].append(event)
    events = []
    for (key, freq), crosses in grouped.items():
        part = physical[key]
        tape = common.base.Tape(part.item)
        original = {e['at']: seed(e, tape, part) for e in crosses}
        check(len(original) == len(crosses), 'CROSS_COUNT')
        taken = None
        for e in common.dynamic.stream(tape, freq, original, points[key][freq], labels, 'daily'):
            if taken == e['cross_at']:
                continue
            detail = common.facts(tape, e)
            why, light = common.qualify(e, detail, 'rules')
            if why == 'PASS':
                taken, action = e['cross_at'], 'OPEN'
            else:
                action = 'OBSERVE' if e['action'] == 'OBSERVE' else 'SKIP'
            events.append(dict(e, check_reason=e['reason'], reason=why, action=action, facts=detail,
                               band=common.breadth.width(part, e), light=light, quick=False))
    return sorted(events, key=lambda e: (AT(e['at']), e['frequency']))

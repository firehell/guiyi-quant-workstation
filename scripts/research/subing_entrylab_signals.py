"""Fixed comparisons of already eligible openings. No change to the observation clock."""
from bisect import bisect_left
from decimal import Decimal as D
from statistics import median

from guiyi_quant import subing_original_risk29 as timing
from scripts.research import subing_relearn_add as evidence, subing_relearn_signals as common
from scripts.research.subing_course_market import check

AT = common.AT
ARMS = ('location', 'impulse', 'force', 'align', 'flow', 'clock', 'trail')
PARENT = dict(location='rules', impulse='rules', force='location', align='force', flow='force',
              clock='location', trail='force')


def ahead(e):
    """None alone cannot distinguish a crossed barrier from absent pivot history."""
    side, point = e['side'], e['structure']
    level = 'high' if side == 'LONG' else 'low'
    latest = point['recent_' + level]
    if latest is None:
        return 'UNKNOWN'
    check(AT(point[level + '_known_at']) <= AT(point['confirmed_at']), 'LEVEL_TIME')
    sign = 1 if side == 'LONG' else -1
    if point['space_' + side.lower()] is not None or sign * (D(e['facts']['close']) - D(latest)) <= 0:
        return 'BLOCKED'
    return 'CLEAR'


def passed(side, close, rows):
    check(side in ('LONG', 'SHORT') and len(rows) == 4, 'REFERENCE_FOUR')
    if side == 'LONG':
        return D(close) > max(D(r['high']) for r in rows)
    return D(close) < min(D(r['low']) for r in rows)


def same_clock(rows, cur):
    """Use only the previous five eligible observations of the same session end clock."""
    at = AT(cur['bar_end'])
    slot = at.astimezone(timing.LOCAL).time()
    seen, sample = {cur['trading_day']}, []
    for row in reversed(rows):
        if row['epoch'] != cur['epoch'] or row['phase'] != 'OWNED':
            break
        time = AT(row['bar_end'])
        if time.astimezone(timing.LOCAL).time() != slot:
            continue
        if (row['trading_day'] in seen or row['trading_day'] >= cur['trading_day']
                or not (row['completed'] and row['quality'] == 'VERIFIED' and row['source']
                        and time <= AT(row['confirmed_at']) < at and D(row['volume']) >= 0)):
            return []
        sample.append(dict(through=row['bar_end'], known=row['confirmed_at'], source=row['source'],
                           day=row['trading_day'], volume=str(row['volume'])))
        seen.add(row['trading_day'])
        if len(sample) == 5:
            return sample
    return []


def observe(part, minutes, e):
    freq, at = e['frequency'], AT(e['at'])
    i = bisect_left(part.ends[freq], at)
    rows = part.data[freq]
    cur, prev = rows[i], rows[i - 1]
    check(i >= 4 and cur['bar_end'] == e['at'] and cur['source'] == e['source'] and e['aligned']
          and e['near'] == 'NEAR' and e['facts']['local'] == 'ALIGNED'
          and D(cur['volume']) == D(e['volume']) and D(prev['volume']) == D(e['previous']), 'ENTRY_JOIN')
    breaking = passed(e['side'], cur['close'], rows[i-4:i])
    check(e['impulse'] == (breaking and D(cur['volume']) >= 3 * D(prev['volume']) > 0), 'IMPULSE')
    tr = e['band']['mean_tr']
    stretch = None
    if tr and i >= 5 and rows[i-5]['epoch'] == cur['epoch']:
        old = rows[i-5]
        check(old['completed'] and old['quality'] == 'VERIFIED' and old['source']
              and AT(old['bar_end']) <= AT(old['confirmed_at']) < AT(prev['bar_end']), 'PRIOR_BREAK')
        stretch = (D(e['facts']['gap']) > 2 * D(tr)
                   and passed(e['side'], prev['close'], rows[i-5:i-1]))
    oi = []
    for row in (prev, cur):
        physical = evidence._terminal(minutes, part, row)
        if not physical or physical.open_interest is None:
            oi = []
            break
        check(physical.open_interest >= 0, 'OPEN_INTEREST')
        oi.append(dict(through=row['bar_end'], source=physical.source_identity, value=str(physical.open_interest)))
    return dict(space=ahead(e), breakout=breaking, stretched=stretch, interest=oi,
                clock=same_clock(rows[:i], cur))


def reason(e, proof, arm):
    check(arm in ARMS and e['reason'] == 'PASS' and e['action'] == 'OPEN', 'ENTRY_FAMILY')
    if arm == 'impulse':
        return 'PASS' if e['impulse'] else 'NO_IMPULSE'
    if e['structure']['break_status'] == 'INVALID' or not proof['breakout']:
        return 'NO_CLEAR_BREAK'
    if proof['space'] != 'CLEAR':
        return 'PIVOT_' + proof['space']
    if proof['stretched'] is not False:
        return 'EXTENSION' if proof['stretched'] else 'EXTENSION_UNKNOWN'
    if arm == 'location':
        return 'PASS'
    if arm == 'clock':
        sample = proof['clock']
        if len(sample) != 5:
            return 'CLOCK_UNKNOWN'
        base = median(D(x['volume']) for x in sample)
        return 'PASS' if D(e['volume']) >= 3 * base > 0 else 'CLOCK_VOLUME'
    if not e['impulse']:
        return 'NO_IMPULSE'
    if arm == 'align' and not all(x and x['trend'] for x in e['facts']['upper'].values()):
        return 'UPPER_CONFLICT'
    if arm == 'flow':
        oi = proof['interest']
        if len(oi) != 2:
            return 'OI_UNKNOWN'
        if D(oi[1]['value']) <= D(oi[0]['value']):
            return 'OI_NOT_UP'
    return 'PASS'


def derive(inputs, raw, points, labels):
    physical = inputs[-1]
    base = common.produce(physical, raw, points, labels)['rules']
    streams = {arm: [] for arm in ARMS}
    for e in base:
        proof = observe(physical[e['contract']], inputs[3], e) if e['action'] == 'OPEN' else None
        for arm, events in streams.items():
            if proof is None:
                events.append(e)
                continue
            why = reason(e, proof, arm)
            events.append(dict(e, entry_check=proof, reason=why, action='OPEN' if why == 'PASS' else 'SKIP'))
    check(streams['trail'] == streams['force'], 'ENTRY_PARITY')
    return streams

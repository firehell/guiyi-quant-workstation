"""Only completed, verified physical prefixes. Never import account outcomes or owner labels."""
from bisect import bisect_left
from decimal import Decimal as D

from app.backtest_center.codec import digest
from guiyi_quant.indicators import ema
from scripts.research import subing_four_signals as first
from scripts.research.subing_course_market import check

common, AT = first.common, first.AT
ARMS = ('lead', 'daily', 'swing', 'confirm')


def daily_index(rows):
    """Reset at the same discontinuities as the physical EMA21, checking its seed against the archive."""
    result = {}
    epoch = None
    for r in rows:
        if not r['completed'] or r['quality'] != 'VERIFIED':
            epoch = None
            continue
        check(r['epoch'] is not None and r['source'] and AT(r['bar_end']) <= AT(r['confirmed_at']), 'DAY_POINT')
        if epoch != r['epoch']:
            epoch = r['epoch']
            a, b = ema.initial_ema_state(21), ema.initial_ema_state(60)
        price = float(r['close'])
        a, short = ema.step_ema(a, price, bar_end=r['bar_end'])
        b, long = ema.step_ema(b, price, bar_end=r['bar_end'])
        if r['ema'] is not None:
            check(short.valid and short.ready and D(str(short.value)) == D(r['ema']), 'EMA21_PARITY')
        if long.ready and long.valid:
            result[r['bar_end']] = str(long.value)
    return result


def sign_of(side):
    check(side in ('LONG', 'SHORT'), 'SIDE')
    return 1 if side == 'LONG' else -1


def higher(part, event, daily):
    at = AT(event['at'])
    i = bisect_left(part.ends['1d'], at) - 1
    check(i >= 0, 'DAY_ORDER')
    row = part.data['1d'][i]
    parent = event['facts']['upper']['1d']
    check(parent and parent['known'] == row['confirmed_at'] and parent['source'] == row['source']
          and AT(row['bar_end']) <= AT(row['confirmed_at']) < at, 'STRICT_DAY')
    long = daily.get(row['bar_end'])
    sign = sign_of(event['side'])
    close = D(row['close'])
    against = sign * (close - D(row['ema'])) < 0
    check(against == parent['against'], 'DAY_DIRECTION')
    return dict(at=row['bar_end'], known=row['confirmed_at'], close=row['close'], source=row['source'],
                ema21=row['ema'], ema60=long, opposed=None if long is None else
                against and sign * (close - D(long)) < 0)


def leading(rows, bar, sign):
    if len(rows) < 10 or any(r['epoch'] != bar['epoch'] or not r['factor_ready'] for r in rows):
        return None
    check(len(rows) == 10 and all(r['completed'] and r['quality'] == 'VERIFIED' and r['source']
          and AT(r['bar_end']) <= AT(r['confirmed_at']) < AT(n['bar_end'])
          for r, n in zip(rows, [*rows[1:], bar], strict=True)), 'PRIOR_TEN')
    slope = ema.ema21_slope_10_bps_per_bar([float(r['ema']) for r in rows])
    check(slope is not None, 'SLOPE')
    return dict(source=digest([r['source'] for r in rows]), through=rows[-1]['confirmed_at'],
                slope=str(slope), aligned=sign * D(str(slope)) > 0)


def level(point, sign, close, at):
    edge = 'high' if sign > 0 else 'low'
    value = point['recent_' + edge]
    if not point['ready'] or value is None:
        return None
    known = point[edge + '_known_at']
    check(AT(point[edge + '_at']) < AT(known) <= AT(point['confirmed_at']) < at, 'SWING_CLOCK')
    box = point['box_' + edge] if point['in_box'] else None
    if point['in_box']:
        check(box and AT(point['box_known_at']) <= AT(point['confirmed_at']), 'BOX_CLOCK')
    return dict(price=value, at=point[edge + '_at'], known=known, box=box, source=point['source'],
                beyond=sign * (close - D(value)) > 0 and (box is None or sign * (close - D(box)) > 0))


def observe(part, event, points, daily):
    f, at, sign = event['frequency'], AT(event['at']), sign_of(event['side'])
    i = bisect_left(part.ends[f], at)
    rows = part.data[f]
    bar = rows[i]
    last = points[part.ends[f][i-1]]
    check(i and part.ends[f][i] == at and bar['source'] == event['source'] and event['aligned']
          and rows[i-1]['source'] == last['source'] and rows[i-1]['epoch'] == bar['epoch']
          and AT(last['confirmed_at']) < at, 'LEAD_CLOCK')
    return dict(lead=leading(rows[max(0, i-10):i], bar, sign), daily=higher(part, event, daily),
                swing=level(last, sign, D(bar['close']), at))


def apply(event, evidence, arm):
    check(arm in ARMS and event['action'] == 'OPEN', 'PARENT')
    why = None
    if arm == 'lead':
        if not evidence['lead'] or not evidence['lead']['aligned']:
            why = 'LEAD_SLOPE'
    elif arm == 'daily':
        contrary = evidence['daily']['opposed']
        if contrary is not False:
            why = 'DAILY_OPPOSED' if contrary else 'DAILY_WARMUP'
    elif not evidence['swing'] or not evidence['swing']['beyond']:
        why = 'OBSERVE_THREE' if arm == 'confirm' else 'SWING_NOT_BROKEN'
    row = dict(event, launch=evidence)
    return row if not why else dict(row, action='OBSERVE' if why == 'OBSERVE_THREE' else 'SKIP',
                                    path='BLOCK', reason=why, light=False, rejected=[why])


def still_valid(bar, point, original, sign):
    """Only called after each new close. A failed observation can never be reactivated."""
    return (bar['phase'] == 'OWNED' and bar['trading_day'] == original['trading_day']
            and bar['completed'] and bar['quality'] == 'VERIFIED' and bar['source'] and bar['factor_ready']
            and point['ready'] and not point['false_break'] and point['break_status'] not in ('INVALID', 'OPPOSITE')
            and sign * (D(bar['close']) - D(bar['ema'])) > 0
            and sign * (D(bar['close']) - D(original['evidence']['edge'])) > 0
            and sign * (D(str(bar['dif'])) - D(str(bar['dea']))) > 0)


def candidates(part, f, points, events):
    """Advance observations chronologically, never modify the bar that started a wait."""
    tape = common.base.Tape(part.item)
    pending = None
    for i, bar in enumerate(part.data[f]):
        hit = events.get(bar['bar_end'])
        if hit and (hit['kind'] == 'CROSS' or hit['reason'] == 'OBSERVE_THREE' or hit['action'] == 'OPEN'):
            pending = (i, bar, hit) if hit['reason'] == 'OBSERVE_THREE' else None
            continue
        if not pending:
            continue
        start, anchor, original = pending
        at = AT(bar['bar_end'])
        point = points[at]
        if anchor['epoch'] != bar['epoch'] or not still_valid(bar, point, original, sign_of(original['side'])):
            pending = None
            continue
        check(i - start <= 3 and AT(part.data[f][i-1]['confirmed_at']) < at <= AT(bar['confirmed_at'])
              and point['source'] == bar['source'] and point['confirmed_at'] == bar['confirmed_at'], 'B3_STEP')
        if i != start + 3:
            continue
        pending = None
        check(not hit or hit['cross_at'] == original['cross_at'] and hit['action'] != 'OPEN', 'B3_COLLISION')
        seed = {k: original[k] for k in ('contract', 'frequency', 'cross_at', 'trading_day', 'side', 'near', 'scale')}
        # Follow only reconstructs the current context. Its legacy impulse test does not certify B3.
        sample = common.dynamic.follow(tape, f, i, dict(seed, reason='OBSERVE_THREE'))
        sample.update(structure=point, age=3, launch_origin=original['at'], initial_reason='OBSERVE_THREE',
                      launch_sources=[b['source'] for b in part.data[f][start:i+1]],
                      band=common.breadth.width(part, sample), quick=False, confirmation_only=True)
        sample['facts'] = common.facts(tape, sample)
        yield original, sample


def settle(original, now, line):
    check(AT(original['at']) < AT(now['at']) and now['source'] == line['source']
          and AT(line['known_at']) <= AT(now['structure']['confirmed_at']), 'B3_LINE')
    mean = first.joint.conservative(line)
    mean.update(source=line['source'], known_at=line['known_at'], pin=digest(line))
    detail = now['facts']
    day = detail['upper']['1d']
    at = AT(now['at']).astimezone(common.timing.LOCAL)
    before_tail = str(at.date()) != now['trading_day'] or at.time() < common.timing.TAIL_CLOCK
    # Current four-bar extreme is a distinct observation from the level being tested.
    view = first.inspect(now, original['evidence']['geometry'], None, mean)
    view.update(current_edge=view['edge'], edge=original['evidence']['edge'], held_three=True)
    gates = (
        (before_tail, 'B3_TAIL'),
        (now['aligned'] and detail['local'] == 'ALIGNED', 'LOCAL_EMA'),
        (now['band']['mean_tr'] and D(detail['gap']) >= D(now['band']['tick']), 'B3_GAP'),
        (not view['confirmed'] and view['space'] in ('FULL', 'CLEAR', 'SHORT'), 'B3_STRUCTURE'),
        (now['opening'] == 'P17_RANGE_EXIT_CONFIRMED', 'OPENING_BOX'),
        (all(detail['upper'].values()) and day and (day['same_side'] or day['against'])
         and not day['weakening'], 'B3_DAY'),
        (D(now['volume']) > 0 and detail['supports']['midpoint'] is True, 'B3_ACTIVITY'),
        (mean['side'] is True and mean['opening_known'] and
         (not mean['chase'] or mean['minutes'] >= 20 and mean['stable']), 'B3_MEAN'),
    )
    failures = [why for passed, why in gates if not passed]
    return dict(now, reason=failures[0] if failures else 'PASS', rejected=failures,
                action='SKIP' if failures else 'OPEN', light=not failures,
                path='BLOCK' if failures else 'TACTICAL', evidence=view)


def delayed(inputs, points, rows):
    physical = inputs[-1]
    lookup = {}
    for e in rows:
        table = lookup.setdefault((e['contract'], e['frequency']), {})
        check(e['at'] not in table, 'DUPLICATE_EVENT')
        table[e['at']] = e
    waiting = [pair for (k, f), table in lookup.items() if any(e['reason'] == 'OBSERVE_THREE' for e in table.values())
               for pair in candidates(physical[k], f, points[k][f], table)]
    if not waiting:
        return rows
    lines = first.joint.vwap.observe(inputs, [e for _, e in waiting])
    for (original, current), line in zip(waiting, lines, strict=True):
        table = lookup[current['contract'], current['frequency']]
        table[current['at']] = settle(original, current, line)
    return sorted((e for t in lookup.values() for e in t.values()), key=lambda r: (AT(r['at']), r['frequency']))


def derive(inputs, raw, points, labels):
    parent = first.derive(inputs, raw, points, labels)['probe']
    streams = {arm: [] for arm in ARMS}
    daily = {}
    for event in parent:
        if event['action'] != 'OPEN':
            for rows in streams.values():
                rows.append(event)
            continue
        key, f = event['contract'], event['frequency']
        part = inputs[-1][key]
        if key not in daily:
            daily[key] = daily_index(part.data['1d'])
        evidence = observe(part, event, points[key][f], daily[key])
        for arm in ARMS:
            streams[arm].append(apply(event, evidence, arm))
    streams['confirm'] = delayed(inputs, points, streams['confirm'])
    return dict(probe=parent, **streams)

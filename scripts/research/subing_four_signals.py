"""Offline opening contrasts. No card identities, answers, outcomes or portfolio decisions here."""
from bisect import bisect_left
from decimal import Decimal as D
from statistics import median

from app.backtest_center.codec import digest
from scripts.research import subing_relearn_joint as joint, subing_relearn_signals as common
from scripts.research.subing_course_market import check

ARMS = ('core', 'local', 'probe', 'trail', 'hour')
AT = common.AT
VERSION = 'subing_four_signals_v1'


def classify(height, price, tr, previous):
    if previous == 'UNPROVEN' or tr is None:
        return 'UNPROVEN'
    check(previous in ('FAR', 'NEAR') and D(tr) > 0 and price > 0, 'GEOMETRY')
    return 'NEAR' if abs(height) * 200 <= price and 4 * abs(height) <= 3 * D(tr) else 'FAR'


def geometry(part, e):
    """Measure the intersection rather than the two final endpoints."""
    f, at = e['frequency'], AT(e['at'])
    i = bisect_left(part.ends[f], at)
    a, b = part.data[f][i-1:i+1]
    check(e['kind'] == 'CROSS' and i and b['source'] == e['source'] and AT(b['bar_end']) == at
          and AT(a['confirmed_at']) < at and a['epoch'] == b['epoch'], 'CROSS_CLOCK')
    point = common.cross_point((float(a['dif']), float(a['dea'])), float(b['dif']), float(b['dea']))
    check(point.cross == ('GOLDEN' if e['side'] == 'LONG' else 'DEATH'), 'CROSS_SIGN')
    h = D(str(point.height))
    tr, price = e['band']['mean_tr'], D(b['close'])
    check(h.is_finite() and price > 0 and (not tr or D(tr) > 0), 'CROSS_SCALE')
    near = classify(h, price, tr, e['rank_near'])
    return dict(height=str(h), price=str(price), tr=tr, verdict=near,
                at=e['at'], sources=[a['source'], b['source']], prior=e['band']['past'])


def activity(part, e):
    """Prior twenty completed bars of this physical epoch, only for extended entries."""
    f, at = e['frequency'], AT(e['at'])
    i = bisect_left(part.ends[f], at)
    bars = part.data[f]
    rows = bars[max(0, i-20):i]
    if len(rows) != 20 or not all(r['epoch'] == bars[i]['epoch'] for r in rows):
        return None
    check(bars[i]['source'] == e['source'] and all(
        r['completed'] and r['source'] and r['quality'] == 'VERIFIED' and D(r['volume']) >= 0
        and AT(r['bar_end']) <= AT(r['confirmed_at']) < at for r in rows), 'VOL_PREFIX')
    return dict(median=str(median(D(r['volume']) for r in rows)), sources=digest([r['source'] for r in rows]))


def inspect(e, position, band, mean):
    s, side, detail = e['structure'], e['side'], e['facts']
    sign = 1 if side == 'LONG' else -1
    edge = e['range_high' if sign > 0 else 'range_low']
    distance = s['space_' + side.lower()]
    level = s['recent_high' if sign > 0 else 'recent_low']
    gap = D(detail['gap'])
    tr = e['band']['mean_tr']
    breaking = sign * (D(detail['close']) - D(edge)) > 0
    warning = 'TOP' if sign > 0 else 'BOTTOM'
    previous = e['prior']
    upper = bool(previous and sign * D(previous[0]['gap']) > 0 and
                 (len(previous) == 1 or D(previous[0]['slope']) * D(previous[1]['slope']) > 0))
    check(e['impulse'] == (breaking and D(e['volume']) >= 3 * D(e['previous']) > 0), 'BREAK_VOLUME')
    space = None if not level else (
        'CLEAR' if distance is None and sign * (D(detail['close']) - D(level)) > 0 else
        'FULL' if distance and D(distance) >= gap + 15 else
        'SHORT' if distance and D(distance) >= gap else 'THIN')
    return dict(geometry=position, activity=band, mean=mean, edge=edge, breakout=breaking, upper=upper,
                warning=s['divergence'] == warning, confirmed=s['confirmed_divergence'] == warning,
                stretched=bool(tr and gap > 2 * D(tr)), space=space, distance=distance)


def route(e, proof):
    s, detail = e['structure'], e['facts']
    day = detail['upper']['1d']
    mean = proof['mean']
    near = proof['geometry']['verdict']
    vol, prev = D(e['volume']), D(e['previous'])
    at = AT(e['at']).astimezone(common.timing.LOCAL)
    late = str(at.date()) == e['trading_day'] and at.time() >= common.timing.TAIL_CLOCK
    conditions = (
        (e['aligned'] and detail['local'] == 'ALIGNED', 'LOCAL_EMA'),
        (near != 'UNPROVEN' and e['band']['mean_tr'] is not None, 'UNKNOWN_SCALE'),
        (s['ready'] and s['break_status'] != 'INVALID', 'UNKNOWN_STRUCTURE'),
        (not s['false_break'] and s['break_status'] != 'OPPOSITE', 'FAILED_BREAK'),
        (not proof['confirmed'], 'CONFIRMED_DIVERGENCE'),
        (e['opening'] == 'P17_RANGE_EXIT_CONFIRMED', 'OPENING_BOX'),
        (all(detail['upper'].values()) and day and (day['same_side'] or day['against']), 'UPPER_UNKNOWN'),
        (day and not day['weakening'], 'DAY_WEAKENING'),
        (D(detail['gap']) >= D(e['band']['tick']), 'TOUCH_EMA'),
        (proof['breakout'], 'NO_LOCAL_BREAK'),
        (vol > prev > 0, 'VOLUME'),
        (detail['supports']['midpoint'] is True, 'MIDPOINT'),
        (mean['side'] is True, 'INTRADAY_DIRECTION'),
        (mean['opening_known'], 'OPENING_UNKNOWN'),
        (not mean['chase'] or mean['minutes'] >= 20 and mean['stable'], 'WAIT_STABLE'),
        (proof['space'] in ('CLEAR', 'FULL', 'SHORT'), 'NO_ROOM'),
    )
    reject = [r for ok, r in conditions if not ok]
    if reject:
        return 'BLOCK', reject
    tactical = (not proof['upper'] or day['against'] or s['in_box']
                or proof['space'] == 'SHORT' or e['turns'] >= 3)
    extended = near == 'FAR' or proof['stretched'] or (s['stage'] == 'LATE' and s['trend'] == e['side'])
    if tactical:
        if late or extended or e['kind'] != 'CROSS' or vol < 2 * prev:
            return 'BLOCK', ['TACTICAL_NOT_CONFIRMED']
        return 'TACTICAL', []
    if extended:
        sample = proof['activity']
        if (not e['impulse'] or e['kind'] != 'CROSS' or not sample
                or not vol >= 3 * D(sample['median']) > 0):
            return 'BLOCK', ['EXTENDED_NOT_CONFIRMED']
        return 'FAR', []
    if e['kind'] != 'CROSS' and e['reason'] != 'PASS':
        return 'BLOCK', ['UNCONFIRMED_FOLLOW']
    return 'TREND', []


def apply(e, evidence, arm, taken):
    check(arm in ARMS, 'ARM')
    path, reject = route(e, evidence)
    if arm == 'hour' and e['frequency'] != '60m':
        reject = ['HOUR_ONLY', *reject]
    if path == 'TACTICAL' and arm == 'core':
        reject = ['TACTICAL_OFF']
    if path == 'FAR' and arm in ('core', 'local'):
        reject = ['FAR_OFF']
    key = e['contract'], e['frequency'], e['cross_at']
    if key in taken:
        reject = ['ALREADY_USED']
    if not reject:
        taken.add(key)
    choice = path if not reject else 'BLOCK'
    light = choice in ('TACTICAL', 'FAR') or (choice == 'TREND' and evidence['mean']['chase'])
    # Preserve the parent's support observations, including its own MACD vote, for audit only.
    return dict(e, parent_reason=e['reason'], parent_action=e['action'], parent_near=e['near'],
                parent_scale=e['scale'], scale=digest([VERSION, e['scale'], evidence['geometry']]),
                near=evidence['geometry']['verdict'], path=choice, evidence=evidence, rejected=reject,
                action='SKIP' if reject else 'OPEN', reason=reject[0] if reject else 'PASS', light=light)


def derive(inputs, raw, points, labels):
    physical = inputs[-1]
    base = common.produce(physical, raw, points, labels)['price']
    streams, taken = {a: [] for a in ARMS}, {a: set() for a in ARMS}
    geometry_at = {}
    for e, line in zip(base, joint.vwap.observe(inputs, base), strict=True):
        key = e['contract'], e['frequency'], e['cross_at']
        part = physical[e['contract']]
        if e['kind'] == 'CROSS':
            check(key not in geometry_at, 'CROSS_DUPLICATE')
            geometry_at[key] = geometry(part, e)
        check(key in geometry_at and AT(line['known_at']) <= AT(e['structure']['confirmed_at'])
              and line['source'] == e['source'], 'EVIDENCE_TIME')
        mean = joint.conservative(line)
        mean.update(source=line['source'], known_at=line['known_at'], pin=digest(line))
        proof = inspect(e, geometry_at[key], activity(part, e), mean)
        for arm, rows in streams.items():
            rows.append(apply(e, proof, arm, taken[arm]))
    check(streams['probe'] == streams['trail'], 'SAME_DECISIONS')
    return streams

"""Completed, physical prefix only. Compare course-based hypotheses, never read owner answers."""
from bisect import bisect_left
from collections import defaultdict
from decimal import Decimal as D

from app.backtest_center.codec import digest
from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY
from guiyi_quant import subing_original_risk29 as timing
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_breadth_replay as breadth
from scripts.research import subing_course_signals as base
from scripts.research import subing_dynamic_signals as dynamic
from scripts.research.subing_course_market import check
from scripts.research.subing_direction import direction

AT = dynamic.AT
ARMS = ('rules', 'price', 'probe', 'resonance', 'flex')


def relative(close, dif, dea):
    """A testable price-relative proxy. No universal numerical definition was supplied."""
    peak = max(abs(D(str(dif))), abs(D(str(dea))))
    price = D(close)
    check(price.is_finite() and price > 0 and peak.is_finite(), 'PRICE_SCALE')
    return 'NEAR' if peak * 200 <= price else 'FAR'


def context(pair, at, side):
    if not pair or not all(r['factor_ready'] for r in pair):
        return None
    a, b = pair
    check(AT(a['confirmed_at']) < AT(b['bar_end']) <= AT(b['confirmed_at']) < at, 'TREND_TIME')
    sign = 1 if side == 'LONG' else -1
    gap = sign * (D(b['close']) - D(b['ema']))
    slope = sign * (D(b['ema']) - D(a['ema']))
    impulse = sign * (D(str(b['dif'])) - D(str(b['dea'])))
    before = sign * (D(str(a['dif'])) - D(str(a['dea'])))
    risk = D(b['close']) < D(a['low']) if side == 'LONG' else D(b['close']) > D(a['high'])
    return dict(same_side=gap > 0, against=gap < 0, weakening=gap > 0 and risk and impulse < before,
                trend=gap > 0 and slope > 0, source=b['source'], known=b['confirmed_at'])


def seed(event, tape, arm):
    """Keep the original rank verdict, but verify the cross and rederive the bar-level facts."""
    freq, side, at = event['frequency'], event['side'], AT(event['at'])
    check(event['kind'] == 'CROSS' and event['contract'] == tape.contract and freq in base.UPPER
          and side in ('LONG', 'SHORT') and event['at'] == event['cross_at'], 'CROSS_ID')
    pair = tape.pair(freq, at)
    check(pair, 'CROSS_PAIR')
    a, b = pair
    check(b['phase'] == 'OWNED' and b['source'] == event['source'] and b['bar_end'] == event['at']
          and b['trading_day'] == event['trading_day']
          and AT(b['confirmed_at']) <= at + INTRADAY_AVAILABILITY, 'CROSS_ID')
    i = bisect_left(tape.ends[freq], at)
    env = base.environment(tape.rows[freq][max(0, i - 4):i + 1], side)
    cross = cross_point((float(a['dif']), float(a['dea'])), float(b['dif']), float(b['dea']))
    check(cross.cross == ('GOLDEN' if side == 'LONG' else 'DEATH'), 'CROSS_DIRECTION')
    opening = tape.opening(dict(b, direction=side, frequency=freq)).reason
    check(event['opening'] == opening and all(event[k] == value for k, value in env.items()), 'CROSS_FACTS')
    upper, prior = base.support(tape, freq, at, side)
    check(event['prior'] == prior, 'CROSS_TREND')
    rank = event['near']
    check(rank in ('NEAR', 'FAR', 'UNPROVEN') and event['scale'], 'CROSS_RANK')
    price = relative(b['close'], b['dif'], b['dea'])
    near = rank if arm == 'rules' or rank == 'UNPROVEN' else price
    reason = next((why for ok, why in (
        (env['aligned'], 'LOCAL_EMA'), (near == 'NEAR', near), (upper, 'UPPER_EMA'),
        (opening == 'P17_RANGE_EXIT_CONFIRMED', 'OPENING_BOX'),
        (env['turns'] < 3 or env['impulse'], 'CHOP')) if not ok), 'PASS')
    scale = digest([arm != 'rules', event['scale'], b['source'], rank, price, near])
    clean = {k: v for k, v in event.items() if k not in (
        'action', 'attention', 'structure', 'initial_reason', 'age')}
    return dict(clean, reason=reason, rank_near=rank, price_near=price, near=near, scale=scale)


def middle(rows, side):
    """Compare with the 21-close arithmetic middle. Never substitute for EMA21."""
    if len(rows) != 21 or any(x['epoch'] != rows[-1]['epoch'] or not x['factor_ready'] for x in rows):
        return None
    at = AT(rows[-1]['bar_end'])
    check(all(x['completed'] and x['quality'] == 'VERIFIED' and x['source'] and
              AT(x['bar_end']) <= AT(x['confirmed_at']) < at for x in rows[:-1]), 'MIDDLE_PREFIX')
    total = sum(D(x['close']) for x in rows)
    return (1 if side == 'LONG' else -1) * (D(rows[-1]['close']) * 21 - total) > 0


def facts(tape, e):
    freq, at, side = e['frequency'], AT(e['at']), e['side']
    prev, bar = tape.pair(freq, at)
    check(bar['source'] == e['source'], 'ENTRY_CLOCK')
    i = bisect_left(tape.ends[freq], at)
    sign = 1 if side == 'LONG' else -1
    local = direction(side, bar['close'], bar['ema'])
    aligned = local == 'ALIGNED' and direction(side, bar['ema'], prev['ema']) == 'ALIGNED'
    check(aligned == e['aligned'], 'LOCAL_TREND_DRIFT')
    horizons = ('30m', '60m', '1d') if freq == '15m' else ('60m', '1d') if freq == '30m' else ('1d',)
    upper = {f: context(tape.pair(f, at, earlier=True), at, side) for f in horizons}
    point = e['structure']
    signals = dict(macd=e['near'] == 'NEAR' and sign * (D(str(bar['dif'])) - D(str(bar['dea']))) > 0,
                   volume=D(e['volume']) > D(e['previous']) > 0,
                   midpoint=middle(tape.rows[freq][max(0, i - 20):i + 1], side),
                   breakout=point['break_side'] == side and point['break_status'] in ('OUTSIDE', 'CONFIRMED'))
    return dict(local=local, ema=bar['ema'], close=bar['close'], upper=upper, supports=signals,
                n=sum(v is True for v in signals.values()), gap=str(abs(D(bar['close']) - D(bar['ema']))))


def qualify(e, detail, arm):
    """Directions are non-negotiable. A light trial is a separate order-size hypothesis."""
    day = detail['upper']['1d']
    point = e['structure']
    if not e['aligned']:
        return 'LOCAL_EMA', False
    if not day or not day['same_side'] and not day['against']:
        return 'DAY_UNKNOWN', False
    if day['weakening']:
        return 'DAY_WEAKENING', False
    at = AT(e['at']).astimezone(timing.LOCAL)
    if day['against'] and timing.TAIL_CLOCK <= at.time() and str(at.date()) == e['trading_day']:
        return 'COUNTER_TAIL', False
    if (arm == 'probe' and e['kind'] == 'CROSS' and e['impulse']
            and e['opening'] == 'P17_RANGE_EXIT_CONFIRMED' and e['rank_near'] != 'UNPROVEN'
            and point['ready'] and not point['false_break'] and not point['in_box']
            and point['break_status'] not in ('OPPOSITE', 'INVALID') and all(detail['upper'].values())
            and e['initial_reason'] in ('PASS', 'FAR', 'UPPER_EMA')
            and dynamic.gate(dict(e, reason='PASS'), point, detail, True) == 'PASS'
            and (e['near'] == 'FAR' or e['rank_near'] == 'FAR' or e['initial_reason'] == 'UPPER_EMA')):
        return 'PASS', True
    if e['reason'] != 'PASS':
        return e['reason'], False
    if arm == 'resonance':
        if not all(u and u['trend'] for u in detail['upper'].values()):
            return 'TIMEFRAME_DISAGREEMENT', False
        if detail['n'] < 3 or any(x is None for x in detail['supports'].values()):
            return 'INSUFFICIENT_SUPPORT', False
    return 'PASS', False


def produce(physical, raw, points, labels):
    grouped = defaultdict(list)
    for event in raw:
        if event['kind'] == 'CROSS':
            grouped[event['contract'], event['frequency']].append(event)
    streams = {a: [] for a in ARMS}
    for (key, freq), crosses in grouped.items():
        part = physical[key]
        tape = base.Tape(part.item)
        for mode in ('rules', 'price'):
            arms = ARMS[:1] if mode == 'rules' else ARMS[1:]
            original = {e['at']: seed(e, tape, mode) for e in crosses}
            check(len(original) == len(crosses), 'SOURCE_COUNT')
            taken = {}
            for e in dynamic.stream(tape, freq, original, points[key][freq], labels, 'daily'):
                detail = facts(tape, e)
                band = breadth.width(part, e)
                for arm in arms:
                    if taken.get(arm) == e['cross_at']:
                        continue
                    why, light = qualify(e, detail, arm)
                    if why == 'PASS':
                        taken[arm] = e['cross_at']
                        action = 'OPEN'
                    else:
                        action = 'OBSERVE' if e['action'] == 'OBSERVE' else 'SKIP'
                    label = e['attention']
                    quick = bool(arm == 'flex' and why == 'PASS' and band['mean_tr'] is not None
                                 and label and label['efficiency'] is not None
                                 and (label['side'] != e['side'] or D(label['efficiency']) < D('0.5')))
                    streams[arm].append(dict(e, check_reason=e['reason'], reason=why, action=action,
                                             facts=detail, band=band, light=light, quick=quick))
    return {a: sorted(events, key=lambda e: (AT(e['at']), e['frequency'])) for a, events in streams.items()}


def select(events):
    """A26: only the largest fully eligible period, abstain on opposite directions."""
    selected = dynamic.schedule(events, 'wait')
    passed = {(AT(e['at']), e['frequency']): e for e in events if e['action'] == 'OPEN'}
    for at, s in selected.items():
        e = passed[at, s['frequency']]
        check(e['aligned'] and e['side'] == s['side'] and e['source'] == s['source'], 'ELIGIBLE')
        s.update(counter=e['facts']['upper']['1d']['against'], light=e['light'], quick=e['quick'],
                 target=e['band']['mean_tr'], ema=e['facts']['ema'])
    return selected

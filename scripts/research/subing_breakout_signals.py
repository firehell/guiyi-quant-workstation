"""Pre-entry comparisons on the audited 60m opportunity stream. No look-ahead classifications."""
from decimal import Decimal as D

from app.backtest_center.codec import digest
from scripts.research import subing_four_signals as original
from scripts.research.subing_course_market import check

ARMS = ('short3', 'triple', 'inside', 'clock', 'interest', 'sync', 'start', 'route', 'joint')
FIELDS = ('inner', 'clock', 'interest', 'lower', 'day', 'turn', 'swing')
AT = original.AT


def short_eligible(e):
    stamp = AT(e['at']).astimezone(original.common.timing.LOCAL)
    late = str(stamp.date()) == e['trading_day'] and stamp.time() >= original.common.timing.TAIL_CLOCK
    extended = e['evidence']['stretched'] or (e['structure']['stage'] == 'LATE' and e['structure']['trend'] == e['side'])
    return (not late and not extended and e['kind'] == 'CROSS' and e['near'] == 'NEAR'
            and D(e['volume']) >= 2 * D(e['previous']) > 0)


def launch(p):
    return p['swing'] and (p['turn'] or p['day'])


def classify(e, p, arm):
    check(arm in ARMS and e['action'] == 'OPEN' and e['reason'] == 'PASS' and e['frequency'] == '60m'
          and e['facts']['local'] == 'ALIGNED' and e['aligned'] and not e['quick']
          and e['evidence']['breakout'] and D(e['volume']) > D(e['previous']) > 0, 'BREAKOUT_PARENT')
    check(all(type(p[k]) is bool or (p[k] is None and k in FIELDS[:4]) for k in FIELDS), 'BREAKOUT_PROOF')
    path = e['path']
    triple = D(e['volume']) >= 3 * D(e['previous'])
    check(e['impulse'] is triple and path in ('TREND', 'TACTICAL', 'FAR')
          and (path != 'FAR' or triple and e['light'])
          and (path != 'TACTICAL' or short_eligible(e) and e['light']), 'BREAKOUT_CLASS')
    if path == 'TREND' and arm in ('start', 'route', 'joint') and not launch(p):
        if arm == 'start' or not short_eligible(e):
            return 'NO_TREND_START'
        path = 'TACTICAL'
    if not triple:
        if arm == 'triple' or (arm == 'short3' and path == 'TACTICAL'):
            return 'BELOW_TRIPLE'
        if arm in ('inside', 'joint') and p['inner'] is not True:
            return 'INNER_UNKNOWN' if p['inner'] is None else 'NO_INNER_VOLUME'
    if arm == 'clock' and p['clock'] is not True:
        return 'CLOCK_UNKNOWN' if p['clock'] is None else 'CLOCK_LOW'
    if arm == 'interest' and p['interest'] is not True:
        return 'INTEREST_UNKNOWN' if p['interest'] is None else 'INTEREST_NOT_UP'
    if arm in ('sync', 'joint') and path == 'TACTICAL' and p['lower'] is not True:
        return 'LOWER_UNKNOWN' if p['lower'] is None else 'LOWER_CONFLICT'
    return path


def revise(e, p, arm):
    result = classify(e, p, arm)
    if result == e['path']:
        return e
    if result == 'TACTICAL':
        return dict(e, path=result, light=True)
    return dict(e, path='BLOCK', action='SKIP', reason=result, rejected=[result], light=False)


def change(rows, proofs, arm):
    it = iter(proofs)
    result = []
    for e in rows:
        if e['action'] != 'OPEN':
            check(e['reason'] != 'PASS', 'BREAKOUT_INACTIVE')
            result.append(e)
            continue
        p = next(it, None)
        check(p and all(e[k] == p[k] for k in ('contract', 'source', 'at', 'side', 'trading_day')), 'BREAKOUT_JOIN')
        result.append(revise(e, p['facts'], arm))
    check(next(it, None) is None, 'BREAKOUT_SURPLUS')
    return result


def transform(rows, proofs, prefixes, arm):
    """Repeat each classification from only the independently recomputed parent and evidence prefixes."""
    check(arm in ARMS and prefixes, 'BREAKOUT_ARM')
    events, cuts = change(rows, proofs, arm), []
    for cut in prefixes:
        def clip(items):
            return [r for r in items if r['contract'] == cut['contract'] and r['trading_day'] <= cut['through']]
        before = clip(rows)
        check(len(before) == cut['events'] and digest(before) == cut['sha256'], 'BREAKOUT_CUT')
        early = change(before, clip(proofs), arm)
        check(early == clip(events), 'BREAKOUT_PREFIX')
        cuts.append(dict(cut, sha256=digest(early)))
    return events, cuts

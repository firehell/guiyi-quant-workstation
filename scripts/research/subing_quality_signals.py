"""Research only. Single changes to already approved 60m signals, before clock arbitration."""
from decimal import Decimal as D

from app.backtest_center.codec import digest
from guiyi_quant import subing_original_risk22 as risk
from scripts.research.subing_course_market import check

ARMS = ('room', 'range', 'harvest', 'handover', 'quick', 'no_tactical', 'light')
EXIT_ONLY = ('harvest', 'handover')
BLOCK = dict(room='LIMITED_SPACE', range='RANGE_UNRESOLVED', no_tactical='SKIP_TACTICAL')


def zone(row):
    s = row['structure']
    first = (s['break_status'] == 'OUTSIDE' and s['bars_after_break'] == 0
             and s['break_side'] == row['side'] and s['break_at'] == row['at'])
    return s['in_box'] or row['turns'] >= 3 or first


def revise(row, arm):
    check(arm in ARMS, 'QUALITY_ARM')
    if row['action'] != 'OPEN':
        return row
    path, gap = row['path'], D(row['facts']['gap'])
    check(row['frequency'] == '60m' and row['facts']['local'] == 'ALIGNED' and gap > 0
          and path in ('TACTICAL', 'TREND', 'FAR') and (path == 'TREND' or row['light'])
          and not row['quick'], 'QUALITY_PARENT')
    if arm == 'room':
        ctx = row['evidence']
        if ctx['space'] == 'CLEAR':
            check(ctx['distance'] is None, 'CLEAR_DISTANCE')
            return row
        check(ctx['space'] in ('SHORT', 'FULL') and D(ctx['distance']) >= gap, 'KNOWN_DISTANCE')
        if D(ctx['distance']) >= 2 * (gap + risk.OFFSET):
            return row
    elif arm == 'range':
        if not zone(row) or (not row['structure']['in_box'] and row['impulse']):
            return row
    elif arm == 'no_tactical':
        if path != 'TACTICAL':
            return row
    elif arm == 'quick' and path == 'TACTICAL':
        check(D(row['band']['mean_tr']) > 0, 'QUICK_TARGET')
        return dict(row, quick=True)
    elif arm == 'light' and path == 'TREND' and not row['light']:
        tr = D(row['band']['mean_tr'])
        check(tr > 0, 'LIGHT_TARGET')
        return dict(row, light=True) if gap > tr else row
    else:
        return row
    return dict(row, action='SKIP', path='BLOCK', light=False, reason=BLOCK[arm], rejected=[BLOCK[arm]])


def transform(initial, arm, previous):
    """Transform a proven prefix independently, without filling a veto with a later signal."""
    rows = [revise(e, arm) for e in initial]
    cuts = []
    for c in previous:
        def sliced(events):
            return [e for e in events if e['contract'] == c['contract'] and e['trading_day'] <= c['through']]
        old = sliced(initial)
        check(len(old) == c['events'] and digest(old) == c['sha256'], 'QUALITY_CUT')
        early = [revise(e, arm) for e in old]
        check(early == sliced(rows), 'QUALITY_PREFIX')
        cuts.append(dict(c, sha256=digest(early)))
    check(cuts, 'QUALITY_CUTS')
    return rows, cuts

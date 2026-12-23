"""Retrospective control cohort. No entry filter, repricing or hypothetical fills."""
from decimal import Decimal as D, localcontext

from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_carry_causes as causes, subing_carry_report as carry
from scripts.research import subing_launch_outcomes as outcomes, subing_quality_audit as audit
from scripts.research.subing_course_market import AT, check


def positive(bars, body, stats, observed, measured):
    """Freeze the original held rounds still open and favorable on close three."""
    check(carry.index(body, stats, set(observed)) == observed, 'QUALITY_CONTROL_INDEX')
    events = {(e['contract'], e['frequency'], AT(e['at']), e['side']): e
              for e in body['filters'] if e['action'] == 'OPEN'}
    needed = {(k[0], k[2]) for k in observed}
    following = outcomes._successors(bars, needed) if needed else {}
    totals = {path: causes._metric() for path in ('all', *causes.PATHS)}
    keys = set()
    with localcontext(MONEY_CONTEXT):
        for row, fills, _, _ in causes._closed(body, bars, stats['rounds']):
            key = carry.key(row)
            if key not in observed:
                continue
            contract, side, freq, signal, _ = key
            pair, at = (contract, freq), AT(signal)
            event = events[*pair, at, side]
            check(outcomes._classify(bars, following, event)[1] == 'held', 'QUALITY_CONTROL_EDGE')
            anchor = bars[*pair, at][1]
            third = AT(outcomes._three(following, pair, anchor)[-1]['bar_end'])
            if not AT(fills[0]['native_fill_at']) <= third < AT(fills[-1]['native_fill_at']):
                continue
            _, mark = causes._marks(following, pair, anchor, fills, 1 if side == 'LONG' else -1, third)
            if mark == 'positive':
                check(key not in keys, 'QUALITY_CONTROL_DUPLICATE')
                keys.add(key)
                for path in ('all', event['path']):
                    causes._add(totals[path], causes._metric(D(row['net'])))
        for path, total in totals.items():
            check(total == measured[path]['third_mark']['positive'], 'QUALITY_CONTROL_SUM')
    return keys


def _actions(body, stats, after, exact):
    """Only native close receipts and effective 60m-to-daily changes in the paired round."""
    paths = dict(harvest='TREND', quick='TACTICAL', handover='TREND', far_exit='FAR')
    groups = {name: set() for name in paths}
    if not exact:
        return groups
    receipts = {f['native_order_id']: audit.ACTIONS[reason][0]
                for (_, _, reason), fills in audit._requests(body).items() for f in fills}
    # These arms never use the early (3–5 close) rule, the only transfer needing bars in _closed.
    check(all('early' not in (m['handover'] or {}) for m in body['management']), 'QUALITY_EARLY')
    days = {AT(m['handover']['active_since']) for m in body['management']
            if m['handover'] and m['handover']['active_frequency'] == '1d' and len(m.get('quality_days', ())) == 3}
    seen = set()
    for row, fills, _, transferred in causes._closed(body, {}, stats['rounds']):
        key = carry.key(row)
        if key not in exact:
            continue
        seen.add(key)
        path = after[key][0]
        actions = [receipts[f['native_order_id']] for f in fills if f['native_order_id'] in receipts]
        if transferred and path == 'TREND':
            start, end = AT(fills[0]['native_fill_at']), AT(fills[-1]['native_fill_at'])
            check(row['frequency'] == '60m' and any(start < t < end for t in days), 'QUALITY_DAILY')
            actions.append('handover')
        if actions:
            check(len(actions) == 1 and path == paths[actions[0]], 'QUALITY_COHORT_ACTION')
            groups[actions[0]].add(key)
    check(seen == exact, 'QUALITY_COHORT_CLOSED')
    return groups


def compare(keys, before, after, body, stats):
    """Keep the control horizon fixed. A matched early exit is eligible, a skipped entry is not."""
    check(keys <= before.keys() and carry.index(body, stats, set(after)) == after, 'QUALITY_COHORT_INDEX')
    missing = keys - after.keys()
    different = {k for k in keys - missing if before[k][:-1] != after[k][:-1]}
    exact = keys - missing - different
    wins = {k for k in keys if before[k][-1] > 0}
    losses = {k for k in keys if before[k][-1] < 0}
    result = dict(count=len(keys), wins=len(wins), losses=len(losses), flat=len(keys - wins - losses),
                  trend_multi_losses=sum(before[k][0] == 'TREND' and before[k][1] >= 2 for k in losses),
                  missing=len(missing), different=len(different), missing_losses=len(missing & losses),
                  different_losses=len(different & losses), matched=len(exact), matched_losses=len(exact & losses),
                  matched_wins=len(exact & wins))
    groups = _actions(body, stats, after, exact)
    with localcontext(MONEY_CONTEXT):
        for name, cohort in [('', exact), *groups.items()]:
            prefix = name + '_' if name else ''
            if name:
                result[prefix + 'count'] = len(cohort)
                result[prefix + 'losses'] = len(cohort & losses)
            result[prefix + 'fixed'] = sum(after[k][-1] > 0 for k in cohort & losses)
            result[prefix + 'lost'] = sum(after[k][-1] <= 0 for k in cohort & wins)
            result[prefix + 'net'] = str(sum((after[k][-1] - before[k][-1] for k in sorted(cohort)), D(0)))
    return result

"""Descriptive paired readback of already audited native accounts, one cost at a time."""
from datetime import date, datetime
from decimal import Context, Decimal as D, localcontext
from zoneinfo import ZoneInfo

from app.backtest_center.codec import digest
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_breakout_report as report
from scripts.research.subing_course_market import check

CONTROL, CANDIDATE = 'far_before', 'skip_surge'
ARMS = (CONTROL, CANDIDATE)
INITIAL = D('1000000')
LOCAL = ZoneInfo('Asia/Shanghai')


def _calendar(days):
    check(days and list(days) == sorted(set(days)) and all(
        date.fromisoformat(day).isoformat() == day for day in days), 'PAIR_CALENDAR')


def daily(body, stats):
    """Use settlement equity, including idle and marked days. Never infer a missing day."""
    days, rows = body['evaluation_trading_days'], body['native_settlements']
    _calendar(days)
    check(len(rows) == len(days) == stats['days'] and body['evaluation_initial_position'] == 'FLAT'
          and D(body['evaluation_initial_equity']) == INITIAL, 'PAIR_START')
    previous, returns = INITIAL, {}
    with localcontext(MONEY_CONTEXT):
        for day, row in zip(days, rows, strict=True):
            at = datetime.fromisoformat(row['at'])
            check(row['trading_day'] == day and at.tzinfo and at.astimezone(LOCAL).date().isoformat() == day,
                  'PAIR_SETTLEMENT_DAY')
            equity = D(row['equity'])
            check(D(row['previous_equity']) == previous and equity.is_finite() and equity > 0, 'PAIR_EQUITY')
            returns[day] = equity / previous - 1
            previous = equity
        check(previous - INITIAL == D(stats['net']), 'PAIR_TERMINAL')
    return returns


def _without_win(nets):
    best = max(nets, default=D(0))
    return str(sum(nets) - best) if best > 0 else None


def _summary(rows, products):
    total, accounts = report.base.summarize(rows, products)
    detail, closed = {}, []
    for product in products:
        stats = rows[product]
        nets = list(report.base.settled(stats).values())
        detail[product] = dict(rate=report.old.rate(stats['wins'], stats['closed']),
                               low_count=stats['closed'] < 30, without_trade=_without_win(nets))
        closed.extend(nets)
    return dict(total=total, accounts=accounts, detail=detail, without_trade=_without_win(closed),
                positive=sorted(p for p in products if D(accounts[p]['closed_net']) > 0))


def _effect(days, differences, a, b):
    enough_days = len(days) >= 60
    enough_rounds = min(a['closed'], b['closed']) >= 30
    pairs = [(day, str(value)) for day, value in zip(days, differences, strict=True)]
    return dict(status='DESCRIPTIVE_ONLY' if enough_days and enough_rounds else 'DESCRIPTIVE_LOW_COUNT',
                enough_days=enough_days, enough_rounds=enough_rounds,
                mean_daily_return_delta=str(sum(differences) / len(days)), daily_sha256=digest(pairs))


def _paired_days(returns, products, days, before, after):
    # Aggregate the complete cross-section first. A batch of 20 accounts on one date is one observation.
    by_product, sums = {}, [D(0)] * len(days)
    for p in products:
        original, trial = (returns[arm][p] for arm in ARMS)
        check(all(isinstance(r, D) and r.is_finite() and r > -1 for x in (original, trial) for r in x.values()),
              'PAIR_RETURN')
        diffs = [trial[day] - original[day] for day in days]
        for i, delta in enumerate(diffs):
            sums[i] += delta
        by_product[p] = _effect(days, diffs, before['accounts'][p], after['accounts'][p])
    panel = [value / len(products) for value in sums]
    return dict(_effect(days, panel, before['total'], after['total']), days=len(days), full_blocks=len(days) // 5,
                calendar_sha256=digest(days), by_product=by_product)


def economics(before, after, rounds):
    """Describe the registered hurdles. No single cost or historical result establishes confirmation."""
    a, b = before['total'], after['total']
    return dict(changed=any(rounds.get(k, 0) for k in ('base_only', 'new_only', 'improved', 'impaired')),
                wins=b['wins'] * a['closed'] > a['wins'] * b['closed'],
                net=D(b['net']) > max(D(0), D(a['net'])),
                closed_net=D(b['closed_net']) > max(D(0), D(a['closed_net'])),
                breadth=b['positive'] > a['positive'] and b['positive'] * 2 > b['expected'],
                closed_breadth=b['closed_positive'] > a['closed_positive'] and b['closed_positive'] * 2 > b['expected'],
                drawdown=D(b['median_dd']) <= D(a['median_dd']),
                without_best=D(b['without_best']) > 0 and D(b['closed_without_best']) > 0,
                without_trade=after['without_trade'] is not None and D(after['without_trade']) > 0)


def compare(records, returns, products, days, tick):
    """Caller verifies run identities, costs and the authoritative calendar before supplying the matrix."""
    _calendar(days)
    check(type(tick) is int and tick in report.TICKS and products and len(set(products)) == len(products)
          and records.keys() == returns.keys() == set(ARMS), 'PAIR_SCOPE')
    seen = set()
    for arm in ARMS:
        check(records[arm].keys() == returns[arm].keys() == set(products), 'PAIR_PRODUCTS')
        for p in products:
            stats = records[arm][p]
            uid = stats['run_id']
            check(isinstance(uid, str) and uid and uid not in seen, 'PAIR_RUN')
            seen.add(uid)
            check(list(returns[arm][p]) == list(days) and stats['days'] == len(days), 'PAIR_DAYS')
    # Keep the development report's account precision and the native settlement precision separate.
    with localcontext(Context(prec=28)):
        before, after = (_summary(records[arm], products) for arm in ARMS)
        rounds = report.base.paired(records[CANDIDATE], records[CONTROL])
        flags = dict(economics(before, after, rounds), rounds=rounds)
    with localcontext(MONEY_CONTEXT):
        paired = _paired_days(returns, products, days, before, after)
    return dict(tick=tick, status=paired['status'], far_before=before, skip_surge=after,
                compare=flags, paired=paired)

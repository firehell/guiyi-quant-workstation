"""Reconcile openings that exist at only one cost in four sealed JM accounts."""
from collections import defaultdict
from decimal import Decimal as D
import json
import sys

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_adaptive_friction60 as friction
from scripts.research import subing_adaptive_legs66 as plans
from scripts.research import subing_adaptive_pause70 as pause
from scripts.research import subing_original_quotes88 as quotes
from scripts.research import subing_original_replay89 as old
from scripts.research import subing_original_replay92 as new

AT, ZERO = cohort.AT, D(0)
DIRECT = 'FIRST_MINUTE_QUOTE'
P7 = 'P7_STREAK'


def check(ok, reason):
    if not ok:
        raise ValueError('SWITCH95_' + reason)


def book(report, market, risk_market, ticks, signals):
    check(report['slippage_ticks'] == ticks and D(report['fee_factor']) == 1, 'COST_MODE')
    rounds = friction.audit_rounds(report, market, D(1), ticks)
    snapshot = friction.snapshot(report)
    attempts, logs, requests = friction.retry.attempts(report)
    check(snapshot[0].keys() == signals.keys() and rounds.keys() <= signals.keys(), 'ATTEMPT_COHORT')
    preflight = {AT(row['at']): row for row in report['preflight']}
    check(len(preflight) == len(report['preflight']) == len(attempts) and
          preflight.keys() == {key[2] for key in signals}, 'PREFLIGHT_COHORT')
    review = pause.audit(report, risk_market, coords=(ticks, ticks))
    blocked = {AT(row['at']): row for row in review['paused_signals']}
    clocks = {key[2]: row for key, row in signals.items()}
    work = pause.frontier(report['order_events'], clocks, {AT(r['at']): r for r in attempts.values()})
    fills = defaultdict(list)
    for key, trade in rounds.items():
        for leg in trade.legs:
            fills[AT(leg['fill_at'])].append(dict(anchor=key, leg=leg))
    count = plans.check_plans(report, market, (ticks, ticks))
    return dict(report=report, snapshot=snapshot, rounds=rounds, requests=requests, logs=logs,
                preflight=preflight, work=work, blocked=blocked, fills=fills,
                risk_counts=dict(halts=len(review['halts']), reviews=len(review['reviews']), plans=count))


def state(book, key):
    at = key[2]
    work = book['work'][at]
    held = [dict(anchor=anchor, position=trade.path.position, quantity=trade.path.quantity(at),
                 opening=trade.legs[0])
            for anchor, trade in book['rounds'].items()
            if trade.path.entered <= at and trade.path.quantity(at) > 0]
    check(len(held) <= 1, 'SINGLE_INVENTORY')
    pending = []
    for identifier in work['pending']:
        relevant = [r for r in book['logs'][identifier] if
                    r['status'] == 'PENDING' and AT(r['at']) <= AT(book['snapshot'][0][key]['known_at'])]
        check(bool(relevant), 'PENDING_ORIGIN')
        pending.append(dict(id=identifier, receipt=relevant[-1]))
    return dict(held=held, pending=pending, clock_events=work['at_clock'],
                clock_fills=book['fills'].get(at, ()), pause=book['blocked'].get(at))


def reason(left, right, paired, position, first_quote, witness):
    other = right if position == 1 else left
    status = cohort.actual_result(other)
    if paired == 'PAIRED_FIRST' and status == cohort.OUTSIDE:
        check(position == 1 and (other['terminal']['status'], first_quote['shape'],
              first_quote['size_compatible']) == ('REJECTED', 'ONE_ONLY', True), 'DIRECT_QUOTE')
        return DIRECT
    if status == pause.STREAK:
        stopped = witness['pause']
        check(not other['request'] and stopped and stopped['scenario'] in (
              'SAME_TRADING_DAY', 'OUTSIDE_CURRENT_COMPLETION') and len(stopped['losses']) == 3
              and not (witness['held'] or witness['pending'] or witness['clock_events'] or witness['clock_fills']),
              'P7_WITNESS')
        return P7
    if status == pause.OCCUPIED:
        check(not other['request'], 'OCCUPIED_HAS_REQUEST')
        if witness['clock_events'] or witness['clock_fills']:
            return 'SAME_CLOCK_CHANGE'
        if witness['held']:
            return 'CARRIED_POSITION'
        check(witness['pending'], 'OCCUPIED_WITNESS')
        return 'WORKING_ORDER'
    return ('OTHER_SUBMITTED:' if other['issued'] else 'OTHER_PRE_SUBMISSION:') + status


def prior_path(book, key, through):
    attempt = book['snapshot'][0][key]
    check(AT(attempt['known_at']) <= through, 'PRIOR_ATTEMPT_CLOCK')
    history = [r for r in book['logs'].get(attempt.get('request_id'), ()) if AT(r['at']) <= through]
    position = book['rounds'].get(key)
    legs = [leg for leg in position.legs if AT(leg['fill_at']) <= through] if position else []
    lots = sum(leg['quantity'] if leg['action'] == 'OPEN' else -leg['quantity'] for leg in legs)
    return dict(attempt=attempt, events=history, legs=legs, lots=lots,
                closed_net=(sum((D(leg['gross'])-D(leg['fee']) for leg in legs), ZERO)
                            if legs and lots == 0 else None))


def preceding_paths(key, books, blocked):
    """Compare just the observed prefixes of the round(s) causing the gate."""
    anchors = {r['anchor'] for r in blocked['held']}
    pause_here = blocked['pause']
    if pause_here:
        anchors.update((r['contract'], r['side'], AT(r['signal'])) for r in pause_here['losses'])
    return [dict(anchor=anchor, paths=[prior_path(b, anchor, key[2]) for b in books])
            for anchor in sorted(anchors, key=lambda r:r[2])]


def isolated(key, signal, books, market, index, factors):
    owner, = (i for i, b in enumerate(books, 1) if key in b['rounds'])
    winner, absent = books[owner-1], books[2-owner]
    trade = winner['rounds'][key]
    orders = [cohort.request_at(b, key, market) for b in books]
    known = AT(signal['confirmed_at'])
    check(all(AT(o['attempt']['known_at']) == known and o['attempt']['evidence'] == signal['evidence']
              for o in orders), 'SIGNAL_KNOWN_AND_SOURCE')
    venue = quotes.first_active(index, market, key[0], known)
    evidence = []
    for report, order in zip(books, orders, strict=True):
        quotes.terminal_order(order, venue)
        evidence.append(quotes.p6_evidence(report, order['request'], factors[key[0]], signal)
                        if order['request'] else None)
    filled = trade.legs[0]
    check(venue['at'] == AT(filled['fill_at']) and venue['reason'] == 'FIRST_NATIVE_MINUTE'
          and cohort.actual_result(orders[owner-1]) == 'OPEN', 'TRADED_CLOCK')
    minute = market.rows[key[0], venue['at']]
    physical = cohort.symmetric_quote(minute, key[1], filled['quantity'])
    price = physical['quotes'][owner-1]
    check(physical['size_compatible'] and price['reason'] is None and D(filled['price']) == price['price']
          and known < physical['at'] and minute.facts_known_at < physical['at']
          and (owner != 2 or physical['shape'] == 'BOTH'), 'NATIVE_MARKET_NESTING')
    matched = cohort.comparable(*orders)
    blocked = state(absent, key)
    category = reason(*orders, matched, owner, physical, blocked)
    preflight = [b['preflight'][key[2]] for b in books]
    blocked_review = preflight[2-owner]
    if category == DIRECT:
        sign = 1 if key[1] == 'LONG' else -1
        check(sign*(physical['quotes'][1]['price']-D(orders[1]['request']['risk_stop'])) > 0, 'DIRECT_PROTECTION')
    elif category == P7:
        terminal_verdict = ('P7_SAME_TRADING_DAY' if blocked['pause']['scenario'] == 'SAME_TRADING_DAY'
                            else 'P7_PAUSE_CURRENT_COMPLETION_REQUIRED')
        check(blocked_review['verdict'] == terminal_verdict and
              blocked_review['p7']['halt_day'] == blocked['pause']['pause_day'], 'P7_PREFLIGHT')
    elif category in ('SAME_CLOCK_CHANGE', 'CARRIED_POSITION', 'WORKING_ORDER'):
        check(blocked_review['verdict'] == 'OCCUPIED_OR_SAME_CLOCK', 'OCCUPIED_PREFLIGHT')
    signed = 1 if owner == 2 else -1
    return dict(anchor=key, signal_source=signal['source'], known_at=known, owner=owner, category=category,
                orders=orders, matched=matched, p6=evidence,
                preflight=preflight, absent_state=blocked, prior_paths=preceding_paths(key, books, blocked),
                fill=filled, exit_legs=trade.legs[1:], first_quote=physical, venue=venue,
                session=quotes.session_path(market, market.rows[key[0], key[2]], minute),
                realized=trade.realized, final_mark=trade.floating, delta=signed*trade.settled)


def totals(rows):
    return dict(count=len(rows), positive=sum(r['delta'] > 0 for r in rows),
                negative=sum(r['delta'] < 0 for r in rows),
                net=sum((r['delta'] for r in rows), ZERO),
                realized=sum(((1 if r['owner'] == 2 else -1)*r['realized'] for r in rows), ZERO),
                mark=sum(((1 if r['owner'] == 2 else -1)*r['final_mark'] for r in rows), ZERO))


def analyze(one, two, prepared, *, context=None):
    """Audit a cost pair. Reports are original decoded objects; result is JSON-ready."""
    execution, factors, _ = prepared
    check(len(execution.rank1_by_day) == 783 and
          (str(min(execution.rank1_by_day)), str(max(execution.rank1_by_day))) == ('2023-01-03', '2026-03-31')
          and all(r['terms'] == execution.sources['snapshot'] and not r['withheld'] for r in (one, two)),
          'MARKET_SCOPE')
    check(all(one[k] == two[k] for k in ('arm', 'protocol', 'mode', 'management_policy', 'proof', 'scale',
                                       'signal_decisions', 'signals', 'terms', 'factors', 'window', 'minute_count'))
          and one['signals'] == payload_hash(one['signal_decisions']), 'PAIR_IDENTITY')
    if context is None:
        market = friction.retry.Market(execution)
        risk_market = pause.s57.Market(execution)
        index = quotes.clock_index(market)
    else:
        market, risk_market, index = context
        check(market.execution is risk_market.ex is execution, 'CONTEXT_IDENTITY')
    signals = {(r['contract'], r['side'], AT(r['at'])): r for r in one['signal_decisions']
               if r['action'].startswith('OPEN_')}
    books = [book(r, market, risk_market, ticks, signals) for ticks, r in enumerate((one, two), 1)]
    left, right = (b['rounds'] for b in books)
    keys = left.keys() ^ right.keys()
    rows = [isolated(key, signals[key], books, market, index, factors) for key in sorted(keys, key=lambda k:k[2])]
    groups = defaultdict(list)
    for item in rows:
        groups[item['owner'], item['category']].append(item)
    settled_delta = D(two['settled_net']) - D(one['settled_net'])
    common = sum((right[k].settled-left[k].settled for k in left.keys() & right.keys()), ZERO)
    check(totals(rows)['net'] + common == settled_delta, 'ACCOUNT_EQUITY_BRIDGE')
    return _wire(dict(accounts=[payload_hash(one), payload_hash(two)], opportunities=len(signals),
                      common_count=len(left.keys() & right.keys()), common_net_check=common, account_delta=settled_delta,
                      count_by_cost=[len(left), len(right)], risk=[b['risk_counts'] for b in books],
                      by_cause=[dict(owner=owner, reason=category, **totals(items))
                                for (owner, category), items in sorted(groups.items())],
                      only=[dict(owner=i, **totals([r for r in rows if r['owner'] == i])) for i in (1,2)],
                      noncommon=totals(rows), rows=rows))


def study():
    prepared = old.chain.h.prepare(market_only=True)
    market = friction.retry.Market(prepared[0])
    context = market, pause.s57.Market(prepared[0]), quotes.clock_index(market)
    return {label: analyze(*(old.read(module.OUTPUT/'accounts', module.PINS[t]) for t in (1,2)),
                           prepared, context=context)
            for label, module in (('89', old), ('92', new))}


if __name__ == '__main__':
    result = study()
    if sys.argv[1:] != ['--full']:
        result = {k: {a:b for a,b in v.items() if a != 'rows'} for k,v in result.items()}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))

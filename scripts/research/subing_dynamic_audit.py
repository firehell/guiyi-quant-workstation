"""Read native fills independently, preserving both opening-leg and flat-to-flat statistics."""
from collections import Counter, defaultdict, deque
from bisect import bisect_right
from datetime import date, datetime
from decimal import Decimal as D, localcontext

from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.plus_reconcile import MONEY_CONTEXT, money
from scripts.research import subing_course_audit as course

AT = datetime.fromisoformat


def _check(ok, reason):
    if not ok:
        raise ValueError('DYNAMIC_AUDIT_' + reason)


def _openings(report, specs):
    """Bind each initial application and each add attempt, even when the child did not fill."""
    queued = {(a['contract'], AT(a['at'])): a for a in report['applications'] if a['status'] == 'QUEUED'}
    _check(len({(a['contract'], AT(a['at'])) for a in report['applications']}) == len(report['applications']),
           'APPLICATIONS')
    receipts = {f['native_order_id']: f for f in report['native_fills']}
    applications = {}
    handovers = defaultdict(list)
    for row in report.get('management', []):
        if row['status'] == 'HANDOVER':
            handovers[row['contract']].append(AT(row['at']))
    parent = None
    for attempt in report['attempts']:
        owner = attempt.get('add_to')
        if attempt['role'] != 'OPEN':
            _check(owner is None, 'EXIT_PARENT')
            parent = None
            continue
        key, at = attempt['contract'], AT(attempt['signal_bar_end'])
        signal = attempt['signal_id']
        child = next(iter(attempt['orders']), None)
        if owner is None:
            application = queued.pop((key, at), None)
            _check(application and application['origin'] == attempt['origin']
                   and (not child or child['direction'] == application['side']), 'APPLICATION')
            applications[signal] = application
            parent = None
            if child and child['filled']:
                fill = receipts.get(child['native_order_id'])
                _check(fill and fill['position_effect'] == 'OPEN', 'INITIAL_FILL')
                parent = attempt.get('decision'), fill, child['quantity']
        else:
            _check(parent and owner and owner == parent[0] and key == parent[1]['contract']
                   and (key, at) not in queued and owner != attempt.get('decision'), 'ADD_PARENT')
            first, target = parent[1:]
            minute = specs[key][1].minutes.get(at)
            opened = AT(first['native_fill_at'])
            sign = 1 if first['direction'] == 'LONG' else -1
            _check(minute and minute.end == at and str(minute.session.day) == first['trading_day']
                   and opened < at and AT(attempt['origin']) == at
                   and bisect_right(handovers[key], opened) == bisect_right(handovers[key], at)
                   and sign * (minute.close - D(first['price'])) > 0
                   and target == first['quantity'] and (not child or (
                       child['direction'] == first['direction'] and child['quantity'] == target)), 'ADD_SIGNAL')
            # Initial open -> at most one attempt -> any reduction or exit forbids another add.
            parent = None
    _check(not queued, 'MISSING_ATTEMPT')
    return applications


def _fills(report, specs, owners, ticks):
    """Replay the actual tranches and record the sole admissible FIFO allocation per exit."""
    orders = course._filled_orders(report)
    applications = _openings(report, specs)
    entries, groups, allocation = {}, {}, {}
    by_day, opened, seen = defaultdict(list), Counter(), set()
    lots = deque()
    quantity, last, pending, first = 0, None, None, None
    for f in report['native_fills']:
        key, day, uid = f['contract'], f['trading_day'], f['native_trade_id']
        order_id, at = f['native_order_id'], AT(f['native_fill_at'])
        _check(uid and uid not in seen and order_id in orders and key in specs and day in owners
               and (last is None or last < at), 'IDENTITY')
        seen.add(uid)
        last = at
        attempt, order = orders.pop(order_id)
        _check(all(attempt[k] == f[k] for k in ('contract', 'signal_id', 'signal_bar_end', 'role', 'origin'))
               and all(order[k] == f[k] for k in ('side', 'position_effect', 'direction', 'native_order_at'))
               and order['filled'] == f['quantity'] and order['candidate_bar_end'] == f['native_fill_at'],
               'ORDER_FILL')
        requested, qty, role = order['quantity'], f['quantity'], f['role']
        course._price_fee(f, requested, specs[key], ticks, opened[key, day])
        sign = 1 if f['direction'] == 'LONG' else -1
        _check(f['positions_before'] == ({key: sign * quantity} if quantity else {}), 'POSITION_BEFORE')
        if f['position_effect'] == 'OPEN':
            _check(role == 'OPEN' and key == owners[day] and not pending, 'OPEN')
            if not quantity:
                app = applications.get(f['signal_id'])
                _check(app and app['side'] == f['direction'] and attempt.get('add_to') is None, 'ENTRY')
                first = uid
                decision = attempt.get('decision')
                groups[first] = []
            else:
                anchor, app = entries[first]
                _check(attempt.get('add_to') and attempt['add_to'] == decision
                       and (key, day, f['direction']) == (anchor['contract'], anchor['trading_day'], anchor['direction'])
                       and sign * (specs[key][1].minutes[at].open - D(anchor['price'])) > 0
                       and len(groups[first]) == 1 and quantity == anchor['quantity'], 'ADD')
            entries[uid] = f, app
            groups[first].append(uid)
            lots.append((uid, qty))
            quantity += qty
            opened[key, day] += qty
        else:
            _check(0 < requested <= quantity, 'EXIT_QUANTITY')
            anchor = entries[first][0]
            _check(key == anchor['contract'] and f['direction'] == anchor['direction']
                   and f['position_effect'] == ('CLOSE_TODAY' if day == anchor['trading_day'] else 'CLOSE')
                   and (role == 'REDUCE' if requested < quantity else role in ('CLEAR', 'ROLL_CLOSE_OLD'))
                   and (key == owners[day]) == (role != 'ROLL_CLOSE_OLD'), 'EXIT')
            _check(not pending or pending == (f['signal_id'], role, requested) or role == 'ROLL_CLOSE_OLD'
                   or (pending[1] == 'REDUCE' and role == 'CLEAR'), 'EXIT_RETRY')
            pending = (f['signal_id'], role, requested - qty) if requested > qty else None
            quantity -= qty
            remaining = qty
            while remaining:
                entry_id, held = lots.popleft()
                piece = min(remaining, held)
                allocation[entry_id, uid] = piece, f
                if held > piece:
                    lots.appendleft((entry_id, held - piece))
                remaining -= piece
        _check(f['positions_after'] == ({key: sign * quantity} if quantity else {}), 'POSITION_AFTER')
        by_day[day].append(f)
    _check(not orders, 'UNMATCHED_ORDER')
    for entry_id, held in lots:
        allocation[entry_id, None] = held, None
    return entries, groups, allocation, by_day


def _rounds(result, entries, groups, allocation, specs, multiplier):
    totals, marked = Counter(), Counter()
    terminal = []
    remaining = [uid for uid, exit_id in allocation if exit_id is None]
    for trade in result['trades']:
        uid, qty = trade['native_entry_id'], trade['quantity']
        pair = uid, trade.get('native_exit_id')
        _check(pair in allocation and type(qty) is int and qty == allocation[pair][0], 'FIFO')
        _, close = allocation.pop(pair)
        entry = entries[uid][0]
        _check(trade['contract'] == entry['contract'] and trade['entry_signal_id'] == entry['signal_id']
               and trade['direction'] == entry['direction'] and trade['entry_at'] == entry['modeled_fill_at']
               and D(trade['entry_price']) == D(entry['price']), 'ENTRY_PAIR')
        fees = D(entry['fee']) * qty / entry['quantity']
        if close:
            _check(trade['status'] == 'CLOSED' and trade['exit_signal_id'] == close['signal_id']
                   and trade['exit_at'] == close['modeled_fill_at']
                   and D(trade['exit_price']) == D(close['price']), 'EXIT_PAIR')
            price = D(close['price'])
            fees += D(close['fee']) * qty / close['quantity']
        else:
            last = result['equity'][-1]
            day = date.fromisoformat(last['trading_day'])
            price = specs[entry['contract']][1].days[day].settlement
            _check(trade['status'] == 'OPEN' and trade['net_pnl'] is None and trade['marked_at'] == last['at']
                   and price == D(trade['mark_price']), 'MARK')
            terminal.append(trade)
            marked[uid] = qty
        gross = (price - D(entry['price'])) * qty * multiplier * (1 if entry['direction'] == 'LONG' else -1)
        _check(money(fees) == D(trade['fees']) and (
            money(gross - fees) == D(trade['net_pnl']) if close
            else money(gross) == D(trade['unrealized_pnl'])), 'TRADE_PNL')
        totals[uid] += gross - fees
    # SignedRollover reports the first marked lot separately. The trades ledger
    # must contain every outstanding lot, even when the initial one already closed.
    report = result['report']
    _check(not allocation and [t['native_entry_id'] for t in terminal] == remaining
           and report['terminal_position'] == (terminal[0] if terminal else None)
           and report.get('terminal_positions', terminal) == terminal, 'COVERAGE')
    rows = []
    for uid, ids in groups.items():
        entry, app = entries[uid]
        key = entry['contract']
        outstanding = sum(marked[i] for i in ids)
        rows.append(dict(contract=key, signal_at=app['at'], side=entry['direction'], entry_id=uid,
                         entry_at=entry['modeled_fill_at'], quantity=entry['quantity'],
                         frequency=app.get('frequency', specs[key][0].signal_frequency),
                         open_qty=outstanding, closed=not outstanding, net=str(money(sum(totals[i] for i in ids))),
                         entry_ids=ids, additions=len(ids) - 1, total_quantity=sum(entries[i][0]['quantity'] for i in ids)))
    native = course._stats([dict(net=str(money(totals[uid])), closed=not marked[uid], open_qty=marked[uid])
                            for uid in entries])
    return rows, native


def audit(result, specs, rank, ticks):
    """Verify native metrics per entry. Report performance per fully closed position."""
    with localcontext(MONEY_CONTEXT):
        return _audit(result, specs, rank, ticks)


def _audit(result, specs, rank, ticks):
    report, metrics = result['report'], result['summary']['metrics']
    initial = D(report['evaluation_initial_equity'])
    owners = {r['trading_day']: r['contract'] for r in rank}
    legs = {c.contract: (c, p, t) for c, p, t in specs}
    _check(ticks in (1, 2) and report['money_policy']['slippage_ticks'] == ticks
           and report['initial_position'] == 'FLAT' and initial > 0 and len(owners) == len(rank) > 0
           and report['evaluation_trading_days'] == list(owners) == sorted(owners)
           and len(legs) == len(specs) and set(legs) == set(owners.values()), 'SCOPE')
    product = specs[0][0].product
    multiplier = GUIDED_PRODUCTS[product].multiplier
    for key, (cfg, packet, costs) in legs.items():
        _check(key == packet.paths[-1].stem == costs.contract and cfg.product == product
               and costs.rows_sha256 == report['dated_cost_profiles'][key]['cost_rows_sha256'], 'INPUT')
    entries, groups, allocation, by_day = _fills(report, legs, owners, ticks)
    course._rolls(report, rank, entries, by_day)
    rows, native = _rounds(result, entries, groups, allocation, legs, multiplier)
    daily, dd, fees, positions = course._curve(result, legs, owners, by_day, initial, multiplier)
    stats = course._stats(rows)
    inventory = {r['contract']: r['open_qty'] * (1 if r['side'] == 'LONG' else -1)
                 for r in rows if not r['closed']}
    rate = metrics['win_rate']['value']
    _check(D(stats['net']) == D(native['net']) == sum(daily) and inventory == positions
           and native['closed'] == metrics['trade_count']['value']
           and abs(dd - D(metrics['max_drawdown']['value'])) < D('1e-15')
           and abs(sum(daily) / initial - D(metrics['net_return']['value'])) < D('1e-15')
           and ((rate is None and not native['closed']) or (native['closed'] and rate is not None
                and abs(D(native['wins']) / native['closed'] - D(rate)) < D('1e-15'))), 'TOTAL')
    n = len(daily)
    cuts = (0, (n + 2) // 3, (2 * n + 2) // 3, n)
    return dict(**stats, drawdown_pct=str(dd * 100), fees=str(fees), rounds=rows, additions=len(entries) - len(rows),
                native_closed=native['closed'], native_wins=native['wins'], native_win_rate_pct=native['win_rate_pct'],
                days=n, thirds=[str(sum(daily[a:b], D(0))) for a, b in zip(cuts, cuts[1:])],
                by_frequency={f: course._stats([r for r in rows if r['frequency'] == f])
                              for f in sorted({r['frequency'] for r in rows})},
                by_side={s: course._stats([r for r in rows if r['side'] == s]) for s in ('LONG', 'SHORT')},
                applications=len(report['applications']), fills=len(report['native_fills']),
                statuses=dict(Counter(a['status'] for a in report['applications'])),
                reasons=dict(Counter(a['reason'] for a in report['attempts'] if a.get('reason'))),
                guards=dict(Counter(o['candidate_guard'] for a in report['attempts'] for o in a['orders']
                                    if o.get('candidate_guard'))),
                exits=dict(Counter(r for a in report['attempts'] if a['role'] != 'OPEN' for r in a['reasons'])))

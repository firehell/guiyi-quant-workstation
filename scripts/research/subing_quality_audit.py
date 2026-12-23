"""Read-only audit of the single-change 60m arms, on top of the native account checks."""
from datetime import timedelta
from decimal import Decimal as D

from scripts.research.subing_breadth_replay import CASH
from scripts.research.subing_carry_holding import routes
from scripts.research.subing_course_market import AT, check
from scripts.research.subing_direction_audit import _bar
from scripts.research.subing_dynamic_management import VERSION
from scripts.research.subing_quality_holding import HARVEST
from scripts.research.subing_relearn_holding import DAY_HIGH, base

FAR_EXIT = 'QUALITY_FAR_FIRST_ADVERSE_CLOSE'
ACTIONS = {HARVEST: ('harvest', 'REDUCE'), CASH: ('quick', 'CLEAR'), FAR_EXIT: ('far_exit', 'CLEAR')}
FAR_ARMS = ('far_local', 'far_warn', 'far_before')
MINUTE = timedelta(minutes=1)


def _requests(body):
    """One parent per intervention. Count a fill only from its own native receipt."""
    fills, requests = {}, {}
    for f in body['native_fills']:
        fills.setdefault(f['signal_id'], []).append(f)
    for a in body['attempts']:
        if not ACTIONS.keys() & set(a['reasons']):
            continue
        reason, = a['reasons']
        _, role = ACTIONS[reason]
        key = a['contract'], AT(a['signal_bar_end']), reason
        known = AT(a['signal_available_at'])
        check(key not in requests and a['role'] == role and key[1] < known, 'QUALITY_REQUEST')
        actual = fills.get(a['signal_id'], [])
        children = [o for o in a['orders'] if o['filled']]
        check(len(actual) == len(children) <= 1 and all(
            o['quantity'] == 1 and o['filled'] in (0, 1) and known < AT(o['candidate_open_at'])
            for o in a['orders']), 'QUALITY_CHILD')
        if actual:
            f, child = actual[0], children[0]
            modeled = AT(f['modeled_fill_at'])
            check(f['native_order_id'] == child['native_order_id'] and f['quantity'] == 1
                  and f['position_effect'] in ('CLOSE', 'CLOSE_TODAY') and f['role'] == role
                  and (f['contract'], AT(f['signal_bar_end'])) == key[:2]
                  and AT(child['candidate_open_at']) == modeled and modeled + MINUTE == AT(f['native_fill_at']),
                  'QUALITY_FILL')
        requests[key] = actual
    return requests


def _stable_six(history, bars, opened, sign):
    """Bind the final six closes to the current position. An add preserves its management period."""
    last = history[-1]
    check(len(history) >= 6 and 6 <= last['safe'] <= last['basis_bars'], 'QUALITY_SIX_COUNT')
    successor = None
    for offset, row in enumerate(reversed(history[-6:])):
        at = AT(row['at'])
        check(row['contract'] == last['contract'] and row['frequency'] == '60m' and at >= opened
              and row['side'] == last['side'] and row.get('safe') == last['safe'] - offset
              and row.get('basis_bars') == last['basis_bars'] - offset
              and row['status'] == ('HOLD' if offset else 'HANDOVER') and bool(row['handover']) == (offset == 0)
              and not row['reasons'] and row['previous_breach'] is False, 'QUALITY_SIX_HISTORY')
        before, cur = _bar(bars, row['contract'], '60m', at)
        edge = D(before['low' if sign > 0 else 'high'])
        old, new = (sign * (D(str(r['dif'])) - D(str(r['dea']))) for r in (before, cur))
        check((successor is None or cur == successor) and sign * (D(cur['close']) - edge) >= 0
              and not old >= 0 > new, 'QUALITY_SIX_BARS')
        successor = before


def _platform_exit(app, sign, close, history, bars):
    box = app['structure']
    if box['break_side'] != app['side'] or not box['box_low'] or not box['box_high']:
        return False
    low, high = D(box['box_low']), D(box['box_high'])
    if sign * (close - (low if sign > 0 else high)) >= 0:
        return False
    for prior in reversed(history):
        price = D(bars[app['contract'], '60m', AT(prior['at'])][1]['close'])
        if low < price < high:
            return True
        if sign * (price - (high if sign > 0 else low)) >= 0:
            return False
    return False


def _daily_pair(bars, contract, end):
    prior, day = bars[contract, '1d', end]
    check(day['phase'] == 'OWNED' and prior['epoch'] == day['epoch']
          and AT(prior['bar_end']) <= AT(prior['confirmed_at']) < end == AT(day['bar_end']) <= AT(day['confirmed_at'])
          and all(b['source'] and b['completed'] and b['quality'] == 'VERIFIED' and b['factor_ready']
                  for b in (prior, day)), 'QUALITY_DAILY_PAIR')
    return prior, day


def _first_daily(row, bars, since, transfer_day):
    # P9 requires a full session after handover, excluding the open trading day, including its night session.
    contract, at = row['contract'], AT(row['at'])
    first = min((end for (key, freq, end), (_, day) in bars.items()
                 if key == contract and freq == '1d' and since < end <= at
                 and day['phase'] == 'OWNED' and day['trading_day'] > transfer_day), default=None)
    check(row['frequency'] == '1d' and row['basis_bars'] == 1 and first == at, 'QUALITY_FAR_FIRST_DAY')
    _daily_pair(bars, contract, at)


def _far(row, app, bars, sign, history, since, trail, handed, pending, arm):
    """Validate FAR against its own active close. Account exits can preempt the entire review."""
    at, freq = AT(row['at']), row['frequency']
    check(row['quantity'] == 1 and freq == ('1d' if handed else '60m')
          and (not row['handover'] or not handed and arm != 'far_local')
          and (row['status'] == 'HANDOVER') == bool(row['handover']), 'QUALITY_FAR_PERIOD')
    if pending:
        check(row['reasons'] == [pending] and row['status'] == 'CLEAR', 'QUALITY_FAR_PENDING')
        return
    if not (arm == 'far_warn' or arm == 'far_before' and not handed):
        return
    if 'safe' not in row:
        check(row['status'] == 'CLEAR' and row['reasons'] and FAR_EXIT not in row['reasons'], 'QUALITY_FAR_EARLY')
        return
    prev, cur = (_daily_pair(bars, row['contract'], at) if handed else _bar(bars, row['contract'], freq, at))
    check(since <= at and row['basis_bars'] == 1 + len(history)
          and (not history or AT(history[-1]['at']) == AT(prev['bar_end'])), 'QUALITY_FAR_CHAIN')
    close = D(cur['close'])
    breached = sign * (close - D(prev['low' if sign > 0 else 'high'])) < 0
    check(row['previous_breach'] is breached and row['breaks'] == int(breached), 'QUALITY_FAR_BREACH')
    if not breached:
        check(FAR_EXIT not in row['reasons'], 'QUALITY_FAR_EARLY')
        return

    # A strict EMA exit supersedes the original hard stops, then a FAR close outranks soft warnings.
    reason = FAR_EXIT
    if sign * (close - D(str(cur['ema']))) < 0:
        reason = base.b19.B19
    elif trail is not None and sign * (close - D(trail)) <= 0:
        reason = 'TRAILING_CLOSE'
    elif not handed and row['basis_bars'] >= 6 and D(row['gross']) < 0:
        reason = base.duration.SIXTY_REASON
    elif handed and row['basis_bars'] >= 3 and D(row['gross']) <= 0:
        reason = 'DAILY_NO_PROFIT'
    elif not handed and _platform_exit(app, sign, close, history, bars):
        reason = 'S2_OPPOSITE_EDGE_AFTER_REENTRY_PROXY'
    elif sign < 0 and app['day'] == cur['trading_day'] and close > D(app['high']):
        reason = DAY_HIGH
    check(row['status'] == 'CLEAR' and row['reasons'] == [reason] and not row['handover'], 'QUALITY_FAR_EXIT')


def _days(row, bars, mark, since, sign, *, trend):
    contract, at, transfer = row['contract'], AT(row['at']), row['handover']
    latest = max((t for c, freq, t in bars if c == contract and freq == '1d' and t < at), default=None)
    check(latest and since < latest == AT(transfer['upper_end']) and transfer['active_frequency'] == '1d'
          and AT(transfer['active_since']) == AT(mark['confirmed_at'])
          and transfer['evidence'] == VERSION + ':' + mark['source'], 'QUALITY_UPPER')
    prior, last = _daily_pair(bars, contract, latest)
    check(AT(last['confirmed_at']) < at and sign * (D(str(last['close'])) - D(str(last['ema']))) > 0
          and sign * (D(str(last['ema'])) - D(str(prior['ema']))) > 0
          and sign * (D(str(last['dif'])) - D(str(last['dea']))) > 0, 'QUALITY_UPPER_DIRECTION')
    if not trend:
        return
    key = contract, '1d', AT(prior['bar_end'])
    check(key in bars and bars[key][1] == prior and last['epoch'] is not None, 'QUALITY_SEQUENCE')
    series = (bars[key][0], prior, last)
    check(row.get('quality_days') == [{k: r[k] for k in ('bar_end', 'confirmed_at', 'source')}
                                      for r in series], 'QUALITY_SOURCES')
    cutoff = at
    for day in reversed(series):
        end = AT(day['bar_end'])
        check(end <= AT(day['confirmed_at']) < cutoff and day['epoch'] == last['epoch']
              and day['quality'] == 'VERIFIED' and day['completed'] and day['source'] and day['factor_ready']
              and sign * (D(str(day['close'])) - D(str(day['ema']))) > 0
              and sign * (D(str(day['dif'])) - D(str(day['dea']))) > 0, 'QUALITY_DAY')
        cutoff = end


def _eligible(row, app, bars, lots, added, trail, sign, action):
    at = AT(row['at'])
    prev, cur = _bar(bars, row['contract'], '60m', at)
    close, qty = D(cur['close']), row['quantity']
    gross = sign * sum((close - price) * size for price, size in lots)
    check((gross > 0) == (D(row['gross']) > 0), 'QUALITY_MARK')
    if (gross <= 0 or sign * (close - D(str(cur['ema']))) < 0
            or trail is not None and sign * (close - D(trail)) <= 0
            or sign < 0 and app['day'] == cur['trading_day'] and close > D(app['high'])
            or added and at >= added[0] + MINUTE and sign * (close - added[1]) < 0):
        return False
    if action == 'handover':
        return row['safe'] >= 6 and not app['counter']
    if not app['target'] or gross < qty * D(app['target']):
        return False
    if action == 'quick':
        return qty == 1
    edge = D(prev['low' if sign > 0 else 'high'])
    old, new = (D(str(b['dif'])) - D(str(b['dea'])) for b in (prev, cur))
    reverse = sign * old >= 0 > sign * new
    check(row['previous_breach'] == (sign * (close - edge) < 0)
          and reverse == (row['cross'] == ('DEATH' if sign > 0 else 'GOLDEN')), 'QUALITY_PRIORITY')
    return not reverse and not row['previous_breach'] and row['box_run'] != 3


def verify(body, arm, bars):
    """Requests count first obligations, fills and unfilled partition them. Day transfers exclude FAR."""
    counts = dict(harvest_requests=0, harvest_fills=0, harvest_unfilled=0,
                  quick_requests=0, quick_fills=0, quick_unfilled=0, day_transfers=0)
    if arm in FAR_ARMS:
        counts.update(far_exit_requests=0, far_exit_fills=0, far_exit_unfilled=0)
    apps = {AT(a['at']): a for a in body['applications']}
    paths = routes(body['filters'], apps)
    signals = {(e['contract'], AT(e['at']), e['source']): e for e in body['filters'] if e['action'] == 'OPEN'}
    requests = _requests(body)
    tape = [(AT(f['native_fill_at']), 0, f) for f in body['native_fills']]
    tape.extend((AT(r['at']), 1, r) for r in body['management'])
    lots = []
    for at, manage, row in sorted(tape, key=lambda item: item[:2]):
        contract, qty = row['contract'], row['quantity']
        if not manage:
            if row['position_effect'] == 'OPEN':
                if not lots:
                    stamp = AT(row['signal_bar_end'])
                    app, path = apps[stamp], paths[contract][stamp]
                    event = signals[contract, stamp, app['source']]
                    quick = arm == 'quick' and path == 'TACTICAL'
                    check(stamp < at and app['status'] == 'QUEUED' and app['frequency'] == '60m'
                          and app['side'] == row['direction'] and app['quick'] is event['quick'] is quick
                          and app['target'] == event['band']['mean_tr']
                          and (app['target'] is None or D(app['target']) > 0), 'QUALITY_CONTEXT')
                    sign = 1 if app['side'] == 'LONG' else -1
                    opened, added, trail, pending = at, None, None, None
                    history, since = [], at
                    far, transfer_day = path == 'FAR', None
                    check(not far or app['light'] and qty == 1, 'QUALITY_FAR_SIZE')
                    used = handed = False
                else:
                    check(not far, 'QUALITY_FAR_ADD')
                    added = at, D(row['price'])
                lots.append((D(row['price']), qty))
            else:
                added = pending = None
                history = []
                while qty:
                    price, size = lots.pop(0)
                    if size > qty:
                        lots.insert(0, (price, size - qty))
                    qty -= min(size, qty)
            continue

        check(lots and qty == sum(q for _, q in lots) and app['contract'] == contract
              and all(row[k] == app[k] for k in ('side', 'quick', 'light', 'counter')), 'QUALITY_POSITION')
        reason = next(iter(ACTIONS.keys() & set(row['reasons'])), None)
        trend_transfer = bool(row['handover']) and path == 'TREND'
        check(('quality_days' in row) == trend_transfer, 'QUALITY_EVIDENCE')
        if reason:
            name, role = ACTIONS[reason]
            if reason == FAR_EXIT:
                scope = far and (arm == 'far_warn' or arm == 'far_before' and not handed and row['frequency'] == '60m')
            else:
                scope = arm == name and row['frequency'] == '60m'
            check(scope and row['status'] == role and row['reasons'] == [reason]
                  and not row['handover'], 'QUALITY_REASON')
        if far:
            if transfer_day is not None and 'basis_bars' in row:
                _first_daily(row, bars, since, transfer_day)
                transfer_day = None
            _far(row, app, bars, sign, history, since, trail, handed, pending, arm)
        history.append(row)
        if row['handover']:
            check((far or trend_transfer and arm == 'handover') and not handed and not pending and row['frequency'] == '60m'
                  and row['status'] == 'HANDOVER' and not row['reasons'] and 'safe' in row
                  and _eligible(row, app, bars, lots, added, trail, sign, 'handover'), 'QUALITY_TRANSFER')
            _stable_six(history, bars, opened, sign)
            mark = bars[contract, '60m', at][1]
            _days(row, bars, mark, opened, sign, trend=trend_transfer)
            transfer_day = mark['trading_day']
            counts['day_transfers'] += int(trend_transfer)
        if not pending:
            scope = (quick or arm == 'harvest' and path == 'TREND' and qty >= 2
                     and 'basis_bars' in row and 1 <= row['basis_bars'] <= 3)
            if not far and (reason or row['status'] == 'HOLD'):
                due = (scope and not used and not handed and row['frequency'] == '60m' and 'safe' in row
                       and _eligible(row, app, bars, lots, added, trail, sign, arm))
                check(bool(reason) == due, 'QUALITY_TRIGGER')
            if reason:
                receipt = requests.pop((contract, at, reason), None)
                check(receipt is not None, 'QUALITY_ATTEMPT')
                if receipt:
                    remaining = {contract: sign * (qty - 1)} if qty > 1 else {}
                    check(receipt[0]['direction'] == app['side'] and receipt[0]['positions_after'] == remaining,
                          'QUALITY_BALANCE')
                counts[name + '_requests'] += 1
                counts[name + ('_fills' if receipt else '_unfilled')] += 1
                used = True
        elif reason:
            check(pending == reason, 'QUALITY_PENDING')
        pending = row['reasons'][0] if row['status'] in ('REDUCE', 'CLEAR') else None
        trail = row['trail_next']
        handed |= bool(row['handover'])
        if row['handover']:
            history, since = [], AT(row['handover']['active_since'])
    check(not requests, 'QUALITY_ORPHAN')
    return counts

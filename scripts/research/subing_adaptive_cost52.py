"""Fixed-path cost accounting for the 48 frozen 51 account receipts."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal as D
from hashlib import sha256
import json

from scripts.research import subing_adaptive_walk51 as walk

ROOT = walk.f.ROOT
SOURCE = 'af13b96c6cbd72a93fddf7a738b9d3ab793855ca49ecb95e693e4f94e2b77573'
PLAN = '27d53edf593db73871f8060cc5beff264caf60b1efbd5554bc2f9c1431ba8aa5'
PROFILES = walk.base.costs.PROFILES
ZERO = D(0)
FIELDS = ('rate', 'slippage_realized', 'slippage_open_basis', 'common_path_realized',
          'one_side_realized', 'ending_inventory_at_base_cost', 'net')


def require(ok, label):
    if not ok:
        raise ValueError('COST52_' + label)


def check_plan():
    path = ROOT / 'docs/research/subing-adaptive-cost52.md'
    fixed, marker, _ = path.read_bytes().partition('\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest() == PLAN, 'PLAN')


def key(row):
    return row['contract'], row['side'], walk.f.clock(row['at'])


@dataclass(frozen=True)
class Episode:
    realized: D = ZERO
    settled: D = ZERO
    marked: D = ZERO
    normalized_realized: D = ZERO
    normalized_settled: D = ZERO
    fee_rate_effect: D = ZERO
    path: tuple = ()
    residual: int = 0


def signed_quote(minute, side, opening, ticks):
    bar, terms = minute.execution.bar, minute.execution.facts
    buy = (side == 'LONG') == opening
    return bar.close + (1 if buy else -1) * terms.tick_size * ticks


def episode(rows, minutes, settlement, ending, profile):
    factor, ticks = PROFILES[profile]
    opening = rows[0]
    contract, side = opening['contract'], opening['side']
    sign = 1 if side == 'LONG' else -1
    entry, normalized_entry = D(opening['price']), None
    net = norm_net = fee_effect = ZERO
    quantity = 0
    path = []
    for leg in rows:
        at = walk.f.clock(leg['fill_at'])
        n, is_open = leg['quantity'], leg['action'] == 'OPEN'
        row = minutes[contract, at]
        bar, facts = row.execution.bar, row.execution.facts
        price, normalized_price = signed_quote(row, side, is_open, ticks), signed_quote(row, side, is_open, 1)
        require((leg['contract'], leg['side'], leg['trading_day'], leg['bar_source'], leg['execution_source']) ==
                (contract, side, str(bar.trading_day), bar.source_identity, facts.source_id) and
                price == D(leg['price']) and facts.limit_down <= bar.low <= price <= bar.high <= facts.limit_up,
                'PHYSICAL_QUOTE')
        if is_open:
            require(not path and row.active_rank1 and n == 4 * row.minimum_order, 'OPEN')
            normalized_entry = normalized_price
            quantity = n
            fee_kind, gross, normalized_gross = 'open', ZERO, ZERO
        else:
            require(0 < n <= quantity, 'INVENTORY')
            quantity -= n
            fee_kind = 'close_today' if leg['trading_day'] == opening['trading_day'] else 'close'
            gross = sign * n * (price-entry) * facts.multiplier
            normalized_gross = sign * n * (normalized_price-normalized_entry) * facts.multiplier
        fee_base = facts.fees.amount(fee_kind, price, facts.multiplier) * n
        fee = fee_base * factor
        fee_normalized = facts.fees.amount(fee_kind, normalized_price, facts.multiplier) * n
        require((fee_kind, gross, fee) == (leg['fee_kind'], D(leg['gross']), D(leg['fee'])), 'CASH_LEG')
        net += gross-fee
        norm_net += normalized_gross-fee_normalized
        fee_effect += fee_base-fee
        path.append((at, leg['action'], n))
    settled = marked = normalized_settled = ZERO
    if quantity:
        end, position = ending
        bar, facts = end.execution.bar, end.execution.facts
        require((bar.physical_contract, position['contract'], position['side']) == (contract, contract, side)
                and sum(lot['quantity'] for lot in position['lots']) == quantity
                and all(D(lot['price']) == entry and lot['trading_day'] == opening['trading_day']
                        for lot in position['lots']), 'OPEN_INVENTORY')
        units = quantity * sign * facts.multiplier
        settled = (settlement-entry) * units
        marked = (bar.close-entry) * units
        normalized_settled = (settlement-normalized_entry) * units
    return Episode(net, settled, marked, norm_net, normalized_settled, fee_effect, tuple(path), quantity)


def broken_quote(row, side, opening, cheap_ticks, expensive_ticks):
    bar = row.execution.bar
    return (bar.volume > 0 and bar.low <= signed_quote(row, side, opening, cheap_ticks) <= bar.high
            and not bar.low <= signed_quote(row, side, opening, expensive_ticks) <= bar.high)


def quote_evidence(row, side, opening, ticks):
    bar, terms = row.execution.bar, row.execution.facts
    return dict(at=bar.bar_end, close=bar.close, low=bar.low, high=bar.high, volume=bar.volume,
                tick=terms.tick_size, minimum_order=row.minimum_order, maximum_order=row.maximum_order,
                lower_limit=terms.limit_down, upper_limit=terms.limit_up, source=bar.source_identity,
                quote_base=signed_quote(row, side, opening, 1), quote_pressure=signed_quote(row, side, opening, ticks))


def trace(report, minutes, end, settlement):
    attempts = {key(row): row for row in report['attempts']}
    pending = {r['request_id']: k for k, r in attempts.items() if 'request_id' in r}
    require(len(attempts) == len(report['attempts']) and len(pending) == sum(
        'request_id' in r for r in attempts.values()), 'SIGNAL_ID')
    legs = {r['fill_id']: r for r in report['fills']}
    events = defaultdict(list)
    for row in report['order_events']:
        events[row['decision_id']].append(row)
    position = next(iter(report['positions']), None)
    sets = [(row['legs'], D(row['net'])) for row in report['closed']]
    sets += [(ids, None) for ids in report['projections']['open_round_fills'].values()]
    rounds, exit_quotes = {}, {}
    ticks = PROFILES[report['costs']][1]
    for ids, closed in sets:
        matched = [legs.pop(leg) for leg in ids]
        opening = matched[0]
        anchor = pending[opening['decision_id']]
        require(anchor not in rounds and opening['action'] == 'OPEN' and
                (opening['contract'], opening['side']) == anchor[:2] and
                anchor[2] < walk.f.clock(opening['fill_at']), 'ROUND_KEY')
        result = episode(matched, minutes, settlement, (end, position), report['costs'])
        require((closed is None and result.residual > 0) or
                (closed == result.realized and not result.residual), 'ROUND_RECEIPT')
        rounds[anchor] = result
        changes = {}
        for leg in matched[1:]:
            for event in events[leg['decision_id']]:
                if event['status'] == 'UNFILLED' and event['reason'] == 'SLIPPAGE_OUTSIDE_BAR':
                    at = walk.f.clock(event['at'])
                    row = minutes[leg['contract'], at]
                    if at < walk.f.clock(leg['fill_at']) and broken_quote(row, leg['side'], False, 1, ticks):
                        changes[at] = quote_evidence(row, leg['side'], False, ticks)
        exit_quotes[anchor] = [changes[at] for at in sorted(changes)]
    last = report['daily'][-1]
    realized = sum(r.realized for r in rounds.values())
    require(not legs and len(report['positions']) <= 1 and sum(r.residual for r in rounds.values()) ==
            report['ending_lots'] and realized == D(last['cash'])-1_000_000 and
            realized+sum(r.settled for r in rounds.values()) == D(report['settled_net']) and
            realized+sum(r.marked for r in rounds.values()) == D(last['close_equity'])-1_000_000, 'ACCOUNT_TOTAL')
    return rounds, attempts, events, exit_quotes


def missing_reason(anchor, trace_value, minutes, ticks):
    _, attempts, events, _ = trace_value
    attempt = attempts.get(anchor)
    if attempt is None:
        return 'MISSING_ATTEMPT'
    status = attempt['status']
    if status != 'QUEUED':
        return status
    history = events[attempt['request_id']]
    if not history:
        return 'MISSING_ORDER_HISTORY'
    last = history[-1]
    if last['status'] == 'REJECTED' and last['reason'] == 'SLIPPAGE_OUTSIDE_BAR':
        at = walk.f.clock(last['at'])
        if broken_quote(minutes[anchor[0], at], anchor[1], True, 1, ticks):
            return 'PRESSURE_QUOTE_OUTSIDE_BAR_BASE_QUOTE_INSIDE'
    return ':'.join((last['status'], last['reason']))


def components(b, s, common):
    path = s.normalized_realized - b.realized
    values = dict(rate=s.fee_rate_effect,
                  slippage_realized=s.realized-s.normalized_realized-s.fee_rate_effect,
                  slippage_open_basis=s.settled-s.normalized_settled,
                  common_path_realized=path if common else ZERO,
                  one_side_realized=ZERO if common else path,
                  ending_inventory_at_base_cost=s.normalized_settled-b.settled,
                  net=s.realized+s.settled-b.realized-b.settled)
    require(sum(values[k] for k in FIELDS[:-1]) == values['net'], 'ROUND_BRIDGE')
    return values


def changed_aspects(b, s):
    entry = 'ENTRY_CLOCK' if b.path[0][0] != s.path[0][0] else None
    exit_ = 'EXIT_CLOCKS' if tuple(r[0] for r in b.path[1:]) != tuple(r[0] for r in s.path[1:]) else None
    legs = 'LEG_ACTION_OR_QUANTITY' if tuple(r[1:] for r in b.path) != tuple(r[1:] for r in s.path) else None
    residual = 'ENDING_QUANTITY' if b.residual != s.residual else None
    return tuple(x for x in (entry, exit_, legs, residual) if x)


def compare(baseline, stressed, minutes, ticks):
    rows, causes, missing_net = [], Counter(), defaultdict(D)
    base, pressure = baseline[0], stressed[0]
    for anchor in sorted(base.keys() | pressure.keys()):
        b, s = base.get(anchor, Episode()), pressure.get(anchor, Episode())
        same_path = b.path == s.path and b.residual == s.residual
        common = bool(b.path and s.path)
        effects = components(b, s, common)
        cause = 'SAME_PATH' if same_path else 'CHANGED_COMMON_PATH'
        if common and same_path:
            require(effects['common_path_realized'] == effects['ending_inventory_at_base_cost'] == 0,
                    'SAME_PATH')
        exit_quotes = stressed[3].get(anchor, ())
        opening_quote = None
        if not common:
            missing, absent_ticks = (stressed, ticks) if b.path else (baseline, 1)
            reason = missing_reason(anchor, missing, minutes, absent_ticks)
            cause = ('PRESSURE_ONLY:' if s.path else 'BASE_ONLY:') + reason
            missing_net[cause] += effects['net']
            if reason == 'PRESSURE_QUOTE_OUTSIDE_BAR_BASE_QUOTE_INSIDE':
                attempt = missing[1][anchor]
                rejection = missing[2][attempt['request_id']][-1]
                at = walk.f.clock(rejection['at'])
                opening_quote = quote_evidence(minutes[anchor[0], at], anchor[1], True, ticks)
                opening_quote.update(order_qty=attempt['planned'], protective_stop=attempt['stop'],
                                     same_minute_as_base=at == b.path[0][0])
        causes[cause] += 1
        rows.append(dict(anchor=anchor, cause=cause, base_path=b.path, stress_path=s.path,
                         changed_aspects=changed_aspects(b, s) if common else (),
                         base_remaining=b.residual, stress_remaining=s.residual,
                         outside_exit_quotes=exit_quotes, outside_opening_quote=opening_quote,
                         base_floating=b.settled, stress_floating=s.settled,
                         close_mark_delta=s.marked-b.marked, **effects))
    totals = {name: sum(row[name] for row in rows) for name in FIELDS}
    return dict(totals=totals, causes=causes, missing_net=missing_net, rounds=rows,
                pressure_exit_quote_rounds=sum(bool(r['outside_exit_quotes']) for r in rows),
                close_net=sum(r['net']+r['close_mark_delta']-r['stress_floating']+r['base_floating'] for r in rows))


def study():
    check_plan()
    matrix = walk.f.matched.read(walk.OUTPUT, SOURCE)
    require((matrix['protocol'], matrix['version']) == (walk.PLAN, walk.VERSION)
            and set(matrix['results']) == set(map(str, range(2, 10))), 'MATRIX')
    result, account_ids = {}, set()
    for n, marker in sorted(matrix['results'].items()):
        data = walk.execution.read_fold(walk.TERMS[int(n)])
        minutes = {(m.execution.bar.physical_contract, m.execution.bar.bar_end): m for m in data.minutes}
        end = next(m for m in reversed(data.minutes) if m.active_rank1)
        settlement = data.settlement[end.execution.bar.trading_day]
        for arm in walk.ARMS:
            cases = marker['groups'][arm]
            identities = {case['account'] for case in cases.values()}
            require(len(identities) == len(PROFILES) and not identities & account_ids, 'DUPLICATE_ACCOUNT')
            account_ids.update(identities)
            reports = {c: walk.f.matched.read(walk.OUTPUT/'accounts', cases[c]['account']) for c in PROFILES}
            require(all((r['fold'], r['arm'], r['costs'], r['protocol'], r['terms']) ==
                        (int(n), arm, c, walk.PLAN, walk.TERMS[int(n)])
                        and r['signals'] == reports['base']['signals']
                        and len(r['daily']) == len(data.settlement)
                        and D(r['daily'][-1]['settlement']) == settlement for c, r in reports.items()), 'INPUT')
            traces = {c: trace(r, minutes, end, settlement) for c, r in reports.items()}
            for cost in ('medium', 'high'):
                pair = compare(traces['base'], traces[cost], minutes, PROFILES[cost][1])
                b, s = reports['base'], reports[cost]
                require(pair['totals']['net'] == D(s['settled_net'])-D(b['settled_net']) and
                        pair['close_net'] == D(s['daily'][-1]['close_equity'])-D(b['daily'][-1]['close_equity']),
                        'TOTAL_BRIDGE')
                result[f'{n}:{arm}:{cost}'] = dict(base=cases['base']['account'], stress=cases[cost]['account'], **pair)
    return dict(source=SOURCE, protocol=PLAN, comparisons=result)


if __name__ == '__main__':
    print(json.dumps(walk.tapes._wire(study()), ensure_ascii=False, sort_keys=True, separators=(',', ':')))

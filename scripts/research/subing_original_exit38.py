"""Classify unresolved Original exits on the two previously opened development windows."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire
from scripts.research import subing_joint37 as later
from scripts.research import subing_original_exit37 as prior


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-original-evidence-38/exit'
LATER_SHA = '487364df028daa71fb71dc658d2aaca4f7db5e6989a6db4fa1bf1df5ed33d5ea'
LATER_PATH = ROOT / 'output/subing-original-evidence-37/joint' / (LATER_SHA+'.json')
SAME_MANAGER = ('15m', '30m', '60m')
FREQUENCY_MINUTES = {'15m': 15, '30m': 30, '60m': 60}
T5_CHECK = 'S2_SIX_SHORT_BARS_CHECK_HIGHER_HANDOVER_CLOCK'
S1_UNCONFIRMED = 'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED'
S1_PRIOR = 'S1_EARLIER_PREVIOUS_HIGH_ACTION_UNRESOLVED'
A20_LAST = 'A20_LAST_LOT_WAIT_MANAGING_EMA'
A20_DEFERRED = 'A20_REDUCTION_REQUIRES_RECONCILIATION'
S2_PENDING = 'S2_EARLIER_REDUCTION_AWAITS_RECONCILIATION'
S1_FIRST = 'S1_FIRST_CLOSE_ABOVE_PREVIOUS_HIGH'
S1_SECOND = 'S1_SECOND_PREVIOUS_HIGH_KEEP_ONE'
RULE_SCOPE = {
    'S1': 'SHORT: 4手、首破减1；首减已成交、回落再破且余3手时减2留1',
    'S3': 'SHORT: 60m，首减已成交，紧接连续二破减1',
    'S4': 'SHORT: 30m，回落后二破减2已成交，余1手，第三破平余1',
    'S5': 'SHORT: 30m，首减已成交，紧接连续二破减1，后续第三破按已证余2手路径',
    'B14': 'LONG: 同仓同主管、首减成交、至少4根完成线未收破前低，第二次收破前低减1',
    'B16': 'LONG: 首减成交余3手，中间一根守前低，二破且明显高于主管EMA21减1',
    'B20': 'LONG: B16减仓已成交，紧接下一根第三次收破前低，平余2',
}
GAPS = frozenset((
    'SHORT_SECOND_ADJACENT_NO_PULLBACK', 'SHORT_SECOND_GAPPED_NO_LOWER_CLOSE',
    'SHORT_THIRD_ONE_LOT_OUTSIDE_S4', 'SHORT_THIRD_PRIOR_SECOND_UNRESOLVED',
    'SHORT_PREVIOUS_HIGH_OTHER_UNPROVEN', 'A20_WAITING_ON_PRIOR_OBLIGATION', 'T5_FACT_UNPROVEN',
    'UNCLASSIFIED_WAIT_EVIDENCE',
))


def clock(value):
    return datetime.fromisoformat(value)


class Market:
    def __init__(self, data):
        tape, self.sessions, _, self.frames, self.source = data
        self.minutes = {minute.received_at: minute for minute in tape}
        self.previous = {period: dict(zip(tuple(frames)[1:], tuple(frames)[:-1], strict=True))
                         for period, frames in self.frames.items()}

    def proof(self, view):
        at, period = clock(view['at']), view['period']
        minute = self.minutes[at]
        end = minute.execution.bar
        prior_at = self.previous[period][at]
        previous, current = self.frames[period][prior_at], self.frames[period][at]
        if (not minute.active_rank1 or end.physical_contract != prior.CONTRACT
                or D(current['close']) != end.close or D(previous['close']) != self.minutes[prior_at].execution.bar.close
                or (D(view['close']), D(view['ema21']), D(view['previous_high'])) != (
                    end.close, D(str(current['ema'])), D(previous['high']))):
            raise ValueError('EXIT38_PHYSICAL_MANAGER_PREFIX')
        scope = self.sessions[end.trading_day][period]
        start, _ = next((a, b) for a, b in scope.sessions if a < at <= b)
        begin = max(prior_at, start)
        length = (at-begin)//timedelta(minutes=1)
        if at not in scope.management_ends or not 0 < length <= FREQUENCY_MINUTES[period]:
            raise ValueError('EXIT38_MANAGER_BUCKET')
        old, new = [D(str(row['dif']))-D(str(row['dea'])) for row in (previous, current)]
        return dict(at=at, known_at=at+prior.TICK, manager=period, bucket_start=begin,
                    bucket_minutes=length, previous_at=prior_at, previous_close=D(previous['close']),
                    previous_high=D(previous['high']), close=end.close, ema21=D(str(current['ema'])),
                    high=D(current['high']), low=D(current['low']), previous_break=end.close>D(previous['high']),
                    strict_ema=end.close>D(str(current['ema'])), adverse_cross=old<=0<new)


def _pending_reason(view, physical, seen, *, transfer, actual_t5):
    reasons = set(view['reasons'])
    if T5_CHECK in reasons and transfer:
        return 'T5_TRANSFER_PROVED'
    if T5_CHECK in reasons and actual_t5 and actual_t5.get('upper', {}).get('supports') is False:
        return 'T5_UPPER_DIRECTION_FAILED'
    if A20_LAST in reasons and reasons <= {A20_LAST, 'OWNER_REVIEW12_ADVERSE_CROSS_DISTANCE_UNCONFIRMED'}:
        return 'A20_LAST_LOT_WAIT_PROVED'
    if S1_UNCONFIRMED in reasons:
        if not physical['previous_break'] or len(seen) < 2:
            raise ValueError('EXIT38_SECOND_BREAK_REASON_DRIFT')
        between = seen[-1]['ordinal'] - seen[-2]['ordinal'] - 1
        return 'SHORT_SECOND_GAPPED_NO_LOWER_CLOSE' if between else 'SHORT_SECOND_ADJACENT_NO_PULLBACK'
    if S1_PRIOR in reasons and physical['previous_break'] and len(seen) == 3:
        return ('SHORT_THIRD_ONE_LOT_OUTSIDE_S4' if view['quantity'] == 1 else
                'SHORT_THIRD_PRIOR_SECOND_UNRESOLVED')
    if A20_DEFERRED in reasons:
        return 'A20_WAITING_ON_PRIOR_OBLIGATION'
    if S1_PRIOR in reasons or S2_PENDING in reasons:
        return 'CARRIED_EARLIER_EXIT_GAP'
    if T5_CHECK in reasons:
        return 'T5_FACT_UNPROVEN'
    if view['status'] == 'WAIT_EVIDENCE':
        return 'UNCLASSIFIED_WAIT_EVIDENCE'
    return None


def _round_views(account, round_, fills, market):
    key = round_['round_id']
    opened, *closing = fills
    opened_at, closed_at = clock(opened['fill_at']), clock(closing[-1]['fill_at'])
    exits = {}
    event_index = defaultdict(list)
    for event in account['account']['account']['order_events']:
        event_index[event['decision_id']].append(event)
        if event['status'] == 'PENDING':
            exits[event['decision_id']] = clock(event['at'])
    transfers = {
        clock(item['at']): item for item in account['transfers']
        if item['proof']['position_id'] == key
    }
    taken = []
    classified, manager_prefix = [], []
    breaks = []
    pullbacks = []
    last_manager = previous_consumed_close = None
    for row in account['management']['SHORT']:
        at = clock(row['at'])
        if not opened_at < at < closed_at or row['position_id'] != key:
            continue
        proof = market.proof(row)
        if proof['manager'] not in SAME_MANAGER:
            raise ValueError('EXIT38_MANAGER_SCOPE')
        if last_manager != proof['manager']:
            last_manager = proof['manager']
            breaks, pullbacks, ordinal = [], [], 0
            previous_consumed_close = None
        ordinal += 1
        settled = [item for item in closing if clock(item['fill_at']) <= at]
        quantity = opened['quantity'] - sum(item['quantity'] for item in settled)
        if quantity != row['quantity'] or quantity <= 0:
            raise ValueError('EXIT38_MANAGER_RECEIPT_OWNERSHIP')
        proof['quantity'] = quantity
        proof['status'] = row['status']
        proof['reasons'] = row['reasons']
        if proof['previous_break']:
            breaks.append(dict(ordinal=ordinal, at=at, close=proof['close']))
        elif breaks and previous_consumed_close is not None and proof['close'] < previous_consumed_close:
            pullbacks.append(at)
        proof['break_number'] = len(breaks)
        proof['pullback_before'] = tuple(pullbacks)
        previous_consumed_close = proof['close']
        if len(breaks) > 1:
            proof['previous_break_at'] = breaks[-2]['at']
            proof['intervening_managed_bars'] = breaks[-1]['ordinal'] - breaks[-2]['ordinal'] - 1
        exit_ = row.get('exit')
        if proof['strict_ema'] and (
                exit_ is None or exit_['action'] != 'CLEAR' or exit_['quantity'] != quantity):
            raise ValueError('EXIT38_STRICT_MANAGER_EMA_UNHANDLED')
        if exit_ and row['status'] == 'EXIT_INTENT':
            matching = [item for item in closing if item['decision_id'] == exit_['intent_id']]
            if (exits.get(exit_['intent_id']) != proof['known_at'] or clock(exit_['confirmed_at']) != proof['known_at']
                    or any(clock(item['fill_at']) <= proof['known_at'] for item in matching)):
                raise ValueError('EXIT38_STALE_OR_UNOWNED_INTENT')
            tags = set(exit_['reasons'])
            if S1_FIRST in tags and (not proof['previous_break'] or len(breaks) != 1
                                     or quantity != 4 or exit_['quantity'] != 1):
                raise ValueError('EXIT38_S1_FIRST_DIVERGENCE')
            if S1_SECOND in tags and (not proof['previous_break'] or len(breaks) != 2 or not pullbacks
                                      or quantity != 3 or exit_['quantity'] != 2):
                raise ValueError('EXIT38_S1_SECOND_DIVERGENCE')
            group = prior._category(exit_['reasons'])
            if group == 'ADVERSE_MACD' and (not proof['adverse_cross'] or exit_['quantity'] != 1 or quantity <= 1):
                raise ValueError('EXIT38_A20_DIVERGENCE')
            taken.append(dict(at=at, group=group, action=exit_['action'],
                              requested=exit_['quantity'], events=event_index[exit_['intent_id']], receipts=[
                                  dict(at=clock(item['fill_at']), quantity=item['quantity'], price=D(item['price']))
                                  for item in matching
                              ]))
        transfer = transfers.get(at)
        if transfer:
            if (not transfer['upper']['supports'] or clock(transfer['upper']['at']) >= at
                    or transfer['observed'] is None or clock(transfer['observed']) <= at):
                raise ValueError('EXIT38_T5_TRANSFER_DRIFT')
        category = _pending_reason(row, proof, breaks, transfer=transfer, actual_t5=row.get('t5_review'))
        if category:
            if category.startswith('SHORT_SECOND'):
                if pullbacks or quantity != 3 or proof['strict_ema']:
                    raise ValueError('EXIT38_UNRESOLVED_SECOND_MAY_BE_COVERED')
                receipt = [item for leg in taken if leg['group'] == 'FIRST_PREVIOUS_HIGH'
                           for item in leg['receipts'] if item['at'] < proof['known_at']]
                if sum(item['quantity'] for item in receipt) != 1:
                    raise ValueError('EXIT38_UNRESOLVED_SECOND_WITHOUT_FIRST_RECEIPT')
                if (proof['manager'] in ('30m', '60m')
                        and category == 'SHORT_SECOND_ADJACENT_NO_PULLBACK'):
                    raise ValueError('EXIT38_APPLICABLE_S3_OR_S5_HAS_NO_ORDER')
            proof['category'] = category
            if category == 'SHORT_SECOND_GAPPED_NO_LOWER_CLOSE':
                proof['label_has_false_adjacency'] = True
            if transfer:
                proof['transfer'] = dict(to=transfer['frequency'], first_observed=clock(transfer['observed']))
            if row.get('t5_review'):
                proof['t5_review'] = row['t5_review']
            classified.append(proof)
        manager_prefix.append(proof)
    for timing in account['time_exits']:
        order = timing['obligation']
        if order['position_id'] != key:
            continue
        matched = [item for item in closing if item['decision_id'] == order['intent_id']]
        at = clock(timing['at'])
        if exits.get(order['intent_id']) != clock(order['confirmed_at']) or clock(order['confirmed_at']) != at+prior.TICK:
            raise ValueError('EXIT38_TIME_EXIT_CLOCK')
        taken.append(dict(at=at, group=prior._category(order['reasons']), action=order['action'],
                          requested=order['quantity'], events=event_index[order['intent_id']], receipts=[
                              dict(at=clock(item['fill_at']), quantity=item['quantity'], price=D(item['price']))
                              for item in matched
                          ]))
    first = next((item for item in classified if item['category'] in GAPS), None)
    marked = None
    if first:
        later_fills = [item for item in closing if clock(item['fill_at']) > first['at']]
        witness = market.minutes[first['at']]
        multiplier = witness.execution.facts.multiplier
        sign = D(-1)
        if sum(item['quantity'] for item in later_fills) != first['quantity']:
            raise ValueError('EXIT38_MARK_REMAINING_QUANTITY')
        marked = dict(mark_price=first['close'], quantity=first['quantity'],
                      mark_to_later_fill_before_fee=sum(
                          ((D(item['price'])-first['close'])*sign*item['quantity']*multiplier for item in later_fills), D(0)),
                      future_close_fees=sum((D(item['fee']) for item in later_fills), D(0)))
    return dict(first_unresolved=first, classified_observations=classified, proven_exit_legs=taken,
                manager_prefix=manager_prefix, mark_to_later_execution=marked)


def _long_views(fills, account, frozen_prior):
    opened, *closing = fills
    if frozen_prior is not None:
        proven = [
            dict(at=clock(item['trigger']['at']), group=item['group'], action=item['obligation']['action'],
                 requested=item['obligation']['quantity'], receipts=[
                     dict(at=clock(item['fill']['at']), quantity=item['fill']['quantity'], price=D(item['fill']['price']))
                 ])
            for item in frozen_prior['exits']
        ]
    else:
        views = [
            row['exit'] for row in account['management']['LONG']
            if row.get('exit') and row['status'] == 'EXIT_INTENT'
        ]
        views += [entry['obligation'] for entry in account['long_b19']]
        views += [entry['obligation'] for entry in account['account']['management_closes'] if entry['obligation']]
        orders = {item['intent_id']: item for item in views if item['position_id'] == opened['decision_id']}
        proven = []
        for fill in closing:
            order = orders[fill['decision_id']]
            at = clock(order['confirmed_at'])
            if not at < clock(fill['fill_at']) or order['quantity'] != fill['quantity']:
                raise ValueError('EXIT38_LONG_PRIOR_RECEIPT_DRIFT')
            proven.append(dict(at=at-prior.TICK, group=prior._category(order['reasons']), action=order['action'],
                               requested=order['quantity'], receipts=[
                                   dict(at=clock(fill['fill_at']), quantity=fill['quantity'], price=D(fill['price']))
                               ]))
    pending = [row for row in account['management']['LONG'] if (
        row['status'] == 'WAIT_EVIDENCE' and clock(opened['fill_at']) < clock(row['at']) < clock(closing[-1]['fill_at'])
    )]
    if pending:
        raise ValueError('EXIT38_LONG_EXIT_UNEXPECTEDLY_UNRESOLVED')
    return dict(first_unresolved=None, classified_observations=[], proven_exit_legs=proven,
                manager_prefix=[], mark_to_later_execution=None)


def _sum(rows, account_net):
    selected = [row for row in rows if row['first_unresolved'] is not None]
    net = sum((row['net'] for row in selected), D(0))
    gross_loss = sum((-row['net'] for row in rows if row['net'] < 0), D(0))
    unresolved_gross_losses = sum((-row['net'] for row in selected if row['net'] < 0), D(0))
    return dict(
        rounds=len(rows), unresolved_rounds=len(selected), net=account_net, net_in_unresolved_rounds=net,
        net_in_other_rounds=account_net-net, unresolved_round_fraction=D(len(selected))/len(rows) if rows else None,
        unresolved_net_signed_fraction=(net/account_net if net else D(0)) if account_net else None,
        unresolved_losing_rounds=sum(row['net'] < 0 for row in selected),
        unresolved_winning_rounds=sum(row['net'] > 0 for row in selected),
        unresolved_gross_loss_share=(unresolved_gross_losses/gross_loss if selected else D(0)) if gross_loss else None,
        first_unresolved_counts=Counter(r['first_unresolved']['category'] for r in selected),
    )


def _analyze(source, data, prior_audit=None):
    verified = {}
    market = Market(data)
    for key, account in source['accounts'].items():
        if data[-1] != account['market_sha256'] or not account['restart_reconciled'] or not account['study_only']:
            raise ValueError('EXIT38_LEDGER_SCOPE')
        index = {item['fill_id']: item for item in account['fills']}
        request = {row['request_id']: row for row in account['candidates'] if 'request_id' in row}
        prior_index = ({item['round_id']: item for item in prior_audit['accounts'][key]['rounds']}
                       if prior_audit else {})
        rows = []
        for item in account['rounds']:
            legs = [index[k] for k in item['fill_ids']]
            opened, *closing = legs
            if (index[legs[-1]['fill_id']]['action'] != 'CLEAR' or item['side'] != opened['side']
                    or item['round_id'] != opened['decision_id']
                    or sum(z['quantity'] for z in closing) != opened['quantity']):
                raise ValueError('EXIT38_ROUND_SCOPE_OR_INCOMPLETE')
            gross = sum(D(fill['gross']) for fill in legs)
            costs = sum(D(fill['fee']) for fill in legs)
            if (gross, costs) != (D(item['gross']), D(item['fees'])):
                raise ValueError('EXIT38_ROUND_CASH')
            details = (_round_views(account, item, legs, market) if item['side'] == 'SHORT' else
                       _long_views(legs, account, prior_index.get(item['round_id'])))
            rows.append(dict(round_id=item['round_id'], side=item['side'], signal_at=clock(request[item['round_id']]['at']),
                             opened_at=clock(opened['fill_at']), closed_at=clock(closing[-1]['fill_at']),
                             entry_price=D(opened['price']), entry_quantity=opened['quantity'],
                             gross=gross, fees=costs, net=gross-costs, **details))
        net = D(account['summary']['final_equity_change'])
        if sum(item['net'] for item in rows) != net or len(rows) != account['summary']['rounds']:
            raise ValueError('EXIT38_ACCOUNT_CASH')
        verified[key] = dict(journal_sha256=account['journal_sha256'], totals=_sum(rows, net), rounds=rows)
    return verified


def _saved(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError('EXIT38_FROZEN_SOURCE_DRIFT')
    return json.loads(data)


def audit():
    older_source = prior._bundle()
    old_exit = '6d8c8af3e52d02441e68816f407ce170639beb845adfbc937d106f41749f9fc1'
    older_audit = _saved(prior.OUTPUT / (old_exit+'.json'), old_exit)
    if older_audit['input_sha256'] != prior.SHA36:
        raise ValueError('EXIT38_OLD_ROUND_PROVENANCE')
    older_data = prior.joint.shorts.archive.old.previous.archive._archive()
    new_source = _saved(LATER_PATH, LATER_SHA)
    frozen = later._load()
    _, gate = later._prepare(frozen)
    if (new_source['input_sha256'] != later.INPUT or tuple(sorted(new_source['accounts'])) != ('aligned', 'base', 'candidate')
            or len(older_data[0]) != 14715 or len(gate.data[0]) != 7125):
        raise ValueError('EXIT38_TWO_WINDOW_SCOPE')
    windows = {
        '36': _analyze(older_source, older_data, older_audit),
        '37': _analyze(new_source, gate.data),
    }
    round_occurrences = [row for accounts in windows.values() for account in accounts.values() for row in account['rounds']]
    unresolved = [row for row in round_occurrences if row['first_unresolved']]
    distinct = {(row['side'], row['signal_at'], row['first_unresolved']['at']): row['first_unresolved']['category']
                for row in unresolved}
    return _wire(dict(policy='subing_original_exit38_two_development_windows_v1', windows=windows,
                      counts=dict(round_occurrences=len(round_occurrences), unresolved_round_occurrences=len(unresolved),
                                  distinct_unresolved_signals=len(distinct),
                                  distinct_unresolved_by_first_case=Counter(distinct.values())),
                      sources={'36': prior.SHA36, '37': LATER_SHA, 'exit37': old_exit},
                      archived_rule_scope=RULE_SCOPE, independent_score=None))


def store(report):
    raw = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    path = OUTPUT / (sha256(raw).hexdigest()+'.json')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as handle:
            handle.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('EXIT38_OUTPUT_DRIFT')
    return path


if __name__ == '__main__':
    report = audit()
    print(store(report))
    print(json.dumps({key: {name: account['totals'] for name, account in accounts.items()}
                      for key, accounts in report['windows'].items()}, ensure_ascii=False))

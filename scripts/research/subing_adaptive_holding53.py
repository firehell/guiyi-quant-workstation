"""Audit pending holding decisions on the 48 frozen quarterly simulated accounts."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire
from guiyi_quant.subing_original.holding import HoldingPeriod
from scripts.research import subing_adaptive_exit49 as exits49
from scripts.research import subing_adaptive_walk51 as walk


base = walk.base
ROOT = walk.f.ROOT
PLAN = 'bc57e1b4459fba63068a2da6057e768a18b7719b5513d6851bec83a368a942fd'
INDEX = 'af13b96c6cbd72a93fddf7a738b9d3ab793855ca49ecb95e693e4f94e2b77573'
AT = datetime.fromisoformat
TICK = base.p9.TICK
A20_WAIT = 'A20_LAST_LOT_WAIT_MANAGING_EMA'
A20_RECONCILE = 'A20_REDUCTION_REQUIRES_RECONCILIATION'
CARRY = frozenset((exits49.S1_INHERITED, exits49.S2_INHERITED))
ORDER_TERMINAL = frozenset(('FILLED', 'REJECTED', 'CANCELLED', 'EXPIRED', 'SUPERSEDED'))


def check(ok, label):
    if not ok:
        raise ValueError('HOLDING53_' + label)


def protocol():
    raw = (ROOT / 'docs/research/subing-adaptive-holding53.md').read_bytes()
    recorded, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(recorded).hexdigest() == PLAN, 'PROTOCOL')


def read(directory, digest):
    check(len(digest) == 64 and set(digest) <= set('0123456789abcdef'), 'DIGEST_FORMAT')
    raw = (directory / (digest + '.json')).read_bytes()
    check(sha256(raw).hexdigest() == digest, 'DIGEST')
    return json.loads(raw)


@dataclass(frozen=True)
class Round:
    opening: dict
    exits: tuple
    signal_at: str
    closed: dict | None

    @property
    def position(self):
        return self.opening['decision_id']

    @property
    def contract(self):
        return self.opening['contract']

    @property
    def side(self):
        return self.opening['side']

    @property
    def entered(self):
        return AT(self.opening['fill_at'])

    def quantity(self, at):
        return self.opening['quantity'] - sum(leg['quantity'] for leg in self.exits if AT(leg['fill_at']) <= at)


class Ledger:
    def __init__(self, run):
        self.orders = defaultdict(list)
        self.approvals = defaultdict(list)
        self.exits, self.closes = {}, {}
        for event in run['order_events']:
            self.orders[event['decision_id']].append(event)
        for item in run['ledger_commands']:
            command = item['command']
            kind, value = command['kind'], command['value']
            if kind == 'SubmitExit':
                order = value['obligation']
                check(order['intent_id'] not in self.exits, 'DUPLICATE_EXIT')
                self.exits[order['intent_id']] = order
            elif kind == 'ManagementHandover':
                self.approvals[value['approval']['position_id']].append(value)
            elif kind == 'ManagementClose':
                key = value['contract'], AT(value['bar_end'])
                check(key not in self.closes, 'DUPLICATE_MANAGER_CLOSE')
                self.closes[key] = value
        check(list(self.closes.values()) == [row['command'] for row in run['projections']['management_closes']],
              'P9_PROJECTION')
        self.rounds = self._rounds(run)

    def _rounds(self, run):
        fills = {row['fill_id']: row for row in run['fills']}
        issued = {row['request_id']: row['at'] for row in run['attempts'] if row['status'] == 'QUEUED'}
        groups = [(tuple(row['legs']), row) for row in run['closed']]
        groups.extend((tuple(ids), None) for ids in run['projections']['open_round_fills'].values())
        remaining = set(fills)
        rounds, open_quantity = {}, 0
        for ids, closed in groups:
            start, *following = (fills[key] for key in ids)
            check(len(ids) == len(set(ids)) and set(ids) <= remaining and start['action'] == 'OPEN'
                  and start['decision_id'] in issued and all(x['action'] in ('REDUCE', 'CLEAR') for x in following)
                  and len({(row['contract'], row['side']) for row in (start, *following)}) == 1, 'ROUND_FILLS')
            for fill in (start, *following):
                pending = [x for x in self.orders[fill['decision_id']] if x['status'] == 'PENDING']
                check(len(pending) == 1 and pending[0]['contract'] == fill['contract']
                      and AT(pending[0]['at']) < AT(fill['fill_at']), 'LEG_KNOWN_BEFORE_FILL')
            balance = start['quantity'] - sum(row['quantity'] for row in following)
            if closed is not None:
                check(following and balance == 0 and start['fill_at'] == closed['entry']
                      and following[-1]['fill_at'] == closed['exit']
                      and sum((D(x['gross'])-D(x['fee']) for x in (start, *following)), D(0)) == D(closed['net']),
                      'CLOSED_ROUND_NET')
            else:
                matching = [position for position in run['positions'] if position['position_id'] == start['decision_id']]
                check(len(matching) == 1 and balance > 0 and sum(lot['quantity'] for lot in matching[0]['lots']) == balance,
                      'ENDING_POSITION')
                open_quantity += balance
            remaining.difference_update(ids)
            check(start['decision_id'] not in rounds, 'DUPLICATE_POSITION')
            rounds[start['decision_id']] = Round(start, tuple(following), issued[start['decision_id']], closed)
        check(not remaining and open_quantity == run['ending_lots'], 'ROUND_COVERAGE')
        return rounds

    def period(self, path, at):
        selected = HoldingPeriod('15m', '15m', path.entered)
        for item in self.approvals[path.position]:
            step = item['approval']
            known = AT(step['known_at'])
            if known >= at:
                break
            check(known > selected.active_since and step['from_frequency'] == selected.active_frequency,
                  'MANAGER_TRANSITION')
            selected = HoldingPeriod('15m', step['to_frequency'], known, step['evidence_id'])
        return selected

    def orders_at(self, path, at, known):
        prior, new = [], []
        for item in self.exits.values():
            created = AT(item['confirmed_at'])
            if item['position_id'] != path.position or created > known:
                continue
            if created == known:
                new.append(item)
                continue
            final = any(ev['status'] in ORDER_TERMINAL and AT(ev['at']) <= at
                        for ev in self.orders[item['intent_id']])
            if not final:
                prior.append(item)
        return prior, new


class Market:
    def __init__(self, execution, factors):
        self.factors = factors
        self.minutes = {(m.execution.bar.physical_contract, m.execution.bar.bar_end): m
                        for m in execution.minutes if m.active_rank1}
        self.days = {(item.contract, item.sessions[0].trading_day): item.sessions for item in execution.calendar}
        self.sessions = defaultdict(list)
        for (contract, _), sessions in self.days.items():
            self.sessions[contract].extend(sessions)

    def proof(self, row, close, ledger, path):
        at, contract, frequency = AT(row['at']), row['contract'], row['frequency']
        tape = self.factors[contract]
        previous, mark = tape.pair(frequency, at)
        minute = self.minutes[contract, at]
        bar, facts = minute.execution.bar, minute.execution.facts
        period = ledger.period(path, at)
        quantity = path.quantity(at)
        check((close['frequency'], close['source_identity'], D(close['close']), AT(close['confirmed_at'])) ==
              (frequency, mark.source, mark.close, mark.known_at) and
              (mark.end, mark.known_at, mark.close, mark.trading_day) == (at, at+TICK, bar.close, bar.trading_day)
              and path.contract == contract
              and period.active_frequency == frequency and quantity == row['quantity'] > 0
              and base.p9._eligible_endpoint(period, self.days[contract, bar.trading_day], at), 'WAIT_MANAGER_FACTS')
        sign = 1 if path.side == 'LONG' else -1
        gross = sign*(mark.close-D(path.opening['price']))*quantity*facts.multiplier
        cross = base.management.cross_point((float(previous.dif), float(previous.dea)), float(mark.dif), float(mark.dea))
        return previous, mark, gross, cross.cross, tape.upper(frequency, at, path.side), period


def handover_reason(row, original, mark, upper, gross, period, sessions):
    signed = row['reasons']
    if row['handover'] is not None:
        check(original is not None and upper is not None and upper.supports_holding is True and gross > 0
              and original['approval']['to_frequency'] == upper.frequency == row['handover']['active_frequency']
              and AT(original['approval']['known_at']) == mark.known_at == AT(row['handover']['active_since'])
              and AT(original['approval']['target_bar_end']) == upper.bar_end
              and AT(original['target']['confirmed_at']) == upper.confirmed_at < mark.end
              and period.active_since < upper.bar_end, 'HANDOVER_RECEIPT')
        return 'TRANSFERRED'
    check(original is None, 'UNLOGGED_HANDOVER')
    if signed == ['P9_HANDOVER_NONPOSITIVE_FLOATING']:
        check(gross <= 0, 'P9_FLOATING_SIGN')
        return 'P9_NONPOSITIVE_FLOATING'
    if mark.frequency == '60m':
        return 'NO_REGISTERED_NEXT_PERIOD'
    if gross <= 0:
        return 'NONPOSITIVE_FLOATING'
    if upper is None or upper.supports_holding is None:
        return 'UPPER_INPUT_UNPROVEN'
    if not upper.supports_holding:
        return 'UPPER_UNSUPPORTIVE'
    if exits49.short.short27.first_complete_upper(upper.frequency, sixth_end=mark.end,
                                                 confirmed_at=mark.known_at, sessions=sessions) is None:
        return 'NEXT_FULL_UPPER_CLOCK_UNPROVEN'
    return 'OTHER_HANDOVER_PRECONDITION'


def classify(reasons, *, prior, new, handover, side, close, ema, previous_high, previous_low, cross, quantity):
    reason_set = set(reasons)
    strict = close < ema if side == 'LONG' else close > ema
    protective_cross = cross == ('DEATH' if side == 'LONG' else 'GOLDEN')
    if strict:
        check(any(item['action'] == 'CLEAR' for item in (*prior, *new)), 'B19_CLEAR_MISSING')
    if prior or new:
        return 'ORDER_ALREADY_OWED', 'EARLIER_PENDING' if prior else 'SAME_ROOT_ORDER'
    if handover is not None:
        return 'HANDOVER_REVIEW', handover
    if A20_WAIT in reason_set:
        check(protective_cross and quantity == 1, 'A20_LAST_LOT_FACTS')
        return 'SIGNED_WAIT', 'A20_LAST_LOT_WAIT_EMA'
    if A20_RECONCILE in reason_set:
        check(protective_cross and quantity > 1, 'A20_DEFERRED_FACTS')
        if exits49.S1_SECOND not in reason_set:
            return 'ACTION_UNRESOLVED', 'A20_REVERSE_UNDER_PRIOR_GAP'
    if exits49.S1_SECOND in reason_set:
        check(side == 'SHORT' and close > previous_high, 'SECOND_HIGH_FACTS')
        return 'ACTION_UNRESOLVED', 'SHORT_SECOND_HIGH_UNSIGNED_QUANTITY'
    if reason_set and reason_set <= CARRY:
        check(side == 'SHORT', 'PRIOR_SHORT_OWNERSHIP')
        return 'PASSIVE_CARRY', 'REBREAK_WHILE_CARRIED' if close > previous_high else 'NO_NEW_TRIGGER'
    if reason_set & {'S1_FIRST_REDUCTION_NOT_SETTLED', 'S1_FIRST_REDUCTION_CONTEXT_OR_SIZE_UNCONFIRMED',
                     'S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED'}:
        check(side == 'SHORT' and close > previous_high, 'HIGH_CONTEXT_FACTS')
        return 'ACTION_UNRESOLVED', 'SHORT_HIGH_RECEIPT_OR_SIZE'
    if reason_set <= {'B14_LATER_PREVIOUS_LOW_ACTION_UNCONFIRMED', 'ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED',
                      'JM_15M_EXIT_EPISODE_UNPROVEN'}:
        check(reason_set and side == 'LONG' and close < previous_low, 'LONG_LOW_FACTS')
        return 'ACTION_UNRESOLVED', 'LONG_PREVIOUS_LOW_' + reasons[0]
    raise ValueError('HOLDING53_UNCLASSIFIED_WAIT:' + ','.join(reasons))


def consecutive_first_receipt(ledger, path, previous, known, period, prior):
    if path.opening['quantity'] != 4 or prior or previous.end <= period.active_since:
        return None
    matches = [fill for fill in path.exits if fill['quantity'] == 1 and AT(fill['fill_at']) < known
               and (order := ledger.exits.get(fill['decision_id'])) is not None
               and AT(order['confirmed_at']) == previous.known_at
               and base.management.original_long.SHORT_FIRST in order['reasons']]
    check(len(matches) <= 1, 'DUPLICATE_FIRST_REDUCTION')
    return matches[0] if matches else None


def audit_account(run, market):
    ledger = Ledger(run)
    active_waits = defaultdict(list)
    handovers = {(h['approval']['position_id'], AT(h['approval']['known_at'])): h
                 for steps in ledger.approvals.values() for h in steps}
    waits, seen = [], set()
    for row in run['management']:
        if row['status'] != 'WAIT_EVIDENCE':
            continue
        at, contract = AT(row['at']), row['contract']
        check((contract, at) not in seen, 'DUPLICATE_WAIT')
        seen.add((contract, at))
        close = ledger.closes[contract, at]
        path = ledger.rounds[close['position_id']]
        old, mark, gross, cross, upper, period = market.proof(row, close, ledger, path)
        prior, new = ledger.orders_at(path, at, mark.known_at)
        reasons = row['reasons']
        approval = handovers.get((path.position, mark.known_at))
        reviewing = exits49.T5_REVIEW in reasons or any(reason.startswith('P9_HANDOVER_') for reason in reasons)
        check(reviewing or approval is None, 'UNEXPECTED_WAIT_HANDOVER')
        review = handover_reason(row, approval, mark, upper, gross, period, market.sessions[contract]) if reviewing else None
        category, detail = classify(reasons, prior=prior, new=new, handover=review, side=path.side,
                                    close=mark.close, ema=mark.ema, previous_high=old.high, previous_low=old.low,
                                    cross=cross, quantity=row['quantity'])
        basis = path.position, period.active_since
        first = None
        if (category == 'ACTION_UNRESOLVED' and exits49.S1_SECOND in reasons and row['quantity'] == 3
                and mark.close < mark.ema and not any(item['category'] == 'ACTION_UNRESOLVED' for item in active_waits[basis])):
            first = consecutive_first_receipt(ledger, path, old, mark.known_at, period, prior)
        signed_scope_review = first is not None and mark.frequency in ('30m', '60m')
        recorded = dict(at=at, known_at=mark.known_at, source=mark.source, trading_day=mark.trading_day,
                        contract=contract, side=path.side, position=path.position, open_at=path.entered,
                        entry_signal=path.signal_at, frequency=mark.frequency, active_since=period.active_since,
                        quantity=row['quantity'], category=category, detail=detail, reasons=reasons,
                        previous_at=old.end, previous_source=old.source, previous_high=old.high,
                        previous_low=old.low, previous_close=old.close, close=mark.close, ema21=mark.ema,
                        low=mark.low, high=mark.high, adverse_cross=cross == ('DEATH' if path.side == 'LONG' else 'GOLDEN'),
                        gross_floating=gross, prior_obligations=prior, same_root_obligations=new, handover=approval,
                        upper=dict(frequency=upper.frequency, end=upper.bar_end, known_at=upper.confirmed_at,
                                   supports=upper.supports_holding) if upper is not None else None,
                        candidate_second_high=first is not None and mark.frequency == '15m',
                        signed_scope_review=signed_scope_review, first_reduction=first)
        waits.append(recorded)
        active_waits[basis].append(recorded)
    episodes = []
    by_position = defaultdict(list)
    for row in waits:
        by_position[row['position']].append(row)
    for owner, rows in by_position.items():
        path = ledger.rounds[owner]
        check(rows == sorted(rows, key=lambda r: r['at']), 'WAIT_ORDER')
        first = next((row for row in rows if row['category'] == 'ACTION_UNRESOLVED'), None)
        candidates = [row['at'] for row in rows if row['candidate_second_high']]
        episodes.append(dict(position=owner, contract=path.contract, side=path.side, signal_at=path.signal_at,
                             open_at=path.entered, closed=path.closed is not None,
                             net=D(path.closed['net']) if path.closed is not None else None,
                             close_at=path.closed['exit'] if path.closed is not None else None,
                             first_wait=rows[0]['at'], first_action_wait=first['at'] if first is not None else None,
                             first_action_reason=first['detail'] if first is not None else None,
                             candidate_second_high=candidates, wait_count=len(rows),
                             categories=dict(Counter(r['category'] for r in rows)), opening=path.opening,
                             exits=[dict(fill=leg, obligation=ledger.exits.get(leg['decision_id'])) for leg in path.exits]))
    settled_orders = {leg['decision_id'] for path in ledger.rounds.values() for leg in path.exits}
    signed_exit_fills = Counter(reason for key in settled_orders if key in ledger.exits
                                for reason in ledger.exits[key]['reasons'] if reason.startswith(
                                    ('B14_', 'B15_', 'B16_', 'B19_', 'B20_', 'A20_', 'S3_', 'S4_', 'S5_', 'T6_')))
    return dict(wait_count=len(waits), categories=dict(Counter(r['category'] for r in waits)),
                reasons=dict(Counter(why for row in waits for why in row['reasons'])),
                details=dict(Counter(r['detail'] for r in waits)), signed_exit_orders_filled=dict(signed_exit_fills),
                all_rounds=len(ledger.rounds), all_closed=len(run['closed']), ending_lots=run['ending_lots'],
                episodes=episodes, waits=waits)


def aggregate(accounts):
    counts, details, signed = Counter(), Counter(), Counter()
    cohorts, by_fill, by_signal, action_signals = defaultdict(list), set(), set(), set()
    all_rounds = all_closed = 0
    for account in accounts:
        n, arm, cost = account['fold'], account['arm'], account['cost']
        all_rounds += account['all_rounds']
        all_closed += account['all_closed']
        counts.update(account['categories'])
        details.update(account['details'])
        signed.update(account['signed_exit_orders_filled'])
        cohorts[arm, cost].extend(account['episodes'])
        for row in account['episodes']:
            prefix = n, row['contract'], row['side']
            by_fill.add((*prefix, row['open_at']))
            by_signal.add((*prefix, row['signal_at']))
            if row['first_action_wait'] is not None:
                action_signals.add((*prefix, row['signal_at']))
    metrics = []
    for (arm, cost), episodes in sorted(cohorts.items()):
        uncertain = [e for e in episodes if e['first_action_wait'] is not None]
        selected = [e for e in uncertain if e['closed']]
        metrics.append(dict(arm=arm, cost=cost, waited_round_paths=len(episodes), action_uncertain_round_paths=len(uncertain),
                            closed_action_uncertain_round_paths=len(selected),
                            closed_action_uncertain_round_path_net=sum((r['net'] for r in selected), D(0))))
    candidate = [(a['fold'], a['arm'], a['cost'], r) for a in accounts for r in a['waits'] if r['candidate_second_high']]
    scope = [(a['fold'], a['arm'], a['cost'], r) for a in accounts for r in a['waits'] if r['signed_scope_review']]
    check(sum(counts.values()) == sum(r['wait_count'] for r in accounts), 'WAIT_COVERAGE')
    candidate_anchors = {(fold, row['contract'], row['side'], row['entry_signal']) for fold, _, _, row in candidate}
    return dict(accounts=len(accounts), all_round_paths=all_rounds, all_closed_round_paths=all_closed,
                categories=counts, details=details, signed_exit_orders_filled=signed,
                by_cohort=metrics, waited_round_paths=sum(len(v) for v in cohorts.values()),
                distinct_waited_fill_anchors=len(by_fill), distinct_waited_signal_anchors=len(by_signal),
                distinct_action_signal_anchors=len(action_signals), candidate_second_high=candidate,
                distinct_candidate_signal_anchors=len(candidate_anchors), signed_scope_review=scope)


def report():
    protocol()
    index = read(walk.OUTPUT, INDEX)
    check((index['protocol'], index['version']) == (walk.PLAN, walk.VERSION)
          and set(index['results']) == set(map(str, range(2, 10))), 'INDEX')
    accounts, seen = [], set()
    for n in range(2, 10):
        execution, physical = walk.prepare(n)
        market = Market(execution, physical)
        row = index['results'][str(n)]
        check((row['since'], row['through']) == (str(min(execution.rank1_by_day)), str(max(execution.rank1_by_day)))
              and set(row['groups']) == set(walk.ARMS), 'FOLD_INDEX')
        for arm, costs in row['groups'].items():
            check(set(costs) == set(walk.f.PROFILES), 'COST_ARMS')
            for cost, item in costs.items():
                digest = item['account']
                check(digest not in seen, 'DUPLICATE_ACCOUNT')
                seen.add(digest)
                run = read(walk.OUTPUT/'accounts', digest)
                check((run['fold'], run['arm'], run['costs'], run['fold_sha'], run['terms'], run['protocol']) ==
                      (n, arm, cost, walk.FOLDS[n], walk.TERMS[n], walk.PLAN) and run['version'].startswith(walk.VERSION+':')
                      and run['factors'] == {key: tape.identity for key, tape in physical.items()}
                      and run['minute_count'] == len(execution.minutes), 'ACCOUNT_SCOPE')
                account = audit_account(run, market)
                check(account['wait_count'] == item['waiting'], 'WAIT_INDEX_COVERAGE')
                accounts.append(dict(fold=n, arm=arm, cost=cost, account=digest, **account))
    check(len(seen) == 48, 'ACCOUNT_COVERAGE')
    return _wire(dict(protocol=PLAN, source_index=INDEX, summary=aggregate(accounts), accounts=accounts))


if __name__ == '__main__':
    print(json.dumps(report(), ensure_ascii=False, sort_keys=True, separators=(',', ':')))

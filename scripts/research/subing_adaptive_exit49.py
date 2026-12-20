"""Trace Original waits and test a separately registered short exit candidate."""
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_adaptive_management47 as original


ROOT = original.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-49/exit'
PLAN = '0d55789447936bd85979f70c1cd900c663d515e96b9a43e6d84c747a243a6b9c'
POLICY = 'subing_adaptive49_short_consecutive_second_and_third_v1'
BASE = {
    '2023': '844d0b0acdeb77bd4d92d4c67cd46674179f7b84b30be98864575405fc11bddf',
    '2024q1': '7a8fa0323a40c73a578eb6306578a42dc4033c423f200e02bd70264e1b2224c5',
}
AT, D = datetime.fromisoformat, Decimal
S1_SECOND = 'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED'
S1_INHERITED = 'S1_EARLIER_PREVIOUS_HIGH_ACTION_UNRESOLVED'
S2_INHERITED = 'S2_EARLIER_REDUCTION_AWAITS_RECONCILIATION'
T5_REVIEW = 'S2_SIX_SHORT_BARS_CHECK_HIGHER_HANDOVER_CLOCK'
SECOND = 'EXIT49_CONSECUTIVE_SECOND_PREVIOUS_HIGH_REDUCE_ONE'
THIRD = 'EXIT49_THIRD_PREVIOUS_HIGH_CLEAR_LAST_TWO'
THIRD_PENDING = 'EXIT49_THIRD_PREVIOUS_HIGH_SECOND_FILL_UNPROVEN'
short = original.short_policy
has_unresolved_protection = short.short27.previous.has_unresolved_protection


def _require(ok, reason):
    if not ok:
        raise ValueError('EXIT49_' + reason)


def check_plan():
    source = (ROOT / 'docs/research/subing-adaptive-exit49.md').read_bytes()
    raw = source.split('\n## 结果\n'.encode(), 1)[0]
    _require(sha256(raw).hexdigest() == PLAN, 'PROTOCOL')


class ManagementReplay(original.ManagementReplay):
    """The same receipt interface, with an explicitly hypothetical short exit."""

    def __init__(self, product, contract, sessions, *, require_p9_handover=False):
        super().__init__(product, contract, sessions, require_p9_handover=require_p9_handover)
        self.policy = f'{self.policy}:{POLICY}'

    def _issue(self, step, frame, action, quantity, reason, sources):
        mark = frame.bar
        state = step.state
        managed = state.position.decision
        held = managed.exit_state
        intent = ExitObligation(f'{held.position_id}:{POLICY}:{action}:{mark.bar_end.isoformat()}',
                                held.position_id, held.contract, action, quantity, quantity, mark.confirmed_at,
                                (reason,), (POLICY, PLAN, *sources))
        updated = replace(managed, exit_state=replace(held, pending=intent))
        inherited = self.cursor.unresolved_structure
        state = replace(state, position=replace(state.position, decision=updated), safe_handover_run=0,
                        unresolved_high_protection=False, unresolved_structure=inherited)
        return replace(step, state=state, status='EXIT_INTENT', reasons=intent.reasons, exit=intent)

    def _short(self, frame, adverse):
        before = self.cursor
        step = super()._short(frame, adverse)
        state = step.state
        bar = frame.bar
        held = before.position.decision.exit_state
        _require(held is not None, 'SHORT_OWNERSHIP')
        # Preserve every signed action, including S3/S5 where they already apply.
        if step.status == 'EXIT_INTENT':
            proven_second = (short.short27.S3 in step.exit.reasons or short.S5_SECOND in step.exit.reasons)
            if proven_second and state.s5_second is None:
                witness = short.short27.SecondReduction(step.exit.intent_id, step.exit.confirmed_at, 1)
                return replace(step, state=replace(state, s5_second=witness))
            return step
        advanced = state.position.decision.exit_state.last_bar_end == bar.bar_end != held.last_bar_end
        if not advanced or before.opened_quantity != 4 or bar.ema21 is None or bar.close >= bar.ema21:
            return step
        if before.s5_second is not None and state.third_observed and not before.third_observed:
            receipt = short._s5_receipt(before, bar)
            if held.pending is not None or receipt is None:
                return replace(step, reasons=(*step.reasons, THIRD_PENDING))
            if before.position.decision.quantity == 2 and step.exit is None and not has_unresolved_protection(before):
                return self._issue(step, frame, 'CLEAR', 2, THIRD, (before.s5_second.intent_id, receipt))
            return step
        if (held.pending is not None or step.exit is not None or has_unresolved_protection(before)
                or not before.high_prefix or not state.high_prefix or not before.last_above_high
                or held.last_bar_end != bar.previous_bar_end or not state.last_above_high or before.pulled_back
                or before.second_high_seen or not state.second_high_seen or before.position.decision.quantity != 3
                or not before.first_high_intent or len(before.first_high_fills) != 1 or S1_SECOND not in step.reasons):
            return step
        selected = self._issue(step, frame, 'REDUCE', 1, SECOND, (before.first_high_intent, *before.first_high_fills))
        witness = short.short27.SecondReduction(selected.exit.intent_id, selected.exit.confirmed_at, 1)
        return replace(selected, state=replace(selected.state, s5_second=witness))


def _load(window):
    digest = BASE[window]
    path = ROOT / 'output/subing-adaptive-47/account' / (digest+'.json')
    raw = path.read_bytes()
    _require(sha256(raw).hexdigest() == digest, 'BASE_DIGEST')
    run = json.loads(raw)
    _require(run['window'] == window and run['lane'] == 'timed' and run['costs'] == 'base'
             and run['ending_lots'] == run['pending_orders'] == 0, 'BASE_SCOPE')
    return run


def _paths(run):
    fills = {row['fill_id']: row for row in run['fills']}
    orders = {row['decision_id']: row for row in run['order_events'] if row['status'] == 'PENDING'}
    exits = {raw['command']['value']['obligation']['intent_id']: raw['command']['value']['obligation']['reasons']
             for raw in run['ledger_commands'] if raw['command']['kind'] == 'SubmitExit'}
    paths = defaultdict(list)
    omitted = set(fills)
    for row in run['closed']:
        legs = tuple(fills[key] for key in row['legs'])
        start, *closing = legs
        owner = start['decision_id']
        _require(start['action'] == 'OPEN' and closing and start['fill_at'] == row['entry']
                 and closing[-1]['fill_at'] == row['exit'] and start['side'] == row['side']
                 and start['quantity'] == sum(leaf['quantity'] for leaf in closing)
                 and {(leg['contract'], leg['side']) for leg in legs} == {(row['contract'], row['side'])}
                 and sum((D(leg['gross'])-D(leg['fee']) for leg in legs), D(0)) == D(row['net'])
                 and all(AT(leg['fill_at']) > AT(orders[leg['decision_id']]['at']) for leg in legs)
                 and set(row['legs']) <= omitted, 'CLOSED_PATH')
        omitted.difference_update(row['legs'])
        pending = orders[closing[-1]['decision_id']]
        reasons = exits.get(closing[-1]['decision_id'], [pending['reason']])
        paths[row['contract']].append((AT(row['entry']), AT(row['exit']), owner, row, legs, reasons))
    _require(not omitted and sum((D(row['net']) for row in run['closed']), D(0)) == D(run['settled_net']),
             'CLOSED_ACCOUNT')
    return paths


def _category(row, previous, mark, opening, upper, gross, sessions):
    reasons = set(row['reasons'])
    categories = []
    if T5_REVIEW in reasons:
        handover = row['handover']
        if handover is not None:
            _require(upper is not None and upper.supports_holding is True and gross > 0 and
                     upper.frequency == handover['active_frequency'] and AT(handover['active_since']) == mark.known_at,
                     'PROVEN_T5_HANDOVER')
            categories.append('T5_TRANSFERRED')
        elif mark.frequency == '60m':
            categories.append('T5_NO_REGISTERED_60M_TO_DAILY')
        elif gross <= 0:
            categories.append('T5_NONPOSITIVE_FLOATING')
        elif upper is None or upper.supports_holding is None:
            categories.append('T5_UPPER_INPUT_UNPROVEN')
        elif not upper.supports_holding:
            categories.append('T5_UPPER_UNSUPPORTIVE')
        elif short.short27.first_complete_upper(upper.frequency, sixth_end=mark.end, confirmed_at=mark.known_at,
                                                sessions=sessions) is None:
            categories.append('T5_NEXT_COMPLETE_UPPER_SESSION_UNPROVEN')
        else:
            categories.append('T5_OTHER_PRECONDITION_UNPROVEN')
    if S1_SECOND in reasons:
        _require(opening['side'] == 'SHORT' and mark.close > previous.high and mark.close < mark.ema,
                 'SECOND_HIGH_PHYSICAL')
        categories.append('S1_CONSECUTIVE_SECOND')
    if 'S1_FIRST_REDUCTION_CONTEXT_OR_SIZE_UNCONFIRMED' in reasons:
        categories.append('S1_FIRST_HIGH_QUANTITY_OR_CONTEXT')
    if 'S1_FIRST_REDUCTION_NOT_SETTLED' in reasons:
        categories.append('S1_SECOND_HIGH_FIRST_RECEIPT_UNPROVEN')
    if 'A20_REDUCTION_REQUIRES_RECONCILIATION' in reasons or 'A20_LAST_LOT_WAIT_MANAGING_EMA' in reasons:
        direction = original.cross_point((float(previous.dif), float(previous.dea)), float(mark.dif), float(mark.dea))
        _require(direction.cross == ('DEATH' if opening['side'] == 'LONG' else 'GOLDEN'), 'A20_PHYSICAL_CROSS')
        categories.append('A20_LAST_LOT_WAIT_EMA' if 'A20_LAST_LOT_WAIT_MANAGING_EMA' in reasons
                          else 'A20_CROSS_DEFERRED_BY_PRIOR_STATE')
    labels = {
        'ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED': 'LONG_60M_PREVIOUS_LOW_SIZE_UNPROVEN',
        'JM_15M_EXIT_EPISODE_UNPROVEN': 'LONG_15M_EXIT_EPISODE_UNPROVEN',
        'B14_FIRST_REDUCTION_OR_REMAINDER_UNPROVEN': 'B14_FIRST_RECEIPT_OR_REMAINDER_UNPROVEN',
    }
    categories.extend(label for reason, label in labels.items() if reason in reasons)
    if not categories:
        _require(bool(reasons) and reasons <= {S1_INHERITED, S2_INHERITED}, 'UNCLASSIFIED_WAIT')
        price_rebreak = mark.close > previous.high
        categories.append('PRIOR_WAIT_REPEAT_AT_NEW_HIGH_BREAK' if price_rebreak else 'PRIOR_WAIT_REPEAT')
    return categories


def diagnose(window):
    from scripts.research import subing_adaptive_roll47 as terms

    run = _load(window)
    paths = _paths(run)
    physical = {}
    for leaf, digest in run['factors'].items():
        tape = original.PhysicalEvidence(ROOT/'output/subing-adaptive-47/universe'/window/'jm'/leaf/'receipt.json')
        _require(tape.identity == digest and tape.contract not in physical, 'OWNED_WITNESS')
        physical[tape.contract] = tape
    actual = terms.read_jm(run['terms'], window=window)
    marks = {(minute.execution.bar.physical_contract, minute.execution.bar.bar_end): minute
             for minute in actual.minutes}
    sessions = defaultdict(list)
    for item in actual.calendar:
        sessions[item.contract].extend(session for session in item.sessions
                                       if actual.rank1_by_day[session.trading_day] == item.contract)
    episodes, counts, events = {}, Counter(), []
    management = run['management']
    clocks = set()
    for row in management:
        if row['status'] != 'WAIT_EVIDENCE':
            continue
        at, contract = AT(row['at']), row['contract']
        _require((contract, at) not in clocks, 'WAIT_DUPLICATE')
        clocks.add((contract, at))
        _, _, owner, round_, legs, exit_reasons = next(p for p in paths[contract] if p[0] <= at < p[1])
        old, now = physical[contract].pair(row['frequency'], at)
        minute = marks[contract, at]
        _require(minute.execution.bar.close == now.close and now.known_at == at+original.management_clock.TICK,
                 'MANAGER_MARK')
        future_exits = [leg for leg in legs[1:] if AT(leg['fill_at']) > at]
        quantity = sum(leg['quantity'] for leg in future_exits)
        _require(row['quantity'] == quantity, 'PREIMAGE_QUANTITY')
        sign = 1 if round_['side'] == 'LONG' else -1
        mult = minute.execution.facts.multiplier
        opening_gross = sign*(now.close-D(legs[0]['price']))*quantity*mult
        upper = physical[contract].upper(row['frequency'], at, round_['side'])
        categories = _category(row, old, now, legs[0], upper, opening_gross, sessions[contract])
        counts.update(categories)
        record = dict(at=at, known_at=now.known_at, frequency=row['frequency'], quantity=quantity,
                      categories=categories, reasons=row['reasons'], position_id=owner, contract=contract,
                      previous_end=old.end, previous_close=old.close, previous_high=old.high,
                      previous_low=old.low, close=now.close, ema=now.ema, gross_floating=opening_gross,
                      original_handover=row['handover'])
        events.append(record)
        episode = episodes.setdefault(owner, dict(
            contract=contract, side=round_['side'], open_at=round_['entry'], final_exit=round_['exit'],
            exit_reasons=exit_reasons, net=D(round_['net']), waited=0, first_wait=at, first_action_uncertainty=None,
            fills=legs,
        ))
        episode['waited'] += 1
        contextual = all(label.startswith(('T5_', 'PRIOR_WAIT_REPEAT')) or label == 'A20_LAST_LOT_WAIT_EMA'
                         for label in categories)
        if not contextual and not episode['first_action_uncertainty']:
            gross_delta = sum((sign*(D(leg['price'])-now.close)*leg['quantity']*mult for leg in future_exits), D(0))
            episode.update(first_action_uncertainty=at, first_action_categories=categories,
                           remaining_mark_to_exit_gross=gross_delta,
                           later_exit_fees=sum((D(leg['fee']) for leg in future_exits), D(0)))
    _require(len(events) == {'2023': 86, '2024q1': 22}[window], 'WAIT_COVERAGE')
    subset = [r for r in episodes.values() if r['first_action_uncertainty'] is not None]
    return dict(window=window, archive=BASE[window], wait_count=len(events), by_reason=dict(counts),
                rounds_with_wait=len(episodes), rounds_total=len(run['closed']),
                distinct_price_or_action_roots=sum(not r['categories'][0].startswith(('T5_', 'PRIOR_WAIT_REPEAT'))
                                                    for r in events),
                continuous_wait_rows=sum(count for label, count in counts.items() if label.startswith('PRIOR_WAIT_REPEAT')),
                observed_handover_checks=sum(count for label, count in counts.items() if label.startswith('T5_')),
                affected_rounds=len(subset), affected_rounds_net=sum((r['net'] for r in subset), D(0)),
                rounds_with_wait_net=sum((r['net'] for r in episodes.values()), D(0)),
                all_rounds_net=D(run['settled_net']), episodes=list(episodes.values()), rows=events)


def report():
    check_plan()
    return _wire(dict(policy=POLICY, preregistration=PLAN, original_rule_changed=False, independent_score=None,
                      windows={window: diagnose(window) for window in BASE}))


if __name__ == '__main__':
    result = report()
    raw = json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()
    target = OUTPUT / (sha256(raw).hexdigest()+'.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        with target.open('xb') as handle:
            handle.write(raw)
    _require(target.read_bytes() == raw, 'OUTPUT_DIGEST')
    print(target)
    for name, item in result['windows'].items():
        print(name, item['wait_count'], item['rounds_with_wait'], item['affected_rounds'], item['by_reason'])

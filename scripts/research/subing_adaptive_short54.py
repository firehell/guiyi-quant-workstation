"""Replay the predeclared 15-minute subset of the 49B short management candidate."""
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_exit49 as exit49
from scripts.research import subing_adaptive_holding53 as holding53
from scripts.research import subing_adaptive_training51 as training
from scripts.research import subing_adaptive_walk51 as walk


base = walk.base
AT = datetime.fromisoformat
ROOT = walk.f.ROOT
OUTPUT = ROOT/'output/subing-adaptive-54/short'
POLICY = 'subing_adaptive54_short15_consecutive_second_and_receipted_third_v1'
PLAN = '0fbbb346def897aa88d1efe1a5589324ac2d893d681a8be2d13cd10a0a266e57'
DIRECT = {exit49.SECOND, exit49.THIRD}


def check(ok, reason):
    if not ok:
        raise ValueError('SHORT54_' + reason)


def protocol():
    source = (ROOT/'docs/research/subing-adaptive-short54.md').read_bytes()
    fixed, marker, _ = source.partition('\n## 结果\n'.encode())
    check(marker and sha256(fixed).hexdigest() == PLAN, 'PROTOCOL')
    exit49.check_plan()


class ManagementReplay(exit49.ManagementReplay):
    def _short(self, frame, adverse):
        if frame.bar.frequency == '15m':
            return super()._short(frame, adverse)
        return base.management.ManagementReplay._short(self, frame, adverse)


class Replay(walk.Replay):
    def __init__(self, number, execution, physical, cost, arm, scales):
        super().__init__(number, execution, physical, cost, arm, scales, training.POLICY)
        self.managers = {key: ManagementReplay('jm', key, old.sessions, require_p9_handover=True)
                         for key, old in self.managers.items()}
        self.policy += ':' + POLICY + ':' + PLAN
        self.book = type(self.book)(payload_hash((self.book.run_id, POLICY, PLAN, exit49.PLAN)), self.book.policy,
                                    calendar=self.book.calendar)


def run_account(number, execution, physical, cost, arm, scales):
    run = Replay(number, execution, physical, cost, arm, scales).drive()
    result = base.audit(run)
    for row in result['attempts']:
        if 'stop' in row:
            _, mark = run.segments[row['contract']][0].pair('15m', row['at'])
            check(row['stop'] == D(mark['ema']) + (15 if row['side']=='SHORT' else -15), 'P6')
    result.update(protocol=PLAN, fold=number, fold_sha=walk.FOLDS[number], arm=arm, scale=run.scale_hash,
                  withheld=run.withheld, signal_decisions=list(run.rows.values()),
                  positions=[asdict(x) for x in run.book.positions.values()],
                  pending=[asdict(x) for x in (*run.book.pending_opens.values(), *run.book.pending_exits.values())])
    return _wire(result)


def neutral(value, run_id):
    if isinstance(value, str) and (value == run_id or value.startswith(run_id+':')):
        return value.removeprefix(run_id)
    if isinstance(value, list):
        return [neutral(child, run_id) for child in value]
    if isinstance(value, dict):
        return {neutral(key, run_id): neutral(child, run_id) for key, child in value.items()}
    return value


def _orders(run, ledger):
    result = []
    fills = {fill['decision_id']: [] for fill in run['fills']}
    for fill in run['fills']:
        fills[fill['decision_id']].append(fill)
    managed = {(row['contract'], AT(row['at'])): row for row in run['management'] if row['status'] == 'EXIT_INTENT'}
    for order in ledger.exits.values():
        if not DIRECT.intersection(order['reasons']):
            continue
        known = AT(order['confirmed_at'])
        at = known-base.p9.TICK
        row = managed[order['contract'], at]
        path = ledger.rounds[order['position_id']]
        check(row['frequency'] == '15m' and path.side == 'SHORT' and row['reasons'] == order['reasons'], 'DIRECT_SCOPE')
        expected = ('REDUCE', 1, 3) if exit49.SECOND in order['reasons'] else ('CLEAR', 2, 2)
        check((order['action'], order['quantity'], path.quantity(at)) == expected, 'DIRECT_QUANTITY')
        result.append(dict(contract=path.contract, signal=path.signal_at, entry=path.opening['fill_at'],
                           at=at, known_at=known, order=order, events=ledger.orders[order['intent_id']],
                           fills=fills.get(order['intent_id'], [])))
    return result


def fill_semantics(rows, ledger):
    return [(row['contract'], row['side'], row['action'], row['quantity'], row['price'], row['fee'], row['fee_kind'],
             row['gross'], row['fill_at'], row['trading_day'],
             tuple(ledger.exits.get(row['decision_id'], {}).get('reasons', ()))) for row in rows]


def compare(original, candidate, end):
    check(all(original[key] == candidate[key] for key in ('fold', 'arm', 'costs', 'factors', 'terms', 'signals',
                                                         'scale', 'signal_decisions', 'minute_count', 'withheld')),
          'PAIRED_INPUTS')
    check(original['run_id'] != candidate['run_id'], 'RUN_ID')
    original_ledger, ledger = holding53.Ledger(original), holding53.Ledger(candidate)
    direct = _orders(candidate, ledger)
    cutoff = min((order['known_at'] for order in direct), default=None)
    for key, timekey in {'fills':'fill_at', 'order_events':'at', 'daily':'at', 'management':'at',
                         'attempts':'at', 'switches':'at', 'positions':None, 'pending':None, 'closed':'exit'}.items():
        before, after = original[key], candidate[key]
        if cutoff is None:
            check(neutral(before, original['run_id']) == neutral(after, candidate['run_id']), 'NO_CHANGE_' + key)
        elif timekey is not None:
            # Management and opening evaluations are confirmed at the physical close plus one microsecond.
            delta = base.p9.TICK if key in ('management', 'attempts') else base.p9.TICK*0
            before = [row for row in before if AT(row[timekey])+delta < cutoff]
            after = [row for row in after if AT(row[timekey])+delta < cutoff]
            check(neutral(before, original['run_id']) == neutral(after, candidate['run_id']), 'PREFIX_' + key)

    def paths(audit):
        return {(r.contract, r.side, r.signal_at): r for r in audit.rounds.values()}

    old, new = paths(original_ledger), paths(ledger)
    original_waits = {(row['contract'], AT(row['at'])) for row in original['management']
                      if row['status']=='WAIT_EVIDENCE' and exit49.S1_SECOND in row['reasons']}
    for row in direct:
        key = row['contract'], 'SHORT', row['signal']
        bar = row['contract'], row['at']
        close = original_ledger.closes.get(bar)
        row['same_original_second_wait'] = (exit49.SECOND in row['order']['reasons'] and bar in original_waits
                                            and key in old and close is not None
                                            and close['position_id'] == old[key].position)
    changes = []
    for key in sorted(old.keys() | new.keys()):
        before, after = old.get(key), new.get(key)
        b = [] if before is None else [before.opening, *before.exits]
        a = [] if after is None else [after.opening, *after.exits]
        if fill_semantics(b, original_ledger) == fill_semantics(a, ledger):
            continue
        related = [r['at'] for r in direct if r['contract'] == key[0] and r['signal'] == key[2]]
        kind = ('DIRECT' if related else 'NEW_AFTER_PATH_CHANGE' if before is None else
                'LOST_AFTER_PATH_CHANGE' if after is None else 'CHANGED_AFTER_PATH_CHANGE')
        changes.append(dict(contract=key[0], side=key[1], signal_at=key[2], kind=kind, direct_at=related,
                            before=b, after=a, before_net=before.closed['net'] if before and before.closed else None,
                            after_net=after.closed['net'] if after and after.closed else None))
    before, after = walk.inspect(original, end), walk.inspect(candidate, end)
    deltas = {key: after[key]-before[key] for key in ('net', 'close', 'realized', 'fees', 'drawdown')}
    return dict(direct=direct, first_direct=cutoff, changes=changes, before=before, after=after, deltas=deltas,
                no_other_changes=not any(r['kind'] != 'DIRECT' for r in changes))


def audit_long_scope(run, physical):
    """Find physical prerequisites of B15/B16 on the frozen long path only."""
    ledger = holding53.Ledger(run)
    sequence, results = {}, []
    for (contract, at), close in ledger.closes.items():
        path = ledger.rounds[close['position_id']]
        frequency = close['frequency']
        if path.side != 'LONG' or frequency not in ('15m', '30m'):
            continue
        older, mark = physical[contract].pair(frequency, at)
        period = ledger.period(path, at)
        check(period.active_frequency == frequency and mark.source == close['source_identity'], 'LONG_SCOPE_PREFIX')
        active = path.position, period.active_since
        first, intervening, last, consecutive = sequence.get(active, (None, 0, None, True))
        if intervening < 0:
            continue
        consecutive = consecutive and (last is None or last == older.end)
        if first is None and mark.close < older.low:
            sequence[active] = mark, 0, at, consecutive
            continue
        if first is None or mark.close >= older.low:
            sequence[active] = first, intervening+int(first is not None), at, consecutive
            continue
        # Keep the first observed second break bound to this management period.
        sequence[active] = first, -1, at, consecutive
        if not consecutive or intervening not in (1, 3) or path.opening['quantity'] != 4 or path.quantity(at) != 3:
            continue
        if mark.close <= mark.ema or (intervening == 1 and mark.low <= mark.ema):
            continue
        first_reason = base.management.original_long.FIRST_15M if frequency == '15m' else 'JM_HANDED_30M_FIRST_PREVIOUS_LOW'
        receipt = [leg for leg in path.exits if AT(leg['fill_at']) < mark.known_at and leg['quantity'] == 1
                   and (order := ledger.exits.get(leg['decision_id'])) is not None
                   and AT(order['confirmed_at']) == first.known_at and first_reason in order['reasons']]
        prior, same = ledger.orders_at(path, at, mark.known_at)
        if len(receipt) == 1 and not prior:
            results.append(dict(physical_rule='B16' if intervening == 1 else 'B15', contract=contract,
                                at=at, known_at=mark.known_at, manager=frequency, signal_at=path.signal_at,
                                first=first.end, first_fill=receipt[0], previous_low=older.low, close=mark.close,
                                low=mark.low, ema=mark.ema, old_orders=same,
                                old_fills=[leg for leg in path.exits if any(o['intent_id'] == leg['decision_id'] for o in same)]))
    return results


def study(numbers=tuple(range(2, 10))):
    protocol()
    index = holding53.read(walk.OUTPUT, holding53.INDEX)
    check(all(type(n) is int and n in range(2, 10) for n in numbers) and len(numbers) == len(set(numbers)), 'FOLDS')
    groups = []
    for number in numbers:
        execution, physical = walk.prepare(number)
        end = next(r for r in reversed(execution.minutes) if r.active_rank1)
        scales = training.verdicts(number)
        for arm in walk.ARMS:
            for cost in walk.f.PROFILES:
                digest = index['results'][str(number)]['groups'][arm][cost]['account']
                original = holding53.read(walk.OUTPUT/'accounts', digest)
                candidate = run_account(number, execution, physical, cost, arm, scales)
                diff = compare(original, candidate, end)
                receipt = base.entry.store(OUTPUT/'accounts', candidate).stem
                groups.append(dict(fold=number, arm=arm, cost=cost, original=digest, candidate=receipt,
                                   original_long_rule_prerequisites=audit_long_scope(original, physical), **diff))
                print(number, arm, cost, len(diff['direct']), len(diff['changes']), str(diff['deltas']['net']), flush=True)
    stats = Counter((row['fold'], row['arm'], row['cost']) for row in groups)
    check(len(stats) == len(numbers)*len(walk.ARMS)*len(walk.f.PROFILES) and set(stats.values()) == {1}, 'MATRIX')
    return base.entry.store(OUTPUT, dict(protocol=PLAN, policy=POLICY, original_index=holding53.INDEX,
                                        source_candidate=exit49.PLAN, groups=groups))


if __name__ == '__main__':
    print(study())

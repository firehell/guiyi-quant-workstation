"""Read-only conditional management parity. Never submit a historical opening."""
from bisect import bisect_right
from collections import Counter
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_original.account import Fill
from scripts.research import subing_original_support67 as support
from scripts.research import subing_adaptive_management47 as management

old, base = support.old, support.base
AT, KEY = old.AT, old.CONTRACT
OUTPUT = old.ROOT / 'output/subing-original-69/replay'
PLAN = '61aaf24709e301978e4e0c80b388afeac087618dbf94f12964538495030a6503'


def check(ok, why):
    if not ok:
        raise ValueError('REPLAY69_' + why)


def receipt(row):
    values = {k: D(row[k]) for k in ('price', 'gross', 'fee')}
    values.update(trading_day=date.fromisoformat(row['trading_day']),
                  bar_end=AT(row['bar_end']), fill_at=AT(row['fill_at']))
    fill = Fill(**{**row, **values})
    check(fill.contract == KEY and fill.side == 'LONG' and fill.fill_at == fill.bar_end
          and str(fill.trading_day) <= old.END and fill.quantity > 0, 'RECEIPT')
    return fill


def align(fill, ref, pending):
    check(ref and pending and fill.decision_id == ref['intent_id']
          and ref['position_id'] == pending.position_id
          and fill.contract == pending.contract == ref['contract']
          and fill.action == pending.action == ref['action']
          and fill.quantity == pending.remaining == ref['remaining']
          and fill.fill_at > pending.confirmed_at == AT(ref['confirmed_at']), 'EXIT_RECEIPT')
    # The archived fill retains its own decision_id. Only the manager's local
    # view can point to the corresponding obligation in the later rule version.
    return replace(fill, decision_id=pending.intent_id)


def outcome(status, action, amount, target):
    if status in ('HOLD', 'WAIT_EVIDENCE'):
        check(not action and not target and amount == 0, 'PASSIVE')
        return 'NO_ORDER'
    if status == 'HANDOVER':
        check(target and not action and amount == 0, 'TRANSFER')
        return 'TO_' + target
    check(status == 'EXIT_INTENT' and action in ('REDUCE', 'CLEAR') and amount > 0 and not target, 'ACTION')
    return f'{action}_{amount}'


def previous(row, position):
    order = row['exit']
    transfer = row['handover']
    check(not order or (order['position_id'] == position and order['contract'] == KEY
          and AT(order['confirmed_at']) == AT(row['bar_confirmed_at'])), 'OLD_EXIT')
    return outcome(row['status'], order and order['action'], order['quantity'] if order else 0,
                   transfer and transfer['period']['active_frequency'])


def observe(manager, minute, physical):
    bar, facts = minute.execution.bar, minute.execution.facts
    at, freq = bar.bar_end, manager.state.period.active_frequency
    qty = manager.state.quantity
    gross = (bar.close - manager.opening_fill.price) * qty * facts.multiplier
    record = dict(at=at, frequency=freq, quantity=qty, close=bar.close, floating=gross)
    if manager.expects(at, bar.trading_day):
        prior, now = physical.pair(freq, at)
        check(now.close == bar.close and now.trading_day == bar.trading_day and prior.known_at < at
              and at == now.end and now.known_at == at + management.management_clock.TICK, 'MARK')
        upper = physical.upper(freq, at, 'LONG')
        step = manager.completed(prior, now, gross_floating=gross, upper=upper)
        order, transfer = step['exit'], step['handover']
        record.update(known=now.known_at, ema=now.ema, previous_low=prior.low,
                      upper_end=upper.bar_end if upper else None, source=now.source,
                      status=step['status'], reasons=step['reasons'],
                      action=outcome(step['status'], order and order.action, order.quantity if order else 0,
                                     transfer and transfer.active_frequency))
    if timed := manager.minute_mark(minute):
        record.update(action='CLEAR_' + str(timed.quantity), known=timed.confirmed_at,
                      status='TIME_CLEAR', reasons=timed.reasons)
    return record if 'action' in record else None


class Prefix:
    pair = management.PhysicalEvidence.pair
    upper = management.PhysicalEvidence.upper

    def __init__(self, source, cut):
        self.product, self.contract = source.product, source.contract
        self.data, self.ends = {}, {}
        for freq, times in source.ends.items():
            n = bisect_right(times, cut)
            self.ends[freq] = times[:n]
            self.data[freq] = source.data[freq][:n]


def run(row, sessions, physical, minutes, fills, trace, checkpoints):
    manager = management.ManagementReplay('jm', KEY, sessions, require_p9_handover=True)
    held = next(iter(fills.values()))
    at = AT(row['at'])
    check(held.action == 'OPEN' and held.fill_at > at and held.decision_id.endswith(':' + at.isoformat()),
          'SEED')
    manager.queue(management.EntryIntent(held.decision_id, 'jm', KEY, 'LONG', at + management.management_clock.TICK,
                                         '15m', at, date.fromisoformat(row['day'])))
    events, consumed, pending = [], [], None
    for minute in minutes:
        bar = minute.execution.bar
        t = bar.bar_end
        fill = fills.get(t)
        if fill:
            check(bar.low <= fill.price <= bar.high and fill.trading_day == bar.trading_day, 'FILL_BAR')
            local = fill if t == held.fill_at else align(fill, pending, manager.pending)
            manager.receive(local)
            consumed.append(dict(at=t, fill=fill.fill_id, original=fill.decision_id, mapped=local.decision_id,
                                 quantity_after=manager.state.quantity))
            pending = None
            if not manager.state.quantity:
                check(t not in trace, 'UNEXPECTED_CLOSE')
                checkpoints[t] = (manager.state, manager.completed_count)
                break
        current = observe(manager, minute, physical)
        ref = trace.get(t)
        if fill or ref or current:
            checkpoints[t] = (manager.state, manager.completed_count)
        if not ref and not current:
            continue
        before = previous(ref, held.decision_id) if ref else None
        same = bool(ref and current and before == current['action'] and current['quantity'] == ref['quantity']
                    and current['frequency'] == ref['frequency'] and current['known'] == AT(ref['bar_confirmed_at']))
        if ref and current and 'ema' in current and ref['frequency'] == current['frequency']:
            check(D(ref['close']) == bar.close and D(ref['previous_low']) == current['previous_low']
                  and abs(D(ref['ema21']) - current['ema']) <= D('0.000001'), 'LEGACY_FACTS')
        events.append(dict(at=t, current=current, old=before, old_status=ref and ref['status'],
                           old_frequency=ref and ref['frequency'], old_quantity=ref and ref['quantity'],
                           period_since=manager.state.period.active_since,
                           old_reasons=ref and ref['reasons'], same=same))
        if not same:
            break
        if ref['exit']:
            check(pending is None, 'OVERLAP')
            pending = ref['exit']
    return dict(events=events, receipts=consumed, remaining=manager.state.quantity,
                active=manager.state.period and manager.state.period.active_frequency,
                pending=manager.pending and manager.pending.intent_id, completed_count=manager.completed_count)


def compare(row, sessions, physical, market, trace):
    fills = {AT(x['fill_at']): receipt(x) for x in row['legs']}
    check(len(fills) == len(row['legs']) and list(fills) == sorted(fills), 'SEQUENCE')
    start, end = min(fills), max(fills)
    tape = [m for t, m in market.items() if start <= t <= end]
    check(tape and fills.keys() <= market.keys() and trace.keys() <= market.keys(), 'MISSING_BAR')
    states = {}
    result = run(row, sessions, physical, tape, fills, trace, states)
    events = result['events']
    check(events, 'EMPTY')
    cuts = {e['at'] for e in events + result['receipts']}
    check(cuts == states.keys(), 'STATE_COVERAGE')
    for cut in sorted(cuts):
        def prior(rows):
            return {t: x for t, x in rows.items() if t <= cut}
        clipped = [m for m in tape if m.execution.bar.bar_end <= cut]
        prefix_states = {}
        part = run(row, sessions, Prefix(physical, cut), clipped, prior(fills), prior(trace), prefix_states)
        check(prefix_states == prior(states), 'STATE_PREFIX')
        for name in ('events', 'receipts'):
            check(part[name] == [x for x in result[name] if x['at'] <= cut], 'PREFIX')
        check(part['remaining'] == part['receipts'][-1]['quantity_after'], 'QUANTITY')
    unused = len(trace) - sum(e['old'] is not None for e in events)
    if events[-1]['same']:
        check(result['remaining'] == unused == 0 and not result['pending']
              and len(result['receipts']) == len(fills), 'UNCLOSED')
    return dict(signal=row['at'], restriction=row['restriction'], full=events[-1]['same'],
                untested=unused, cuts=len(cuts), **result)


def study():
    raw = (old.ROOT/'docs/research/subing-original-replay69.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')
    prepared = base.h.prepare(market_only=True)
    check(base.seal(prepared) == base.SEALED, 'RECOMPUTE')
    ex, physical, _ = prepared
    market = {m.execution.bar.bar_end: m for m in ex.minutes
              if m.active_rank1 and m.execution.bar.physical_contract == KEY}
    check(list(market) == sorted(market), 'CLOCK')
    sessions = tuple(s for c in ex.calendar if c.contract == KEY for s in c.sessions)
    strict = support.read(base.OUTPUT, base.SEALED)
    prior = support.read(old.OUTPUT, support.BRIDGE)
    check(prior['original'] == base.SEALED and prior['clock'] == old.SNAPSHOTS, 'IDENTITY')
    results = {}
    for sample in ('training', 'development'):
        report = old.archive(sample)['report']
        all_trace = [r for r in report['holding_trace'] if AT(r['bar_end']).date().isoformat() <= old.END]
        seen, paths = set(), []
        for row in prior['results'][sample]['rows']:
            if not row['legs']:
                continue
            first, last = (AT(row['legs'][i]['fill_at']) for i in (0, -1))
            trace = {AT(r['bar_end']): r for r in all_trace if first <= AT(r['bar_end']) <= last}
            check(trace and seen.isdisjoint(trace), 'TRACE_OVERLAP')
            seen.update(trace)
            paths.append(compare(row, sessions, physical[KEY], market, trace))
        check(len(seen) == len(all_trace), 'TRACE_COVERAGE')
        results[sample] = paths
    return base.e.store(OUTPUT, dict(protocol=PLAN, market=base.SEALED, bridge=support.BRIDGE,
        management=management.P9_GATE_POLICY, decisions=Counter(x['action'] for x in strict['rows']),
        given_only=True, results=results, original_profit=None, independent_score=None))


if __name__ == '__main__':
    print(study())

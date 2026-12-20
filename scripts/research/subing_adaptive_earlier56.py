"""Revalidate the 15m short exit candidate on the two already observed earlier JM windows."""
from collections import Counter
from dataclasses import asdict
from datetime import date
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_factorial49 as factorial
from scripts.research import subing_adaptive_holding53 as holding
from scripts.research import subing_adaptive_short54 as short


base = factorial.baseline
ROOT = factorial.ROOT
OUTPUT = ROOT/'output/subing-adaptive-56/earlier'
PLAN = 'aa512233cac4c7549134bf27cad519fc15df5f0b9a3f52671cfe311eff4fc05e'
INDEX = '109a6ebbc2b8c501b85977ca355ef79be77a367ed5e8de657b9164386c80fdea'
POLICY = 'subing_adaptive56_earlier_jm15_short54_semantic_parity_v1'
WINDOWS = {'2023': (date(2023, 1, 3), date(2023, 12, 29)),
           '2024q1': (date(2024, 1, 2), date(2024, 3, 29))}
AT = short.AT
LEDGER_FIELDS = ('fills', 'order_events', 'management', 'daily', 'attempts', 'switches', 'closed')


def check(ok, reason):
    if not ok:
        raise ValueError('EARLIER56_' + reason)


def protocol():
    raw = (ROOT/'docs/research/subing-adaptive-earlier56.md').read_bytes()
    fixed, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(fixed).hexdigest() == PLAN, 'PROTOCOL')
    factorial.protocol()
    short.protocol()
    index = holding.read(factorial.OUTPUT, INDEX)
    check(index['protocol'] == factorial.PLAN and index['version'] == factorial.VERSION
          and set(index['results']) == set(WINDOWS), 'FACTORIAL_INDEX')
    return index['results']


class Trial(factorial.Trial):
    def __init__(self, window, execution, cost):
        super().__init__(window, execution, cost, 'ref')
        self.managers = {key: short.ManagementReplay('jm', key, old.sessions, require_p9_handover=True)
                         for key, old in self.managers.items()}
        self.policy += ':'+POLICY+':'+PLAN+':'+short.PLAN
        book = self.book
        self.book = type(book)(payload_hash((book.run_id, self.policy)), book.policy, calendar=book.calendar)


def replay(window, execution, cost, *, candidate):
    check(window in WINDOWS and cost in factorial.PROFILES and type(candidate) is bool, 'SCOPE')
    check((min(execution.rank1_by_day), max(execution.rank1_by_day)) == WINDOWS[window], 'WINDOW_CALENDAR')
    run = (Trial(window, execution, cost) if candidate else
           factorial.Trial(window, execution, cost, 'ref')).drive()
    report = base.audit(run)
    check(report['ending_lots'] == report['pending_orders'] == 0, 'INCOMPLETE_ROUND')
    if not candidate:
        factorial.verify_reference(window, cost, report)
        report.update(experiment=factorial.VERSION, arm='ref', protocol=factorial.PLAN,
                      p7_crosschecks=run.p7_checked, signal_decisions=list(run.rows.values()))
    else:
        report.update(protocol=PLAN, arm='short54', signal_decisions=list(run.rows.values()),
                      positions=[asdict(x) for x in run.book.positions.values()],
                      pending=[asdict(x) for x in (*run.book.pending_opens.values(), *run.book.pending_exits.values())])
    return _wire(report)


def verify_inputs(window, cost, reference, frozen_ref, broad, candidate):
    check(reference == frozen_ref, 'REFERENCE_BYTES_SEMANTICS')
    peers = reference, broad, candidate
    check(all((account['window'], account['costs'], account['terms'], account['factors'], account['ending_lots'],
               account['pending_orders']) == (window, cost, *base.ARCHIVES[window], 0, 0) for account in peers), 'ACCOUNT_SCOPE')
    check(broad['arm'] == 'B' and broad['protocol'] == factorial.PLAN and candidate['protocol'] == PLAN
          and len({p['run_id'] for p in peers}) == 3, 'ACCOUNT_IDENTITY')
    for field in ('signal_decisions', 'signals', 'minute_count'):
        check(all(p[field] == reference[field] for p in peers), 'INPUT_PARITY_' + field)


def positions(ledger):
    return {(p.contract, p.side, p.signal_at): p for p in ledger.rounds.values()}


def changes(before_ledger, after_ledger):
    before, after = positions(before_ledger), positions(after_ledger)
    changed = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        a = [old.opening, *old.exits] if old else []
        b = [new.opening, *new.exits] if new else []
        if short.fill_semantics(a, before_ledger) != short.fill_semantics(b, after_ledger):
            changed.append(dict(contract=key[0], side=key[1], signal=key[2], before=a, after=b,
                                before_net=old.closed['net'] if old else None, after_net=new.closed['net'] if new else None))
    return changed


def direct_orders(account, ledger):
    management = {(r['contract'], AT(r['at'])): r for r in account['management'] if r['status'] == 'EXIT_INTENT'}
    result = []
    for order in ledger.exits.values():
        if not short.DIRECT.intersection(order['reasons']):
            continue
        path = ledger.rounds[order['position_id']]
        known = AT(order['confirmed_at'])
        at = known-base.p9.TICK
        row = management[path.contract, at]
        expected = ('REDUCE', 1, 3) if short.exit49.SECOND in order['reasons'] else ('CLEAR', 2, 2)
        fills = [leg for leg in path.exits if leg['decision_id'] == order['intent_id']]
        passive = [ev for ev in ledger.orders[order['intent_id']] if ev['status'] == 'UNFILLED']
        check(row['reasons'] == order['reasons'] and path.side == 'SHORT' and row['frequency'] == ledger.period(path, at).active_frequency
              and (order['action'], order['quantity'], path.quantity(at)) == expected, 'DIRECT_ORDER')
        result.append(dict(contract=path.contract, signal=path.signal_at, frequency=row['frequency'], at=at,
                           known_at=known, reason=order['reasons'][0], quantity=order['quantity'],
                           fills=fills, unsuccessful=passive))
    return result


def history_before(reference, candidate, cutoff):
    clocks = {'fills': 'fill_at', 'order_events': 'at', 'management': 'at',
              'daily': 'at', 'attempts': 'at', 'switches': 'at', 'closed': 'exit'}
    for field, clock in clocks.items():
        old, new = reference[field], candidate[field]
        if cutoff is not None:
            lag = base.p9.TICK if field in ('management', 'attempts') else base.p9.TICK*0
            old = [row for row in old if AT(row[clock])+lag < cutoff]
            new = [row for row in new if AT(row[clock])+lag < cutoff]
        check(short.neutral(old, reference['run_id']) == short.neutral(new, candidate['run_id']), 'PREFIX_' + field)


def compare(reference, wide49, narrow54):
    original, wide, narrow = (holding.Ledger(report) for report in (reference, wide49, narrow54))
    wide_direct = direct_orders(wide49, wide)
    narrow_direct = direct_orders(narrow54, narrow)
    check(all(r['frequency'] == '15m' for r in narrow_direct), 'NARROW_FREQUENCY')
    history_before(reference, narrow54, min((row['known_at'] for row in narrow_direct), default=None))
    differences = changes(wide, narrow)
    ledger_match = all(short.neutral(wide49[k], wide49['run_id']) == short.neutral(narrow54[k], narrow54['run_id'])
                       for k in LEDGER_FIELDS)
    summaries = {label: factorial.inspect_account(account) for label, account in (
        ('reference', reference), ('wide49', wide49), ('narrow54', narrow54))}
    dw, dn = (summaries[key]['net']-summaries['reference']['net'] for key in ('wide49', 'narrow54'))
    return dict(summaries=summaries, wide_delta=dw, narrow_delta=dn, wide_vs_narrow=dn-dw,
                narrow_changes=changes(original, narrow), wide_vs_narrow_changes=differences,
                repeat_ledger=ledger_match,
                repeat_trigger_scope={(row['contract'], row['signal'], row['at'], row['frequency'], row['reason'])
                                      for row in wide_direct} ==
                                     {(row['contract'], row['signal'], row['at'], row['frequency'], row['reason'])
                                      for row in narrow_direct},
                broad49_orders=wide_direct, narrow54_orders=narrow_direct)


def study():
    index = protocol()
    rows = []
    for window in WINDOWS:
        ex = base.inputs.read_jm(base.ARCHIVES[window][0], window=window)
        for cost in factorial.PROFILES:
            fixed = index[window][cost]['metrics']
            ref_id, broad_id = fixed['ref']['account'], fixed['B']['account']
            frozen_ref, broad = (holding.read(factorial.OUTPUT/'accounts', key) for key in (ref_id, broad_id))
            ref, candidate = (replay(window, ex, cost, candidate=value) for value in (False, True))
            verify_inputs(window, cost, ref, frozen_ref, broad, candidate)
            diff = compare(ref, broad, candidate)
            account = base.entry.store(OUTPUT/'accounts', candidate).stem
            rows.append(dict(window=window, cost=cost, reference=ref_id, wide49=broad_id, narrow54=account, **diff))
            print(window, cost, diff['narrow_delta'], diff['wide_vs_narrow'], len(diff['narrow_changes']), flush=True)
    check(len(rows) == 6, 'MATRIX')
    ids = {(row['window'], touch['contract'], touch['signal']) for row in rows for touch in row['narrow54_orders']
           if touch['reason'] == short.exit49.SECOND}
    labels = Counter('DUPLICATE_49' if row['repeat_trigger_scope'] and row['repeat_ledger'] else 'DIFFERENT_49'
                     for row in rows)
    return base.entry.store(OUTPUT, dict(protocol=PLAN, policy=POLICY, source_factorial=INDEX,
                                        source_short54=short.PLAN, cases=sorted(ids), cases_by_comparison=labels, rows=rows))


if __name__ == '__main__':
    print(study())

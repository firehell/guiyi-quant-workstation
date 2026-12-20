"""One opened JM2405 short round under four explicitly hypothetical reductions."""
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy, SubmitExit
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_adaptive_account47 as original
from scripts.research import subing_original_risk27 as journal


ROOT = original.management.ROOT
OUT = ROOT / 'output/subing-adaptive-48/ambiguity'
PLAN = '682e13696bb19510b2183a3b2ee45fc7965727cd23b1a0febd3304ed0e0b5147'
BASE = '2d8c36f9866453958a7a14fc0c098d83b28e0e1cef4048b821bc1637eaf36d81'
D, AT = Decimal, datetime.fromisoformat
CONTRACT = 'JM2405'
ENTRY = AT('2024-01-30T03:30:00+00:00')
FIRST = AT('2024-01-31T02:45:00+00:00')
AMBIGUOUS = AT('2024-01-31T03:00:00+00:00')
FINAL = AT('2024-02-01T02:15:00+00:00')
STOP = AT('2024-02-01T07:00:00+00:00')
COUNTS = (0, 1, 2, 3)


def _require(ok, code):
    if not ok:
        raise ValueError('AMBIGUITY48_' + code)


def check_plan():
    doc = (ROOT / 'docs/research/subing-adaptive-ambiguity48.md').read_bytes().split('\n## 结果\n'.encode(), 1)[0]
    _require(sha256(doc).hexdigest() == PLAN, 'PROTOCOL')


def original_round():
    raw = (original.OUTPUT / (BASE + '.json')).read_bytes()
    _require(sha256(raw).hexdigest() == BASE, 'BASE_DIGEST')
    run = json.loads(raw)
    _require((run['lane'], run['costs'], run['window'], run['terms']) ==
             ('timed', 'base', '2024q1', original.TERMS), 'OPENED_ACCOUNT')
    entry, = (row for row in run['attempts'] if AT(row['at']) == ENTRY)
    _require(entry['side'] == 'SHORT' and entry['planned'] == 4 and entry['contract'] == CONTRACT
             and entry['status'] == 'QUEUED', 'ORIGINAL_OPEN_INTENT')
    unresolved, = (row for row in run['management'] if AT(row['at']) == AMBIGUOUS)
    _require(unresolved['quantity'] == 3 and unresolved['frequency'] == '15m' and
             'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED' in unresolved['reasons'], 'ORIGINAL_AMBIGUITY')
    owner = entry['request_id']
    instruments = [row for row in run['ledger_commands'] if owner in json.dumps(row['command'])]
    permission, = (item['command']['value']['requests'][0] for item in instruments
                   if item['command']['kind'] == 'SubmitOpenings')
    sizing, = (row['command'] for row in run['ledger_commands'] if row['command']['kind'] == 'Basis'
               and row['command']['value']['source_identity'] == permission['evidence_id']
               and AT(row['command']['value']['bar_end']) == ENTRY)
    checkpoints = defaultdict(list)
    checkpoints[ENTRY].append(journal._command(sizing))
    for item in instruments:
        raw = item['command']
        value = raw['value']
        moment = value.get('bar_end') or value.get('confirmed_at') or value['obligation']['confirmed_at']
        checkpoints[AT(moment).replace(microsecond=0)].append(journal._command(raw))
    _require(len(checkpoints[ENTRY]) == 2 and permission['quantity'] == 4, 'OPENING_BASIS')
    first, = (command.obligation for command in checkpoints[FIRST] if isinstance(command, SubmitExit))
    final, = (command.obligation for command in checkpoints[FINAL] if isinstance(command, SubmitExit))
    _require((first.action, first.quantity, first.reasons) == ('REDUCE', 1, ('S1_FIRST_CLOSE_ABOVE_PREVIOUS_HIGH',))
             and (final.action, final.quantity) == ('CLEAR', 3) and original.management.rules.B19 in final.reasons
             and all(isinstance(c, p9.ManagementClose) for c in checkpoints[AMBIGUOUS]), 'ORIGINAL_EXITS')
    legs = [f for f in run['fills'] if f['decision_id'] == owner or f['decision_id'].startswith(owner+':')]
    _require([f['action'] for f in legs] == ['OPEN', 'REDUCE', 'CLEAR'], 'ORIGINAL_LEGS')
    return owner, checkpoints, legs


def _receipt_audit(book, tape):
    by_at = {m.execution.bar.bar_end: m for m in tape}
    pending = {ev.decision_id: ev.at for ev in book.order_events if ev.status == 'PENDING'}
    opening = next((leg for leg in book.fills if leg.action == 'OPEN'), None)
    retries = []
    for leg in book.fills:
        row = by_at[leg.fill_at]
        bar, facts = row.execution.bar, row.execution.facts
        sell = leg.action == 'OPEN'
        quote = bar.close + (-1 if sell else 1) * facts.tick_size * book.policy.slippage_ticks
        fee_kind = 'open' if sell else 'close_today' if leg.trading_day == opening.trading_day else 'close'
        fee = quote * facts.multiplier * leg.quantity * getattr(facts.fees, fee_kind+'_rate')
        gross = D(0) if sell else (opening.price-quote)*leg.quantity*facts.multiplier
        _require((leg.price, leg.fee, leg.gross, leg.fee_kind) == (quote, fee, gross, fee_kind) and
                 leg.fill_at > max(pending[leg.decision_id], row.facts_known_at) and
                 facts.limit_down <= bar.low <= quote <= bar.high <= facts.limit_up and
                 leg.quantity <= bar.volume, 'FILL_FACTS')
    for ev in book.order_events:
        if ev.status != 'UNFILLED':
            continue
        row = by_at[ev.at]
        bar, facts = row.execution.bar, row.execution.facts
        quote = bar.close + facts.tick_size*book.policy.slippage_ticks
        _require(ev.at > max(pending[ev.decision_id], row.facts_known_at), 'RETRY_CLOCK')
        if ev.reason == 'SLIPPAGE_OUTSIDE_BAR':
            _require(facts.limit_down <= quote <= facts.limit_up and not bar.low <= quote <= bar.high, 'RETRY_PRICE')
        retries.append(dict(event=asdict(ev), quote=quote, low=bar.low, high=bar.high, volume=bar.volume))
    return retries


def replay(*, profile, reduce, execution, source):
    _require(type(reduce) is int and reduce in COUNTS and profile in original.costs.PROFILES, 'DESIGN_CELL')
    owner, checkpoints, original_legs = source
    factor, ticks = original.costs.PROFILES[profile]
    tape = tuple(original.costed((m for m in execution.minutes if ENTRY <= m.execution.bar.bar_end <= STOP), factor))
    identity = payload_hash((PLAN, BASE, execution.sources['snapshot'], profile, reduce))
    book = p9.Account(identity, ResearchPolicy(('jm',), slippage_ticks=ticks), calendar=execution.calendar)
    fork_quantity = None
    final_quantity = None
    for minute in tape:
        at = minute.execution.bar.bar_end
        book.apply(MinuteBatch((minute,)))
        for command in checkpoints.get(at, ()):
            if at == ENTRY:
                book.apply(command)
            elif CONTRACT in book.positions and final_quantity is None:
                if isinstance(command, p9.ManagementClose) and book.expects_management_close(CONTRACT):
                    book.apply(command)
                elif isinstance(command, SubmitExit):
                    pos = book.positions[CONTRACT]
                    native = book.pending_exits.get(CONTRACT)
                    if native is not None and native.action == 'CLEAR':
                        _require(at == FINAL, 'EARLIER_NATIVE_CLEAR')
                        continue
                    qty = pos.quantity if at == FINAL else command.obligation.quantity
                    book.apply(SubmitExit(replace(command.obligation, quantity=qty, remaining=qty)))
        if at == AMBIGUOUS:
            fork_quantity = book.positions[CONTRACT].quantity if CONTRACT in book.positions else 0
            if fork_quantity == 3 and reduce:
                intent = ExitObligation(f'{owner}:AMBIGUITY48:REDUCE:{reduce}', owner, CONTRACT, 'REDUCE',
                                        reduce, reduce, at+p9.TICK, ('HYPOTHETICAL_REDUCTION',), (PLAN, BASE))
                book.apply(SubmitExit(intent))
        if at == FINAL:
            final_quantity = book.positions[CONTRACT].quantity if CONTRACT in book.positions else 0
        if at >= FINAL and not book.positions and not book.pending_opens and not book.pending_exits:
            break
    restored = journal.restore(book.run_id, book.policy, [journal.record(c) for c in book.tape], calendar=book.calendar)
    _require(journal.projection(book) == journal.projection(restored) and fork_quantity is not None
             and final_quantity is not None, 'JOURNAL_REPLAY')
    retries = _receipt_audit(book, tape)
    net = sum((leg.gross-leg.fee for leg in book.fills), D(0))
    status = ('BOUNDARY_CONDITION_UNPROVEN' if fork_quantity != 3 else 'OPEN_REMAINDER' if book.positions else 'CLOSED')
    if status == 'CLOSED':
        round_, = book.closed_rounds
        _require(round_.gross-round_.fees == net == book.cash-book.policy.initial_cash, 'CLOSED_ROUND_NET')
    if profile == 'base' and reduce == 0:
        fields = ('contract', 'decision_id', 'side', 'action', 'quantity', 'price', 'fee', 'fee_kind',
                  'gross', 'fill_at', 'trading_day')
        _require([tuple(f[k] for k in fields) for f in _wire([asdict(x) for x in book.fills])] ==
                 [tuple(f[k] for k in fields) for f in original_legs], 'BASE_ORIGINAL_RECEIPTS')
    return dict(profile=profile, reduction=reduce, opening_before_fork=fork_quantity,
                quantity_at_original_clear=final_quantity, status=status, closed_net=net if status == 'CLOSED' else None,
                gross=sum((leg.gross for leg in book.fills), D(0)), fees=sum((leg.fee for leg in book.fills), D(0)),
                remaining=sum(p.quantity for p in book.positions.values()),
                fills=[asdict(leg) for leg in book.fills], order_events=[asdict(e) for e in book.order_events],
                retry_quotes=retries, original_clear_at=FINAL+p9.TICK,
                journal_sha256=payload_hash([journal.record(c) for c in book.tape]))


def report():
    check_plan()
    source = original_round()
    execution = original.inputs.read_jm(original.TERMS)
    paths = {}
    for profile in original.costs.PROFILES:
        results = [replay(profile=profile, reduce=q, execution=execution, source=source) for q in COUNTS]
        base = results[0]['closed_net']
        for row in results:
            observed = row['closed_net']
            row['difference_to_zero'] = observed-base if observed is not None and base is not None else None
        paths[profile] = results
    return _wire(dict(preregistered=PLAN, account_base=BASE, market=original.TERMS, contract=CONTRACT,
                      admitted_signal=ENTRY, originally_ambiguous_at=AMBIGUOUS, original_clear_at=FINAL,
                      single_round_only=True, author_action=None, paths=paths))


if __name__ == '__main__':
    result = report()
    print(original.entry.store(OUT, result))
    for profile, rows in result['paths'].items():
        print(profile, [(r['reduction'], r['status'], r['closed_net'], len(r['retry_quotes'])) for r in rows])

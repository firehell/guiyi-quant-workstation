"""Revisit the registered 129 short scenarios. No independent entries or owner decisions."""
from collections import Counter
from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import MinuteBatch, SubmitExit
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_original_close19 as old
from scripts.research import subing_original_holding24 as holding
from scripts.research import subing_original_risk24 as ledger


PRIOR = 'c0bca72a83e600ebc50c9ddf058124458e548e6fc83e40e591f432ee0411c141'
CLOCKS, CONTRACT = old.rule.CLOCKS, old.rule.CONTRACT


def _branch(book, at, close, index, reasons):
    """Clone this exact prefix. Never feed the experiment back to normal management."""
    before = ledger.projection(book)
    clone = ledger.restore(book.run_id, book.policy, map(ledger.record, book.tape), calendar=book.calendar)
    if before != ledger.projection(clone) or clone.pending_exits or clone.pending_opens or clone.last_at != at:
        raise ValueError('CLOSE24_PREFIX')
    pos = clone.positions[CONTRACT]
    identity = f'{pos.position_id}:close24:{at.isoformat()}'
    intent = ExitObligation(identity, pos.position_id, CONTRACT, 'CLEAR', pos.quantity, pos.quantity,
                            at + holding.TICK, reasons, (index[at].execution.bar.source_identity,))
    clone.apply(SubmitExit(intent))
    steps = (close-at) // timedelta(minutes=1)
    for i in range(1, steps+1):
        minute = index[at + timedelta(minutes=i)]
        bar = minute.execution.bar
        if (bar.physical_contract != CONTRACT or not minute.active_rank1 or bar.session_close_at != close
                or minute.received_at != bar.bar_end or bar.trading_day != close.astimezone(old.rule.LOCAL).date()):
            raise ValueError('CLOSE24_SESSION')
        clone.apply(MinuteBatch((minute,)))
    fills = clone.fills[len(book.fills):]
    pending = clone.pending_exits.get(CONTRACT)
    left = clone.positions[CONTRACT].quantity if CONTRACT in clone.positions else 0
    restored = ledger.restore(clone.run_id, clone.policy, map(ledger.record, clone.tape), calendar=clone.calendar)
    if (clone.last_at != close or ledger.projection(book) != before or ledger.projection(restored) != ledger.projection(clone)
            or any(f.decision_id != identity or f.contract != CONTRACT
                   or not intent.confirmed_at < f.bar_end <= f.fill_at <= close for f in fills)
            or left + sum(f.quantity for f in fills) != intent.quantity or (pending.remaining if pending else 0) != left):
        raise ValueError('CLOSE24_SUFFIX')
    return dict(reasons=reasons, intent=asdict(intent), before_sha256=payload_hash(before),
                fills=list(map(asdict, fills)), left=left, after_sha256=payload_hash(ledger.projection(clone)))


def _measure(study, at, close):
    book, cursor = study.account, study.cursor
    unknown = bool(book.positions and cursor and (
        cursor.unresolved_high_protection or cursor.unresolved_structure or not cursor.high_prefix))
    row, _ = old.rule.assess(book, end=at, day_close=close, unresolved=unknown, given_short=True)
    row.update(round_net=None, branch=None)
    if not row['quantity']:
        return row
    # One isolated opening per day/period. Fees already paid include any earlier reductions.
    if (sum(f.action == 'OPEN' for f in book.fills) != 1
            or any(f.fill_at > at or f.contract != CONTRACT or f.side != 'SHORT' for f in book.fills)):
        raise ValueError('CLOSE24_ROUND_IDENTITY')
    net = row['gross'] + sum((f.gross - f.fee for f in book.fills), Decimal(0))
    if net != book.equity() - book.policy.initial_cash:
        raise ValueError('CLOSE24_ROUND_NET')
    row.update(round_net=net)
    reasons = tuple(kind for kind, value in (('FLOATING_GROSS', row['gross']), ('ROUND_TO_DATE_NET', net))
                    if value < 0)
    if reasons and not unknown and not row['pending']:
        row['branch'] = _branch(book, at, close, study.index, reasons)
    return row


def replay():
    prior = json.loads(old.long.sizing._verified(old.REPORT, PRIOR))
    data = old.old._archive()
    minutes, clocks, _, _, hashes = data
    if hashes != prior['market_sha256'] or len(clocks) != 43 or len(minutes) != 14715:
        raise ValueError('CLOSE24_SCOPE')
    compare = {(row['day'], row['scope'], row['clock']): row for row in prior['rows'] if row['scope'] != 'long'}
    rows, episodes = [], []
    for day, day_clocks in sorted(clocks.items()):
        for freq in old.old.FREQS:
            clock = day_clocks[freq]
            start, close = clock.management_ends[0], clock.minute_ends[-1]
            scenario = holding.Scenario(freq, start, None, ('CLOSE19_FIRST_COMPLETION',))
            study = holding.Study(data, scenario, namespace='close24')
            for at in clock.minute_ends:
                minute = study.index[at]
                if study.finish is None:
                    study.step(minute)
                else:
                    if study.account.positions or study.account.pending_exits or study.account.pending_opens:
                        raise ValueError('CLOSE24_NOT_FLAT')
                    study.account.apply(MinuteBatch((minute,)))
                wall = at.astimezone(old.rule.LOCAL).strftime('%H:%M')
                if wall not in CLOCKS:
                    continue
                original = compare.pop((str(day), freq, wall))
                row = _measure(study, at, close)
                if (row['source'] != original['source'] or row['mark'] != Decimal(original['mark'])
                        or row['clock'] != wall or row['day'] != day):
                    raise ValueError('CLOSE24_CLOCK_OR_MARK')
                rows.append(dict(row, scope=freq, old_status=original['status']))
            book = study.account
            episodes.append(dict(day=day, scope=freq, entry_at=start, plan=study.plan.status,
                                 stop=study.plan.formula_price, unconfirmed=[
                                     r for r in study.trace if not r['action'] and r['close'] > r['previous_high']],
                                 status=study.finish or 'OPEN_AT_DAY_END', fills=list(map(asdict, book.fills)),
                                 events=list(map(asdict, book.order_events)), quantity=study.engine.state.quantity,
                                 pending_exits=[asdict(x) for x in book.pending_exits.values()]))
    if compare or len(rows) != 387 or len(episodes) != 129:
        raise ValueError('CLOSE24_INCOMPLETE')
    summary = {}
    for wall in CLOCKS:
        group = [row for row in rows if row['clock'] == wall]
        branches = [row['branch'] for row in group if row['branch']]
        summary[wall] = dict(before=Counter(row['old_status'] for row in group),
                             after=Counter(row['status'] for row in group),
                             criteria=Counter('+'.join(branch['reasons']) for branch in branches),
                             fully_cleared=sum(branch['left'] == 0 for branch in branches))
    return _wire(dict(scope='GIVEN_SHORT_SEPARATE_ACCOUNT_PER_DAY_AND_PERIOD', prior_sha256=PRIOR,
                      market_sha256=hashes, summary=summary, episodes=episodes, rows=rows,
                      autonomous_entries=0, independent_score=None))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, allow_nan=False))

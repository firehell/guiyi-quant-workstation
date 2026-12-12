"""Replay only the given historical C05 lot and the owner's retrospective CLEAR."""
from datetime import datetime
from decimal import Decimal
import json

from guiyi_quant.subing_original.account import (
    MinuteBatch, OriginalAccount, ResearchPolicy, SubmitExit, replay_account,
)
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_original_holding17 as training
from scripts.research.subing_original_chain_check import ROOT, read
from scripts.research.subing_original_account_journal import _command, _record, projection


def replay():
    answers = json.loads(read(ROOT / 'output/subing-demand-owner-20261103-10e9f571/owner-answers.json',
                              '10e9f571e1680b22c39d7bff4dae246c33362d69fa7baa37bbd4762428154415'))
    cards = json.loads(read(ROOT / 'output/subing-demand-review-20261103-final/cards.json',
                            '9f7e693e4fe05cbc188ed3ce6508b13940f38ecefc5b3f2864e3263194e545b9'))
    card, = [row for row in cards['cards'] if row['id'] == 'C05']
    position, contract = card['position'], card['contract']
    layer, = position['layers']
    if (answers['dataset_id'] != cards['dataset_id'] or answers['answers']['C05']['action'] != '申请全清'
            or contract != 'JM2605' or position['side'] != 'SHORT' or position['quantity'] != 1):
        raise ValueError('C05_SCENARIO_ONLY')
    end = datetime.fromisoformat(card['at'])
    day = end.date()
    tape, clocks, _, factors, _ = training._archive()
    minutes = tuple(m for m in tape if m.execution.bar.trading_day == day)
    clock = clocks[day]['30m']
    if tuple(m.execution.bar.bar_end for m in minutes) != clock.minute_ends or end not in clock.management_ends:
        raise ValueError('C05_CLOCK')
    given_at = datetime.fromisoformat(layer['at'])
    request_at = max(t for t in clock.management_ends if t < given_at)
    if next(t for t in clock.minute_ends if t > request_at) != given_at:
        raise ValueError('C05_PREVIOUS_ENDPOINT')
    chart = {datetime.fromisoformat(row['time']): row for row in card['bars']}
    for t in clock.management_ends:
        if request_at <= t <= end and any(
            Decimal(str(chart[t][k])) != Decimal(str(factors['30m'][t][k]))
            for k in ('open', 'high', 'low', 'close', 'ema')
        ):
            raise ValueError('C05_CHART_MISMATCH')
    account = OriginalAccount('C05:historical-given-short:owner-clear', ResearchPolicy(('jm',)))
    engine = training.bridge.GivenShortReplay(account, 'jm', contract, clock)
    # The stop is the old card's input to the budget check, not a learned stop policy.
    for index, minute in enumerate(minutes):
        engine.apply_minute(minute)
        at = minute.execution.bar.bar_end
        if at == request_at:
            engine.request_given_short(quantity=position['quantity'], risk_stop=Decimal(position['initial_stop']))
        if at == end:
            break
    opening, = account.fills
    if (opening.bar_end != given_at or opening.price != Decimal(layer['price'])
            or opening.action != 'OPEN' or opening.side != 'SHORT' or opening.quantity != 1
            or account.pending_exits or account.pending_opens or engine.anchor.high != Decimal('1070')):
        raise ValueError('C05_GIVEN_LOT_MISMATCH')
    # Inject the old answer only at its chart cutoff. No strategy sees it.
    known = minute.received_at + training.bridge.TICK
    clear = ExitObligation('C05:owner-clear', opening.decision_id, contract, 'CLEAR', 1, 1, known,
                           ('RETROSPECTIVE_OWNER_CLEAR',), ('C05:10e9f571e168',))
    account.apply(SubmitExit(clear))
    if account.positions[contract].quantity != 1 or account.pending_exits.get(contract) != clear:
        raise ValueError('C05_EARLY_CLEAR')
    prefix = json.loads(json.dumps([_record(command) for command in account.tape]))
    restored = replay_account(account.run_id, account.policy, (_command(row) for row in prefix))
    if projection(account) != projection(restored):
        raise ValueError('C05_PENDING_RESTART')
    following = minutes[index + 1]
    for book in (account, restored):
        book.apply(MinuteBatch((following,)))
    _, closing = account.fills
    if (projection(account) != projection(restored) or account.positions or account.pending_exits
            or account.pending_opens or closing.decision_id != clear.intent_id or closing.quantity != 1
            or closing.bar_end != following.execution.bar.bar_end or not known < closing.bar_end <= closing.fill_at
            or account.cash != account.policy.initial_cash + closing.gross - opening.fee - closing.fee):
        raise ValueError('C05_CLOSE_RECONCILIATION')
    return dict(scope='GIVEN_HISTORICAL_LOT_OWNER_EXIT_ONLY', autonomous_entries=0, independent_score=None,
                pending_restart_equal=True, simulated_exit_request_at=known.isoformat(), account=projection(account))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True))

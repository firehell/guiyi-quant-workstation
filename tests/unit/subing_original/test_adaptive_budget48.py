from dataclasses import replace
from decimal import Decimal as D
import json

import pytest

from guiyi_quant.subing_original.account import MinuteBatch, SubmitOpenings
from guiyi_quant.subing_original_risk27 import Account as P9Account
from scripts.research import subing_adaptive_budget48 as budget
from scripts.research import subing_original_risk27 as journal
from tests.unit.subing_original.test_account import minute
from tests.unit.subing_original.test_original_risk24 import example


def queued(account_type, maximum, side='LONG'):
    origin, basis, request = example(side)
    account = account_type('offline-budget-test', replace(origin.policy, trade_risk_limit=D(maximum)),
                           calendar=origin.calendar)
    account.apply(origin.tape[0])
    account.apply(basis)
    account.apply(SubmitOpenings(request.confirmed_at, (request,)))
    return account, request


def test_later_quote_can_exceed_signal_budget_and_preserves_original_p9_implementation():
    hardened, request = queued(budget.Account, '700')
    original, _ = queued(P9Account, '700')
    assert hardened.plans[request.decision_id][1].target_loss == D(696)
    next_row = minute(1, day=1, close=109)
    hardened.apply(MinuteBatch((next_row,)))
    original.apply(MinuteBatch((next_row,)))
    assert not hardened.fills and len(original.fills) == 1
    check, = hardened.budget_checks
    assert (check.technical_protection, check.execution_protection, check.entry_quote, check.exit_quote) == (
        D('85.25'), D(85), D(110), D(84))
    assert (check.opening_fee_per_lot, check.closing_fee_per_lot, check.estimated_loss) == (D(1), D(3), D(1056))
    assert hardened.order_events[-1].reason == check.reason == budget.OVER_BUDGET
    assert not hardened.pending_opens


@pytest.mark.parametrize('side,maximum', [('LONG', '696'), ('SHORT', '736')])
def test_inclusive_budget_and_ledger_restore_replay_the_same_quote(side, maximum):
    account, _ = queued(budget.Account, maximum, side)
    account.apply(MinuteBatch((minute(1, day=1),)))
    evidence, = account.budget_checks
    assert evidence.reason == 'P48_FILL_BUDGET_CONFIRMED'
    assert evidence.estimated_loss == D(maximum)
    assert len(account.fills) == 1 and account.fills[0].fee == D(4)
    raw = json.loads(json.dumps(list(map(journal.record, account.tape))))
    restored = budget.restore(account.run_id, account.policy, raw, calendar=account.calendar)
    assert journal.projection(restored) == journal.projection(account)
    assert budget.budget_projection(restored) == budget.budget_projection(account)


def test_quote_rejection_does_not_claim_a_budget_price():
    account, _ = queued(budget.Account, '700')
    account.apply(MinuteBatch((minute(1, day=1, volume=0),)))
    assert not account.fills and not account.budget_checks
    assert account.order_events[-1].reason == 'ZERO_VOLUME'


def test_unavailable_protection_cannot_produce_an_estimated_budget():
    account, request = queued(budget.Account, '700')
    row = minute(1, day=1)
    verdict = budget.review_fill_budget(row, request, None, account.policy, row.received_at)
    assert verdict.reason == budget.UNPROVEN
    assert verdict.loss_per_lot is verdict.estimated_loss is None


def test_same_endpoint_execution_terms_are_not_strictly_prior():
    account, request = queued(budget.Account, '5000')
    row = minute(1, day=1, close=109)
    row = replace(row, facts_known_at=row.execution.bar.bar_end)
    plan = account.plans[request.decision_id][1]
    assert budget.review_fill_budget(row, request, plan, account.policy, row.received_at).reason == budget.UNPROVEN

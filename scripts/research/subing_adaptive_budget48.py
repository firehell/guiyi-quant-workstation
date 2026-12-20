"""Offline P9 account with a hard, cost-inclusive execution-time opening budget."""
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal

from guiyi_quant.subing_one_lot import planned_loss
from guiyi_quant.subing_original.account import _quote
from guiyi_quant.subing_original_risk27 import Account as P9Account, VERSION as P9_VERSION

VERSION = P9_VERSION + '_p48_costed_fill_budget_v1'
OVER_BUDGET = 'P48_FILL_RISK_EXCEEDS_BUDGET'
UNPROVEN = 'P48_FILL_RISK_UNPROVEN'


@dataclass(frozen=True)
class BudgetCheck:
    decision_id: str
    contract: str
    side: str
    at: datetime
    quantity: int
    budget: Decimal
    entry_quote: Decimal | None
    technical_protection: Decimal | None
    execution_protection: Decimal | None
    exit_quote: Decimal | None
    opening_fee_per_lot: Decimal | None
    closing_fee_per_lot: Decimal | None
    loss_per_lot: Decimal | None
    estimated_loss: Decimal | None
    price_source: str
    execution_source: str
    fee_source: str
    reason: str


def review_fill_budget(row, request, plan, policy, received):
    """Compute the costed stop loss from the actual eligible minute and its dated fees."""
    bar, facts = row.execution.bar, row.execution.facts
    protection = plan.execution_protection if plan is not None else None
    entry, quote_reason = _quote(row, request.side, True, policy.slippage_ticks)
    exit_quote = opening_fee = closing_fee = unit_loss = estimated_loss = None
    reason = UNPROVEN
    if (not quote_reason and plan is not None and plan.status == 'P6_RISK_ESTIMATED'
            and plan.formula_price == request.risk_stop and plan.target_lots == request.quantity
            and protection is not None and protection.is_finite() and protection > 0
            and policy.fee_factor == 1 and row.active_rank1
            and (bar.physical_contract, facts.physical_contract, bar.trading_day) ==
                (request.contract, request.contract, facts.trading_day)
            and bar.product == request.product and request.confirmed_at < bar.bar_end <= row.received_at <= received
            and row.facts_known_at < bar.bar_end
            and facts.limit_down <= protection <= facts.limit_up and protection % facts.tick_size == 0):
        direction = 1 if request.side == 'LONG' else -1
        exit_quote = protection - direction * policy.slippage_ticks * facts.tick_size
        if facts.limit_down <= exit_quote <= facts.limit_up:
            unit_loss = planned_loss(entry, protection, request.side, facts, policy.slippage_ticks)
            if unit_loss is not None and unit_loss.is_finite() and unit_loss > 0:
                opening_fee = facts.fees.amount('open', entry, facts.multiplier)
                closing_fee = max(facts.fees.amount(k, exit_quote, facts.multiplier) for k in ('close', 'close_today'))
                estimated_loss = unit_loss * request.quantity
                reason = OVER_BUDGET if estimated_loss > policy.trade_risk_limit else 'P48_FILL_BUDGET_CONFIRMED'
    return BudgetCheck(request.decision_id, request.contract, request.side, received, request.quantity,
                       policy.trade_risk_limit, entry, request.risk_stop, protection, exit_quote, opening_fee,
                       closing_fee, unit_loss, estimated_loss, bar.source_identity, facts.source_id,
                       facts.fees.source_id, reason)


class Account(P9Account):
    """Keep P9 order processing and enforce the independently reproducible budget before a fill."""

    def __post_init__(self):
        super().__post_init__()
        self.budget_checks = []
        self._budget_context = None
        self._current_budget_check = None

    def _fill_open(self, row, received):
        self._budget_context = row, received
        self._current_budget_check = None
        try:
            super()._fill_open(row, received)
        finally:
            self._budget_context = None
            self._current_budget_check = None

    def _within_trade_budget(self, request, exposure):
        if self._budget_context is None or not super()._within_trade_budget(request, exposure):
            return False
        row, received = self._budget_context
        _, plan = self.plans[request.decision_id]
        evidence = review_fill_budget(row, request, plan, self.policy, received)
        self.budget_checks.append(evidence)
        self._current_budget_check = evidence
        return evidence.reason == 'P48_FILL_BUDGET_CONFIRMED'

    def _event(self, decision, contract, at, status, reason):
        check = self._current_budget_check
        if (reason == 'RESEARCH_PLANNED_RISK_LIMIT' and check is not None
                and (check.decision_id, check.contract, check.at) == (decision, contract, at)
                and check.reason in (OVER_BUDGET, UNPROVEN)):
            reason = check.reason
        super()._event(decision, contract, at, status, reason)


def budget_projection(book):
    """Audit rows rebuilt from the same immutable minute and intent commands."""
    return tuple(asdict(row) for row in book.budget_checks)


def restore(run_id, policy, records, *, calendar=()):
    from scripts.research.subing_original_risk27 import _command

    book = Account(run_id, policy, calendar=calendar)
    for row in records:
        book.apply(_command(row))
    return book

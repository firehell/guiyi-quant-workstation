"""Conditional replay with opening-period P6 and P7. No extra monetary P1 cap."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from . import subing_original_risk22 as rules
from . import subing_original_risk23 as p7
from .subing_original.account import MinuteBatch


VERSION = p7.VERSION + '_p6_minimum_x4_opening_ema21_v1'
InstrumentDay = p7.InstrumentDay


@dataclass(frozen=True, slots=True)
class Basis:
    contract: str
    side: str
    frequency: str
    bar_end: datetime
    ema: Decimal
    source_identity: str


class Account(p7.Account):
    """Only the offline EMA-based comparison, never the fixed-budget account."""

    def __post_init__(self):
        super().__post_init__()
        if self.policy.fee_factor != 1:
            raise ValueError('P6_ARCHIVED_FEE_SCHEDULE_REQUIRED')
        self.bases = {}
        self.plans = {}

    def estimate(self, basis: Basis) -> rules.SizingReview:
        row = self.marks.get(basis.contract)
        at = basis.bar_end
        if (row is None or not row.active_rank1 or self.last_at != at
                or row.received_at != at or self.last_received_at != at or row.execution.bar.bar_end != at
                or self.rank1.get(row.execution.bar.product) != basis.contract
                or basis.frequency not in ('15m', '30m', '60m', '1d')):
            raise ValueError('P6_CURRENT_OPENING_BAR_REQUIRED')
        bar = row.execution.bar
        session = self._active_session(bar)
        if session is None:
            raise ValueError('P6_SESSION_PROOF_REQUIRED')
        day = bar.trading_day
        end_of_day = session == self._windows[basis.contract, day][-1]
        entry = rules.capital.EntryPrice(basis.contract, day, basis.frequency, basis.side, bar.close,
                                         at, bar.source_identity)
        average = rules.Average(basis.contract, basis.frequency, day, at, at,
                                basis.ema, basis.source_identity, 'EMA21')
        terms = rules.capital.ExecutionReceipt(row.execution.facts, row.facts_known_at,
                                               row.minimum_order, row.maximum_order, bar.source_identity)
        ticks = self.policy.slippage_ticks
        return rules.review_sizing(
            at=at, entry=entry, average=average, execution=terms,
            costs=rules.capital.KnownCosts(ticks, ticks, at, VERSION),
            completion=rules.Completion(basis.contract, basis.frequency, at, at, session, end_of_day))

    def apply(self, command):
        if isinstance(command, Basis):
            current = self.bases.get(command.contract)
            if current is not None and current != command:
                raise ValueError('P6_CONFLICTING_BASIS')
            plan = self.estimate(command)
            if plan.status != 'P6_RISK_ESTIMATED':
                raise ValueError(plan.status)
            self.bases[command.contract] = command
            self._tape.append(command)
            return
        super().apply(command)
        if isinstance(command, MinuteBatch):
            self.bases.clear()

    def _submit_openings(self, command):
        if len(command.requests) != 1 or command.requests[0].decision_id in self._seen:
            return super()._submit_openings(command)
        request, = command.requests
        basis = self.bases.get(request.contract)
        if (basis is None or request.side != basis.side or request.product != rules._product(basis.contract)
                or not request.protective_stop
                or not basis.bar_end <= request.confirmed_at < basis.bar_end + timedelta(minutes=1)):
            raise ValueError('P6_OPENING_BASIS_MISMATCH')
        plan = self.estimate(basis)
        if (plan.status != 'P6_RISK_ESTIMATED' or request.risk_stop != plan.formula_price
                or request.quantity != plan.target_lots):
            raise ValueError('P6_OPENING_TERMS_MISMATCH')
        super()._submit_openings(command)
        self.plans[request.decision_id] = basis, plan

    def _within_trade_budget(self, request, exposure):
        # A target estimated at the decision price is not a new cash limit.
        # Execution still checks rank, quote, price side, margin, bounds and P7.
        _, plan = self.plans[request.decision_id]
        return (request.protective_stop and request.quantity == plan.target_lots
                and request.risk_stop == plan.formula_price and plan.target_loss > 0
                and exposure.is_finite() and exposure > 0)

    def _fill_open(self, row, received):
        bar = row.execution.bar
        request = self.pending_opens[bar.physical_contract]
        if self._eligible(row, request.confirmed_at) and not self._gate(bar.product):
            facts = row.execution.facts
            _, plan = self.plans[request.decision_id]
            if (bar.close - request.risk_stop) * (1 if request.side == 'LONG' else -1) <= 0:
                del self.pending_opens[request.contract]
                self._event(request.decision_id, request.contract, received, 'REJECTED', 'P6_STOP_ALREADY_REACHED')
                return
            if (self._active_session(bar) is None or not row.active_rank1
                    or row.minimum_order is None or row.minimum_order * rules.MINIMUM_MULTIPLE != request.quantity
                    or not all(facts.limit_down <= px <= facts.limit_up and px % facts.tick_size == 0
                               for px in (plan.execution_protection, plan.exit_with_slippage))
                    or not facts.limit_down <= request.risk_stop <= facts.limit_up):
                del self.pending_opens[request.contract]
                self._event(request.decision_id, request.contract, received, 'REJECTED', 'P6_EXECUTION_TERMS_CHANGED')
                return
        super()._fill_open(row, received)

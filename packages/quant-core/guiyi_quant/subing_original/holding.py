"""Observe larger periods and change the active basis only on verified evidence."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Literal

from .exits import ExitObservation, ExitResult

PERIODS = ("5m", "15m", "30m", "60m", "1d")
JM_LONG_15M_HANDOVER = "OWNER_ORIGINAL_20261211_JM_LONG_PREVIOUS_LOW_SIX_BAR_V2"


@dataclass(frozen=True)
class HoldingPeriod:
    entry_frequency: str
    active_frequency: str
    active_since: datetime
    handover_evidence_id: str | None = None

    def __post_init__(self):
        if (self.entry_frequency not in PERIODS or self.active_frequency not in PERIODS
                or self.active_since.utcoffset() is None):
            raise ValueError("ORIGINAL_HOLDING_PERIOD_IDENTITY")


@dataclass(frozen=True)
class HoldingObservation:
    product: str
    contract: str
    frequency: str
    bar_end: datetime
    confirmed_at: datetime
    supports_holding: bool | None

    def __post_init__(self):
        if (self.frequency not in PERIODS or self.bar_end.utcoffset() is None
                or self.confirmed_at.utcoffset() is None or self.confirmed_at < self.bar_end
                or (self.supports_holding is not None and type(self.supports_holding) is not bool)):
            raise ValueError("ORIGINAL_HANDOVER_OBSERVATION_IDENTITY")


@dataclass(frozen=True)
class HandoverApproval:
    """An individually verified decision, keyed to the exact observed upper frame."""

    evidence_id: str
    position_id: str
    product: str
    contract: str
    from_frequency: str
    to_frequency: str
    target_bar_end: datetime
    known_at: datetime

    def __post_init__(self):
        if (not self.evidence_id or self.target_bar_end.utcoffset() is None
                or self.known_at.utcoffset() is None or self.known_at < self.target_bar_end):
            raise ValueError("ORIGINAL_HANDOVER_APPROVAL_IDENTITY")


@dataclass(frozen=True)
class HandoverResult:
    period: HoldingPeriod
    status: Literal["OBSERVATION", "INPUT_INSUFFICIENT", "RULE_PENDING", "NOT_ELIGIBLE", "HANDOVER"]
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class ContinuationBar:
    """Optional momentum observations; the price and action gates use the exit input."""

    bar_end: datetime
    previous_bar_end: datetime
    volume_continues: bool | None = None
    macd_histogram_continues: bool | None = None

    def __post_init__(self):
        if (self.bar_end.utcoffset() is None or self.previous_bar_end.utcoffset() is None
                or self.previous_bar_end >= self.bar_end or any(value is not None and type(value) is not bool
                    for value in (self.volume_continues, self.macd_histogram_continues))):
            raise ValueError("ORIGINAL_CONTINUATION_BAR_IDENTITY")


@dataclass(frozen=True)
class ContinuationProgress:
    last_bar_end: datetime | None = None
    qualified_run: int = 0
    momentum_run: int = 0
    protection_failed_at: datetime | None = None
    opening_sequence_unproven_at: datetime | None = None
    effective_exit_at: datetime | None = None


def evaluate_15m_continuation(
    period: HoldingPeriod, progress: ContinuationProgress, bar: ExitObservation, exit_result: ExitResult,
    *, momentum: ContinuationBar | None,
) -> tuple[ContinuationProgress, HandoverResult]:
    """Check the six completed bars immediately following the JM long signal."""
    if progress.last_bar_end is not None and progress.last_bar_end >= bar.bar_end:
        raise ValueError("ORIGINAL_CONTINUATION_CLOCK")
    if (period.entry_frequency, period.active_frequency, bar.frequency, bar.product, exit_result.state.side) != (
        "15m", "15m", "15m", "jm", "LONG",
    ) or bar.bar_end <= period.active_since:
        return progress, HandoverResult(period, "OBSERVATION", ("OUTSIDE_ACTIVE_15M_EPISODE",))
    previous_known = bar.previous_bar_end is not None and bar.previous_low is not None
    continuous = previous_known and progress.last_bar_end == bar.previous_bar_end
    pending = exit_result.state.pending
    effective_exit_at = progress.effective_exit_at or (pending.confirmed_at if pending else None)
    breach = progress.protection_failed_at
    if previous_known and bar.close < bar.previous_low:
        breach = breach or bar.bar_end
    unproven = progress.opening_sequence_unproven_at
    if not continuous or (exit_result.status != "NO_ACTION" and not pending and breach is None):
        unproven = unproven or bar.bar_end
    qualified_run = progress.qualified_run + 1 if not (breach or unproven or effective_exit_at) else 0
    momentum_continues = momentum is not None and (
        momentum.volume_continues is True or momentum.macd_histogram_continues is True
    )
    momentum_run = (progress.momentum_run if continuous else 0) + 1 if momentum_continues else 0
    next_progress = ContinuationProgress(bar.bar_end, qualified_run, momentum_run, breach, unproven, effective_exit_at)
    if pending:
        return next_progress, HandoverResult(period, "NOT_ELIGIBLE", ("EFFECTIVE_EXIT_OR_PENDING",))
    if breach is not None:
        return next_progress, HandoverResult(period, "NOT_ELIGIBLE", ("OPENING_15M_PREVIOUS_LOW_BREACHED",))
    if effective_exit_at is not None:
        return next_progress, HandoverResult(period, "NOT_ELIGIBLE", ("OPENING_15M_EFFECTIVE_EXIT",))
    if unproven is not None:
        return next_progress, HandoverResult(period, "INPUT_INSUFFICIENT", ("OPENING_15M_SEQUENCE_OR_EXIT_UNPROVEN",))
    if qualified_run < 6:
        reasons = ("CONTINUING_15M_OBSERVATION",)
        if momentum_run < 3:
            reasons += ("THREE_BAR_MOMENTUM_CONTINUATION_UNPROVEN",)
        return next_progress, HandoverResult(period, "OBSERVATION", reasons)
    return next_progress, HandoverResult(
        replace(period, active_frequency="30m", active_since=bar.confirmed_at,
                handover_evidence_id=JM_LONG_15M_HANDOVER),
        "HANDOVER", ("SIX_COMPLETED_15M_BARS_PROTECTED_PREVIOUS_LOW",),
    )


def evaluate_handover(
    period: HoldingPeriod,
    *,
    position_id: str,
    product: str,
    contract: str,
    at: datetime,
    target: HoldingObservation,
    gross_floating: Decimal | None,
    observation_only: bool = False,
    approval: HandoverApproval | None = None,
    earlier_exit_due: bool = False,
) -> HandoverResult:
    """Preserve the holding basis when only context or incomplete evidence is supplied."""
    if (at.utcoffset() is None or at < period.active_since or
            (target.product, target.contract) != (product, contract) or target.confirmed_at > at):
        raise ValueError("ORIGINAL_HANDOVER_CLOCK_OR_PHYSICAL_IDENTITY")
    if gross_floating is not None and (
            type(gross_floating) is not Decimal or not gross_floating.is_finite()):
        raise ValueError("ORIGINAL_HANDOVER_FLOATING")
    active, proposed = map(PERIODS.index, (period.active_frequency, target.frequency))
    if earlier_exit_due:
        return HandoverResult(period, "NOT_ELIGIBLE", ("KEEP_EXISTING_EXIT_OBLIGATION",))
    if observation_only or proposed == active:
        return HandoverResult(period, "OBSERVATION", ("PERIOD_CONTEXT_ONLY",))
    if proposed < active:
        return HandoverResult(period, "RULE_PENDING", ("DOWNGRADE_RULE_UNCONFIRMED",))
    if target.bar_end <= period.active_since or target.supports_holding is None or gross_floating is None:
        return HandoverResult(period, "INPUT_INSUFFICIENT", ("ELIGIBILITY_INPUT_UNPROVEN",))
    if gross_floating <= 0 or not target.supports_holding:
        return HandoverResult(period, "NOT_ELIGIBLE", ("PROFIT_OR_UPPER_BASIS_NOT_SUPPORTED",))
    if proposed != active + 1:
        return HandoverResult(period, "RULE_PENDING", ("SKIPPING_PERIODS_UNCONFIRMED",))
    if approval is None:
        return HandoverResult(period, "RULE_PENDING", ("FORMAL_HANDOVER_RULE_UNCONFIRMED",))
    if ((approval.position_id, approval.product, approval.contract, approval.from_frequency,
            approval.to_frequency, approval.target_bar_end) !=
            (position_id, product, contract, period.active_frequency, target.frequency, target.bar_end)
            or not target.confirmed_at <= approval.known_at <= at):
        raise ValueError("ORIGINAL_HANDOVER_APPROVAL_SCOPE")
    if target.confirmed_at >= at:
        return HandoverResult(period, "INPUT_INSUFFICIENT", ("UPPER_FACT_NOT_STRICTLY_EARLIER",))
    return HandoverResult(
        replace(period, active_frequency=target.frequency, active_since=at,
                handover_evidence_id=approval.evidence_id),
        "HANDOVER", ("CASE_SCOPED_HANDOVER",),
    )

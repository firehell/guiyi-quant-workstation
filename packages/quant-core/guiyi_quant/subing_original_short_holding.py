"""Evidence-scoped SuBing Original short holding and discipline research."""

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from .subing_original.decision import DecisionState, FillReceipt, apply_fill
from .subing_original.exits import ExitObligation, ExitObservation
from .subing_original.holding import HoldingObservation, PERIODS
from .subing_original_position_v2 import StopRiskSize, size_from_stop_risk


POLICY = "subing_original_short_holding_v2"
DAY_HIGH_OWNER = "OWNER_20261108_C017_R05_PRE_ENTRY_DAY_HIGH"
DAY_LOSS_OWNER = "OWNER_20261108_C005_R01_DAILY_STOP"
LOSS_STREAK_OWNER = "OWNER_20261108_C008_R03_STOP_AND_RECOVERY"


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _decimal(value, *, positive=False):
    return isinstance(value, Decimal) and value.is_finite() and (not positive or value > 0)


@dataclass(frozen=True)
class OpeningDayHigh:
    product: str
    contract: str
    position_id: str
    trading_day: date
    through_bar_end: datetime
    known_at: datetime
    high: Decimal
    source_identity: str
    complete_session_prefix: bool


@dataclass(frozen=True)
class ShortPosition:
    decision: DecisionState
    opened_at: datetime
    opening_trading_day: date
    day_high: OpeningDayHigh | None = None
    last_trading_day: date | None = None

    def __post_init__(self):
        state, anchor = self.decision, self.day_high
        if not _aware(self.opened_at) or type(self.opening_trading_day) is not date or (
            state.quantity and (
                state.exit_state.side != "SHORT" or state.period.active_since < self.opened_at
                or state.as_of is not None and state.as_of < self.opened_at
            )
        ):
            raise ValueError("ORIGINAL_SHORT_POSITION_IDENTITY")
        if self.last_trading_day is not None and (
            type(self.last_trading_day) is not date or self.last_trading_day < self.opening_trading_day
        ):
            raise ValueError("ORIGINAL_SHORT_TRADING_DAY_SEQUENCE")
        if anchor is not None and (
            not _aware(anchor.through_bar_end) or not _aware(anchor.known_at)
            or not anchor.through_bar_end <= anchor.known_at < self.opened_at
            or not anchor.source_identity.strip() or not _decimal(anchor.high, positive=True)
            or type(anchor.complete_session_prefix) is not bool
            or (anchor.product, anchor.contract, anchor.trading_day) !=
            (state.product, state.contract, self.opening_trading_day)
            or state.exit_state is not None and anchor.position_id != state.exit_state.position_id
        ):
            raise ValueError("ORIGINAL_SHORT_PRE_ENTRY_HIGH_IDENTITY")


@dataclass(frozen=True)
class RangeReentry:
    """A prior, separately evidenced box actually used for the short breakout premise."""

    contract: str
    frequency: str
    lower: Decimal
    upper: Decimal
    confirmed_at: datetime
    breakout_bar_end: datetime
    breakout_close: Decimal
    source_identity: str


@dataclass(frozen=True)
class BottomDivergence:
    """A separately confirmed observation, without inferring a pivot or exit quantity."""

    contract: str
    frequency: str
    confirmed_bar_end: datetime
    confirmed_at: datetime
    source_identity: str


@dataclass(frozen=True)
class ShortHoldingFrame:
    bar: ExitObservation
    trading_day: date
    coverage_ok: bool
    previous_confirmed_at: datetime | None = None
    range_reentry: RangeReentry | None = None
    bottom_divergence: BottomDivergence | None = None
    higher: HoldingObservation | None = None
    gross_floating: Decimal | None = None
    mark_at: datetime | None = None


@dataclass(frozen=True)
class ShortHoldingStep:
    position: ShortPosition
    status: str
    reasons: tuple[str, ...]
    observations: tuple[str, ...] = ()
    exit: ExitObligation | None = None


def _course_observations(state: ShortPosition, frame: ShortHoldingFrame):
    bar = frame.bar
    previous_confirmation = frame.previous_confirmed_at
    tracked_confirmation = state.decision.exit_state.last_confirmed_at
    observations = []
    if bar.previous_high is not None and bar.previous_bar_end is not None and _aware(previous_confirmation) and (
        bar.previous_bar_end <= previous_confirmation <= bar.bar_end
        and previous_confirmation < bar.confirmed_at
        and (tracked_confirmation is None or previous_confirmation == tracked_confirmation)
    ):
        if bar.close > bar.previous_high:
            observations.append("C004_R01_CLOSE_ABOVE_PREVIOUS_HIGH")
    else:
        observations.append("PREVIOUS_HIGH_INPUT_UNPROVEN")
    if bar.ema21 is None:
        observations.append("MANAGING_EMA_INPUT_UNPROVEN")
    elif bar.close > bar.ema21:
        observations.append("MANAGING_EMA_ABOVE_SHORT_CONTEXT_C003_R03_C009_R03")
    box = frame.range_reentry
    if box is not None:
        if (
            (box.contract, box.frequency) != (bar.contract, bar.frequency)
            or not box.source_identity.strip() or not _aware(box.confirmed_at) or not _aware(box.breakout_bar_end)
            or not box.confirmed_at < box.breakout_bar_end < state.opened_at
            or not all(_decimal(value, positive=True) for value in (box.lower, box.upper, box.breakout_close))
            or not box.breakout_close < box.lower < box.upper
        ):
            raise ValueError("ORIGINAL_SHORT_RANGE_SOURCE")
        if box.lower < bar.close < box.upper:
            observations.append("C004_R03_BELOW_BOX_BREAKOUT_REENTERED_BOX")
    divergence = frame.bottom_divergence
    if divergence is not None:
        if (
            (divergence.contract, divergence.frequency) != (bar.contract, bar.frequency)
            or not divergence.source_identity.strip() or not _aware(divergence.confirmed_at)
            or not _aware(divergence.confirmed_bar_end)
            or not divergence.confirmed_bar_end <= bar.bar_end
            or not divergence.confirmed_bar_end <= divergence.confirmed_at <= bar.confirmed_at
        ):
            raise ValueError("ORIGINAL_SHORT_DIVERGENCE_SOURCE")
        observations.append("C011_R02_CONFIRMED_BOTTOM_DIVERGENCE_PROTECTION_ONLY")
    return observations


def observe_short_handover(
    position: ShortPosition, *, higher: HoldingObservation, gross_floating: Decimal | None,
    mark_at: datetime | None, as_of: datetime,
) -> tuple[str, ...]:
    state = position.decision
    if (not state.quantity or not _aware(as_of) or as_of < position.opened_at
            or (higher.product, higher.contract) != (state.product, state.contract) or higher.confirmed_at > as_of):
        raise ValueError("ORIGINAL_SHORT_HIGHER_SOURCE")
    if state.exit_state.pending is not None:
        return ("KEEP_EXISTING_EXIT_OBLIGATION",)
    if PERIODS.index(higher.frequency) <= PERIODS.index(state.period.active_frequency):
        return ("LOWER_OR_SAME_PERIOD_OBSERVATION_ONLY",)
    if (higher.bar_end <= state.period.active_since or higher.confirmed_at >= as_of
            or not _decimal(gross_floating) or not _aware(mark_at)
            or not higher.bar_end <= mark_at <= as_of or higher.supports_holding is None):
        return ("HANDOVER_INPUT_UNPROVEN",)
    if gross_floating <= 0 or not higher.supports_holding:
        return ("C005_R05_HANDOVER_NOT_ELIGIBLE",)
    return ("C005_R05_PROFIT_AND_HIGHER_SUPPORT_OBSERVED_HANDOVER_CLOCK_UNKNOWN",)


def advance_short_holding(position: ShortPosition, frame: ShortHoldingFrame) -> ShortHoldingStep:
    """Evaluate a verified completed same-leg frame, with no automatic period transfer."""
    state, bar = position.decision, frame.bar
    if type(frame.trading_day) is not date or type(frame.coverage_ok) is not bool or (
        (state.product, state.contract) != (bar.product, bar.contract)
        or state.as_of is not None and bar.confirmed_at <= state.as_of
        or frame.trading_day < position.opening_trading_day
        or bar.case_reduce_evidence_id is not None or bar.ema_close_evidence_id is not None
    ):
        raise ValueError("ORIGINAL_SHORT_HOLDING_FRAME_IDENTITY")
    if position.last_trading_day is not None and frame.trading_day < position.last_trading_day:
        raise ValueError("ORIGINAL_SHORT_TRADING_DAY_SEQUENCE")
    held = state.exit_state
    after = replace(position, decision=replace(state, as_of=bar.confirmed_at), last_trading_day=frame.trading_day)
    if held is None:
        return ShortHoldingStep(after, "FLAT", ("NO_SHORT_POSITION",))
    pending = held.pending
    if pending is not None:
        return ShortHoldingStep(after, "EXIT_PENDING", pending.reasons, exit=pending)
    if not frame.coverage_ok:
        return ShortHoldingStep(after, "WAIT_EVIDENCE", ("MANAGING_BARS_COVERAGE_UNPROVEN",))
    if bar.frequency != held.basis_frequency or bar.bar_end <= held.basis_since:
        return ShortHoldingStep(after, "OBSERVE", ("NOT_A_NEW_MANAGING_PERIOD_BAR",))
    if (bar.previous_bar_end is None or (
        bar.previous_bar_end != held.last_bar_end if held.last_bar_end is not None else bar.previous_bar_end > held.basis_since
    )):
        raise ValueError("ORIGINAL_SHORT_HOLDING_PREFIX")
    after = replace(after, decision=replace(after.decision, exit_state=replace(
        held, last_bar_end=bar.bar_end, last_confirmed_at=bar.confirmed_at,
    )))
    facts = tuple(_course_observations(position, frame))
    if frame.higher is not None:
        facts += observe_short_handover(
            position, higher=frame.higher, gross_floating=frame.gross_floating,
            mark_at=frame.mark_at, as_of=bar.confirmed_at,
        )
    anchor = position.day_high
    if anchor is None or not anchor.complete_session_prefix or anchor.trading_day != frame.trading_day:
        facts += ("PRE_ENTRY_TRADING_DAY_HIGH_UNPROVEN",)
    elif bar.close > anchor.high:
        reason = "C017_R05_COMPLETED_CLOSE_ABOVE_FIXED_PRE_ENTRY_DAY_HIGH"
        intent = ExitObligation(
            f"{held.position_id}:{POLICY}:CLEAR:{bar.bar_end.isoformat()}", held.position_id, state.contract,
            "CLEAR", state.quantity, state.quantity, bar.confirmed_at, (reason,),
            (POLICY, DAY_HIGH_OWNER, anchor.source_identity),
        )
        after = replace(after, decision=replace(after.decision, exit_state=replace(after.decision.exit_state, pending=intent)))
        return ShortHoldingStep(after, "EXIT_INTENT", intent.reasons, facts, intent)
    # Course-based flags identify retirement pressure without assuming JM-long exit counts.
    return ShortHoldingStep(
        after, "WAIT_EVIDENCE", ("SHORT_HOLDING_ACTION_OR_CLOCK_UNPROVEN",), facts,
    )


def apply_short_fill(position: ShortPosition, fill: FillReceipt) -> ShortPosition:
    if fill.action not in ("REDUCE", "CLEAR") or fill.side != "SHORT":
        raise ValueError("ORIGINAL_SHORT_PROTECTION_FILL_SCOPE")
    return replace(position, decision=apply_fill(position.decision, fill))


@dataclass(frozen=True)
class InitialStopPlan:
    contract: str
    frequency: str
    side: str
    entry_reference: Decimal
    stop_price: Decimal
    confirmed_at: datetime
    source_identity: str
    nominal_size: StopRiskSize


def plan_initial_stop(
    *, contract: str, frequency: str, side: str, entry_reference: Decimal, stop_price: Decimal,
    risk_budget: Decimal, multiplier: Decimal, confirmed_at: datetime, opening_at: datetime, source_identity: str,
) -> InitialStopPlan:
    """Size from an already defined technical protection price; do not select or widen it."""
    if (
        not contract.strip() or not source_identity.strip() or frequency not in PERIODS or side not in ("LONG", "SHORT")
        or not _aware(confirmed_at) or not _aware(opening_at) or confirmed_at >= opening_at
        or not _decimal(entry_reference, positive=True) or not _decimal(stop_price, positive=True)
        or (stop_price >= entry_reference if side == "LONG" else stop_price <= entry_reference)
    ):
        raise ValueError("ORIGINAL_INITIAL_STOP_PLAN_UNPROVEN")
    sizing = size_from_stop_risk(
        risk_budget=risk_budget, stop_distance=abs(entry_reference - stop_price), multiplier=multiplier,
    )
    return InitialStopPlan(contract, frequency, side, entry_reference, stop_price, confirmed_at, source_identity, sizing)


@dataclass(frozen=True)
class DisciplineState:
    account_id: str
    last_at: datetime | None = None
    last_day: date | None = None
    daily_halt_on: date | None = None
    product_halts: tuple[tuple[str, date], ...] = ()
    account_clear_pending: bool = False


@dataclass(frozen=True)
class DisciplineFrame:
    account_id: str
    product: str
    at: datetime
    trading_day: date
    source_identity: str
    observed_daily_loss: Decimal | None
    approved_daily_budget: Decimal | None
    consecutive_loss_stop: bool | None  # True means the certified streak threshold was reached at this observation.
    fresh_clear_trend: bool | None = None
    fresh_entry_qualified: bool | None = None
    account_flat_confirmed: bool | None = None
    stop_plan: InitialStopPlan | None = None
    standard_regime: str | None = None
    direction_supported: bool | None = None
    candidate_contract: str | None = None
    candidate_frequency: str | None = None
    candidate_side: str | None = None


@dataclass(frozen=True)
class DisciplineStep:
    state: DisciplineState
    status: str
    source_evidence: tuple[str, ...]


def evaluate_discipline(state: DisciplineState, event: DisciplineFrame) -> DisciplineStep:
    """Evaluate documented stop/recovery gates from certified account and entry facts."""
    if (
        event.account_id != state.account_id or not event.product.strip() or not event.source_identity.strip()
        or not _aware(event.at) or type(event.trading_day) is not date
        or state.last_at is not None and event.at <= state.last_at
        or state.last_day is not None and event.trading_day < state.last_day
    ):
        raise ValueError("ORIGINAL_DISCIPLINE_EVENT_IDENTITY")
    known_loss = _decimal(event.observed_daily_loss) and event.observed_daily_loss >= 0
    known_budget = _decimal(event.approved_daily_budget, positive=True)
    day_halt = state.daily_halt_on
    product_halts = dict(state.product_halts)
    pending = state.account_clear_pending and event.account_flat_confirmed is not True
    if known_loss and known_budget and event.observed_daily_loss >= event.approved_daily_budget:
        day_halt, pending = event.trading_day, event.account_flat_confirmed is not True
    if event.consecutive_loss_stop is True:
        product_halts[event.product] = event.trading_day
    product_halt = product_halts.get(event.product)
    state = replace(state, last_at=event.at, last_day=event.trading_day, daily_halt_on=day_halt,
                    product_halts=tuple(sorted(product_halts.items())), account_clear_pending=pending)
    if pending or day_halt == event.trading_day:
        return DisciplineStep(state, "ACCOUNT_CLEAR_PENDING" if pending else "DAILY_NEW_ENTRY_BLOCKED", (DAY_LOSS_OWNER,))
    if product_halt is not None and (
        product_halt == event.trading_day or event.fresh_clear_trend is not True or event.fresh_entry_qualified is not True
    ):
        return DisciplineStep(state, "PRODUCT_NEW_ENTRY_BLOCKED_AFTER_LOSS_STREAK", (LOSS_STREAK_OWNER,))
    if not known_loss or not known_budget or event.consecutive_loss_stop is not False:
        return DisciplineStep(state, "WAIT_RISK_FACTS", ())
    if event.standard_regime == "RANGE":
        return DisciplineStep(state, "STANDARD_TREND_ENTRY_BLOCKED", ("C001_R01",))
    if event.direction_supported is False:
        return DisciplineStep(state, "STANDARD_TREND_ENTRY_BLOCKED", ("C003_R03",))
    stop = event.stop_plan
    if (stop is None or not _aware(stop.confirmed_at) or stop.confirmed_at >= event.at or stop.nominal_size.quantity < 1
            or (stop.contract, stop.frequency, stop.side) != (
                event.candidate_contract, event.candidate_frequency, event.candidate_side,
            ) or stop.contract.rstrip("0123456789").lower() != event.product):
        return DisciplineStep(state, "WAIT_PROTECTIVE_STOP_PLAN", ("C008_R03", "C020_R04"))
    if event.standard_regime != "TREND" or event.direction_supported is not True or event.fresh_entry_qualified is not True:
        return DisciplineStep(state, "WAIT_ENTRY_FACTS", ("C003_R03",))
    evidence = (LOSS_STREAK_OWNER,) if product_halt is not None else ()
    return DisciplineStep(state, "ENTRY_RECHECK_ALLOWED", evidence)

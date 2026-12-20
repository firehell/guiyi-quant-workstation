"""Source-bounded SuBing Original exit decisions and remaining obligations."""
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Literal

EXIT_VERSION = "subing_original_exit_v1"
JM_15M_LONG_EXIT_V2 = "subing_original_jm_15m_long_exit_v2"
FREQUENCIES = frozenset({"5m", "15m", "30m", "60m", "1d"})
SHORT_FREQUENCIES = frozenset({"5m", "15m"})


@dataclass(frozen=True)
class ExitObservation:
    product: str
    contract: str
    frequency: str
    bar_end: datetime
    confirmed_at: datetime
    close: Decimal
    previous_bar_end: datetime | None
    previous_low: Decimal | None
    previous_high: Decimal | None = None
    ema21: Decimal | None = None
    range_broken: bool | None = None
    divergence: bool | None = None
    raw_macd_cross: bool = False
    case_reduce_evidence_id: str | None = None
    ema_close_evidence_id: str | None = None

    def __post_init__(self):
        if (not self.product or not self.contract or self.frequency not in FREQUENCIES
                or self.bar_end.utcoffset() is None or self.confirmed_at.utcoffset() is None
                or self.confirmed_at < self.bar_end):
            raise ValueError("ORIGINAL_EXIT_BAR_IDENTITY")
        if self.previous_bar_end is not None and (
            self.previous_bar_end.utcoffset() is None or self.previous_bar_end >= self.bar_end
        ):
            raise ValueError("ORIGINAL_EXIT_PREVIOUS_BAR_IDENTITY")
        for value in (self.close, self.previous_low, self.previous_high, self.ema21):
            if value is not None and (type(value) is not Decimal or not value.is_finite() or value <= 0):
                raise ValueError("ORIGINAL_EXIT_PRICE")


@dataclass(frozen=True)
class ExitState:
    position_id: str
    product: str
    contract: str
    side: Literal["LONG", "SHORT"]
    basis_frequency: str
    basis_since: datetime
    # The first known episode can be anchored by an explicit case or research hypothesis.
    # A handover alone does not establish whether its count should be reset or inherited.
    episode_evidence_id: str | None = None
    last_bar_end: datetime | None = None
    last_confirmed_at: datetime | None = None
    first_break_at: datetime | None = None
    intervening_bars: int = 0
    consecutive_observations: bool = True
    pending: "ExitObligation | None" = None
    rule_version: str = EXIT_VERSION
    reduced_once: bool = False
    reduced_again_on_previous_low: bool = False

    def __post_init__(self):
        if (not self.position_id or not self.product or not self.contract
                or self.side not in ("LONG", "SHORT") or self.basis_frequency not in FREQUENCIES
                or self.basis_since.utcoffset() is None
                or self.rule_version not in (EXIT_VERSION, JM_15M_LONG_EXIT_V2)
                or type(self.reduced_once) is not bool
                or type(self.reduced_again_on_previous_low) is not bool
                or self.reduced_again_on_previous_low and not self.reduced_once):
            raise ValueError("ORIGINAL_EXIT_POSITION_IDENTITY")


@dataclass(frozen=True)
class ExitObligation:
    intent_id: str
    position_id: str
    contract: str
    action: Literal["REDUCE", "CLEAR"]
    quantity: int
    remaining: int
    confirmed_at: datetime
    reasons: tuple[str, ...]
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class ExitResult:
    state: ExitState
    status: Literal["NEW_INTENT", "KEEP_PENDING", "WAIT_EVIDENCE", "NO_ACTION", "IGNORED"]
    reasons: tuple[str, ...] = ()
    intent: ExitObligation | None = None


def change_basis(state: ExitState, frequency: str, since: datetime) -> ExitState:
    """Accept the holding component's verified handover while preserving unpaid work."""
    if since < state.basis_since or state.last_confirmed_at and since < state.last_confirmed_at:
        raise ValueError("ORIGINAL_EXIT_BASIS_REGRESSION")
    return replace(
        state, basis_frequency=frequency, basis_since=since, episode_evidence_id=None,
        last_bar_end=None, last_confirmed_at=None, first_break_at=None, intervening_bars=0,
        consecutive_observations=True, reduced_once=False, reduced_again_on_previous_low=False,
    )


def record_exit_fill(state: ExitState, intent_id: str, quantity: int, fill_at: datetime) -> ExitState:
    """Update only an owned obligation after its actual simulated Fill is accepted."""
    pending = state.pending
    if (pending is None or pending.intent_id != intent_id or type(quantity) is not int
            or not 1 <= quantity <= pending.remaining or fill_at <= pending.confirmed_at):
        raise ValueError("ORIGINAL_EXIT_FILL_MISMATCH")
    remaining = pending.remaining - quantity
    reduction_completed = (
        state.rule_version == JM_15M_LONG_EXIT_V2 and not remaining and pending.action == "REDUCE"
    )
    return replace(state, pending=replace(pending, remaining=remaining) if remaining else None,
                   reduced_once=state.reduced_once or reduction_completed,
                   reduced_again_on_previous_low=state.reduced_again_on_previous_low or (
                       state.reduced_once and reduction_completed
                       and pending.reasons == ("JM_15M_FIRST_PREVIOUS_LOW",)
                       and JM_15M_LONG_EXIT_V2 in pending.evidence_ids
                   ))


def _proposal(state, observation, action, quantity, reasons, evidence_ids, *, rule_version=EXIT_VERSION):
    pending = state.pending
    if pending is not None and (pending.action == "CLEAR" or action == "REDUCE"):
        return ExitResult(state, "KEEP_PENDING", reasons)
    identity = state.position_id if rule_version == EXIT_VERSION else f"{state.position_id}:{rule_version}"
    if rule_version != EXIT_VERSION:
        evidence_ids = (rule_version, *evidence_ids)
    intent = ExitObligation(
        f"{identity}:{action}:{observation.bar_end.isoformat()}", state.position_id,
        state.contract, action, quantity, quantity, observation.confirmed_at, reasons, evidence_ids,
    )
    return ExitResult(replace(state, pending=intent), "NEW_INTENT", reasons, intent)


def _second_previous_low(state, observation, quantity, *, rule_version=EXIT_VERSION):
    return _proposal(state, observation, "CLEAR", quantity, ("O3_SECOND_PREVIOUS_LOW",),
                     ("O3-13", "O3-14", "O3-15", state.episode_evidence_id), rule_version=rule_version)


def _evaluate_jm_15m_long(state, observation, quantity, unresolved):
    has_previous = observation.previous_bar_end is not None and observation.previous_low is not None
    if not has_previous:
        state = replace(state, consecutive_observations=False)
    previous_low_broken = has_previous and observation.close < observation.previous_low
    ema_broken = observation.ema21 is not None and observation.close < observation.ema21
    if has_previous and not previous_low_broken and state.first_break_at is not None:
        state = replace(state, intervening_bars=state.intervening_bars + 1)
    reduced_episode = state.reduced_once and (quantity == 3 or quantity == 2 and state.reduced_again_on_previous_low)
    opening_episode = quantity == 4 and not state.reduced_once and state.first_break_at is None
    calibrated_episode = state.episode_evidence_id and (opening_episode or reduced_episode)
    if (not state.pending and calibrated_episode and ema_broken and
            (reduced_episode or previous_low_broken and state.consecutive_observations)):
        reasons = ("ACTIVE_BASIS_EMA21",)
        if previous_low_broken:
            reasons += ("ACTIVE_BASIS_PREVIOUS_LOW",)
        return _proposal(state, observation, "CLEAR", quantity, reasons, (state.episode_evidence_id,),
                         rule_version=JM_15M_LONG_EXIT_V2)
    if (previous_low_broken and state.episode_evidence_id and state.consecutive_observations
            and state.first_break_at is not None and state.intervening_bars in (0, 3)):
        return _second_previous_low(state, observation, quantity, rule_version=JM_15M_LONG_EXIT_V2)
    if state.pending:
        return ExitResult(state, "KEEP_PENDING", state.pending.reasons)
    if observation.ema21 is None:
        return ExitResult(state, "WAIT_EVIDENCE", unresolved + ("ACTIVE_BASIS_EMA21_MISSING",))
    if not (previous_low_broken or ema_broken):
        if not has_previous:
            unresolved += ("PREVIOUS_COMPLETED_BAR_MISSING",)
        return ExitResult(state, "WAIT_EVIDENCE", unresolved) if unresolved else ExitResult(state, "NO_ACTION")
    if not calibrated_episode:
        return ExitResult(state, "WAIT_EVIDENCE", unresolved + ("JM_15M_EXIT_EPISODE_UNPROVEN",))
    if ema_broken:
        return ExitResult(state, "WAIT_EVIDENCE", unresolved + ("JM_15M_EMA_EXIT_CONTEXT_UNPROVEN",))
    if not state.consecutive_observations:
        unresolved += ("SHORT_COUNT_OR_SEQUENCE_UNPROVEN",)
    if state.first_break_at is not None:
        unresolved += ("JM_15M_SUBSEQUENT_PREVIOUS_LOW_UNCONFIRMED",)
    if observation.close == observation.ema21:
        unresolved += ("JM_15M_FIRST_PREVIOUS_LOW_AT_EMA_UNCONFIRMED",)
    if unresolved:
        return ExitResult(state, "WAIT_EVIDENCE", unresolved)
    return _proposal(
        replace(state, first_break_at=observation.bar_end), observation, "REDUCE", 1,
        ("JM_15M_FIRST_PREVIOUS_LOW",), (state.episode_evidence_id,), rule_version=JM_15M_LONG_EXIT_V2,
    )


def evaluate_exit(state: ExitState, observation: ExitObservation, *, quantity: int) -> ExitResult:
    """Evaluate completed observations on the active holding basis; no execution occurs here."""
    if type(quantity) is not int or quantity < 0 or state.pending and state.pending.remaining > quantity:
        raise ValueError("ORIGINAL_EXIT_QUANTITY")
    if (observation.product, observation.contract) != (state.product, state.contract):
        raise ValueError("ORIGINAL_EXIT_PHYSICAL_MISMATCH")
    if quantity == 0:
        return ExitResult(state, "IGNORED", ("FLAT",))
    if observation.frequency != state.basis_frequency or observation.bar_end <= state.basis_since:
        return ExitResult(state, "IGNORED", ("INACTIVE_HOLDING_BASIS",))
    if state.last_bar_end is not None and observation.bar_end <= state.last_bar_end:
        same = observation.bar_end == state.last_bar_end
        return ExitResult(state, "IGNORED", ("REPEATED_OBSERVATION" if same else "LATE_OBSERVATION",))
    if state.last_confirmed_at is not None and observation.confirmed_at < state.last_confirmed_at:
        return ExitResult(state, "IGNORED", ("LATE_CONFIRMATION",))
    new_jm_15m = state.rule_version == JM_15M_LONG_EXIT_V2 and observation.frequency == "15m"
    continuous = state.consecutive_observations and (
        state.last_bar_end is None or observation.previous_bar_end == state.last_bar_end
    )
    if new_jm_15m and state.last_bar_end is None:
        continuous = (continuous and observation.previous_bar_end is not None
                      and observation.previous_bar_end <= state.basis_since)
    state = replace(state, last_bar_end=observation.bar_end, last_confirmed_at=observation.confirmed_at,
                    consecutive_observations=continuous)
    if state.product.lower() != "jm" or state.side != "LONG":
        return ExitResult(state, "WAIT_EVIDENCE", ("PRODUCT_OR_DIRECTION_NOT_CONFIRMED",))

    if (observation.range_broken is True or observation.divergence is True
            or observation.raw_macd_cross):
        unresolved = ("RANGE_OR_MACD_ACTION_UNCONFIRMED",)
    else:
        unresolved = ()
    if new_jm_15m:
        return _evaluate_jm_15m_long(state, observation, quantity, unresolved)
    if observation.ema21 is not None and observation.close < observation.ema21:
        if observation.frequency == "1d" or observation.ema_close_evidence_id:
            evidence = ("O1", "O3-13") if observation.frequency == "1d" else (
                "O1", observation.ema_close_evidence_id,
            )
            return _proposal(state, observation, "CLEAR", quantity,
                             ("ACTIVE_BASIS_EMA21",), evidence)
        unresolved += ("EMA_ACTION_FOR_BASIS_UNCONFIRMED",)

    if observation.frequency not in SHORT_FREQUENCIES and observation.previous_low is not None:
        if observation.close < observation.previous_low:
            unresolved += ("PREVIOUS_LOW_ACTION_FOR_BASIS_UNCONFIRMED",)
    if observation.frequency in SHORT_FREQUENCIES:
        if observation.previous_low is None or observation.previous_bar_end is None:
            unresolved += ("PREVIOUS_COMPLETED_BAR_MISSING",)
            state = replace(state, consecutive_observations=False)
        elif observation.close < observation.previous_low:
            if not state.episode_evidence_id or not continuous:
                unresolved += ("SHORT_COUNT_OR_SEQUENCE_UNPROVEN",)
            elif state.first_break_at is None:
                state = replace(state, first_break_at=observation.bar_end)
                if observation.frequency == "15m" and observation.case_reduce_evidence_id and not unresolved:
                    return _proposal(state, observation, "REDUCE", 1, ("C01_FIRST_PREVIOUS_LOW",),
                                     ("C01-07", "O6-25", observation.case_reduce_evidence_id))
                unresolved += ("FIRST_BREAK_REDUCTION_SCOPE_UNCONFIRMED",)
            elif state.intervening_bars in (0, 3):
                return _second_previous_low(state, observation, quantity)
            else:
                unresolved += ("O3_INTERVENING_COUNT_UNCONFIRMED",)
        elif state.first_break_at is not None:
            state = replace(state, intervening_bars=state.intervening_bars + 1)
    if unresolved:
        return ExitResult(state, "WAIT_EVIDENCE", unresolved)
    return ExitResult(state, "KEEP_PENDING" if state.pending else "NO_ACTION")

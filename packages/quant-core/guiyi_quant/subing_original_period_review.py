"""Evidence-scoped Original period comparisons for offline entry reviews."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .subing_original.decision import DecisionState
from .subing_original.exits import ExitObligation
from .subing_original.holding import PERIODS


Side = Literal["LONG", "SHORT"]
Scope = Literal["UNSPECIFIED", "COURSE_5M_15M_RESONANCE", "JM_15M_LONG_SINGLE_POSITION"]
POLICY = "subing_original_period_review_v1"


@dataclass(frozen=True)
class PeriodFact:
    product: str
    contract: str
    frequency: str
    bar_end: datetime
    confirmed_at: datetime
    source_identity: str
    side: Side | None
    role: Literal["REVIEWED_DIRECTION", "EMA_SIDE", "INDEPENDENT_ENTRY", "EXIT_ONLY"]
    completed: bool = True


@dataclass(frozen=True)
class PeriodReview:
    status: str
    reasons: tuple[str, ...]
    source_evidence: tuple[str, ...] = ()
    entry_for_review: PeriodFact | None = None
    exit_obligation: ExitObligation | None = None


def _aware(at: datetime) -> bool:
    return isinstance(at, datetime) and at.utcoffset() is not None


def _visible_facts(state: DecisionState, facts: tuple[PeriodFact, ...], as_of: datetime) -> tuple[PeriodFact, ...]:
    slots: dict[tuple, PeriodFact] = {}
    for fact in facts:
        if (
            (fact.product, fact.contract) != (state.product, state.contract)
            or not _aware(fact.bar_end) or not _aware(fact.confirmed_at) or fact.bar_end > fact.confirmed_at
            or not fact.source_identity.strip() or fact.frequency not in PERIODS
            or fact.role not in ("REVIEWED_DIRECTION", "EMA_SIDE", "INDEPENDENT_ENTRY", "EXIT_ONLY")
            or fact.side not in ("LONG", "SHORT", None)
            or fact.side is None and fact.role in ("INDEPENDENT_ENTRY", "EXIT_ONLY")
            or type(fact.completed) is not bool
        ):
            raise ValueError("ORIGINAL_PERIOD_REVIEW_FACT_IDENTITY")
        if not fact.completed or fact.confirmed_at > as_of:
            continue
        key = (fact.frequency, fact.bar_end, fact.role)
        prior = slots.get(key)
        if prior is not None and prior.side != fact.side:
            raise ValueError("ORIGINAL_PERIOD_REVIEW_FACT_CONFLICT")
        if prior is None or (fact.confirmed_at, fact.source_identity) < (prior.confirmed_at, prior.source_identity):
            slots[key] = fact
    return tuple(sorted(slots.values(), key=lambda f: (f.confirmed_at, f.bar_end, f.frequency, f.role)))


def _course_pair(entries: tuple[PeriodFact, ...], facts: tuple[PeriodFact, ...]) -> PeriodReview | None:
    """Compare a concurrent completed 5m/15m pair known at the current entry check."""
    signal = min(entries, key=lambda entry: (entry.bar_end, entry.confirmed_at))
    by_frequency = {
        fact.frequency: fact for fact in facts
        if fact.role == "REVIEWED_DIRECTION" and fact.frequency in ("5m", "15m")
        and fact.bar_end == signal.bar_end and fact.confirmed_at <= signal.confirmed_at
    }
    if len(by_frequency) != 2 or any(f.side is None for f in by_frequency.values()):
        return PeriodReview("WAIT_EVIDENCE", ("COURSE_5M_15M_DIRECTIONS_UNPROVEN",), ("C003_R03",))
    if by_frequency["5m"].side != by_frequency["15m"].side:
        return PeriodReview("NO_NEW_ENTRY", ("COURSE_5M_15M_DIRECTIONS_CONFLICT",), ("C003_R03",))
    if any(entry.side != by_frequency["5m"].side for entry in entries):
        return PeriodReview("NO_NEW_ENTRY", ("COURSE_ENTRY_SIDE_OUTSIDE_RESONANCE",), ("C003_R03",))
    return None


def _backgrounds(facts: tuple[PeriodFact, ...], signal: PeriodFact) -> tuple[str, ...]:
    """A higher completed bar must be available before the entry signal bar closes."""
    higher = PERIODS[PERIODS.index(signal.frequency) + 1:]
    latest = {}
    same_endpoint = False
    for fact in facts:
        if fact.role not in ("EMA_SIDE", "REVIEWED_DIRECTION") or fact.frequency not in higher:
            continue
        if fact.confirmed_at >= signal.bar_end:
            same_endpoint |= fact.bar_end == signal.bar_end
            continue
        key = (fact.frequency, fact.role)
        if key not in latest or latest[key].bar_end < fact.bar_end:
            latest[key] = fact
    reasons = []
    if any(f.side is not None and f.side != signal.side for f in latest.values()):
        reasons.append("HIGHER_PERIOD_DIRECTION_OR_PRICE_SIDE_DIFFERS_NO_UNIFIED_RULE")
    if set(higher) - {frequency for frequency, _ in latest}:
        reasons.append("HIGHER_PERIOD_BACKGROUND_MISSING_OR_NOT_PRIOR")
    if same_endpoint:
        reasons.append("SAME_ENDPOINT_HIGHER_PERIOD_NOT_PRIOR_BACKGROUND")
    return tuple(reasons)


def evaluate_period_entry(
    state: DecisionState, facts: tuple[PeriodFact, ...], *, as_of: datetime, scope: Scope = "UNSPECIFIED",
) -> PeriodReview:
    """Review one contract's completed evidence with the supplied strategy cursor.

    At cold start only an entry confirmed at this evaluation clock is current.
    The classroom adapter covers the concurrent 5m/15m case; other alignments remain unproven.
    """
    if (
        not _aware(as_of) or state.as_of is not None and as_of < state.as_of
        or scope not in ("UNSPECIFIED", "COURSE_5M_15M_RESONANCE", "JM_15M_LONG_SINGLE_POSITION")
        or scope == "JM_15M_LONG_SINGLE_POSITION" and state.product != "jm"
    ):
        raise ValueError("ORIGINAL_PERIOD_REVIEW_SCOPE_OR_CLOCK")
    held = state.exit_state
    pending = held.pending if held is not None else None
    if pending is not None:
        if (
            (pending.position_id, pending.contract) != (held.position_id, state.contract)
            or not _aware(pending.confirmed_at) or pending.confirmed_at > as_of
            or not 0 < pending.remaining <= min(state.quantity, pending.quantity)
        ):
            raise ValueError("ORIGINAL_PERIOD_REVIEW_EXIT_IDENTITY")
        return PeriodReview("EXIT_FIRST", ("PRESERVE_RECORDED_EXIT_OBLIGATION",), pending.evidence_ids,
                            exit_obligation=pending)
    if state.pending_entry is not None:
        order = state.pending_entry
        if (
            (order.product, order.contract) != (state.product, state.contract)
            or not _aware(order.confirmed_at) or order.confirmed_at > as_of
        ):
            raise ValueError("ORIGINAL_PERIOD_REVIEW_OPEN_IDENTITY")
        return PeriodReview("ENTRY_PENDING", ("NO_SECOND_OPEN_WHILE_AWAITING_FILL",))

    visible = _visible_facts(state, facts, as_of)
    current = tuple(f for f in visible if (
        f.confirmed_at == as_of if state.as_of is None else f.confirmed_at > state.as_of
    ))
    entries = tuple(f for f in current if f.role == "INDEPENDENT_ENTRY")
    if not entries:
        if any(f.role == "EXIT_ONLY" for f in current):
            return PeriodReview("NO_NEW_ENTRY", ("PROTECTION_IS_NOT_AN_INDEPENDENT_REVERSAL_ENTRY",),
                                ("C002_R04", "C010_R03", "C012_R05"))
        return PeriodReview("WAIT_EVIDENCE", ("CURRENT_INDEPENDENT_ENTRY_UNPROVEN",))

    if held is not None:
        if scope == "JM_15M_LONG_SINGLE_POSITION" and (state.period.entry_frequency, held.side) == ("15m", "LONG"):
            return PeriodReview("NO_NEW_ENTRY", ("O6_JM_NO_ADD_READD_OR_REVERSE_WHILE_HELD",), ("O6-24", "O6-25"))
        if any(entry.side != held.side for entry in entries):
            return PeriodReview("WAIT_EVIDENCE", ("OPPOSITE_ENTRY_WHILE_HELD_SEQUENCE_UNPROVEN",), ("C012_R05",))
        return PeriodReview("WAIT_EVIDENCE", ("SAME_SIDE_NEW_ENTRY_WHILE_HELD_ADD_POLICY_UNPROVEN",))

    if scope == "COURSE_5M_15M_RESONANCE":
        outcome = _course_pair(entries, visible)
        if outcome is not None:
            return outcome
    if len(entries) > 1:
        if len({entry.side for entry in entries}) > 1:
            reason = "COMPETING_OPPOSITE_ENTRIES_PRIORITY_UNCONFIRMED"
        else:
            reason = "SAME_SIDE_DISTINCT_ENTRIES_MERGE_OR_PRIORITY_UNCONFIRMED"
        return PeriodReview("WAIT_EVIDENCE", (reason,))
    entry, = entries
    if scope == "JM_15M_LONG_SINGLE_POSITION" and (entry.frequency, entry.side) != ("15m", "LONG"):
        return PeriodReview("WAIT_EVIDENCE", ("OUTSIDE_REVIEWED_JM_15M_LONG_ENTRY_SCOPE",), ("O6-24", "O6-25"))
    if scope == "COURSE_5M_15M_RESONANCE" and entry.frequency not in ("5m", "15m"):
        return PeriodReview("WAIT_EVIDENCE", ("OUTSIDE_REVIEWED_COURSE_ENTRY_PAIR",), ("C003_R03",))
    return PeriodReview("RECHECK_ENTRY", ("SINGLE_INDEPENDENT_ENTRY_EVIDENCE", *_backgrounds(visible, entry)),
                        ("C002_R01", "C012_R03"), entry_for_review=entry)

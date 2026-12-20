"""Answer-grounded offline entry screens for Original reviews 06 and 07."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from .subing_original_feature_review_v2 import ChartScope
from .subing_original_learned_entry import EntryFactors
from .subing_original_period16 import review_period_collision
from .subing_original_period_review import PeriodFact
from .subing_original_priority14 import PriorityCursor


POLICY = 'subing_original_entry22_owner_slope_screens_v2'
ANSWER_SHA256 = 'f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071'
CLARIFICATION_SHA256 = '067e76eb4f9fa9d51b848cc24d6b184e7a7cdff269ae8bb2255fe1f7a07b6a1e'
JM_LONG = ChartScope('jm', '15m', 'LONG')
PERIODS = frozenset({'15m', '30m', '60m', '1d'})
UPPERS = frozenset({'30m', '60m'})


@dataclass(frozen=True, slots=True)
class LongScreen22:
    status: str
    reasons: tuple[str, ...]
    slope: Decimal | None = None
    upper_slopes: tuple[tuple[str, Decimal], ...] = ()
    actual_volume: Decimal | None = None
    evaluated_volume: Decimal | None = None
    previous_volume: Decimal | None = None
    counterfactual: bool = False
    shrinkage_can_observe: bool = False
    intent: None = None


@dataclass(frozen=True, slots=True)
class UpperSlope22:
    bar: PeriodFact
    previous_bar_end: datetime
    previous_confirmed_at: datetime
    previous_source: str
    ema21: Decimal
    previous_ema21: Decimal


@dataclass(frozen=True, slots=True)
class PeriodScreen22:
    status: str
    reasons: tuple[str, ...]
    cursor: PriorityCursor
    raw_relation: str | None
    independent_relation: str | None
    quantity: int = 0
    managing_frequency: str | None = None
    intent: None = None


def _aware(at):
    return isinstance(at, datetime) and at.utcoffset() is not None


def _finite(value):
    return isinstance(value, Decimal) and value.is_finite()


def screen_jm_long(facts: EntryFactors, *, as_of: datetime, upper: tuple[UpperSlope22, ...] = (),
                   expected_prior: tuple[tuple[str, datetime], ...] = (),
                   hypothetical_volume: Decimal | None = None) -> LongScreen22:
    """Apply the new necessary conditions without treating observation as a required action.

    The caller supplies the prior endpoints from a verified session schedule.
    A different scope, missing bars, and unresolved original entry gates abstain.
    """
    cross = facts.cross
    if cross.scope != JM_LONG:
        return LongScreen22('WAIT_EVIDENCE', ('SCOPE_NOT_CONFIRMED_BY_REVIEW_06_07',))
    if (not all(map(_aware, (as_of, cross.bar_end, cross.confirmed_at)))
            or not cross.bar_end <= cross.confirmed_at <= as_of or not cross.contract
            or not cross.signal_source or not cross.previous_source or cross.signal_source == cross.previous_source):
        return LongScreen22('WAIT_EVIDENCE', ('COMPLETED_LOCAL_SOURCE_UNPROVEN',))
    expected = dict(expected_prior)
    if (len(expected) != len(expected_prior) or expected.keys() - UPPERS
            or any(not _aware(at) or at >= cross.bar_end for at in expected.values())):
        raise ValueError('ENTRY22_INVALID_PRIOR_SCHEDULE')
    visible = {}
    for point in upper:
        bar = point.bar
        if ((bar.product, bar.contract) != (cross.scope.product, cross.contract)
                or bar.frequency not in UPPERS or bar.role != 'EMA_SIDE'
                or bar.side not in ('LONG', 'SHORT', None) or bar.completed is not True
                or not bar.source_identity or not _aware(bar.confirmed_at) or not _aware(bar.bar_end)
                or bar.bar_end > bar.confirmed_at or not _aware(point.previous_bar_end) or not _aware(point.previous_confirmed_at)
                or not point.previous_bar_end <= point.previous_confirmed_at < bar.confirmed_at
                or point.previous_bar_end >= bar.bar_end or not point.previous_source
                or point.previous_source == bar.source_identity or not _finite(point.ema21) or not _finite(point.previous_ema21)):
            raise ValueError('ENTRY22_INVALID_UPPER_FACT')
        if bar.confirmed_at >= cross.bar_end or bar.bar_end != expected.get(bar.frequency):
            continue
        if bar.frequency in visible and visible[bar.frequency] != point:
            raise ValueError('ENTRY22_CONFLICTING_UPPER_FACT')
        visible[bar.frequency] = point
    slopes = tuple((freq, point.ema21 - point.previous_ema21) for freq, point in sorted(visible.items()))
    values = tuple(value for _, value in slopes)
    actual, prior, slope = facts.actual_volume, facts.previous_volume, facts.local_ema21_change
    volume = actual if hypothetical_volume is None else hypothetical_volume
    known_volume = all(_finite(v) and v > 0 for v in (actual, prior, volume))
    if hypothetical_volume is not None and (not _finite(hypothetical_volume) or hypothetical_volume <= 0):
        raise ValueError('ENTRY22_INVALID_HYPOTHETICAL_VOLUME')

    def result(status, *reasons):
        return LongScreen22(status, reasons, slope, slopes, actual, volume, prior,
                            hypothetical_volume is not None, status == 'WAIT_EVIDENCE' and known_volume and volume < prior)

    blocked = []
    if _finite(slope) and slope <= 0:
        blocked.append('J2_LOCAL_EMA21_MUST_RISE')
    if len(values) == 2 and values[0] * values[1] < 0:
        blocked.append('A16_STRICT_PRIOR_30M_AND_60M_SLOPES_OPPOSE')
    if blocked:
        return result('DO_NOT_OPEN', *blocked)
    missing = []
    if not _finite(slope):
        missing.append('LOCAL_EMA21_SLOPE_UNPROVEN')
    if len(values) != 2:
        missing.append('A16_STRICT_PRIOR_30M_AND_60M_SLOPES_UNPROVEN')
    elif all(value < 0 for value in values):
        missing.append('A16_BOTH_FALLING_ACTION_UNCONFIRMED')
    elif 0 in values:
        missing.append('A16_FLAT_UPPER_SLOPE_ACTION_UNCONFIRMED')
    if not known_volume:
        missing.append('VOLUME_COMPARISON_UNPROVEN')
    if known_volume and volume < prior:
        missing.append('A18_SHRINKAGE_PERMITS_OBSERVATION_WITHOUT_FORCING_IT')
    return result('WAIT_EVIDENCE', *missing, 'NEAR_ZERO_AND_FULL_ENTRY_QUALIFICATION_NOT_ESTABLISHED')


def review_period22(cursor, state, *, incoming, background, long_background: PeriodFact | None = None,
                    **clock_arguments) -> PeriodScreen22:
    """Resolve only a finalized same-endpoint cohort and the A17 daily-managed case.

    Independent entries come from the upstream evaluator. Raw MACD co-occurrence
    cannot turn into qualification. Later qualified endpoints do not add to a past cohort.
    """
    incoming = tuple(incoming)
    collision = review_period_collision(cursor, state, incoming=incoming, background=background, **clock_arguments)

    def result(status, reason, quantity=0, frequency=None):
        return PeriodScreen22(status, (reason,), collision.finalized.cursor, collision.cross_relation,
                              collision.independent_relation, quantity, frequency)

    if collision.finalized.status != 'REVIEWED':
        return result(collision.finalized.status, 'FINALIZED_ENDPOINT_REQUIRED_FOR_A17')
    if state.product != 'jm':
        return result('WAIT_EVIDENCE', 'A17_OTHER_PRODUCT_UNCONFIRMED')
    endpoint = clock_arguments['endpoint']
    if long_background is not None and (
        (long_background.product, long_background.contract, long_background.frequency, long_background.role,
         long_background.side) != (state.product, state.contract, '1d', 'REVIEWED_DIRECTION', 'LONG')
        or long_background.completed is not True or not long_background.source_identity
        or not _aware(long_background.bar_end) or not _aware(long_background.confirmed_at)
        or not long_background.bar_end <= long_background.confirmed_at < endpoint
    ):
        raise ValueError('ENTRY22_INVALID_LONG_BACKGROUND')
    entries = collision.independently_qualified
    crosses = collision.finalized.sequence.crosses
    if state.pending_entry is not None or state.exit_state is not None and state.exit_state.pending is not None:
        return result('KEEP_PENDING', 'A17_EXISTING_EXECUTION_OBLIGATION')
    if state.quantity:
        if state.exit_state.side != 'LONG' or state.period.active_frequency != '1d':
            return result('WAIT_EVIDENCE', 'A17_OUTSIDE_LONG_DAILY_MANAGEMENT_SCOPE')
        if collision.finalized.sequence.active_protection:
            return result('WAIT_EVIDENCE', 'A17_SIMULTANEOUS_ACTIVE_PROTECTION_PRIORITY_UNCONFIRMED', frequency='1d')
        if any(f.frequency == '1d' and f.side == 'SHORT' for f in crosses):
            if state.quantity == 1:
                return result('WAIT_EVIDENCE', 'A17_ONE_LOT_CLEAR_UNCONFIRMED', frequency='1d')
            return result('REDUCE_EXISTING', 'A17_DAILY_REVERSE_CROSS_WITH_EXISTING_POSITION', 1, '1d')
        if any(f.side == 'SHORT' for f in crosses):
            return result('WAIT_EVIDENCE', 'A17_LOWER_REVERSE_CROSS_BASIS_UNCONFIRMED', frequency='1d')
        return result('KEEP_POSITION', 'A17_EXISTING_POSITION_NO_NEW_ENTRY', frequency='1d')
    if any(f.side == 'SHORT' for f in crosses) or any(f.side == 'SHORT' for f in entries):
        if long_background is not None and any(f.frequency == '1d' and f.side == 'SHORT' for f in crosses):
            return result('KEEP_FLAT', 'A17_DAILY_REVERSE_DOES_NOT_OPEN_WITH_GIVEN_LONG_DIRECTION')
        return result('WAIT_EVIDENCE', 'A17_COMPETING_ENTRY_OR_UNPROVEN_REVERSAL_DIRECTION')
    if len(entries) == len(PERIODS) and {f.frequency for f in entries if f.side == 'LONG'} == PERIODS:
        return result('OPEN_ONCE', 'A17_FOUR_INDEPENDENT_SAME_SIDE_PERIODS', 4, '1d')
    return result('WAIT_EVIDENCE', 'A17_ALL_FOUR_INDEPENDENT_QUALIFICATIONS_REQUIRED')

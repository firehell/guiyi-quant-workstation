"""Course-source research facts and conditional short setup, without execution."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import re

from .indicators.subing_macd import cross_point
from .indicators.subing_ths import SubingThs15mKernel


@dataclass(frozen=True, slots=True)
class CompletedBar:
    bar_end: datetime
    confirmed_at: datetime
    trading_day: date
    close: Decimal
    volume: Decimal


@dataclass(frozen=True, slots=True)
class CourseFacts:
    product: str
    contract: str
    frequency: str
    source_identity: str
    bar: CompletedBar
    previous: CompletedBar
    sma10: Decimal
    sma21: Decimal
    ema21: float
    dif: float
    dea: float
    previous_dif: float
    previous_dea: float
    cross: str
    cross_height: float | None

    @property
    def volume_ratio(self) -> Decimal | None:
        return self.bar.volume / self.previous.volume if self.previous.volume > 0 else None


@dataclass(frozen=True, slots=True)
class CoursePremise:
    selected_short_direction: bool | None = None
    near_zero: bool | None = None
    material_volume: bool | None = None


@dataclass(frozen=True, slots=True)
class CourseDecision:
    status: str
    reason: str
    ma_context: str | None = None
    conditional_action: str | None = None
    unproven: tuple[str, ...] = ()


_SCOPES = {('jm', '5m'): '15m', ('sa', '5m'): '15m', ('jm', '15m'): '1d'}


def _aware(value: datetime | None) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def _physical(product: str, contract: str) -> bool:
    return (product in {'jm', 'sa'} and isinstance(contract, str)
            and re.fullmatch(rf'{product.upper()}\d{{2}}(?:0[1-9]|1[0-2])', contract, re.ASCII) is not None)


def market_facts(*, product: str, contract: str, frequency: str, source_identity: str,
                 bars: tuple[CompletedBar, ...], expected: tuple[tuple[datetime, date], ...],
                 as_of: datetime) -> CourseFacts:
    """Rebuild the cutoff-only series with a separately supplied exchange endpoint proof."""
    if not _physical(product, contract) or not source_identity.strip() or frequency not in {'5m', '15m', '1d'}:
        raise ValueError('SHORT_COURSE_IDENTITY')
    if (not _aware(as_of) or len(bars) < 35
            or tuple((bar.bar_end, bar.trading_day) for bar in bars) != expected
            or any(not _aware(bar.bar_end) or not _aware(bar.confirmed_at)
                   or not bar.bar_end <= bar.confirmed_at <= as_of
                   or not bar.close.is_finite() or not bar.volume.is_finite()
                   or bar.close <= 0 or bar.volume < 0 for bar in bars)
            or any(a.bar_end >= b.bar_end or a.confirmed_at >= b.confirmed_at or a.trading_day > b.trading_day
                   for a, b in zip(bars, bars[1:]))):
        raise ValueError('SHORT_COURSE_PREFIX_NOT_PROVEN')
    kernel = SubingThs15mKernel(frequency=frequency)
    state = kernel.initial_state()
    previous = current = None
    for bar in bars:
        previous = current
        state, current = kernel.step(state, float(bar.close), bar_end=bar.bar_end.isoformat())
    if (previous is None or current is None or previous.dif is None or previous.dea is None
            or current.dif is None or current.dea is None or current.ema21 is None):
        raise ValueError('SHORT_COURSE_INDICATORS_UNAVAILABLE')
    cross = cross_point((previous.dif, previous.dea), current.dif, current.dea)
    sma10 = sum(bar.close for bar in bars[-10:]) / 10
    sma21 = sum(bar.close for bar in bars[-21:]) / 21
    return CourseFacts(product, contract, frequency, source_identity, bars[-1], bars[-2], sma10, sma21,
                       current.ema21, current.dif, current.dea, previous.dif, previous.dea, cross.cross, cross.height)


def evaluate_course_short(current: CourseFacts, higher: CourseFacts | None, *, as_of: datetime,
                          expected_higher_end: datetime | None,
                          premise: CoursePremise = CoursePremise()) -> CourseDecision:
    """Evaluate only the scoped course setup. Given chart premises permit a conditional action."""
    scope = (current.product, current.frequency)
    if scope not in _SCOPES:
        return CourseDecision('WAIT_EVIDENCE', 'COURSE_SCOPE_UNPROVEN')
    if (not _aware(as_of) or not _aware(current.bar.confirmed_at)
            or not _aware(current.bar.bar_end) or not current.bar.bar_end <= current.bar.confirmed_at <= as_of):
        return CourseDecision('WAIT_EVIDENCE', 'CURRENT_NOT_CONFIRMED')
    if (higher is None or not _aware(expected_higher_end)
            or (higher.product, higher.contract, higher.frequency) != (current.product, current.contract, _SCOPES[scope])
            or higher.bar.bar_end != expected_higher_end or not _aware(higher.bar.confirmed_at)
            or not higher.bar.bar_end <= higher.bar.confirmed_at < current.bar.bar_end
            or higher.frequency == '1d' and higher.bar.trading_day >= current.bar.trading_day):
        return CourseDecision('WAIT_EVIDENCE', 'STRICT_BEFORE_SAME_CONTRACT_CONTEXT_UNPROVEN')

    local_below = current.bar.close < current.sma21
    higher_below = higher.bar.close < higher.sma21
    if local_below and higher_below:
        context = 'BOTH_BELOW_SMA21'
    elif current.bar.close > current.sma21 and higher.bar.close > higher.sma21:
        context = 'BOTH_ABOVE_SMA21'
    else:
        context = 'MIXED_OR_AT_SMA21'

    if scope != ('jm', '5m'):
        return CourseDecision('WAIT_EVIDENCE', 'COURSE_CONTEXT_ONLY', context)
    if current.cross in {'NONE', 'GOLDEN'} or not local_below:
        return CourseDecision('DO_NOT_OPEN_THIS_SETUP', 'NEW_DEATH_CROSS_AND_BELOW_SMA21_REQUIRED', context)
    if current.cross != 'DEATH' or current.cross_height is None or current.volume_ratio is None or current.bar.volume <= 0:
        return CourseDecision('WAIT_EVIDENCE', 'CROSS_OR_ACTUAL_VOLUME_UNPROVEN', context)

    given = (('SELECTED_SHORT_DIRECTION', premise.selected_short_direction), ('NEAR_ZERO', premise.near_zero),
             ('MATERIAL_VOLUME', premise.material_volume))
    unresolved = tuple(name for name, verdict in given if verdict is not True and verdict is not False)
    if unresolved:
        return CourseDecision('WAIT_EVIDENCE', 'COURSE_PREMISES_UNPROVEN', context, unproven=unresolved)
    if not premise.selected_short_direction or not premise.near_zero:
        return CourseDecision('CONDITIONAL', 'GIVEN_PREMISES', context, 'DO_NOT_OPEN_THIS_SETUP')
    if not premise.material_volume:
        return CourseDecision('WAIT_EVIDENCE', 'ACTION_WITHOUT_MATERIAL_VOLUME_UNPROVEN', context,
                              unproven=('ACTION_WITHOUT_MATERIAL_VOLUME',))
    if current.bar.volume <= current.previous.volume:
        return CourseDecision('WAIT_EVIDENCE', 'ACTUAL_VOLUME_DOES_NOT_EXPAND_VS_PREVIOUS', context,
                              unproven=('MATERIAL_VOLUME_BASELINE',))
    return CourseDecision('CONDITIONAL', 'GIVEN_PREMISES', context, 'OPEN_SHORT')

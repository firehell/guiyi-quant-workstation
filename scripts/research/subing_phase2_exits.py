"""Offline research exits over confirmed facts and positions owned by the simulator."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from guiyi_quant.compute.price_action import strict_pivot

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Set

    from scripts.research.subing_phase2_signals import FactorFrame


EXIT_POLICY = 'subing_phase2_four_exits_v1'
REDUCTION_POLICY = 'half_current_floor_keep_one_v1'
RULES = ('EMA', 'PREVIOUS_BAR', 'CONFIRMED_RANGE', 'MACD')
ALL_RULES = frozenset(RULES)
BASELINE_RULES = frozenset({'EMA'})
_LIVE_BOX_PHASES = frozenset({'RANGE_ACTIVE', 'RANGE_EXPANDING', 'BOUNDARY_TEST', 'BREAK_PENDING', 'BREAK_FAILED'})


@dataclass(frozen=True)
class Pivot:
    at: datetime
    price: Decimal
    dif: Decimal | None


@dataclass(frozen=True)
class Divergence:
    side: str
    first: Pivot
    second: Pivot
    confirmed_at: datetime


@dataclass(frozen=True)
class ExitFrame:
    contract: str
    bar_end: datetime
    confirmed_at: datetime
    close: Decimal
    ema21: Decimal | None = None
    previous_high: Decimal | None = None
    previous_low: Decimal | None = None
    range_high: Decimal | None = None
    range_low: Decimal | None = None
    range_known_at: datetime | None = None
    macd_cross: str | None = None
    crossing_height: Decimal | None = None
    macd_divergence: Divergence | None = None
    hard_risk_reason: str | None = None


@dataclass(frozen=True)
class ExitPosition:
    position_id: str
    contract: str
    side: str
    quantity: int
    opened_at: datetime


@dataclass(frozen=True)
class ExitIntent:
    intent_id: str
    position_id: str
    contract: str
    side: str
    bar_end: datetime
    at: datetime
    action: str
    quantity: int
    reason: str
    triggers: tuple[str, ...]
    supersedes_intent_id: str | None = None


def exit_comparison_profiles() -> dict[str, frozenset[str]]:
    return {
        'HARD_ONLY': frozenset(),
        'ALL_RULES': ALL_RULES,
        **{f'ONLY_{rule}': frozenset({rule}) for rule in RULES},
        **{f'WITHOUT_{rule}': ALL_RULES - {rule} for rule in RULES},
    }


def _aware(value: datetime) -> bool:
    return value.utcoffset() is not None


def _positive(value: Decimal | None) -> bool:
    return value is not None and value.is_finite() and value > 0


def _price_break(close: Decimal, level: Decimal | None, *, long: bool) -> bool:
    return _positive(level) and (close < level if long else close > level)


def legacy_extreme_cross(frame: ExitFrame, side: str) -> bool:
    """Display the original absolute geometric comparison separately from G."""
    h = frame.crossing_height
    return h is not None and h.is_finite() and (
        (side == 'LONG' and frame.macd_cross == 'DEATH' and h > 17)
        or (side == 'SHORT' and frame.macd_cross == 'GOLDEN' and h < -17)
    )


def choose_exit(frame: ExitFrame, position: ExitPosition, *, enabled: 'Set[str]' = ALL_RULES,
                pending: ExitIntent | None = None) -> ExitIntent | None:
    """Evaluate at known time. Only the simulator may apply confirmed fills."""
    if frame.contract != position.contract:
        raise ValueError('EXIT_CONTRACT_MISMATCH')
    if (position.side not in {'LONG', 'SHORT'} or type(position.quantity) is not int
            or position.quantity <= 0 or not position.position_id or not _positive(frame.close)):
        raise ValueError('EXIT_INPUT_INVALID')
    if (not all(map(_aware, (position.opened_at, frame.bar_end, frame.confirmed_at)))
            or frame.confirmed_at < frame.bar_end):
        raise ValueError('EXIT_TIME_INVALID')
    if not enabled <= ALL_RULES:
        raise ValueError('EXIT_RULE_UNKNOWN')
    if pending is not None and ((pending.position_id, pending.contract, pending.side)
                                != (position.position_id, position.contract, position.side)
                                or pending.at > frame.confirmed_at):
        raise ValueError('EXIT_PENDING_MISMATCH')
    # A delayed completed candle from before the confirmed opening is ineligible.
    if frame.bar_end <= position.opened_at:
        return None

    long = position.side == 'LONG'
    full, reduced = [], []
    if frame.hard_risk_reason:
        full.append(frame.hard_risk_reason)
    if 'EMA' in enabled and _price_break(frame.close, frame.ema21, long=long):
        full.append('EMA')
    if ('CONFIRMED_RANGE' in enabled and frame.range_known_at is not None
            and _aware(frame.range_known_at) and frame.range_known_at <= frame.bar_end
            and frame.range_known_at < frame.confirmed_at
            and _positive(frame.range_low) and _positive(frame.range_high)
            and frame.range_low < frame.range_high
            and _price_break(frame.close, frame.range_low if long else frame.range_high, long=long)):
        full.append('CONFIRMED_RANGE')
    if 'PREVIOUS_BAR' in enabled and _price_break(
            frame.close, frame.previous_low if long else frame.previous_high, long=long):
        reduced.append('PREVIOUS_BAR')
    if 'MACD' in enabled:
        divergence = frame.macd_divergence
        expected = 'BEARISH' if long else 'BULLISH'
        if divergence is not None and divergence.side == expected and divergence.confirmed_at == frame.confirmed_at:
            reduced.append(f'MACD_{expected}_DIVERGENCE')
        cross, height = frame.macd_cross, frame.crossing_height
        if height is not None and height.is_finite() and ((long and cross == 'DEATH' and height > 0)
                                                        or (not long and cross == 'GOLDEN' and height < 0)):
            reduced.append('MACD_REVERSE_CROSS')
    if not full and (not reduced or position.quantity == 1):
        return None
    if pending is not None and (pending.action == 'CLEAR' or not full):
        return None

    action = 'CLEAR' if full else 'REDUCE'
    quantity = position.quantity if full else position.quantity // 2
    triggers = tuple(dict.fromkeys(full + reduced))
    return ExitIntent(
        intent_id=f'{position.position_id}:{frame.confirmed_at.isoformat()}:{action}',
        position_id=position.position_id,
        contract=position.contract,
        side=position.side,
        bar_end=frame.bar_end,
        at=frame.confirmed_at,
        action=action,
        quantity=quantity,
        reason=triggers[0],
        triggers=triggers,
        supersedes_intent_id=pending.intent_id if pending is not None else None,
    )


def _detect_divergence(history: deque, previous: dict[str, Pivot]) -> Divergence | None:
    if len(history) < 5:
        return None
    first, second, center, fourth, latest = history
    high = strict_pivot(center.high, (first.high, second.high), (fourth.high, latest.high), high=True)
    low = strict_pivot(center.low, (first.low, second.low), (fourth.low, latest.low), high=False)
    # OHLC does not resolve intrabar ordering when a candle is both pivots.
    if high == low:
        return None
    key = 'BEARISH' if high else 'BULLISH'
    dif = Decimal(str(center.dif)) if center.dif is not None else None
    pivot = Pivot(center.bar_end, center.high if high else center.low, dif)
    prior = previous.get(key)
    previous[key] = pivot
    if (prior is None or pivot.dif is None or prior.dif is None
            or not (pivot.dif.is_finite() and prior.dif.is_finite())):
        return None
    if high and pivot.price > prior.price and 0 < pivot.dif < prior.dif:
        return Divergence(key, prior, pivot, latest.confirmed_at)
    if low and pivot.price < prior.price and prior.dif < pivot.dif < 0:
        return Divergence(key, prior, pivot, latest.confirmed_at)
    return None


def exit_frames(factor_frames: 'Iterable[FactorFrame]') -> 'Iterator[ExitFrame]':
    """Build causal facts in supplied order inside each verified physical segment."""
    history: deque = deque(maxlen=5)
    pivots: dict[str, Pivot] = {}
    last_identity = None
    for frame in factor_frames:
        identity = (frame.product, frame.contract, frame.segment_id, frame.frequency)
        if identity != last_identity:
            history.clear()
            pivots.clear()
            last_identity = identity
        prior = history[-1] if history else None
        if (not _aware(frame.bar_end) or not _aware(frame.confirmed_at) or frame.confirmed_at < frame.bar_end
                or (prior is not None and (frame.bar_end <= prior.bar_end or frame.confirmed_at <= prior.confirmed_at))):
            raise ValueError('EXIT_FACTOR_ORDER_INVALID')
        history.append(frame)
        prior_known = prior is not None and prior.confirmed_at <= frame.bar_end
        prior_box = prior if prior_known and prior.range_phase in _LIVE_BOX_PHASES else None
        yield ExitFrame(
            contract=frame.contract,
            bar_end=frame.bar_end,
            confirmed_at=frame.confirmed_at,
            close=frame.close,
            ema21=frame.ema21,
            previous_high=frame.previous_high if prior_known else None,
            previous_low=frame.previous_low if prior_known else None,
            range_high=prior_box.range_upper if prior_box is not None else None,
            range_low=prior_box.range_lower if prior_box is not None else None,
            range_known_at=prior_box.confirmed_at if prior_box is not None else None,
            macd_cross=frame.cross,
            crossing_height=frame.crossing_height,
            macd_divergence=_detect_divergence(history, pivots),
        )

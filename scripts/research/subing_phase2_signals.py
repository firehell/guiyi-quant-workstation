"""Offline SuBing factor observations and entry variants for the first historical fold."""
from __future__ import annotations

from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from app.market_data.domain import CanonicalBar
from guiyi_quant.indicators import macd, subing_macd, subing_range, subing_trend, subing_volume
from scripts.research.subing_jm_zero_axis import fit_threshold


VERSION = 'subing_phase2_entry_factors_v1'
FREQUENCIES = ('30m', '60m', '1d')
HIGHER = {'30m': ('60m', '1d'), '60m': ('1d',), '1d': ()}
SCALES = {'RAW_Q25': 'height', 'ATR_Q25': 'height_atr', 'FIXED_4': 'legacy_inside'}
VARIANTS = ('A', *(f'{factor}_{scale}' for factor in 'BCDEFG' for scale in SCALES))
RANGE_PROFILE = 'bounded_confirmed'


@dataclass(frozen=True, slots=True)
class SourceBlock:
    product: str
    contract: str
    frequency: str
    segment_id: str
    owned_since: date
    owned_through: date
    bars: tuple[CanonicalBar, ...]
    quality_breaks: tuple[datetime, ...] = ()


@dataclass(frozen=True, slots=True)
class FactorFrame:
    product: str
    contract: str
    segment_id: str
    frequency: str
    trading_day: date
    bar_end: datetime
    confirmed_at: datetime
    owned: bool
    bar_index: int | None
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    previous_high: Decimal | None
    previous_low: Decimal | None
    ema21: Decimal | None
    atr14: Decimal | None
    trend_angle: float | None
    trend_direction: str
    dif: float | None
    dea: float | None
    histogram: float | None
    cross: str
    crossing_height: Decimal | None
    legacy_inside: bool | None
    volume_effective: bool | None
    volume_ratio: Decimal | None
    volume_tier: str | None
    range_regime: str
    range_phase: str
    range_lower: Decimal | None
    range_upper: Decimal | None
    range_confirmed_at: datetime | None


@dataclass(frozen=True, slots=True)
class Decision:
    status: str
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class SignalEvent:
    event_id: str
    product: str
    contract: str
    segment_id: str
    frequency: str
    trading_day: date
    observed_at: datetime
    side: str
    confirmed_close: Decimal
    bar_index: int
    factor_frame: FactorFrame
    higher_context: tuple[FactorFrame, ...]
    decisions: Mapping[str, Decision]


def _higher_macd_state(contract: str, frequency: str) -> subing_macd.CrossState:
    return subing_macd.CrossState((contract, frequency), macd.initial_macd_state(
        12, 26, 9, ema_seed_policy='sma_window', histogram_scale=2,
    ))


def _step_higher_macd(state: subing_macd.CrossState, bar: CanonicalBar):
    new_macd, (dif, dea, histogram) = macd.step_macd(state.macd, float(bar.close), bar_end=bar.bar_end.isoformat())
    if not all(p.ready and p.valid and p.value is not None for p in (dif, dea, histogram)):
        return subing_macd.CrossState(state.identity, new_macd, None, bar.bar_end), subing_macd.CrossPoint(dif=dif.value, dea=dea.value)
    point = subing_macd.cross_point(state.previous, dif.value, dea.value)
    return (subing_macd.CrossState(state.identity, new_macd, (dif.value, dea.value), bar.bar_end),
            replace(point, histogram=histogram.value))


def _initial_factors(contract, frequency):
    return (
        subing_trend.initial_state(contract, frequency),
        subing_macd.initial_state(contract, frequency) if frequency == '30m' else _higher_macd_state(contract, frequency),
        subing_volume.VolumeState((contract, frequency)) if frequency == '60m' else subing_volume.initial_state(contract, frequency),
        subing_range.initial_state(contract, frequency, profile=RANGE_PROFILE),
    )


def observe_segment(source: SourceBlock) -> tuple[FactorFrame, ...]:
    """Return all frames in one continuous physical history, marking owned evaluation bars.

    The caller proves completed prices and endpoints. A known pre-owner D1 quality
    interruption starts a new state. The historical clock uses completed endpoints.
    """
    contract, frequency = source.contract, source.frequency
    bars = source.bars
    if (frequency not in FREQUENCIES or not bars or source.owned_since > source.owned_through
            or any(bar.trading_day > source.owned_through for bar in bars)
            or any(a.bar_end >= b.bar_end or a.trading_day > b.trading_day for a, b in zip(bars, bars[1:]))
            or any(bar.low <= 0 or bar.open <= 0 for bar in bars)):
        raise ValueError('PHYSICAL_FACTOR_PREFIX_INVALID')
    first_owned = next((bar for bar in bars if bar.trading_day >= source.owned_since), None)
    if first_owned is None or (source.quality_breaks and max(source.quality_breaks) >= first_owned.bar_end):
        raise ValueError('OWNED_FACTOR_PREFIX_INVALID')
    immediately_after = max(source.quality_breaks, default=None)
    trend_state, cross_state, volume_state, range_state = _initial_factors(contract, frequency)
    previous, owned_index = None, 0
    frames = []
    for bar in bars:
        if immediately_after is not None and bar.bar_end <= immediately_after:
            continue
        identity = dict(contract=contract, frequency=frequency, bar_end=bar.bar_end)
        trend_state, trend = subing_trend.step(
            trend_state, **identity, high=float(bar.high), low=float(bar.low), close=float(bar.close),
        )
        if frequency == '30m':
            cross_state, cross = subing_macd.step(cross_state, **identity, close=float(bar.close))
        else:
            cross_state, cross = _step_higher_macd(cross_state, bar)
        volume_state, volume = subing_volume.observe(volume_state, **identity, volume=bar.volume)
        atr14 = Decimal(str(trend.atr14)) if trend.atr14 is not None and trend.atr14 > 0 else None
        range_state, regime = subing_range.step(
            range_state, **identity, high=bar.high, low=bar.low, close=bar.close, atr=atr14,
            trend_direction=trend.direction,
        )
        is_owned = bar.trading_day >= source.owned_since
        frames.append(FactorFrame(
            product=source.product, contract=contract, segment_id=source.segment_id, frequency=frequency,
            trading_day=bar.trading_day, bar_end=bar.bar_end, confirmed_at=bar.bar_end, owned=is_owned,
            bar_index=owned_index if is_owned else None, open=bar.open, high=bar.high, low=bar.low,
            close=bar.close, volume=bar.volume, previous_high=previous.high if previous else None,
            previous_low=previous.low if previous else None,
            ema21=Decimal(str(trend.ema21)) if trend.ema21 is not None else None, atr14=atr14,
            trend_angle=trend.angle, trend_direction=trend.direction, dif=cross.dif, dea=cross.dea,
            histogram=cross.histogram, cross=cross.cross,
            crossing_height=Decimal(str(cross.height)) if cross.height is not None else None,
            legacy_inside=(cross.near_zero_golden or cross.near_zero_death) if cross.height is not None else None,
            volume_effective=volume.effective, volume_ratio=volume.ratio, volume_tier=volume.tier,
            range_regime=regime.regime, range_phase=regime.phase, range_lower=regime.box.lower if regime.box else None,
            range_upper=regime.box.upper if regime.box else None,
            range_confirmed_at=regime.box.confirmed_at if regime.box else None,
        ))
        owned_index += int(is_owned)
        previous = bar
    return tuple(frames)


def fit_thresholds(frames: Sequence[FactorFrame]) -> dict:
    """Fit only owned and confirmed geometry, for exactly one product and frequency."""
    if len({(frame.product, frame.frequency) for frame in frames}) != 1:
        raise ValueError('TRAINING_CELL_IDENTITY_INVALID')
    rows = []
    for frame in frames:
        if frame.owned and frame.cross in ('GOLDEN', 'DEATH'):
            h = frame.crossing_height
            assert h is not None
            rows.append(dict(side=frame.cross, height=h, height_atr=h/frame.atr14 if frame.atr14 else None))
    return {scale: fit_threshold(rows, field) for scale, field in SCALES.items() if scale != 'FIXED_4'}


def _decision(allowed, *, rejection, missing):
    if allowed is None:
        return Decision('SOURCE_UNAVAILABLE', missing)
    return Decision('QUALIFIED') if allowed else Decision('REJECTED', rejection)


def _require(parent, qualify):
    return qualify if parent.status == 'QUALIFIED' else parent


def _scale_match(frame, scale, thresholds):
    if scale == 'FIXED_4':
        return _decision(frame.legacy_inside, rejection='FAR_FROM_ZERO', missing='CROSS_HEIGHT_UNAVAILABLE')
    entry = thresholds.get(scale, {})
    interval = entry.get('interval')
    if not interval:
        return Decision('SAMPLE_INSUFFICIENT', 'LEARNED_WIDTH_UNAVAILABLE')
    if scale == 'ATR_Q25' and frame.atr14 is None:
        return Decision('SOURCE_UNAVAILABLE', 'ATR14_UNAVAILABLE')
    assert frame.crossing_height is not None
    value = frame.crossing_height if scale == 'RAW_Q25' else frame.crossing_height/frame.atr14
    return _decision(Decimal(interval[0]) <= value <= Decimal(interval[1]),
                     rejection='FAR_FROM_ZERO', missing='CROSS_HEIGHT_UNAVAILABLE')


def _event(frame, thresholds, context):
    side = 'LONG' if frame.cross == 'GOLDEN' else 'SHORT'
    direction = 'UP' if side == 'LONG' else 'DOWN'
    local_trend = _decision(None if frame.trend_direction == 'UNKNOWN' else frame.trend_direction == direction,
                            rejection='LOCAL_TREND_NOT_ALIGNED', missing='LOCAL_TREND_UNAVAILABLE')
    volume = _decision(frame.volume_effective, rejection='VOLUME_NOT_EXPANDED', missing='VOLUME_PREDECESSOR_UNAVAILABLE')
    regime = _decision(None if frame.range_regime == 'UNKNOWN' else frame.range_regime == f'TREND_{direction}',
                       rejection='RANGE_OR_OPPOSITE_REGIME', missing='RANGE_REGIME_UNAVAILABLE')
    required = HIGHER[frame.frequency]
    if not required:
        resonance = Decision('SOURCE_UNAVAILABLE', 'NO_HIGHER_FREQUENCY')
    elif len(context) != len(required) or any(f.trend_direction == 'UNKNOWN' for f in context):
        resonance = Decision('SOURCE_UNAVAILABLE', 'HIGHER_TREND_UNAVAILABLE')
    else:
        resonance = _decision(all(f.trend_direction == direction for f in context),
                              rejection='HIGHER_TREND_NOT_ALIGNED', missing='HIGHER_TREND_UNAVAILABLE')
    decisions = {'A': Decision('QUALIFIED')}
    for scale in SCALES:
        near = _scale_match(frame, scale, thresholds)
        near_volume = _require(near, volume)
        decisions.update({
            f'B_{scale}': near, f'C_{scale}': near_volume,
            f'D_{scale}': _require(near_volume, local_trend),
            f'E_{scale}': resonance if not required else _require(near_volume, resonance),
            f'F_{scale}': _require(near_volume, regime), f'G_{scale}': near,
        })
    assert frame.bar_index is not None
    return SignalEvent(
        event_id=f'{frame.segment_id}:{frame.frequency}:{frame.bar_end.isoformat()}',
        product=frame.product, contract=frame.contract, segment_id=frame.segment_id, frequency=frame.frequency,
        trading_day=frame.trading_day, observed_at=frame.confirmed_at, side=side, confirmed_close=frame.close,
        bar_index=frame.bar_index, factor_frame=frame, higher_context=context, decisions=decisions,
    )


def classify_events(frames: Sequence[FactorFrame], thresholds: Mapping[tuple[str, str], dict]) -> tuple[SignalEvent, ...]:
    """Compare variants on identical events and join strictly earlier physical context."""
    blocks: dict[tuple[str, str, str, str], list[FactorFrame]] = {}
    for frame in frames:
        key = (frame.product, frame.contract, frame.segment_id, frame.frequency)
        blocks.setdefault(key, []).append(frame)
    timeline = {key: [frame.confirmed_at for frame in block] for key, block in blocks.items()}
    if any(any(a >= b for a, b in zip(times, times[1:])) for times in timeline.values()):
        raise ValueError('FRAME_ORDER_INVALID')
    events = []
    for frame in frames:
        if not frame.owned or frame.cross not in ('GOLDEN', 'DEATH'):
            continue
        context = []
        for frequency in HIGHER[frame.frequency]:
            key = (frame.product, frame.contract, frame.segment_id, frequency)
            times = timeline.get(key, ())
            i = bisect_left(times, frame.confirmed_at)-1
            if i >= 0:
                context.append(blocks[key][i])
        events.append(_event(frame, thresholds.get((frame.product, frame.frequency), {}), tuple(context)))
    return tuple(sorted(events, key=lambda event: (event.observed_at, event.event_id)))


def qualified_events(events: Sequence[SignalEvent], variant: str) -> tuple[SignalEvent, ...]:
    if variant not in VARIANTS:
        raise ValueError('ENTRY_VARIANT_UNKNOWN')
    return tuple(event for event in events if event.decisions[variant].status == 'QUALIFIED')

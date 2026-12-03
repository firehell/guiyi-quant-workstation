"""共享的只读市场研究统计。

本模块不执行 I/O。EMA 与 ATR 的算法只委托给 quant-core；此处只组合已经确认的
Canonical 日线或周线，并把缺失、不足窗口和无效分母显式表示为 ``None``。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Sequence

from guiyi_quant.indicators.atr import atr_series
from guiyi_quant.indicators.ema import ema21_slope_10_bps_per_bar, ema_series

from app.market_data.domain import CanonicalBar


Trend = Literal["up", "down", "neutral", "unavailable"]
RangeBreak = Literal["above", "below", "inside"]


@dataclass(frozen=True, slots=True)
class ResearchMetrics:
    """Product Research 复用的一组冻结研究指标。"""

    price_change_1d: Decimal | None
    price_change_5d: Decimal | None
    daily_trend: Trend
    weekly_trend: Trend
    position20: Decimal | None
    distance_to_20d_high: Decimal | None
    distance_to_20d_low: Decimal | None
    volume_ratio20: Decimal | None
    oi_change_1d: Decimal | None
    turnover_change_5d: Decimal | None
    atr14_percentile252: Decimal | None
    ema21_slope_bps: Decimal | None = None
    daily_range_break: RangeBreak | None = None


def calculate_research_metrics(
    daily_bars: Sequence[CanonicalBar],
    weekly_bars: Sequence[CanonicalBar],
) -> ResearchMetrics:
    """计算 P0 冻结的共享研究指标，不以缺失数据替代为零。"""
    daily = _after_last_no_trade(tuple(daily_bars))
    weekly = _after_last_no_trade(tuple(weekly_bars))
    daily_trend, slope = _trend_and_slope(daily)
    weekly_trend, _ = _trend_and_slope(weekly)
    return ResearchMetrics(
        ema21_slope_bps=slope,
        daily_range_break=_prior_range(daily),
        price_change_1d=_change(daily, 1, field="close"),
        price_change_5d=_change(daily, 5, field="close"),
        daily_trend=daily_trend,
        weekly_trend=weekly_trend,
        position20=_position20(daily),
        distance_to_20d_high=_distance_to_extreme(daily, field="high"),
        distance_to_20d_low=_distance_to_extreme(daily, field="low"),
        volume_ratio20=_ratio_to_prior_mean(daily, field="volume", window=20),
        oi_change_1d=_change(daily, 1, field="open_interest"),
        turnover_change_5d=_ratio_to_prior_mean(
            daily,
            field="turnover",
            window=5,
            subtract_one=True,
        ),
        atr14_percentile252=_atr_percentile(daily),
    )


def _after_last_no_trade(bars: tuple[CanonicalBar, ...]) -> tuple[CanonicalBar, ...]:
    """A zero-price no-trade fact interrupts numeric history without erasing time."""
    for index in range(len(bars) - 1, -1, -1):
        bar = bars[index]
        if (
            bar.open == bar.high == bar.low == bar.close == 0
            and bar.volume == 0
        ):
            return bars[index + 1:]
    return bars


def _change(
    bars: Sequence[CanonicalBar],
    offset: int,
    *,
    field: Literal["close", "open_interest"],
) -> Decimal | None:
    if len(bars) <= offset:
        return None
    current = _finite_decimal(getattr(bars[-1], field))
    previous = _finite_decimal(getattr(bars[-1 - offset], field))
    return _relative_change(current, previous)


def _trend_and_slope(bars: Sequence[CanonicalBar]) -> tuple[Trend, Decimal | None]:
    if len(bars) < 2:
        return "unavailable", None
    series = ema_series(
        [float(item.close) for item in bars],
        period=21,
        seed_policy="sma_window",
    )
    latest, previous = series.points[-1], series.points[-2]
    if not (
        latest.ready
        and latest.valid
        and latest.value is not None
        and previous.ready
        and previous.valid
        and previous.value is not None
    ):
        return "unavailable", None
    tail = series.points[-10:]
    slope = ema21_slope_10_bps_per_bar([p.value if p.ready and p.valid else None for p in tail]) if len(tail) == 10 else None
    slope_bps = Decimal(str(slope)) if slope is not None else None
    close = bars[-1].close
    latest_ema = Decimal(str(latest.value))
    previous_ema = Decimal(str(previous.value))
    if close > latest_ema and latest_ema > previous_ema:
        return "up", slope_bps
    if close < latest_ema and latest_ema < previous_ema:
        return "down", slope_bps
    return "neutral", slope_bps


def completed_trend(bars: Sequence[CanonicalBar]) -> Trend:
    return _trend_and_slope(_after_last_no_trade(tuple(bars)))[0]


def _prior_range(bars: Sequence[CanonicalBar]) -> RangeBreak | None:
    if len(bars) < 21:
        return None
    prior = bars[-21:-1]
    close = bars[-1].close
    if close > max(bar.high for bar in prior):
        return "above"
    if close < min(bar.low for bar in prior):
        return "below"
    return "inside"


def _position20(bars: Sequence[CanonicalBar]) -> Decimal | None:
    if len(bars) < 20:
        return None
    window = bars[-20:]
    highest = max(item.high for item in window)
    lowest = min(item.low for item in window)
    denominator = highest - lowest
    return None if denominator == 0 else (window[-1].close - lowest) / denominator


def _distance_to_extreme(
    bars: Sequence[CanonicalBar],
    *,
    field: Literal["high", "low"],
) -> Decimal | None:
    if len(bars) < 20:
        return None
    extreme = (
        max(item.high for item in bars[-20:])
        if field == "high"
        else min(item.low for item in bars[-20:])
    )
    return _relative_change(bars[-1].close, extreme)


def _ratio_to_prior_mean(
    bars: Sequence[CanonicalBar],
    *,
    field: Literal["volume", "turnover"],
    window: int,
    subtract_one: bool = False,
) -> Decimal | None:
    if len(bars) <= window:
        return None
    current = _finite_decimal(getattr(bars[-1], field))
    prior = [_finite_decimal(getattr(item, field)) for item in bars[-1 - window : -1]]
    if current is None or any(value is None for value in prior):
        return None
    values = [value for value in prior if value is not None]
    mean = sum(values, Decimal("0")) / Decimal(len(values))
    if mean == 0:
        return None
    ratio = current / mean
    return ratio - Decimal("1") if subtract_one else ratio


def _atr_percentile(bars: Sequence[CanonicalBar]) -> Decimal | None:
    if not bars:
        return None
    series = atr_series(
        [float(item.high) for item in bars],
        [float(item.low) for item in bars],
        [float(item.close) for item in bars],
        period=14,
        smoothing_policy="wilder_sma_seed",
    )
    ready = [
        Decimal(str(point.value))
        for point in series.points
        if point.ready and point.valid and point.value is not None
    ]
    if not ready:
        return None
    latest = ready[-1]
    baseline = ready[-253:-1]
    if len(baseline) < 20:
        return None
    return Decimal(sum(value <= latest for value in baseline)) / Decimal(len(baseline))


def _relative_change(current: Decimal | None, previous: Decimal | None) -> Decimal | None:
    if current is None or previous is None or previous <= 0:
        return None
    return current / previous - Decimal("1")


def _finite_decimal(value: Decimal | None) -> Decimal | None:
    return value if value is not None and value.is_finite() else None

"""Streaming math for the BDMA and BD formulas recovered from the TDX backup."""

from dataclasses import dataclass, replace
from math import fsum, nan, sqrt


TDX_MATH_VERSION = "guiyi_tdx_math_v1"
TDX_STUDY_IDS = frozenset(("bdma", "bd"))
BDMA_OUTPUTS = ("bdma_high", "bdma_low", "upper", "lower", "rsi_marker", "rsi_marker_price")
TDX_OPTIONAL_OUTPUTS = {"bdma": frozenset(("bdma_high", "bdma_low"))}
_NO_BAND = (nan,) * len(BDMA_OUTPUTS)


@dataclass(slots=True)
class _Deviation:
    period: int
    closes: tuple[float, ...] = ()
    value: tuple[float, ...] = (nan,)

    def copy(self):
        return replace(self)

    def update(self, close: float) -> tuple[float, ...]:
        self.closes = (*self.closes, close)[-self.period:]
        if len(self.closes) == self.period:
            mean = fsum(self.closes) / self.period
            self.value = ((close / mean - 1) * 100 if mean else nan,)
        return self.value


@dataclass(slots=True)
class _AdaptiveBand:
    period: int
    closes: tuple[float, ...] = ()
    ema_high: float = 0.0
    ema_low: float = 0.0
    smooth_up: float = 0.0
    smooth_abs: float = 0.0
    value: tuple[float, ...] = _NO_BAND

    def copy(self):
        return replace(self)

    def update(self, high: float, low: float, close: float) -> tuple[float, ...]:
        previous_high, previous_low = self.ema_high, self.ema_low
        if not self.closes:
            self.ema_high, self.ema_low = high, low
        else:
            alpha = 2 / (self.period + 1)
            self.ema_high = alpha * high + (1 - alpha) * previous_high
            self.ema_low = alpha * low + (1 - alpha) * previous_low
            delta = close - self.closes[-1]
            up, absolute = max(delta, 0.0), abs(delta)
            if len(self.closes) == 1:
                self.smooth_up, self.smooth_abs = up, absolute
            else:
                self.smooth_up = (up + 7 * self.smooth_up) / 8
                self.smooth_abs = (absolute + 7 * self.smooth_abs) / 8

        self.closes = (*self.closes, close)[-(self.period + 1):]
        self.value = self._band(high, low, previous_high, previous_low)
        return self.value

    def _band(self, high: float, low: float, previous_high: float, previous_low: float):
        if len(self.closes) <= self.period:
            return _NO_BAND
        window = self.closes[1:]
        volatility = fsum(abs(right - left) for left, right in zip(self.closes[:-1], window, strict=True))
        adaptive_high, adaptive_low = nan, nan
        if volatility:
            efficiency = abs((window[-1] - self.closes[0]) / volatility)
            smoothing = efficiency * (2 / 3 - 2 / 31) + 2 / 31
            constant = smoothing * smoothing
            adaptive_high = previous_high + constant * (high - previous_high)
            adaptive_low = previous_low + constant * (low - previous_low)
        middle = fsum(window) / self.period
        # TDX STD estimates sample variability. TA-Lib BBANDS uses population variability.
        deviation = sqrt(fsum((value - middle)**2 for value in window) / (self.period - 1))
        marker, marker_price = 0.0, 0.0
        if self.smooth_abs:
            rsi = self.smooth_up / self.smooth_abs * 100
            if rsi > 87:
                marker, marker_price = 1.0, high * 1.002
            elif rsi < 15:
                marker, marker_price = -1.0, low * 0.9998
        return (
            adaptive_high,
            adaptive_low,
            middle + 2 * deviation,
            middle - 2 * deviation,
            marker,
            marker_price,
        )


def tdx_stream(feature_id: str, period: int):
    return _AdaptiveBand(period) if feature_id == "bdma" else _Deviation(period)

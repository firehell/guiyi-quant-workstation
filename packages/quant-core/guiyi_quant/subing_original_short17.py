"""Limited offline JM short research. No order or intent interface."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from math import isfinite
import re

from .indicators.subing_macd import cross_point


D = Decimal
VERSION = 'SUBING_ORIGINAL_SHORT17_RESEARCH_V1'
# Exact completed-line anchors. These are comparative bounds for the research
# rule, with the source chart held out from prediction, never general thresholds.
LESSON_NEAR = D('-1.4145969344581368')
LESSON_VOLUMES = (D(3815), D(470))
C3_NEAR = D('2.288924021495257')
C3_FAR = D('22.139165110802796')
C3_VOLUMES = (D(6142), D(16230))
HIGHER = {'5m': '15m', '30m': '1d'}


@dataclass(frozen=True, slots=True)
class Bar:
    product: str
    contract: str
    segment: str
    frequency: str
    source: str
    end: datetime
    known: datetime
    trading_day: date
    previous_end: datetime | None
    close: D
    high: D
    volume: D
    average: D | None
    dif: float | None
    dea: float | None


@dataclass(frozen=True, slots=True)
class Verdict:
    strict: str
    research: str
    reason: str
    crossing: str | None = None
    height: D | None = None
    prior_high: D | None = None
    prior_high_known: datetime | None = None


def _visible(bar: Bar, at: datetime) -> bool:
    return (bar.end.utcoffset() is not None and bar.known.utcoffset() is not None
            and bar.end <= bar.known <= at and all(x.is_finite() and x > 0 for x in (bar.close, bar.high))
            and bar.high >= bar.close and bar.volume.is_finite() and bar.volume >= 0
            and bar.average is not None and bar.average.is_finite() and bar.average > 0
            and bar.dif is not None and bar.dea is not None and isfinite(bar.dif) and isfinite(bar.dea))


def _scope(bar: Bar):
    return bar.product, bar.contract, bar.segment, bar.source


def _previous(previous: Bar, current: Bar, at: datetime) -> bool:
    return (_scope(previous) == _scope(current) and previous.frequency == current.frequency
            and _visible(previous, at) and previous.end == current.previous_end
            and previous.known < current.end and previous.trading_day <= current.trading_day)


def evaluate(current: Bar, previous: Bar, *, as_of: datetime, upper: Bar | None = None,
             upper_previous: Bar | None = None, expected_upper: tuple[datetime, date] | None = None,
             prior_pivot: tuple[Bar, Bar, Bar] | None = None, anchors_available: bool = True) -> Verdict:
    """Evaluate proven OHLCV factors. The adapter certifies the expected upper endpoint and latest live pivot."""
    wait = 'WAIT_EVIDENCE'
    reject = 'NO_OPEN_SHORT'
    if (as_of.utcoffset() is None or current.product != 'jm' or current.frequency not in HIGHER
            or re.fullmatch(r'JM\d{2}(?:0[1-9]|1[0-2])', current.contract, re.ASCII) is None
            or not current.source or not current.segment or not _visible(current, as_of)
            or not _previous(previous, current, as_of)):
        return Verdict(wait, wait, 'LOCAL_PREFIX_OR_SCOPE_UNPROVEN')
    point = cross_point((previous.dif, previous.dea), current.dif, current.dea)
    height = D(str(point.height)) if point.height is not None else None

    def result(research, reason, strict=wait, pivot=None):
        return Verdict(strict, research, reason, point.cross, height,
                       pivot[1].high if pivot else None, pivot[2].known if pivot else None)

    if point.cross != 'DEATH':
        return result(reject, 'NO_NEW_DEATH_CROSS_FOR_THIS_SETUP', reject)
    if current.close >= current.average:
        return result(reject, 'SIGNAL_CLOSE_NOT_BELOW_OWN_AVERAGE', reject)
    if (upper is None or upper_previous is None or _scope(upper) != _scope(current)
            or upper.frequency != HIGHER[current.frequency] or (upper.end, upper.trading_day) != expected_upper
            or not _visible(upper, as_of) or upper.known >= current.end
            or not _previous(upper_previous, upper, as_of)
            or (upper.frequency == '1d' and upper.trading_day >= current.trading_day)):
        return result(wait, 'STRICT_BEFORE_UPPER_PREFIX_UNPROVEN')
    if upper.close > upper.average and upper.average > upper_previous.average and upper.dif > upper.dea:
        return result('OBSERVE', 'OPPOSED_UPPER_DIRECTION_RESEARCH')
    if not (upper.close < upper.average and upper.average < upper_previous.average and upper.dif < upper.dea):
        return result(wait, 'MIXED_UPPER_DIRECTION')
    if not anchors_available:
        return result(wait, 'SOURCE_CHART_EXCLUDED')
    if height is None:
        return result(wait, 'CROSS_INTERSECTION_UNAVAILABLE')
    if current.frequency == '30m' and height >= C3_FAR:
        return result(reject, 'SAME_SIGN_AT_LEAST_AS_FAR_AS_C3')
    if not (LESSON_NEAR <= height < 0 if current.frequency == '5m' else 0 < height <= C3_NEAR):
        return result(wait, 'NO_SAME_SIGN_NEAR_SUPPORT')
    if (prior_pivot is None or _scope(prior_pivot[2]) != _scope(current)
            or prior_pivot[2].frequency != current.frequency or not _visible(prior_pivot[2], as_of)
            or not _previous(prior_pivot[0], prior_pivot[1], as_of)
            or not _previous(prior_pivot[1], prior_pivot[2], as_of)
            or prior_pivot[2].known >= current.end or prior_pivot[0].trading_day != current.trading_day
            or prior_pivot[2].trading_day != current.trading_day
            or prior_pivot[1].high <= max(prior_pivot[0].high, prior_pivot[2].high, current.high)):
        return result(wait, 'PRIOR_HIGH_PROTECTION_UNPROVEN')
    current_volume, previous_volume = current.volume, previous.volume
    if not current_volume or not previous_volume:
        return result(wait, 'POSITIVE_ADJACENT_VOLUME_UNPROVEN')
    if current.frequency == '5m':
        lesson_now, lesson_before = LESSON_VOLUMES
        if current_volume >= lesson_now and current_volume * lesson_before >= previous_volume * lesson_now:
            return result('OPEN_SHORT', 'COURSE_5M_ACTUAL_VOLUME_AND_GEOMETRY_DOMINANCE', pivot=prior_pivot)
    else:
        c3_now, c3_before = C3_VOLUMES
        if current_volume >= previous_volume:
            return result('OPEN_SHORT', 'C3_HYPOTHETICAL_EQUAL_TO_REAL_NONSHRINK_PROBE', pivot=prior_pivot)
        if current_volume * c3_before <= previous_volume * c3_now:
            return result('OBSERVE', 'WEAK_VOLUME_AT_LEAST_AS_MARKED_AS_C3', pivot=prior_pivot)
    return result(wait, 'NO_MATCHED_VOLUME_DECISION', pivot=prior_pivot)

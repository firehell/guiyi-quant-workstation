"""Prediction-only short entry research using the reviewed C3–C5 chart geometry."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from .indicators.subing_macd import cross_point
from .subing_original.entry import EntryObservation, _aware, _check_observation, _source
from .subing_original_feature_review_v2 import ChartScope, CrossChartFacts, cross_chart_facts


POLICY = 'subing_original_short_entry_research_v1'
MIRROR_POLICY = 'subing_original_short_direction_mirror_probe_v1'
C2_REVIEW_SOURCE = '29238d4138f7d81d39dc8389636533552ed9269df0bdb93a43b68b37b5a1eb3b:C2'
REVIEW03_SHA256 = '79a506c6cd63d5fb3071cb5463f636f9cdb236a0a5d6930719af82b0ca8054c4'
COURSE_DIRECTION_SOURCES = ('c002_r01', 'c003_r03', 'c016_r02')

ShortStatus = Literal['OPEN_SHORT', 'OBSERVE', 'NO_OPEN_SHORT', 'WAIT_EVIDENCE']
Geometry = Literal['NEAR', 'FAR', 'UNPROVEN']
CourseDirection = Literal['SUPPORTS_SHORT', 'CONFLICT', 'OPPOSES_SHORT', 'NEUTRAL', 'UNPROVEN']


@dataclass(frozen=True, slots=True)
class GeometryAnchors:
    case: str
    near_points: Decimal
    near_close: Decimal
    far_points: Decimal
    far_close: Decimal

    @property
    def review_source_ids(self) -> tuple[str, str]:
        return (f'{REVIEW03_SHA256}:{self.case}:A', f'{REVIEW03_SHA256}:{self.case}:B')


# Signed geometry and completed closes from the already approved Review 03 report.
# These are reference observations. The comparison also requires normalized distance.
ANCHORS = (
    (ChartScope('jm', '30m', 'SHORT'), GeometryAnchors(
        'C3', Decimal('2.288924021495257'), Decimal('1387.5'), Decimal('22.139165110802796'), Decimal('2006'),
    )),
    (ChartScope('jm', '60m', 'SHORT'), GeometryAnchors(
        'C4', Decimal('-3.2916168653353495'), Decimal('1805'), Decimal('-19.555043887734584'), Decimal('1823.5'),
    )),
    (ChartScope('sa', '30m', 'SHORT'), GeometryAnchors(
        'C5', Decimal('4.00716450173155'), Decimal('2346'), Decimal('20.239895435901936'), Decimal('1836'),
    )),
)


@dataclass(frozen=True, slots=True)
class ShortEntryEvidence:
    cross: CrossChartFacts | None = None
    actual_volume: Decimal | None = None
    previous_volume: Decimal | None = None
    evaluated_volume: Decimal | None = None
    evaluated_volume_ratio: Decimal | None = None
    volume_scenario: Literal['ACTUAL', 'EQUAL_PREVIOUS'] = 'ACTUAL'
    local_close_minus_ema21: Decimal | None = None
    daily_close_minus_ema21: Decimal | None = None
    daily_source_identity: str | None = None
    daily_bar_end: datetime | None = None
    daily_confirmed_at: datetime | None = None
    geometry_source_ids: tuple[str, ...] = ()
    course_source_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ShortEntryDecision:
    status: ShortStatus
    reasons: tuple[str, ...]
    evidence: ShortEntryEvidence
    geometry: Geometry = 'UNPROVEN'
    course_direction: CourseDirection = 'UNPROVEN'
    mode: Literal['ORIGINAL_EVIDENCE', 'POST_REVIEW_EXPLORATION',
                  'POST_REVIEW_DIRECTION_MIRROR_PROBE'] = 'ORIGINAL_EVIDENCE'
    policy: str = POLICY

    @property
    def intent(self) -> None:
        return None


def _prefix_is_visible(o: EntryObservation, as_of: datetime) -> bool:
    return (
        _aware(as_of) and o.completed and o.confirmed_at <= as_of
        and _source(o.source_identity) and _source(o.previous_source_identity)
        and o.source_identity != o.previous_source_identity
        and _aware(o.previous_bar_end) and _aware(o.previous_confirmed_at)
        and o.previous_bar_end <= o.previous_confirmed_at < o.bar_end
        and all(value is not None for value in (o.previous_dif, o.previous_dea, o.dif, o.dea))
    )


def _daily_is_visible(o: EntryObservation) -> bool:
    d = o.daily
    return (
        o.frequency in ('5m', '15m', '30m', '60m') and d is not None
        and d.contract == o.contract and _source(d.source_identity)
        and d.source_identity not in (o.source_identity, o.previous_source_identity)
        and type(o.prior_trading_day) is date and d.trading_day == o.prior_trading_day < o.trading_day
        and _aware(d.bar_end) and _aware(d.confirmed_at) and d.bar_end <= d.confirmed_at < o.bar_end
        and d.close is not None and d.ema21 is not None
    )


def _direction(local: Decimal | None, daily: Decimal | None) -> CourseDirection:
    if local is None or daily is None:
        return 'UNPROVEN'
    if local == 0 or daily == 0:
        return 'NEUTRAL'
    if (local < 0) != (daily < 0):
        return 'CONFLICT'
    return 'SUPPORTS_SHORT' if local < 0 else 'OPPOSES_SHORT'


def compare_geometry(facts: CrossChartFacts) -> tuple[Geometry, tuple[str, ...]]:
    """Exploratory partial order, only within the product, period, side and sign of a pair."""
    if (not isinstance(facts.close, Decimal) or not facts.close.is_finite() or facts.close <= 0
            or not isinstance(facts.height_points, Decimal) or not facts.height_points.is_finite()):
        return 'UNPROVEN', ()
    anchors = next((pair for scope, pair in ANCHORS if scope == facts.scope), None)
    if (anchors is None or facts.height_points == 0
            or (facts.height_points < 0) != (anchors.near_points < 0)):
        return 'UNPROVEN', ()
    distance = abs(facts.height_points)
    near, far = abs(anchors.near_points), abs(anchors.far_points)
    # Cross-multiply the normalized distances to preserve the exact observed endpoints.
    if distance <= near and distance * anchors.near_close <= near * facts.close:
        return 'NEAR', anchors.review_source_ids
    if distance >= far and distance * anchors.far_close >= far * facts.close:
        return 'FAR', anchors.review_source_ids
    return 'UNPROVEN', anchors.review_source_ids


def evaluate_short_entry(
    observation: EntryObservation, *, as_of: datetime, research: bool = False, equal_volume: bool = False,
) -> ShortEntryDecision:
    """Compare completed market facts using an observation built from adjacent physical bars.

    The caller supplies certified adjacency across sessions and the prior trading day.
    Research actions are after-answer predictions only.
    """
    if type(research) is not bool or type(equal_volume) is not bool:
        raise ValueError('ORIGINAL_SHORT_ENTRY_MODE')
    _check_observation(observation)
    mode = 'POST_REVIEW_EXPLORATION' if research else 'ORIGINAL_EVIDENCE'
    scenario = 'EQUAL_PREVIOUS' if equal_volume else 'ACTUAL'
    evidence = ShortEntryEvidence(volume_scenario=scenario)
    result = ShortEntryDecision('WAIT_EVIDENCE', (), evidence, mode=mode)
    o = observation
    # The autonomous path does not accept either externally supplied near-zero labels or environments.
    if o.near_zero is not None or o.environment is not None:
        return replace(result, reasons=('MARKET_ONLY_INPUT_REQUIRED',))
    if not _prefix_is_visible(o, as_of):
        return replace(result, reasons=('COMPLETED_PREFIX_UNPROVEN',))

    cross = cross_chart_facts(o, as_of=as_of)
    if cross is None:
        point = cross_point((o.previous_dif, o.previous_dea), o.dif, o.dea)
        if point.cross == 'NONE':
            return replace(result, status='NO_OPEN_SHORT', reasons=('NO_COMPLETED_DEATH_CROSS',))
        return replace(result, reasons=('CROSS_GEOMETRY_UNPROVEN',))
    evidence = replace(evidence, cross=cross, actual_volume=o.volume, previous_volume=o.previous_volume)
    if cross.scope.side != 'SHORT':
        return replace(result, status='NO_OPEN_SHORT', evidence=evidence, reasons=('COMPLETED_GOLDEN_CROSS',))

    daily = o.daily if _daily_is_visible(o) else None
    daily_gap = daily.close - daily.ema21 if daily is not None else None
    direction = _direction(cross.close_minus_ema21, daily_gap)
    geometry, anchors = compare_geometry(cross) if research else ('UNPROVEN', ())
    volume = None
    if o.volume is not None and o.volume > 0 and o.previous_volume is not None and o.previous_volume > 0:
        volume = o.previous_volume if equal_volume else o.volume
    evidence = replace(
        evidence, evaluated_volume=volume, evaluated_volume_ratio=volume / o.previous_volume if volume is not None else None,
        local_close_minus_ema21=cross.close_minus_ema21, daily_close_minus_ema21=daily_gap,
        daily_source_identity=daily.source_identity if daily is not None else None,
        daily_bar_end=daily.bar_end if daily is not None else None,
        daily_confirmed_at=daily.confirmed_at if daily is not None else None, geometry_source_ids=anchors,
        course_source_ids=COURSE_DIRECTION_SOURCES if direction != 'UNPROVEN' else (),
    )
    result = replace(result, evidence=evidence, geometry=geometry, course_direction=direction)
    if not research:
        return replace(result, reasons=('ORIGINAL_SHORT_AUTONOMOUS_RULE_UNPROVEN',))
    if cross.scope != ChartScope('jm', '30m', 'SHORT'):
        return replace(result, reasons=('GEOMETRY_OR_COURSE_DIRECTION_ONLY',))
    if direction == 'UNPROVEN' or volume is None:
        return replace(result, reasons=tuple(
            reason for missing, reason in ((direction == 'UNPROVEN', 'DAILY_OR_LOCAL_DIRECTION_UNPROVEN'),
                                            (volume is None, 'ACTUAL_AND_PRIOR_VOLUME_REQUIRED')) if missing
        ))
    if direction in ('CONFLICT', 'OPPOSES_SHORT'):
        return replace(result, status='NO_OPEN_SHORT', reasons=('COURSE_DIRECTION_RESEARCH_REFUSAL',))
    if direction == 'NEUTRAL':
        return replace(result, reasons=('COURSE_DIRECTION_NEUTRAL',))
    if geometry == 'UNPROVEN':
        return replace(result, reasons=('SIGNED_GEOMETRY_ORDER_INCONCLUSIVE',))
    if volume > o.previous_volume:
        return replace(result, reasons=('VOLUME_EXPANSION_ACTION_UNPROVEN',))
    if geometry == 'FAR':
        return replace(result, status='NO_OPEN_SHORT', reasons=('C3_FAR_RESEARCH_REFUSAL',))
    if volume < o.previous_volume:
        return replace(result, status='OBSERVE', reasons=('C3_NEAR_RESEARCH_SHRINKAGE_OBSERVE',))
    return replace(result, status='OPEN_SHORT', reasons=('C3_NEAR_RESEARCH_EQUAL_VOLUME_CONDITIONAL',))


def evaluate_short_direction_mirror(
    observation: EntryObservation, *, as_of: datetime, equal_volume: bool = False,
) -> ShortEntryDecision:
    """Probe the C2 direction mirror, keeping actual and hypothetical volume separate."""
    base = evaluate_short_entry(observation, as_of=as_of, research=True, equal_volume=equal_volume)
    result = replace(base, mode='POST_REVIEW_DIRECTION_MIRROR_PROBE', policy=MIRROR_POLICY)
    evidence = result.evidence
    cross = evidence.cross
    if cross is None or cross.scope.side != 'SHORT':
        return result
    result = replace(result, status='WAIT_EVIDENCE',
                     evidence=replace(evidence, course_source_ids=(*evidence.course_source_ids, C2_REVIEW_SOURCE)))
    if result.course_direction in ('UNPROVEN', 'NEUTRAL'):
        return replace(result, reasons=('MIRROR_DIRECTION_UNPROVEN_OR_NEUTRAL',))
    if evidence.evaluated_volume_ratio is None:
        return replace(result, reasons=('MIRROR_ACTUAL_AND_PRIOR_VOLUME_REQUIRED',))
    if result.geometry == 'UNPROVEN':
        return replace(result, reasons=('MIRROR_SIGNED_GEOMETRY_INCONCLUSIVE',))
    if result.geometry == 'FAR':
        return replace(result, status='NO_OPEN_SHORT', reasons=('MIRROR_SIGNED_FAR_REFUSAL',))
    if result.course_direction in ('CONFLICT', 'OPPOSES_SHORT'):
        return replace(result, status='OBSERVE', reasons=('MIRROR_DIRECTION_CONFLICT_OBSERVE',))

    action = 'OPEN_SHORT' if evidence.evaluated_volume_ratio >= 1 else 'OBSERVE'
    volume_reason = 'MIRROR_NEAR_NONSHRINKING' if action == 'OPEN_SHORT' else 'MIRROR_NEAR_SHRINKING'
    scope_reason = ('C3_DIRECTION_MIRROR_PROBE' if cross.scope == ChartScope('jm', '30m', 'SHORT')
                    else 'C4_C5_VOLUME_ACTION_EXTRAPOLATION')
    return replace(result, status=action, reasons=(volume_reason, scope_reason))

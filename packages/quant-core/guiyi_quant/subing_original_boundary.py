"""Whole-chart holdout research for the Original JM 15m long boundaries."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
import re
from typing import Literal

from .subing_original_feature_review_v2 import ChartScope
from .subing_original_learned_entry import EntryFactors, ReviewedEntryExample


POLICY = 'subing_original_jm_15m_long_boundary_research_v1'
SCOPE = ChartScope('jm', '15m', 'LONG')
MIN_INDEPENDENT_CHARTS = 2
Action = Literal['OPEN', 'OBSERVE']
Label = Literal['NEAR', 'FAR']


@dataclass(frozen=True, order=True, slots=True)
class ChartKey:
    contract: str
    frequency: str
    side: str
    bar_end: datetime


@dataclass(frozen=True, slots=True)
class VolumeWitness:
    chart: ChartKey
    ratio: Decimal
    counterfactual: bool
    action: Action


@dataclass(frozen=True, slots=True)
class BoundaryDecision:
    status: Literal['WAIT_EVIDENCE', 'DO_NOT_OPEN', 'OPEN', 'OBSERVE'] = 'WAIT_EVIDENCE'
    geometry: Literal['NEAR', 'FAR', 'UNCONFIRMED'] = 'UNCONFIRMED'
    reasons: tuple[str, ...] = ()
    near_witnesses: tuple[ChartKey, ...] = ()
    far_witnesses: tuple[ChartKey, ...] = ()
    volume_witnesses: tuple[VolumeWitness, ...] = ()
    volume_probe: Literal['OPEN', 'OBSERVE', 'UNCONFIRMED'] = 'UNCONFIRMED'
    volume_basis: Literal['ORDERED_SUPPORT', 'OBSERVED_INTERVAL', 'UNCONFIRMED'] = 'UNCONFIRMED'
    candidates_in_scope: int = 0
    evaluated_volume: Decimal | None = None
    actual_volume: Decimal | None = None
    previous_volume: Decimal | None = None
    ratio: Decimal | None = None
    counterfactual: bool = False
    policy: str = POLICY
    intent: None = None


def chart_key(factors: EntryFactors) -> ChartKey:
    f = factors.cross
    return ChartKey(f.contract, f.scope.frequency, f.scope.side, f.bar_end)


def _decimal(value, *, positive=False) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and (not positive or value > 0)


def _aware(value) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def _market_valid(factors, as_of):
    f = factors.cross
    return (
        f.scope == SCOPE and isinstance(f.contract, str) and re.fullmatch(r'JM[0-9]{2}(?:0[1-9]|1[0-2])', f.contract)
        and _aware(f.bar_end) and _aware(f.confirmed_at) and f.bar_end <= f.confirmed_at <= as_of
        and isinstance(f.signal_source, str) and bool(f.signal_source.strip())
        and isinstance(f.previous_source, str) and bool(f.previous_source.strip())
        and f.signal_source != f.previous_source and _decimal(f.height_points) and _decimal(f.close, positive=True)
    )


def _geometry(factors, examples):
    f = factors.cross
    distance = abs(f.height_points)
    if distance == 0:
        return 'UNCONFIRMED', (), ()
    near, far = set(), set()
    for row in examples:
        p = row.factors.cross
        if p.height_points == 0 or (p.height_points < 0) != (f.height_points < 0):
            continue
        magnitude = abs(p.height_points)
        scaled = distance * p.close
        anchor = magnitude * f.close
        if row.near_zero == 'NEAR' and distance <= magnitude and scaled <= anchor:
            near.add(chart_key(row.factors))
        if row.near_zero == 'FAR' and distance >= magnitude and scaled >= anchor:
            far.add(chart_key(row.factors))
    near, far = tuple(sorted(near)), tuple(sorted(far))
    # A contrary chart is enough to prevent extrapolation in the proposed order.
    if len(near) >= MIN_INDEPENDENT_CHARTS and not far:
        return 'NEAR', near, far
    if len(far) >= MIN_INDEPENDENT_CHARTS and not near:
        return 'FAR', near, far
    return 'UNCONFIRMED', near, far


def _volume(factors, ratio, examples):
    votes, witnesses = set(), set()
    largest_open_ratio = None
    for row in examples:
        p = row.factors
        if p.regime != factors.regime or not _decimal(p.previous_volume, positive=True):
            continue
        for label in row.actions:
            anchor = label.evaluated_volume / p.previous_volume
            if (anchor < 1) != (ratio < 1):
                continue
            vote = VolumeWitness(chart_key(p), anchor, label.counterfactual, label.action)
            votes.add(vote)
            if label.action == 'OPEN':
                largest_open_ratio = anchor if largest_open_ratio is None else max(anchor, largest_open_ratio)
                supports = anchor <= ratio
            else:
                supports = anchor >= ratio
            if supports:
                witnesses.add(vote)
    ordered = tuple(sorted(witnesses, key=lambda v: (v.chart, v.ratio, v.counterfactual, v.action)))
    opening = {v.chart for v in ordered if v.action == 'OPEN'}
    observing = {v.chart for v in ordered if v.action == 'OBSERVE'}
    if len(opening) >= MIN_INDEPENDENT_CHARTS and not observing and ratio <= largest_open_ratio:
        return 'OPEN', 'ORDERED_SUPPORT', ordered
    if len(observing) >= MIN_INDEPENDENT_CHARTS and not opening:
        return 'OBSERVE', 'ORDERED_SUPPORT', ordered
    if not opening:
        bracket = _observed_bracket(ratio, votes)
        if bracket:
            return 'OBSERVE', 'OBSERVED_INTERVAL', bracket
    return 'UNCONFIRMED', 'UNCONFIRMED', ordered


def _observed_bracket(ratio, votes):
    observations = sorted((v for v in votes if v.action == 'OBSERVE'),
                          key=lambda v: (v.ratio, v.chart, v.counterfactual))
    opens = [v.ratio for v in votes if v.action == 'OPEN']
    pairs = [
        (right.ratio - left.ratio, left.chart, right.chart, left.counterfactual, right.counterfactual, left, right)
        for left in observations for right in observations
        if left.chart != right.chart and left.ratio <= ratio <= right.ratio
        and not any(left.ratio <= point <= right.ratio for point in opens)
    ]
    if not pairs:
        return ()
    *_, left, right = min(pairs, key=lambda item: item[:-2])
    return left, right


def _comparables(factors, examples, earlier_charts_only):
    target = chart_key(factors)
    markets, geometry_labels, volume_labels = {}, {}, {}
    for row in examples:
        p = row.factors
        key = chart_key(p)
        if p.cross.scope != SCOPE or key == target:
            continue
        if earlier_charts_only and _aware(key.bar_end) and _aware(p.cross.confirmed_at) and (
            key.bar_end >= target.bar_end or p.cross.confirmed_at >= factors.cross.confirmed_at
        ):
            continue
        if (
            not _aware(p.cross.confirmed_at) or not _market_valid(p, p.cross.confirmed_at)
            or not isinstance(row.review_identity, str) or not row.review_identity.strip()
            or row.near_zero not in ('NEAR', 'FAR', None)
            or any(label.action not in ('OPEN', 'OBSERVE') or not all(
                _decimal(value, positive=True) for value in (label.evaluated_volume, p.actual_volume, p.previous_volume)
            ) or type(label.counterfactual) is not bool or not label.counterfactual and label.evaluated_volume != p.actual_volume
                   for label in row.actions)
        ):
            raise ValueError('ORIGINAL_BOUNDARY_TRAINING_EVIDENCE')
        market = (p.cross.close, p.cross.height_points, p.regime, p.actual_volume, p.previous_volume)
        if key in markets and markets[key] != market:
            raise ValueError('ORIGINAL_BOUNDARY_CONFLICTING_CHART_FACTS')
        markets[key] = market
        if row.near_zero is not None and geometry_labels.setdefault(key, row.near_zero) != row.near_zero:
            raise ValueError('ORIGINAL_BOUNDARY_CONFLICTING_CHART_GEOMETRY')
        for label in row.actions:
            if volume_labels.setdefault((key, label.evaluated_volume), label.action) != label.action:
                raise ValueError('ORIGINAL_BOUNDARY_CONFLICTING_CHART_ACTION')
        yield row


def evaluate_boundary(
    factors: EntryFactors, examples: tuple[ReviewedEntryExample, ...], *, as_of: datetime,
    counterfactual_volume: Decimal | None = None, earlier_charts_only: bool = False,
) -> BoundaryDecision:
    """Transfer partial-order support only from other charts. Outputs are never executable.

    The market clock is a completed-prefix check. Training labels are retrospective
    even if the caller also restricts donor charts to earlier market endpoints.
    """
    initial = BoundaryDecision(actual_volume=factors.actual_volume, previous_volume=factors.previous_volume,
                               counterfactual=counterfactual_volume is not None)
    if not _aware(as_of) or not _market_valid(factors, as_of):
        return replace(initial, reasons=('UNPROVEN_COMPLETED_JM_15M_LONG_MARKET',))
    rows = tuple(_comparables(factors, examples, earlier_charts_only))
    geometry, near, far = _geometry(factors, rows)
    result = replace(initial, geometry=geometry, near_witnesses=near, far_witnesses=far,
                     candidates_in_scope=len({chart_key(row.factors) for row in rows}))
    current = counterfactual_volume if counterfactual_volume is not None else factors.actual_volume
    if not all(_decimal(value, positive=True) for value in (current, factors.actual_volume, factors.previous_volume)):
        return replace(result, reasons=('REAL_AND_EVALUATED_VOLUME_REQUIRED',))
    ratio = current / factors.previous_volume
    result = replace(result, evaluated_volume=current, ratio=ratio)
    if factors.regime not in ('UNCONFIRMED', 'CONFIRMED_RANGE') and factors.daily_background != 'UNCONFIRMED':
        probe, basis, votes = _volume(factors, ratio, rows)
        result = replace(result, volume_probe=probe, volume_basis=basis, volume_witnesses=votes)
    if geometry == 'FAR':
        return replace(result, status='DO_NOT_OPEN', reasons=('OTHER_CHARTS_SUPPORT_SIGNED_FAR_GEOMETRY',))
    if geometry != 'NEAR':
        return replace(result, reasons=('SIGNED_GEOMETRY_HAS_NO_UNAMBIGUOUS_TWO_CHART_ORDER',))
    if result.volume_probe == 'UNCONFIRMED':
        return replace(result, reasons=('VOLUME_AND_CONTEXT_HAVE_NO_UNAMBIGUOUS_TWO_CHART_ORDER',))
    return replace(result, status=result.volume_probe,
                   reasons=('OTHER_CHARTS_SUPPORT_SIGNED_NEAR_GEOMETRY', result.volume_basis))

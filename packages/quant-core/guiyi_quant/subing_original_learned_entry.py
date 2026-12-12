"""Frozen, explainable offline entry inference from opened Original calibration charts."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import Literal

from guiyi_quant.subing_original.entry import DailyBackground, EntryIntent, EntryObservation
from guiyi_quant.subing_original_entry_v5 import Ema21ShapeObservation
from guiyi_quant.subing_original_entry_v7 import ChartPrefix, evaluate_jm_15m_long_v7
from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts, cross_chart_facts

POLICY = 'subing_original_learned_entry_v1'
MIN_CHARTS = 2
Action = Literal['OPEN', 'OBSERVE']
NearLabel = Literal['NEAR', 'FAR']


@dataclass(frozen=True, slots=True)
class EntryFactors:
    cross: CrossChartFacts
    trading_day: str
    actual_volume: Decimal | None
    previous_volume: Decimal | None
    daily_background: str = 'UNCONFIRMED'
    local_shape: str = 'UNCONFIRMED'
    regime: str = 'UNCONFIRMED'
    local_ema21_change: Decimal | None = None
    local_low_minus_ema21: Decimal | None = None
    previous_close_minus_ema21: Decimal | None = None
    last_daily_ema21_change: Decimal | None = None
    close_minus_prior_daily_ema21: Decimal | None = None
    rising_low_suffix: tuple[Decimal, ...] = ()


@dataclass(frozen=True, slots=True)
class ReviewedVolumeAction:
    evaluated_volume: Decimal
    counterfactual: bool
    action: Action


@dataclass(frozen=True, slots=True)
class ReviewedEntryExample:
    factors: EntryFactors
    review_identity: str
    near_zero: NearLabel | None = None
    actions: tuple[ReviewedVolumeAction, ...] = ()


@dataclass(frozen=True, slots=True)
class SignedGeometry:
    sign: str
    near_examples: int
    far_examples: int
    near_through: Decimal | None
    far_from: Decimal | None
    far_through: Decimal | None
    overlap: bool


@dataclass(frozen=True, slots=True)
class VolumeRule:
    regime: str
    relation: str
    action: Action
    examples: int
    min_ratio: Decimal
    max_ratio: Decimal


@dataclass(frozen=True, slots=True)
class EntryProfile:
    scope: ChartScope
    geometry: tuple[SignedGeometry, ...]
    volume_rules: tuple[VolumeRule, ...]
    training_contracts: tuple[str, ...]
    training_charts: int


@dataclass(frozen=True, slots=True)
class FrozenEntryModel:
    profiles: tuple[EntryProfile, ...]
    training_sha256: str
    model_sha256: str
    policy: str = POLICY


@dataclass(frozen=True, slots=True)
class LearnedEntryDecision:
    status: Literal['OPEN', 'OBSERVE', 'DO_NOT_OPEN', 'WAIT_EVIDENCE']
    reasons: tuple[str, ...]
    model_sha256: str
    near_zero: str = 'UNCONFIRMED'
    volume_ratio: Decimal | None = None
    counterfactual: bool = False
    matched_rule: VolumeRule | None = None
    intent: EntryIntent | None = None
    daily_background: str = 'UNCONFIRMED'
    local_shape: str = 'UNCONFIRMED'


def _local_shape(e):
    gap, slope = e.local_close_minus_ema21, e.local_ema21_change
    previous, low = e.previous_close_minus_ema21, e.local_low_minus_ema21
    if any(value is None for value in (gap, slope, previous, low)):
        return 'UNCONFIRMED'
    if low > 0 and previous > 0 and slope > 0:
        return 'STANDING_ABOVE_RISING'
    if gap >= 0 and low <= 0 and previous <= 0:
        return 'JUST_RECLAIMED'
    if gap > 0 and low < 0 and previous > 0 and slope > 0:
        return 'RECLAIMED_AFTER_INTRABAR_DIP'
    shape = e.completed_shape
    if (gap < 0 and slope < 0 and shape is not None and len(shape.suffix_lows) > 1
            and shape.trailing_moves_closer_from_below > 0 and shape.suffix_close_minus_ema21[0] < gap):
        return 'RISING_LOWS_APPROACH_FROM_BELOW'
    return 'OTHER'


def market_entry_factors(
    observation: EntryObservation, *, as_of: datetime, prior_local_ema21: Decimal | None = None,
    daily_context: tuple[DailyBackground, ...] = (), ema_shape_observation: Ema21ShapeObservation | None = None,
    chart_prefix: ChartPrefix | None = None,
) -> EntryFactors | None:
    """Use completed market data only, with the original verified indicator and price contracts."""
    if observation.near_zero is not None:
        raise ValueError('ORIGINAL_LEARNED_ENTRY_REVIEW_LABEL_NOT_MARKET_FACT')
    cross = cross_chart_facts(observation, as_of=as_of)
    if cross is None:
        return None
    o = observation
    common = (cross, o.trading_day.isoformat(), o.volume, o.previous_volume)
    if cross.scope != ChartScope('jm', '15m', 'LONG'):
        return EntryFactors(*common)
    result = evaluate_jm_15m_long_v7(o, prior_local_ema21=prior_local_ema21, daily_context=daily_context,
                                     ema_shape_observation=ema_shape_observation, chart_prefix=chart_prefix)
    e = result.evidence
    shape = _local_shape(e)
    regime = 'UNCONFIRMED'
    if e.confirmed_range:
        regime = 'CONFIRMED_RANGE'
    elif (e.daily_background == 'SUPPORTIVE' and e.local_close_minus_ema21 is not None
          and e.local_close_minus_ema21 > 0 and e.local_ema21_change is not None and e.local_ema21_change > 0):
        regime = 'SUPPORTIVE_LOCAL_RISING'
    elif e.daily_background == 'WEAK':
        if shape == 'STANDING_ABOVE_RISING':
            regime = 'WEAK_STANDING'
        elif shape in ('JUST_RECLAIMED', 'RECLAIMED_AFTER_INTRABAR_DIP'):
            # Both categories describe recovery without proof of standing above EMA21.
            regime = 'WEAK_UNSTEADY_RECOVERY'
        elif shape == 'RISING_LOWS_APPROACH_FROM_BELOW':
            regime = 'WEAK_APPROACH_FROM_BELOW'
    return EntryFactors(*common, e.daily_background, shape, regime, e.local_ema21_change,
                        e.local_low_minus_ema21, e.previous_close_minus_ema21,
                        e.daily_ema21_changes[-1] if e.daily_ema21_changes else None,
                        e.local_close_minus_prior_daily_ema21, e.completed_shape.suffix_lows if e.completed_shape else ())


def _chart_id(example):
    f = example.factors.cross
    return f.scope, f.contract, f.bar_end


def _json_ready(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False, default=str))


def _digest(value):
    return sha256(json.dumps(_json_ready(value), ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _sort_scope(scope):
    return scope.product, scope.frequency, scope.side


def _sign(height):
    return 'NEGATIVE' if height < 0 else 'POSITIVE'


def _fit_geometry(examples, sign):
    signs = [row for row in examples if row.factors.cross.height_points != 0 and _sign(row.factors.cross.height_points) == sign]
    near = [abs(row.factors.cross.height_points) for row in signs if row.near_zero == 'NEAR']
    far = [abs(row.factors.cross.height_points) for row in signs if row.near_zero == 'FAR']
    overlap = bool(near and far and max(near) >= min(far))
    return SignedGeometry(sign, len(near), len(far), max(near) if len(near) >= MIN_CHARTS and not overlap else None,
                          min(far) if len(far) >= MIN_CHARTS and not overlap else None,
                          max(far) if len(far) >= MIN_CHARTS and not overlap else None, overlap)


def _fit_volume(examples):
    by_group = {}
    for row in examples:
        e = row.factors
        if e.regime in ('UNCONFIRMED', 'CONFIRMED_RANGE') or e.previous_volume in (None, Decimal(0)):
            continue
        for action in row.actions:
            ratio = action.evaluated_volume / e.previous_volume
            relation = 'LOWER' if ratio < 1 else 'NONSHRINKING'
            by_group.setdefault((e.regime, relation), []).append((_chart_id(row), ratio, action.action))
    rules = []
    for (regime, relation), votes in sorted(by_group.items()):
        for chosen in ('OPEN', 'OBSERVE'):
            group = [(chart, ratio) for chart, ratio, action in votes if action == chosen]
            supporting = len({chart for chart, _ in group})
            if supporting < MIN_CHARTS:
                continue
            lower, upper = min(ratio for _, ratio in group), max(ratio for _, ratio in group)
            if any(action != chosen and (relation == 'NONSHRINKING' or lower <= ratio <= upper)
                   for _, ratio, action in votes):
                continue
            rules.append(VolumeRule(regime, relation, chosen, supporting, lower, upper))
    return tuple(rules)


def _artifact(profiles, training_sha):
    return {'policy': POLICY, 'training_sha256': training_sha, 'profiles': [asdict(profile) for profile in profiles]}


def fit_entry_model(examples: tuple[ReviewedEntryExample, ...]) -> FrozenEntryModel:
    """Fit aggregate support and disagreement cells. Each chart counts once per rule."""
    grouped = {}
    seen = set()
    for row in examples:
        key = _chart_id(row)
        e = row.factors
        if (key in seen or not row.review_identity.strip() or row.near_zero not in (None, 'NEAR', 'FAR')
                or row.near_zero is None and not row.actions
                or row.near_zero == 'FAR' and row.actions
                or len({(a.counterfactual, a.evaluated_volume) for a in row.actions}) != len(row.actions)
                or row.actions and (e.previous_volume is None or e.previous_volume <= 0)
                or any(a.action not in ('OPEN', 'OBSERVE') or not a.evaluated_volume.is_finite() or a.evaluated_volume < 0
                       or not a.counterfactual and a.evaluated_volume != e.actual_volume for a in row.actions)):
            raise ValueError('ORIGINAL_LEARNED_ENTRY_TRAINING_IDENTITY')
        seen.add(key)
        grouped.setdefault(e.cross.scope, []).append(row)
    profiles = tuple(EntryProfile(scope, tuple(_fit_geometry(rows, sign) for sign in ('NEGATIVE', 'POSITIVE')),
                                  _fit_volume(rows), tuple(sorted({row.factors.cross.contract for row in rows})), len(rows))
                     for scope, rows in sorted(grouped.items(), key=lambda item: _sort_scope(item[0])))
    ordered = sorted(examples, key=lambda item: (_sort_scope(item.factors.cross.scope),
                                                 item.factors.cross.contract, item.factors.cross.bar_end))
    training_sha = _digest([asdict(row) for row in ordered])
    return FrozenEntryModel(profiles, training_sha, _digest(_artifact(profiles, training_sha)))


def entry_model_payload(model: FrozenEntryModel) -> dict:
    return _json_ready(_artifact(model.profiles, model.training_sha256) | {'model_sha256': model.model_sha256})


def load_entry_model(payload: dict, *, expected_sha256: str | None = None) -> FrozenEntryModel:
    body = dict(payload)
    digest = body.pop('model_sha256')
    if body['policy'] != POLICY or _digest(body) != digest or expected_sha256 not in (None, digest):
        raise ValueError('ORIGINAL_LEARNED_ENTRY_MODEL_IDENTITY')
    profiles = []
    for row in body['profiles']:
        geometry = tuple(SignedGeometry(**(point | {key: Decimal(point[key]) if point[key] is not None else None
                                                    for key in ('near_through', 'far_from', 'far_through')}))
                         for point in row['geometry'])
        volume = tuple(VolumeRule(**(rule | {key: Decimal(rule[key]) for key in ('min_ratio', 'max_ratio')}))
                       for rule in row['volume_rules'])
        profiles.append(EntryProfile(ChartScope(**row['scope']), geometry, volume,
                                     tuple(row['training_contracts']), row['training_charts']))
    if (len({p.scope for p in profiles}) != len(profiles)
            or any(tuple(g.sign for g in p.geometry) != ('NEGATIVE', 'POSITIVE') for p in profiles)):
        raise ValueError('ORIGINAL_LEARNED_ENTRY_MODEL_SCOPE')
    return FrozenEntryModel(tuple(profiles), body['training_sha256'], digest)


def evaluate_learned_entry(
    model: FrozenEntryModel, factors: EntryFactors | None, *, as_of: datetime,
    counterfactual_volume: Decimal | None = None,
) -> LearnedEntryDecision:
    """A research decision from frozen aggregate features; counterfactuals never carry intents."""
    hypothetical = counterfactual_volume is not None
    if (model.policy != POLICY or re.fullmatch(r'[0-9a-f]{64}', model.training_sha256) is None
            or _digest(_artifact(model.profiles, model.training_sha256)) != model.model_sha256):
        raise ValueError('ORIGINAL_LEARNED_ENTRY_MODEL_IDENTITY')

    def decision(status, *reasons, near='UNCONFIRMED', ratio=None, matched_rule=None, intent=None):
        return LearnedEntryDecision(status, reasons, model.model_sha256, near, ratio, hypothetical, matched_rule, intent,
                                    factors.daily_background if factors else 'UNCONFIRMED',
                                    factors.local_shape if factors else 'UNCONFIRMED')

    if as_of.utcoffset() is None:
        raise ValueError('ORIGINAL_LEARNED_ENTRY_AS_OF_INVALID')
    if factors is None or not factors.cross.bar_end <= factors.cross.confirmed_at <= as_of:
        return decision('WAIT_EVIDENCE', 'COMPLETED_CROSS_UNAVAILABLE')
    f = factors.cross
    if (not f.signal_source.strip() or not f.previous_source.strip()
            or re.fullmatch(rf'{re.escape(f.scope.product.upper())}[0-9]{{3,4}}', f.contract) is None):
        return decision('WAIT_EVIDENCE', 'MARKET_SOURCE_OR_PHYSICAL_SCOPE_UNPROVEN')
    profile = next((item for item in model.profiles if item.scope == f.scope), None)
    if profile is None:
        return decision('WAIT_EVIDENCE', 'SCOPE_NOT_REVIEWED')
    height = abs(f.height_points)
    geometry = next(item for item in profile.geometry if item.sign == _sign(f.height_points))
    if geometry.far_from is not None and geometry.far_from <= height <= geometry.far_through:
        return decision('DO_NOT_OPEN', 'FROZEN_SIGNED_FAR_SUPPORT', near='FAR')
    if height and (geometry.near_through is None or height > geometry.near_through):
        return decision('WAIT_EVIDENCE', 'SIGNED_NEAR_OR_FAR_BRACKET_UNPROVEN')
    if factors.regime == 'CONFIRMED_RANGE':
        return decision('DO_NOT_OPEN', 'CONFIRMED_RANGE_NO_NEW_ENTRY', near='NEAR')
    if factors.daily_background == 'UNCONFIRMED':
        return decision('WAIT_EVIDENCE', 'HIGHER_CONTEXT_UNPROVEN', near='NEAR')
    current = counterfactual_volume if hypothetical else factors.actual_volume
    if (not all(isinstance(value, Decimal) and value.is_finite() and value >= 0
                for value in (factors.actual_volume, factors.previous_volume, current)) or factors.previous_volume <= 0):
        return decision('WAIT_EVIDENCE', 'VOLUME_COMPARISON_UNPROVEN', near='NEAR')
    ratio = current / factors.previous_volume
    if factors.regime == 'UNCONFIRMED':
        return decision('WAIT_EVIDENCE', 'LOCAL_STRUCTURE_COMBINATION_UNPROVEN', near='NEAR', ratio=ratio)
    relation = 'LOWER' if ratio < 1 else 'NONSHRINKING'
    rules = tuple(rule for rule in profile.volume_rules if (rule.regime, rule.relation) == (factors.regime, relation)
                  and rule.min_ratio <= ratio <= rule.max_ratio)
    if len(rules) != 1:
        return decision('WAIT_EVIDENCE', 'SUPPORTED_VOLUME_AND_CONTEXT_COMBINATION_UNPROVEN', near='NEAR', ratio=ratio)
    rule = rules[0]
    intent = None
    if rule.action == 'OPEN' and not hypothetical:
        key = f'{POLICY}:{model.model_sha256}:{f.contract}:{f.scope.frequency}:{f.bar_end.astimezone(UTC).isoformat()}:{f.scope.side}'
        intent = EntryIntent(key, f.scope.product, f.contract, f.scope.side, f.confirmed_at, f.scope.frequency,
                             f.bar_end, date.fromisoformat(factors.trading_day))
    return decision(rule.action, 'FROZEN_SIGNED_NEAR_SUPPORT', factors.regime, 'MULTI_CHART_VOLUME_SUPPORT',
                    near='NEAR', ratio=ratio, matched_rule=rule, intent=intent)

"""Evidence-only entry and period conditions from Original reviews 09–11."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction

from .subing_original_period16 import review_period_collision


POLICY = 'subing_original_entry27_owner_conditions_v1'
SCENARIOS = ('actual', 'equal')
PERIODS = ('5m', '15m', '30m', '60m', '1d')
SIDES = ('LONG', 'SHORT')
REVIEWED_SHORT = frozenset({('jm', '30m'), ('jm', '60m'), ('sa', '30m')})


@dataclass(frozen=True, slots=True)
class ShortFacts:
    product: str
    contract: str
    frequency: str
    trading_day: date
    bar_end: datetime
    confirmed_at: datetime
    previous_end: datetime
    previous_confirmed_at: datetime
    source: str
    previous_source: str
    height: Decimal
    close: Decimal
    local_ema: Decimal | None
    previous_local_ema: Decimal | None
    daily_regime: str
    volume: Decimal
    previous_volume: Decimal
    duration_pair: tuple[int, int, bool] | None = None

    @property
    def slope(self):
        if self.local_ema is not None and self.previous_local_ema is not None:
            return self.local_ema - self.previous_local_ema
        return None


@dataclass(frozen=True, slots=True)
class Anchor:
    identity: str
    facts: ShortFacts
    geometry: str
    actual: str | None
    equal: str | None


@dataclass(frozen=True, slots=True)
class Finding:
    action: str
    reason: str
    geometry: str = 'UNPROVEN'
    donors: tuple[str, ...] = ()
    intent: None = None


@dataclass(frozen=True, slots=True)
class PullbackSupport:
    product: str
    contract: str
    frequency: str
    bar_end: datetime
    confirmed_at: datetime
    source: str


def _aware(at):
    return isinstance(at, datetime) and at.utcoffset() is not None


def _finite(amount):
    return isinstance(amount, Decimal) and amount.is_finite()


def _visible(facts, as_of):
    return (all(map(_aware, (facts.bar_end, facts.confirmed_at, facts.previous_end, facts.previous_confirmed_at, as_of)))
            and facts.previous_end <= facts.previous_confirmed_at < facts.bar_end <= facts.confirmed_at <= as_of
            and facts.frequency in PERIODS and facts.product and facts.contract and facts.source and facts.previous_source
            and facts.source != facts.previous_source and _finite(facts.height) and _finite(facts.close) and facts.close > 0
            and all(value is None or _finite(value) for value in (facts.local_ema, facts.previous_local_ema)))


def strict_short(facts: ShortFacts, *, as_of) -> Finding:
    if (facts.product, facts.frequency) not in REVIEWED_SHORT:
        return Finding('WAIT_EVIDENCE', 'OWNER_SHORT_SCOPE_UNPROVEN')
    if not _visible(facts, as_of):
        return Finding('WAIT_EVIDENCE', 'SAME_PHYSICAL_COMPLETED_PREFIX_REQUIRED')
    if facts.slope is None:
        return Finding('WAIT_EVIDENCE', 'LOCAL_EMA_SLOPE_UNPROVEN')
    if facts.slope > 0:
        return Finding('DO_NOT_OPEN', 'U03_U06_POSITIVE_LOCAL_EMA_SLOPE_VETO')
    return Finding('WAIT_EVIDENCE', 'ORIGINAL_SHORT_POSITIVE_ENTRY_RULE_UNPROVEN')


def _same_scope(target, evidence):
    return (target.product, target.frequency) == (evidence.product, evidence.frequency) and target.height * evidence.height > 0


def _bounds(facts):
    return abs(Fraction(facts.height)), abs(Fraction(facts.height) / Fraction(facts.close))


def _dominated(target, observed, label):
    return all(a <= b if label == 'NEAR' else a >= b for a, b in zip(_bounds(target), _bounds(observed), strict=True))


def _volume_ratio(facts, lane):
    if _finite(facts.volume) and facts.volume > 0 and _finite(facts.previous_volume) and facts.previous_volume > 0:
        return Fraction(facts.volume) / Fraction(facts.previous_volume) if lane == 'actual' else Fraction(1)
    return None


def _volume_group(ratio):
    return (ratio > 1) - (ratio < 1)


def research_short(facts: ShortFacts, anchors: tuple[Anchor, ...], *, as_of, lane='actual', match_duration=False) -> Finding:
    """Use only observed same-scope action ranges. Do not bridge opposite actions."""
    if lane not in SCENARIOS:
        raise ValueError('ENTRY27_VOLUME_SCENARIO')
    official = strict_short(facts, as_of=as_of)
    if official.reason in ('SAME_PHYSICAL_COMPLETED_PREFIX_REQUIRED', 'OWNER_SHORT_SCOPE_UNPROVEN'):
        return official
    donors = tuple(row for row in anchors if _same_scope(facts, row.facts)
                   and facts.trading_day != row.facts.trading_day and facts.source != row.facts.source
                   and (facts.contract, facts.bar_end) != (row.facts.contract, row.facts.bar_end)
                   and _visible(row.facts, row.facts.confirmed_at))
    geometric = {label: tuple(row for row in donors if row.geometry == label and _dominated(facts, row.facts, label))
                 for label in ('NEAR', 'FAR')}
    supported = tuple(label for label, rows in geometric.items() if rows)
    geometry = supported[0] if len(supported) == 1 else 'UNPROVEN'
    if official.action == 'DO_NOT_OPEN':
        return Finding(official.action, official.reason, geometry)
    if geometry == 'UNPROVEN':
        return Finding('WAIT_EVIDENCE', 'SIGNED_DUAL_DISTANCE_UNPROVEN_OR_CONFLICTING')
    ratio = _volume_ratio(facts, lane)
    if (ratio is None or facts.slope is None or facts.slope == 0 or facts.close >= facts.local_ema
            or facts.daily_regime == 'UNPROVEN'):
        return Finding('WAIT_EVIDENCE', 'VOLUME_OR_DECLINING_LOCAL_CONTEXT_UNPROVEN', geometry)
    if match_duration and facts.duration_pair is None:
        return Finding('WAIT_EVIDENCE', 'AUTHORITATIVE_BUCKET_PAIR_UNPROVEN', geometry)

    def comparable(row):
        r = row.facts
        return (r.slope is not None and r.slope < 0 and r.close < r.local_ema and r.daily_regime == facts.daily_regime
                and (not match_duration or r.duration_pair == facts.duration_pair))

    action_rows = tuple(row for row in donors if row.geometry == geometry and comparable(row) and getattr(row, lane))
    if geometry == 'FAR':
        eligible = tuple(row.identity for row in geometric['FAR'] if row in action_rows and getattr(row, lane) == 'DO_NOT_OPEN')
        return (Finding('DO_NOT_OPEN', 'SAME_CONTEXT_FAR_REFUSAL', geometry, eligible) if eligible
                else Finding('WAIT_EVIDENCE', 'FAR_ACTION_NOT_ISOLATED_FROM_OTHER_VETOES', geometry))
    grouped = {}
    for row in action_rows:
        peer_ratio = _volume_ratio(row.facts, lane)
        if peer_ratio is not None and _volume_group(peer_ratio) == _volume_group(ratio):
            grouped.setdefault(getattr(row, lane), []).append((peer_ratio, row))
    supported_actions = {}
    for action, observations in grouped.items():
        points = [value for value, _ in observations]
        if min(points) <= ratio <= max(points) and any(_dominated(facts, row.facts, 'NEAR') for _, row in observations):
            supported_actions[action] = tuple(row.identity for _, row in observations)
    if len(supported_actions) == 1:
        action, = supported_actions
        return Finding(action, 'WITHIN_OBSERVED_SAME_ACTION_VOLUME_RANGE', geometry, supported_actions[action])
    reasons = 'CONFLICTING_OBSERVED_ACTION_RANGES' if supported_actions else 'OUTSIDE_OBSERVED_SAME_ACTION_VOLUME_RANGE'
    return Finding('WAIT_EVIDENCE', reasons, geometry, tuple(sorted({row.identity for rows in grouped.values() for _, row in rows})))


def management_reverse_action(*, quantity, position_side, active_frequency, completed_frequency, cross_side,
                              existing_exit=False):
    """Action only for an independently reconstructed complete same-contract cross."""
    if (type(quantity) is not int or quantity < 0 or position_side not in (None, *SIDES)
            or cross_side not in (None, *SIDES) or type(existing_exit) is not bool
            or active_frequency not in (None, *PERIODS) or completed_frequency not in PERIODS):
        raise ValueError('ENTRY27_MANAGED_REVERSE_INPUT')
    if existing_exit:
        return 'KEEP_EXISTING_EXIT'
    if not quantity or position_side is None or active_frequency != completed_frequency or cross_side in (None, position_side):
        return 'NO_REVERSE_ACTION'
    return 'REDUCE_ONE' if quantity > 1 else 'WAIT_MANAGEMENT_EMA'


def review_period27(cursor, state, *, incoming, background, verified_pullback_support=None, **clock):
    """Partial same-side sizing and adding remain conditional on separate evidence."""
    collision = review_period_collision(cursor, state, incoming=tuple(incoming), background=background, **clock)
    if collision.finalized.status != 'REVIEWED':
        return collision, collision.finalized.status
    if state.pending_entry is not None or state.exit_state and state.exit_state.pending is not None:
        return collision, 'KEEP_EXISTING_OBLIGATION'
    if not state.quantity:
        qualified = collision.independently_qualified
        if (state.product == 'jm' and len(qualified) == 4
                and {fact.frequency for fact in qualified if fact.side == 'LONG'} == {'15m', '30m', '60m', '1d'}
                and not any(fact.side == 'SHORT' for fact in collision.finalized.sequence.crosses)):
            return collision, 'A17_EXISTING_FOUR_PERIOD_ONE_OPEN_DAILY_RULE'
        return collision, ('WAIT_RECENT_ONE_OR_TWO_PERIOD_SELECTION' if collision.independent_relation == 'SAME_SIDE'
                           else 'WAIT_INDEPENDENT_ENTRY_QUALIFICATION')
    management = state.period.active_frequency
    sequence = collision.finalized.sequence
    if sequence.active_protection:
        return collision, 'REVIEW_ACTIVE_PROTECTION_FIRST'
    cross = next((fact for fact in sequence.crosses if fact.frequency == management), None)
    if cross is not None:
        action = management_reverse_action(quantity=state.quantity, position_side=state.exit_state.side,
                                           active_frequency=management, completed_frequency=cross.frequency, cross_side=cross.side)
        if action != 'NO_REVERSE_ACTION':
            return collision, action
    support = verified_pullback_support
    if support is None:
        return collision, 'KEEP_POSITION_NO_CONFIRMED_PULLBACK_SUPPORT'
    if ((support.product, support.contract, support.frequency, support.bar_end)
            != (state.product, state.contract, management, clock['endpoint']) or not support.source
            or not _aware(support.confirmed_at) or not support.bar_end <= support.confirmed_at <= clock['as_of']):
        raise ValueError('ENTRY27_PULLBACK_SUPPORT_IDENTITY_OR_CLOCK')
    return collision, 'RECHECK_ADD_ONLY_QUANTITY_AND_TRIGGER_UNPROVEN'

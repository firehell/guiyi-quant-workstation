"""Conditional cross-chart identification, not a fitted threshold or trade instruction."""
from __future__ import annotations

from fractions import Fraction

from guiyi_quant import subing_original_boundary as b


def quantities(f):
    for value in (f.previous_volume, f.actual_volume):
        if not b._decimal(value, positive=True) or int(value) != value:
            raise ValueError('TRANSFER17_QUANTITY')
    return {'actual': int(f.actual_volume), **{
        str(p): (int(f.previous_volume) * p + 50) // 100 for p in (95, 97, 99, 100)}}


def bounds(votes):
    """votes are (value, low-side classification, chart); allow either side to be empty."""
    lo = max((v for v, left, _ in votes if left), default=None)
    hi = min((v for v, left, _ in votes if not left), default=None)
    return dict(lo=lo, hi=hi, charts=sorted({k for _, _, k in votes}),
                at_lo=sorted({k for v, left, k in votes if left and v == lo}),
                at_hi=sorted({k for v, left, k in votes if not left and v == hi}))


def identify(zone, target, left, right):
    lo, hi = zone['lo'], zone['hi']
    if lo is not None and hi is not None and lo >= hi:
        return 'CONFLICT'
    if lo is not None and target <= lo:
        return left
    if hi is not None and target >= hi:
        return right
    return 'GAP' if lo is not None and hi is not None else 'NO_SUPPORT'


def probe(f, examples, *, as_of, prior=False):
    if not b._aware(as_of) or not b._market_valid(f, as_of):
        raise ValueError('TRANSFER17_MARKET')
    scenarios = quantities(f)
    donors = tuple(b._comparables(f, examples, prior))
    cross = f.cross
    axes = {}
    for name, scaled in (('points', False), ('relative', True)):
        def measure(c, scale=scaled):
            return abs(Fraction(c.height_points)) / (Fraction(c.close) if scale else 1)

        zone = bounds([(measure(r.factors.cross), r.near_zero == 'NEAR', r.review_identity)
                       for r in donors if r.near_zero and r.factors.cross.height_points * cross.height_points > 0])
        value = measure(cross)
        axes[name] = dict(zone, target=value, result=identify(zone, value, 'NEAR', 'FAR'))
    results = {axis['result'] for axis in axes.values()}
    geometry = next(iter(results)) if len(results) == 1 else 'UNRESOLVED'
    votes = []
    if f.regime not in ('CONFIRMED_RANGE', 'UNCONFIRMED') and f.daily_background != 'UNCONFIRMED':
        for row in donors:
            if row.factors.regime != f.regime or not row.actions:
                continue
            quantities(row.factors)
            for label in row.actions:
                ratio = Fraction(label.evaluated_volume) / Fraction(row.factors.previous_volume)
                votes.append((ratio, label.action == 'OBSERVE', row.review_identity))
    zone = bounds(votes)
    return dict(geometry=geometry, axes=axes, volume=zone,
                quantities=scenarios, ratios={key: Fraction(q, int(f.previous_volume)) for key, q in scenarios.items()},
                donors=sorted(r.review_identity for r in donors), intent=None)


def volume(result, ratio):
    return identify(result['volume'], ratio, 'OBSERVE', 'OPEN')


def conditional(result, ratio):
    if result['geometry'] == 'FAR':
        return 'DO_NOT_OPEN'
    if result['geometry'] != 'NEAR':
        return 'UNCONFIRMED'
    value = volume(result, ratio)
    return value if value in ('OPEN', 'OBSERVE') else 'UNCONFIRMED'

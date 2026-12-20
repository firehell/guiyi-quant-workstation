from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

import pytest

from scripts.research import subing_adaptive_scale49 as scale


AT = datetime(2023, 8, 23, 2, 45, tzinfo=timezone.utc)


def _point(contract='JM2401', at=AT, distance=Fraction(1), height='1'):
    return scale.Point('2023', 'jm', '15m', contract, at.date().isoformat(), at,
                       at + timedelta(microseconds=1), 'market:' + at.isoformat(), Decimal(height),
                       Decimal(100), Decimal(1), distance, 'LONG', None, 'UNPROVEN', None)


def _owner(code, offset, n=20):
    last = AT - timedelta(days=offset)
    return scale.Owner(code, last.date().isoformat(), last,
                       tuple(_point(code, at=last-timedelta(hours=1, minutes=15*i)) for i in range(n)))


def test_same_month_future_delivery_and_unfinished_owners_are_excluded():
    older = _owner('JM2309', 3)
    same = _owner('JM2401', 4)
    higher = _owner('JM2405', 10)
    unfinished = _owner('JM2305', 0)
    missing_close = scale.Owner('JM2301', '2023-01-08', None, ())
    references = scale._reference(scale._older_owners(_point(), (same, higher, older, unfinished, missing_close)))
    assert references.contracts == ('JM2309',)
    assert references.count == 20
    assert references.last_reference < AT


def test_fixed_ratio_edges_and_evidence_floor():
    full = scale._reference((_owner('JM2309', 3),))
    assert scale._judge(_point(distance=Fraction(1, 2)), full)['verdict'] == 'NEAR'
    assert scale._judge(_point(distance=Fraction(2)), full)['verdict'] == 'FAR'
    assert scale._judge(_point(), full)['verdict'] == 'UNPROVEN'
    sparse = scale._reference((_owner('JM2309', 3, n=19),))
    assert scale._judge(_point(distance=Fraction(1, 10)), sparse)['verdict'] == 'UNPROVEN'


def test_zero_and_unproven_current_scales_never_admit():
    full = scale._reference((_owner('JM2309', 3),))
    assert scale._judge(_point(distance=Fraction(0), height='0'), full)['reason'] == 'ZERO_TARGET_HEIGHT'
    assert scale._judge(_point(distance=None), full)['reason'] == 'TARGET_ATR20_UNPROVEN'
    empty = scale._judge(_point(), scale._reference(()))
    assert empty['count'] == 0 and empty['last_reference'] is None


def test_duplicate_or_late_donor_fails_closed():
    older = _owner('JM2309', 3)
    with pytest.raises(ValueError, match='DUPLICATE_DONOR'):
        scale._reference((older, older))
    late = _point('JM2309', at=older.completed_at)
    with pytest.raises(ValueError, match='DONOR_CLOCK'):
        scale._reference((scale.Owner(older.contract, older.last_day, older.completed_at, (late,)),))


def test_verdicts_exposes_aware_bar_end_keys_and_explicit_clock_evidence(monkeypatch):
    wrapped = scale._wire(scale._judge(_point(), scale._reference(())))
    monkeypatch.setattr(scale, '_market_cache', lambda: {'entries': [wrapped]})
    row = scale.verdicts()[('JM2401', '15m', AT)]
    assert row['target_source'] == _point().target_source
    assert row['known_at'] == _point().known_at.isoformat()
    assert row['source'] and row['last_reference'] is None

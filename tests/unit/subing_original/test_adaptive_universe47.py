from collections import deque
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest

from scripts.research.subing_adaptive_universe47 import (
    CLOCK,
    FREQUENCIES,
    PLAN,
    SCHEMA,
    _geometry,
    _store,
    _upper,
    factor_rows,
    load_segment,
)


START = datetime(2024, 1, 2, 1, tzinfo=timezone.utc)
DAY = date(2024, 1, 2)
D = Decimal


def _physical(at, close):
    point = SimpleNamespace(bar_end=at, trading_day=DAY, open=D(close), high=D(close)+1, low=D(close)-1,
                            close=D(close), volume=D(4), turnover=D(close)*4, open_interest=None)
    return point


def test_missing_endpoint_resets_indicators_and_volume_comparison():
    expected = tuple((START+i*timedelta(minutes=15), DAY) for i in range(80))
    prices = {key: _physical(key[0], 100+i) for i, key in enumerate(expected) if i != 40}
    rows = list(factor_rows('15m', expected, prices, {}, first=DAY))
    assert rows[39]['factor_ready']
    assert rows[39]['volume_ratio'] == '1'
    assert rows[40]['quality'] == 'MISSING_CANONICAL_ENDPOINT'
    assert rows[40]['completed'] is False
    assert rows[41]['ema'] is None and rows[41]['volume_ratio'] is None
    assert rows[41]['epoch'] > rows[39]['epoch']
    assert rows[41]['confirmed_at'] == rows[41]['bar_end'] + CLOCK
    assert list(factor_rows('15m', expected[:54], prices, {}, first=DAY)) == rows[:54]


def test_upper_excludes_same_clock_and_does_not_skip_missing_endpoint():
    rows = [dict(bar_end=START+timedelta(minutes=30*i), epoch=0, quality='VERIFIED', close=D(110+i),
                 ema=D(105+i), source=f'source:{i}') for i in range(4)]
    for row in rows:
        row['confirmed_at'] = row['bar_end'] + CLOCK
    ends = [row['bar_end'] for row in rows]
    selected = _upper(dict(at=ends[-1], close=D(100)), rows, ends)
    assert selected['bar_end'] == ends[-2]
    assert selected['previous_end'] == ends[-3]
    assert selected['direction'] == 'UP'
    assert selected['current_close_minus_ema'] == -7
    rows[2]['quality'] = 'MISSING_CANONICAL_ENDPOINT'
    withheld = _upper(dict(at=ends[-1], close=D(100)), rows, ends)
    assert withheld['status'] == 'UPPER_GAP_OR_WARMING'


def test_frozen_geometry_requires_all_four_votes_and_strict_history():
    prior = [dict(known_at=START+timedelta(days=i-60), source=f'market:{i}',
                  values=dict.fromkeys(('price', 'atr20'), Fraction(1 if i%2 == 0 else 4)))
             for i in range(60)]
    independent = deque(prior[-20:], maxlen=20)
    signed = deque(prior, maxlen=60)
    target = dict(at=START, height=D(1), values=dict.fromkeys(('price', 'atr20'), Fraction(1)))
    half, relative = _geometry(target, independent, signed)
    assert half['verdict'] == relative['verdict'] == 'NEAR'
    assert half['ratio'] == '2/5'
    assert _geometry(target, independent, deque(prior[1:]))[1]['verdict'] == 'UNPROVEN'
    prior[-1]['known_at'] = START
    with pytest.raises(ValueError, match='MEDIAN_LOOKAHEAD'):
        _geometry(target, independent, signed)


def test_exact_zero_and_zero_reference_median_abstain():
    prior = [dict(known_at=START+timedelta(days=i-60), source=f'market:{i}',
                  values=dict.fromkeys(('price', 'atr20'), Fraction(1))) for i in range(60)]
    target = dict(at=START, height=D(0), values=dict.fromkeys(('price', 'atr20'), Fraction(0)))
    half, relative = _geometry(target, prior[-20:], prior)
    assert half['verdict'] == relative['verdict'] == 'UNPROVEN'
    assert half['reason'] == 'BACKGROUND_SCOPE_OR_COMPLETION_UNPROVEN'
    assert half['ratio'] is None
    for row in prior:
        row['values']['price'] = Fraction(0)
    target = dict(at=START, height=D(2), values=dict.fromkeys(('price', 'atr20'), Fraction(2)))
    assert _geometry(target, prior[-20:], prior)[0]['reason'] == 'ZERO_REFERENCE_MEDIAN'


def test_completed_segment_receipt_checks_content_identity(tmp_path):
    path = tmp_path / 'receipt.json'
    payload = dict(schema=SCHEMA, protocol=PLAN, product='jm', frequencies={
        frequency: dict(status='VERIFIED', bars=[]) for frequency in FREQUENCIES},
        crossings={frequency: [] for frequency in FREQUENCIES})
    result = _store(path, payload)
    assert load_segment(path) == payload
    import_path = path.parent / f'{result["sha256"]}.json'
    import_path.write_bytes(b'{ }')
    with pytest.raises(ValueError, match='SEGMENT_DIGEST'):
        load_segment(path)

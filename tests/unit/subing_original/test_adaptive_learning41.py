from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest

from scripts.research.subing_adaptive_learning41 import (
    A27,
    SCALES,
    _learn,
    _trend,
    market_crosses,
)


AT = datetime(2026, 2, 6, 1, 15, tzinfo=timezone.utc)


def _reference(index, value):
    at = AT + timedelta(days=index)
    return dict(at=at, known_at=at, trading_day=at.date(), source=f'tape:{at.isoformat()}',
                height=Decimal(1), values=dict.fromkeys(SCALES, Fraction(value)))


def test_relative_breaks_need_full_60_and_ignore_future_references():
    recent = [_reference(index, 1 if index % 2 else 10) for index in range(-60, 0)]
    target = _reference(0, 1)
    verdict, proof = _learn(target, recent)
    assert verdict == 'NEAR'
    assert proof['20']['known_through'] < AT
    assert proof['60']['scales']['price']['thresholds'] == ['11/2']
    assert _learn(target, recent + [_reference(1, 1000)]) == (verdict, proof)
    assert _learn(target, recent[1:])[0] == 'UNPROVEN'


def test_scale_disagreement_abstains():
    recent = [_reference(index, 1 if index % 2 else 10) for index in range(-60, 0)]
    target = _reference(0, 1)
    target['values']['atr20'] = Fraction(9)
    assert _learn(target, recent)[0] == 'UNPROVEN'


def test_cross_scale_uses_prior_completed_bars_only():
    rows = []
    for index in range(24):
        at = AT + timedelta(minutes=15*index)
        rows.append(dict(bar_end=at, trading_day=date(2026, 2, 6), close='100', high='101', low='99',
                         dif=1 if index < 22 else 3, dea=2))
    rows[22].update(high='500')
    instance = dict(contract='JM2605', frequency='15m', source='unit')
    crosses = list(market_crosses(rows, **instance))
    assert crosses == list(market_crosses(rows[:23], **instance))
    assert crosses[0]['atr20'] == Decimal(2)
    assert crosses[0]['dif_peak20'] == Decimal(1)
    assert crosses[0]['values']['atr20'] == 1


def test_trend_needs_current_price_and_upper_slope_with_prior_confirmation():
    prior = AT - timedelta(minutes=30)
    bar = SimpleNamespace(product='jm', contract='JM2605', frequency='30m', completed=True, source_identity='unit',
                          bar_end=prior, confirmed_at=prior)
    average = SimpleNamespace(bar=bar, slope=Decimal(-1), close_minus_average=Decimal(5))
    adjacent = SimpleNamespace(average=average, expected_end=prior)
    row = dict(side='SHORT', base_reason=A27, action='DO_NOT_OPEN', ratio='1/2')
    target = dict(at=AT, contract='JM2605', close=Decimal(99))
    upper = {prior: dict(ema='100', close='105')}
    complete = SimpleNamespace(reason='P17_RANGE_EXIT_CONFIRMED')
    assert _trend(row, target, adjacent, upper, complete)[0] == 'OPEN_SHORT'
    assert _trend(dict(row, ratio='3/4'), target, adjacent, upper, complete)[0] == 'WAIT_EVIDENCE'
    average.slope = Decimal(1)
    assert _trend(row, target, adjacent, upper, complete)[0] == 'WAIT_EVIDENCE'
    bar.confirmed_at = AT
    with pytest.raises(ValueError, match='ADJACENT_CLOCK'):
        _trend(row, target, adjacent, upper, complete)

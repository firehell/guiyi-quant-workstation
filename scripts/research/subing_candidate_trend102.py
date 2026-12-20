"""Causal higher-period filters for the frozen historical JM15 crossings."""

from bisect import bisect_left
from dataclasses import asdict
from datetime import date
from decimal import Decimal

from guiyi_quant.indicators import subing_range, subing_trend
from scripts.research.subing_adaptive_regime59 import AT, STOP, Bar
from scripts.research.subing_original_periods90 import adm, verify_crosses


POLICY = 'subing_candidate102_jm_higher_trend_v1'
VERSIONS = ('V0', 'V1', 'V2', 'V3', 'V4')
FREQUENCIES = ('30m', '60m')
RAW = frozenset(('UP', 'DOWN', 'NEUTRAL'))
CONFIRMED = frozenset(('TREND_UP', 'TREND_DOWN', 'RANGE'))
ACTIVE_BOX = frozenset(('RANGE_ACTIVE', 'RANGE_EXPANDING'))


def _check(condition, reason):
    if not condition:
        raise ValueError('CANDIDATE_TREND102_' + reason)


def _history(contract, frequency, rows, *, stop=STOP):
    """Keep one append-only trajectory per physical contract and frequency."""
    trend = regime = None
    prior = None
    observations = []
    for row in rows:
        bar = Bar.read(row, stop=stop)
        _check(row['quality'] == 'VERIFIED' and (prior is None or prior.known < bar.end),
               'PHYSICAL_PREFIX')
        if prior is None or prior.epoch != bar.epoch:
            trend = subing_trend.initial_state(contract, frequency)
            regime = subing_range.initial_state(contract, frequency)
        prices = dict(high=bar.high, low=bar.low, close=bar.close)
        identity = dict(contract=contract, frequency=frequency, bar_end=bar.end)
        trend, raw = subing_trend.step(trend, **identity,
                                       **{key: float(value) for key, value in prices.items()})
        atr = Decimal(str(raw.atr14)) if raw.atr14 is not None else None
        regime, point = subing_range.step(regime, **identity, **prices, atr=atr,
                                          trend_direction=raw.direction)
        observations.append((bar, raw, point))
        prior = bar
    return observations


def _prior(times, observations, at, *, stop=STOP):
    index = bisect_left(times, at) - 1
    _check(index >= 0, 'MISSING_PRIOR')
    bar, raw, point = observations[index]
    _check(bar.ready and bar.end < bar.known < at <= stop
           and raw.direction in RAW and point.regime in CONFIRMED, 'PRIOR_UNPROVEN')
    return bar, raw, point


def _inside(close, point):
    if point.phase not in ACTIVE_BOX:
        return False
    box = point.box
    _check(box is not None and box.confirmed_at <= point.at and box.lower <= box.upper,
           'ACTIVE_BOX')
    return box.lower <= close <= box.upper


def _allow(side, raw30, raw60, state30, state60, inside60):
    _check(side in ('LONG', 'SHORT') and raw30 in RAW and raw60 in RAW
           and state30 in CONFIRMED and state60 in CONFIRMED, 'DIRECTION')
    aligned, opposed = ('UP', 'DOWN') if side == 'LONG' else ('DOWN', 'UP')
    raw_pair = (raw30, raw60)
    state_pair = (state30, state60)
    trend, opposite = 'TREND_' + aligned, 'TREND_' + opposed
    v2 = trend in state_pair and opposite not in state_pair
    return {
        'V0': True,
        'V1': aligned in raw_pair and opposed not in raw_pair,
        'V2': v2,
        'V3': state60 == trend and state30 in (trend, 'RANGE'),
        'V4': v2 and not inside60,
    }


def _evidence(witness):
    bar, raw, point = witness
    return dict(at=bar.end, confirmed_at=bar.known, source=bar.source, epoch=bar.epoch,
                angle=raw.angle, direction=raw.direction, regime=point.regime, phase=point.phase,
                box=asdict(point.box) if point.box else None)


def build(q):
    """Derive labels from the certified market-only input already held by the caller."""
    execution, physical, _ = q
    days = execution.rank1_by_day
    _check(len(days) == 783 and min(days) == date(2023, 1, 3) and max(days) == date(2026, 3, 31)
           and set(physical) == set(days.values()), 'ARCHIVE_SCOPE')
    windows = adm._calendar(execution)
    result = {}
    for contract, part in physical.items():
        _check(part.product == 'jm' and part.contract == contract and not part.missing,
               'CONTRACT_IDENTITY')
        crosses = verify_crosses(part, '15m', windows)
        histories = {}
        for frequency in FREQUENCIES:
            verify_crosses(part, frequency, windows)
            history = _history(contract, frequency, part.data[frequency])
            histories[frequency] = ([bar.known for bar, _, _ in history], history)
        for row in crosses:
            at, known, side = AT(row['bar_end']), AT(row['confirmed_at']), row['direction']
            _check(at < known <= STOP and at not in result, 'SIGNAL_CLOCK')
            witness30, witness60 = (_prior(*histories[frequency], at) for frequency in FREQUENCIES)
            evidence30, evidence60 = _evidence(witness30), _evidence(witness60)
            raw30, raw60 = evidence30['direction'], evidence60['direction']
            state30, state60 = evidence30['regime'], evidence60['regime']
            close = Decimal(row['close'])
            _check(close.is_finite() and close > 0, 'SIGNAL_CLOSE')
            inside60 = _inside(close, witness60[2])
            result[at] = dict(contract=contract, at=at, confirmed_at=known, side=side,
                              source=row['source'], close=close, raw30=raw30, raw60=raw60,
                              state30=state30, state60=state60, inside60=inside60,
                              at30=evidence30['at'], at60=evidence60['at'],
                              evidence30=evidence30, evidence60=evidence60,
                              allow=_allow(side, raw30, raw60, state30, state60, inside60))
    _check(len(result) == 1379, 'CROSS_COUNT')
    return dict(sorted(result.items()))

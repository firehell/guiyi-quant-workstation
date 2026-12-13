from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

from guiyi_quant.subing_original_entry31 import MarketCross
from guiyi_quant.subing_original_entry32 import CrossPrefix
from guiyi_quant.subing_original_entry33 import estimate_background_geometry, evaluate_background_prefix
from tests.unit.subing_original.test_original_entry28 import AT
from tests.unit.subing_original.test_original_entry29 import adjacent
from tests.unit.subing_original.test_original_entry32 import _facts


def _prior(facts, minutes, *, close='1000', height='10', side='LONG'):
    bar = facts.market
    at = bar.bar_end - timedelta(minutes=minutes)
    previous = at - timedelta(minutes=15)
    return MarketCross(replace(bar, bar_end=at, confirmed_at=at, previous_end=previous,
                               previous_confirmed_at=previous, height=D(height), close=D(close),
                               source=f'bar:{at}', previous_source=f'bar:{previous}'), side)


def _background(facts):
    return tuple(_prior(facts, minutes * 15, height='10' if minutes % 2 else '-10',
                        side='SHORT' if minutes % 2 else 'LONG') for minutes in range(20, 0, -1))


def _prefix(facts, rows):
    bar = facts.market
    return CrossPrefix(bar.product, bar.contract, bar.frequency, bar.previous_end, 'locked-physical-prefix', tuple(rows))


def test_normalization_and_fixed_median_band_apply_before_volume_scenarios():
    near = _facts(height='15', close='3000')
    history = _prefix(near, _background(near))
    for volume in (None, D(50), D(89), D(100), D(120)):
        evidence, finding = evaluate_background_prefix(near, history, as_of=AT, hypothetical_volume=volume)
        assert (evidence.geometry, evidence.median_distance, evidence.ratio) == ('NEAR', '1/100', '1/2')
        assert (finding.action, finding.intent) == ('OPEN_LONG', None)
    far = _facts(height='10', close='500')
    evidence, finding = evaluate_background_prefix(far, history, as_of=AT)
    assert (evidence.geometry, evidence.ratio, finding.action) == ('FAR', '2', 'DO_NOT_OPEN')
    middle = _facts(height='10', close='1000')
    assert evaluate_background_prefix(middle, history, as_of=AT)[1].action == 'WAIT_EVIDENCE'


def test_last_twenty_are_strictly_prior_and_reject_a_late_latest_intersection():
    facts = _facts(height='1')
    history = _background(facts)
    clean = estimate_background_geometry(facts, _prefix(facts, history), as_of=AT)
    future = _prior(facts, -15, height='9999')
    old = _prior(facts, 315, height='999')
    assert clean == estimate_background_geometry(facts, _prefix(facts, (future, *reversed(history), old)), as_of=AT)
    last = history[-1]
    late = replace(last, market=replace(last.market, confirmed_at=AT))
    assert estimate_background_geometry(facts, _prefix(facts, (*history[:-1], late)), as_of=AT).reason == (
        'BACKGROUND_PRECEDING_CROSS_NOT_YET_CONFIRMED')
    more = _prior(facts, 315, height='8')
    assert estimate_background_geometry(facts, _prefix(facts, (more, *history[:-1], late)), as_of=AT).reason == (
        'BACKGROUND_PRECEDING_CROSS_NOT_YET_CONFIRMED')
    assert estimate_background_geometry(facts, _prefix(facts, history[:-1]), as_of=AT).count == 19
    wrong_contract = replace(last, market=replace(last.market, contract='JM2601'))
    assert estimate_background_geometry(facts, _prefix(facts, (*history[:-1], wrong_contract)), as_of=AT).reason == (
        'BACKGROUND_INVALID_CROSS_SOURCE')


def test_dedup_and_upper_veto_preserve_physical_and_decision_boundaries():
    facts = _facts(height='-1', side='SHORT')
    history = _background(facts)
    result = estimate_background_geometry(facts, _prefix(facts, (*history, history[-1])), as_of=AT)
    assert (result.geometry, result.count) == ('NEAR', 20)
    conflicted = replace(history[-1], market=replace(history[-1].market, close=D(864)))
    assert estimate_background_geometry(facts, _prefix(facts, (*history, conflicted)), as_of=AT).reason == (
        'BACKGROUND_CONFLICTING_CROSS_SOURCE')
    invalid_prefix = replace(_prefix(facts, history), covered_through=AT - timedelta(minutes=30))
    assert estimate_background_geometry(facts, invalid_prefix, as_of=AT).reason == 'BACKGROUND_CONTIGUOUS_PHYSICAL_PREFIX_REQUIRED'
    rejected = adjacent(facts.market, '30m', close='0.5')
    _, finding = evaluate_background_prefix(facts, _prefix(facts, history), as_of=AT, adjacent=rejected)
    assert (finding.action, finding.reason) == ('DO_NOT_OPEN', 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE')

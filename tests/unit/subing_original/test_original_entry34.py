from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

from guiyi_quant.subing_original_entry34 import compare_volume, estimate_swing_geometry, evaluate_entry
from tests.unit.subing_original.test_original_entry28 import AT, average
from tests.unit.subing_original.test_original_entry32 import _facts, _peer, _prefix


def _swings(facts):
    return tuple(_peer(facts, minutes=minutes, height=height, side=side)
                 for minutes, height, side in ((60, '60', 'LONG'), (45, '-10', 'SHORT'),
                                               (30, '8', 'LONG'), (15, '-40', 'SHORT')))


def test_both_prior_swings_and_both_distance_scales_are_required():
    near = _facts(height='20')
    evidence = estimate_swing_geometry(near, _prefix(near, *_swings(near)), as_of=AT)
    assert (evidence.geometry, evidence.near_boundary, evidence.far_boundary) == (
        'NEAR', ('20', '1/50'), ('60', '3/50'))
    split = _facts(height='20', close='500')
    assert estimate_swing_geometry(split, _prefix(split, *_swings(split)), as_of=AT).geometry == 'UNPROVEN'
    boundary = _facts(height='60')
    assert estimate_swing_geometry(boundary, _prefix(boundary, *_swings(boundary)), as_of=AT).geometry == 'UNPROVEN'
    far = _facts(height='61')
    result = evaluate_entry(far, _prefix(far, *_swings(far)), as_of=AT)
    assert (result[0].geometry, result[2].action, result[2].intent) == ('FAR', 'DO_NOT_OPEN', None)


def test_strict_prior_prefix_and_missing_physical_evidence():
    facts = _facts(height='20')
    history = _swings(facts)
    prefix = _prefix(facts, *history)
    correct = estimate_swing_geometry(facts, prefix, as_of=AT)
    future = _peer(facts, minutes=-15, height='1000', side='LONG')
    assert estimate_swing_geometry(facts, _prefix(facts, future, *history, history[0]), as_of=AT) == correct
    assert estimate_swing_geometry(facts, prefix, as_of=AT - timedelta(seconds=1)).geometry == 'UNPROVEN'
    for bad in (replace(history[0], market=replace(history[0].market, contract='JM2601')),
                replace(history[0], market=replace(history[0].market, confirmed_at=AT)),
                replace(history[0], side='SHORT')):
        assert estimate_swing_geometry(facts, _prefix(facts, bad, *history[1:]), as_of=AT).geometry == 'UNPROVEN'
    assert estimate_swing_geometry(facts, _prefix(facts, *history[1:]), as_of=AT).reason == 'TWO_COMPLETE_SWINGS_REQUIRED'


def test_volume_diagnostics_and_original_direction_rules_are_independent():
    facts = _facts(height='20')
    facts = replace(facts, market=replace(facts.market, duration_pair=(15, 15, False)))
    prefix = _prefix(facts, *_swings(facts))
    for qty, label in ((D(90), 'SHRINKING'), (D(100), 'EQUAL'), (D(110), 'EXPANDING')):
        _, volume, finding = evaluate_entry(facts, prefix, as_of=AT, hypothetical_volume=qty)
        assert (volume.relation, finding.action, finding.counterfactual, finding.intent) == (
            label, 'OPEN_LONG', True, None)
    shorter = replace(facts, market=replace(facts.market, duration_pair=(15, 5, False)))
    result = compare_volume(shorter, as_of=AT, hypothetical_volume=D(50))
    assert (result.relation, result.raw_ratio, result.per_minute_ratio) == ('UNEQUAL_BUCKET_DURATION', '1/2', '3/2')
    no_duration = replace(facts, market=replace(facts.market, duration_pair=None))
    assert compare_volume(no_duration, as_of=AT).relation == 'BUCKET_DURATION_UNPROVEN'
    no_volume = replace(facts, market=replace(facts.market, previous_volume=D(0)))
    assert compare_volume(no_volume, as_of=AT).relation == 'VOLUME_UNPROVEN'
    opposed = replace(facts, prior=(average(facts.market, '30m', slope='1'),
                                    average(facts.market, '60m', slope='-1')))
    assert evaluate_entry(opposed, prefix, as_of=AT)[2].reason == 'A16_OPPOSITE_30M_AND_60M_AVERAGES'

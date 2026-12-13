from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor
from guiyi_quant.subing_original_entry30 import ReviewedGeometry
from guiyi_quant.subing_original_entry31 import (
    FiveMinuteUpper, MarketCross, estimate_prefix_geometry, evaluate_entry, evaluate_prefix, review_five_minute_upper,
)
from tests.unit.subing_original.test_original_entry28 import AT, average, market
from tests.unit.subing_original.test_original_entry29 import adjacent


def _sample(day, points, side='LONG'):
    return MarketCross(market(day, frequency='15m', height=str(points)), side)


def _long(points):
    base = market(frequency='15m', height=str(points))
    return EntryFacts(replace(base, previous_local_ema=D(999)), 'LONG', 'EMA21',
                      tuple(average(base, period, slope='1') for period in ('30m', '60m')))


def test_a32_requires_the_prior_15m_ema_and_checks_price_even_when_local_fit_is_near():
    local = market(frequency='5m')
    facts = EntryFacts(local, 'SHORT', 'SMA21')
    label = ReviewedGeometry(GeometryAnchor('near', market(-2, frequency='5m', height='-4'), 'SHORT', 'NEAR'),
                             AT - timedelta(days=1), 'owner:old')
    ema_above = FiveMinuteUpper(adjacent(local, '15m', close='0.5', slope='-2'))
    sma_below = FiveMinuteUpper(adjacent(local, '15m', close='-0.5'), basis='SMA21')
    assert review_five_minute_upper(facts, sma_below) == 'A32_STRICT_PRIOR_15M_EMA21_REQUIRED'
    assert evaluate_entry(facts, (label,), as_of=AT, five_minute_upper=sma_below).action == 'WAIT_EVIDENCE'
    stopped = evaluate_entry(facts, (label,), as_of=AT, five_minute_upper=ema_above)
    assert (stopped.action, stopped.reason, stopped.intent) == ('DO_NOT_OPEN', 'A32_PRIOR_15M_CLOSE_ABOVE_EMA21', None)
    below = FiveMinuteUpper(adjacent(local, '15m', close='-0.5', slope='1'))
    assert evaluate_entry(facts, (label,), as_of=AT, five_minute_upper=below).action == 'OPEN_SHORT'
    for stale in (FiveMinuteUpper(adjacent(local, '15m', minutes=0)),
                  FiveMinuteUpper(replace(below.witness, expected_end=AT - timedelta(minutes=20))),
                  FiveMinuteUpper(adjacent(local, '30m'))):
        assert evaluate_entry(facts, (label,), as_of=AT, five_minute_upper=stale).action == 'WAIT_EVIDENCE'


def test_prefix_excludes_same_day_wrong_direction_side_and_future_confirmation():
    facts = _long(2)
    history = tuple(_sample(-i, i + 4) for i in range(1, 17))
    invalid = (_sample(0, 99), _sample(1, 99), _sample(-21, -1), _sample(-22, 100, 'SHORT'),
               replace(_sample(-23, 1000), market=replace(_sample(-23, 1000).market, confirmed_at=AT)))
    known = estimate_prefix_geometry(facts, history, as_of=AT)
    assert (known.geometry, known.samples, known.trading_days, known.point_bounds) == ('NEAR', 16, 16, ('8', '16'))
    assert known == estimate_prefix_geometry(facts, (*invalid, *reversed(history), history[0]), as_of=AT)
    assert estimate_prefix_geometry(facts, history[:10], as_of=AT).geometry == 'UNPROVEN'
    same_physical = replace(history[0], market=replace(history[0].market, source='different-proof'))
    assert estimate_prefix_geometry(facts, (*history, same_physical), as_of=AT).reason == 'PREFIX_CONFLICTING_BAR_IDENTITIES'


def test_prefix_near_far_and_middle_plus_volume_variants_leave_no_intents():
    history = tuple(_sample(-i, i + 4) for i in range(1, 17))
    for volume in (None, D(89), D(100), D(120)):
        near, open_result = evaluate_prefix(_long(7), history, as_of=AT, hypothetical_volume=volume)
        middle, wait_result = evaluate_prefix(_long(11), history, as_of=AT, hypothetical_volume=volume)
        far, refuse_result = evaluate_prefix(_long(21), history, as_of=AT, hypothetical_volume=volume)
        assert (near.geometry, open_result.action, open_result.intent) == ('NEAR', 'OPEN_LONG', None)
        assert (middle.geometry, wait_result.action) == ('UNPROVEN', 'WAIT_EVIDENCE')
        assert (far.geometry, refuse_result.action) == ('FAR', 'DO_NOT_OPEN')
    veto = replace(_long(7), prior=(average(_long(7).market, '30m', slope='1'),
                                   average(_long(7).market, '60m', slope='-1')))
    assert evaluate_prefix(veto, history, as_of=AT)[1].reason == 'A16_OPPOSITE_30M_AND_60M_AVERAGES'


def test_context_uses_relative_history_but_does_not_leak_a_late_answer_or_current_day():
    from guiyi_quant.subing_original_entry31 import compare_reviewed_context

    history = tuple(_sample(-i, 70) for i in range(3, 21))
    facts = _long(15)
    profile = estimate_prefix_geometry(facts, history, as_of=AT)
    assert (profile.prior_median, profile.distance_over_median) == ('70', '3/14')
    donor = _sample(-1, 18).market
    anchor = ReviewedGeometry(GeometryAnchor('earlier', donor, 'LONG', 'NEAR'), AT, 'source')
    assert compare_reviewed_context(facts, (anchor,), history, known_at=AT) == ('NEAR', ('earlier',), ())
    for other in (replace(anchor, known_by=AT + timedelta(minutes=1)),
                  replace(anchor, anchor=replace(anchor.anchor, market=facts.market)),
                  replace(anchor, anchor=replace(anchor.anchor, side='SHORT')),
                  replace(anchor, anchor=replace(anchor.anchor, market=_sample(-16, 18).market))):
        assert compare_reviewed_context(facts, (other,), history, known_at=AT) == ('UNPROVEN', (), ())
    assert compare_reviewed_context(facts, (anchor,), history[:6], known_at=AT) == ('UNPROVEN', (), ())

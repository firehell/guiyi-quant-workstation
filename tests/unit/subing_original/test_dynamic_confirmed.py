"""Controlled management bars and fill callbacks only. No replay or owner labels."""
from dataclasses import replace
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.account import Lot
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_dynamic_confirmed as rules
from tests.unit.subing_original.test_course_holding import DAY, KEY, MINUTE, START, Study


def study(side='LONG', freq='15m', qty=4, box=False):
    p = Study(side, freq, qty)
    physical = p.physical[KEY]
    points = {f: {end: dict(source=row['source'], ready=True, confirmed_at=row['confirmed_at'],
                            confirmed_divergence=None, recent_low=None, recent_high=None)
                  for end, row in zip(physical.ends[f], series, strict=True)} for f, series in physical.data.items()}
    p.m = p.managers[KEY] = rules.ConfirmedManager(physical, p.book, p.managed, 'daily', points)
    p.m.queue(EntryIntent('open', 'rb', KEY, side, START + rules.base.p9.TICK, freq, START, DAY))
    if box:
        low, high = ('100', '110') if side == 'SHORT' else ('90', '100')
        p.m.box = D(low if side == 'SHORT' else high)
        points[freq][START].update(box_low=low, box_high=high, break_side=side,
                                   box_known_at=(START - MINUTE).isoformat(), break_at=START.isoformat())
    else:
        physical.data[freq][0].update(high='100', low='100', close='100')
    p.m.receive(p.book.round_legs[KEY][0])
    return p


def reduce(p, n, amount=None):
    """Model the book after a validated native partial or full reduction callback."""
    order = p.book.pending_exits[KEY]
    assert order.action == 'REDUCE'
    at = START + n * MINUTE
    amount = amount or order.remaining
    fill = replace(p.book.round_legs[KEY][0], action='REDUCE', quantity=amount, decision_id=order.intent_id,
                   fill_id='fill-' + str(n), fill_at=at, bar_end=at, fee_kind='close_today')
    p.book.round_legs[KEY].append(fill)
    p.book.positions[KEY].lots = [Lot(p.m.state.quantity - amount, D(100), DAY)]
    if order.remaining == amount:
        del p.book.pending_exits[KEY]
    else:
        p.book.pending_exits[KEY] = replace(order, remaining=order.remaining - amount)
    p.m.receive(fill)
    assert p.m.pending == p.book.pending_exits.get(KEY)
    return fill


def long_bar(p, n, close, ema=90, **fields):
    p.step(n, close=str(close), low=str(close - 1), high=str(close + 1), ema=str(ema), **fields)


def short_bar(p, n, close, **fields):
    long_bar(p, n, close, ema=115, **fields)


def test_b16_proxy_after_one_held_low_then_b20_only_with_its_own_fill():
    p = study()
    long_bar(p, 15, 99)
    assert p.m.pending.quantity == 1 and p.m.state.quantity == 4
    first = reduce(p, 16)
    long_bar(p, 30, 101)
    long_bar(p, 45, 99)
    assert p.m.pending.reasons == (rules.B16,) and p.m.pending.quantity == 1
    assert first.fill_id in p.m.pending.evidence_ids and p.m.state.quantity == 3
    second = reduce(p, 46)
    with pytest.raises(ValueError):
        p.m.receive(second)
    long_bar(p, 60, 97)
    assert p.m.pending.reasons == (rules.B20,) and p.m.pending.quantity == 2
    assert second.fill_id in p.m.pending.evidence_ids and p.m.state.quantity == 2
    assert p.managed[-1]['evidence_scope'] == 'CROSS_PRODUCT_PROXY'


def test_third_breach_before_second_fill_does_not_turn_fourth_into_third():
    p = study()
    long_bar(p, 15, 99)
    reduce(p, 16)
    long_bar(p, 30, 101)
    long_bar(p, 45, 99)
    old = p.m.pending
    long_bar(p, 60, 97)
    assert p.m.pending == old
    reduce(p, 61)
    long_bar(p, 75, 95)
    assert p.m.pending is None and p.managed[-1]['breaks'] == 4


@pytest.mark.parametrize('gap,expected', [(1, None), (2, None), (3, rules.h28.B15_CLEAR), (4, rules.h22.LONG_GAP)])
def test_exact_gap_and_whole_candle_clearance(gap, expected):
    p = study()
    long_bar(p, 15, 99)
    reduce(p, 16)
    for i in range(gap):
        long_bar(p, 30 + 15*i, 101)
    long_bar(p, 30 + 15*gap, 99, ema=98)
    if expected:
        assert p.m.pending.reasons == (expected,)
        assert p.m.pending.quantity == (3 if gap == 3 else 1)
    else:
        assert not p.m.pending


@pytest.mark.parametrize('width,reason', [(15, None), (30, rules.h28.S5_SECOND), (60, rules.h27.S3)])
def test_short_consecutive_second_is_period_specific(width, reason):
    p = study('SHORT', f'{width}m')
    short_bar(p, width, 101)
    reduce(p, width + 1)
    short_bar(p, width * 2, 103)
    if not reason:
        assert not p.m.pending
        return
    assert p.m.pending.reasons == (reason,) and p.m.pending.quantity == 1
    reduce(p, width * 2 + 1)
    short_bar(p, width * 3, 105)
    if width == 30:
        assert p.m.pending.reasons == (rules.h28.S5_THIRD,) and p.m.pending.quantity == 2
    else:
        assert not p.m.pending


@pytest.mark.parametrize('late', [True, False])
def test_s1_two_lots_require_both_receipts_before_s4(late):
    p = study('SHORT', '30m')
    short_bar(p, 30, 101)
    reduce(p, 31)
    short_bar(p, 60, 99)
    short_bar(p, 90, 101)
    assert p.m.pending.reasons == (rules.h22.SHORT_SECOND,) and p.m.pending.quantity == 2
    reduce(p, 91, 1)
    assert not p.m.episode.second_fill
    if not late:
        reduce(p, 92)
    short_bar(p, 120, 103)
    if late:
        assert p.m.pending.action == 'REDUCE' and p.m.pending.remaining == 1
        reduce(p, 121)
        short_bar(p, 150, 105)
        assert p.m.pending is None
    else:
        assert p.m.pending.reasons == (rules.h27.S4,) and p.m.pending.quantity == 1


@pytest.mark.parametrize('side,inside,edge', [('SHORT', 103, 100), ('LONG', 97, 100)])
def test_three_inside_the_entry_box_once_only_side_mirror(side, inside, edge):
    p = study(side, '30m', box=True)
    for i, close in enumerate([inside, edge, inside, inside, inside], 1):
        p.step(30*i, close=str(close), ema='115' if side == 'SHORT' else '85')
        if i < 5:
            assert not p.m.pending
    assert p.m.pending.reasons == (rules.BOX,) and p.m.pending.quantity == 1
    reduce(p, 151)
    for n in (180, 210, 240):
        p.step(n, close=str(inside), ema='115' if side == 'SHORT' else '85')
    assert not p.m.pending


@pytest.mark.parametrize('qty', [1, 2, 4])
def test_divergence_and_simultaneous_reverse_or_first_break_only_one_order(qty):
    p = study(qty=qty)
    p.m.points['15m'][START + 15*MINUTE]['confirmed_divergence'] = 'TOP'
    long_bar(p, 15, 99, dif='-1')
    assert p.m.state.quantity == qty
    if qty == 1:
        assert p.m.pending is None
    else:
        assert p.m.pending.quantity == 1 and p.m.pending.action == 'REDUCE'


def test_sixth_loss_has_priority_over_box_or_divergence_reduction():
    p = study('LONG', '60m', box=True)
    p.m.points['60m'][START + 360*MINUTE]['confirmed_divergence'] = 'TOP'
    for n in range(60, 361, 60):
        p.step(n, close='99' if n == 360 else '100', ema='95', dif='-1' if n == 360 else '1')
    assert p.m.pending.reasons == (rules.base.duration.SIXTY_REASON,) and p.m.pending.quantity == 4


def test_small_first_breach_has_no_order_and_ema_overrides_unfilled_reduction():
    p = study(qty=3)
    long_bar(p, 15, 99)
    assert not p.m.pending and p.managed[-1]['breaks'] == 1
    p = study()
    long_bar(p, 15, 99)
    long_bar(p, 30, 96, ema=97)
    assert p.m.pending.reasons == (rules.base.b19.B19,) and p.m.pending.quantity == 4


def test_only_a_confirmed_opposite_cross_is_a_divergence_exit():
    p = study()
    p.m.points['15m'][START + 15*MINUTE]['confirmed_divergence'] = 'TOP'
    with pytest.raises(ValueError, match='DIVERGENCE_CONFIRMATION'):
        long_bar(p, 15, 101)


def test_opposite_box_edge_requires_reentry_and_box_reduction_keeps_last_lot():
    p = study('SHORT', '30m', qty=1, box=True)
    for n, close in enumerate((111, 103, 104, 105), 1):
        p.step(30*n, close=str(close), high='112', low='95', ema='115')
        assert p.m.pending is None
    p.step(150, close='111', high='112', low='95', ema='115')
    assert p.m.pending.action == 'CLEAR'
    assert p.m.pending.reasons == ('S2_OPPOSITE_EDGE_AFTER_REENTRY_PROXY',)


def test_handover_resets_extreme_sequence_and_does_not_reuse_a_smaller_box():
    p = study('LONG', '15m', box=True)
    for n in range(15, 91, 15):
        p.step(n)
    assert p.m.state.period.active_frequency == '30m'
    assert not p.m.episode.bounds and not p.m.episode.breaks
    assert p.managed[-1]['status'] == 'HANDOVER'

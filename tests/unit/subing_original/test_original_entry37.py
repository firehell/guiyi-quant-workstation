from dataclasses import replace
from datetime import timedelta
from fractions import Fraction as F

from guiyi_quant.subing_original_entry31 import MarketCross
from guiyi_quant.subing_original_entry37 import evaluate, natural_breaks
from tests.unit.subing_original.test_original_entry28 import AT
from tests.unit.subing_original.test_original_entry32 import _facts, _peer


def _history(target, heights):
    return tuple(_peer(target, minutes=(len(heights) - index) * 30, height=str(height), side='LONG')
                 for index, height in enumerate(heights))


def test_exact_division_requires_two_members_and_keeps_disagreeing_ties_unproven():
    model = natural_breaks(tuple(map(F, (1, 1, 2, 3, 3))))
    assert model.error == F(2, 3)
    assert model.thresholds == (F(3, 2), F(5, 2))
    assert model.classify(F(3, 2)) == 'NEAR'
    assert model.classify(F(2)) == 'UNPROVEN'
    assert model.classify(F(3)) == 'FAR'
    assert not natural_breaks((F(1), F(1), F(10))).thresholds
    assert not natural_breaks((F(1),) * 20).thresholds


def test_five_temporal_holdouts_do_not_enter_the_fit_until_after_their_decision():
    facts = _facts(height='2')
    target = MarketCross(facts.market, facts.side)
    rows = _history(facts, [1] * 10 + [10] * 10)
    result = evaluate(target, rows, as_of=AT)
    assert (result.geometry, result.full, result.first_fifteen, len(result.holdouts)) == ('NEAR', 'NEAR', 'NEAR', 5)
    assert all(h.fit_through < h.end <= h.known < AT for h in result.holdouts)
    moved = replace(rows[-1], market=replace(rows[-1].market, height=rows[-1].market.height + 100))
    changed = evaluate(target, (*rows[:-1], moved), as_of=AT)
    assert changed.first_fifteen_thresholds == result.first_fifteen_thresholds
    assert changed.holdouts[:-1] == result.holdouts[:-1]
    assert changed.holdouts[-1].rolling_thresholds == result.holdouts[-1].rolling_thresholds
    truncated = evaluate(target, _history(facts, [1] * 15 + [10] * 5), as_of=AT)
    assert truncated.full == 'NEAR' and truncated.geometry == 'UNPROVEN'
    late = replace(rows[14], market=replace(rows[14].market, confirmed_at=rows[15].market.bar_end))
    assert evaluate(target, (*rows[:14], late, *rows[15:]), as_of=AT).reason == 'HOLDOUT_STRICT_PREFIX_UNPROVEN'


def test_cutoff_uses_target_confirmation_and_disallows_cross_contract_reference_fill():
    facts = _facts(height='2')
    target = MarketCross(facts.market, facts.side)
    rows = _history(facts, [1] * 10 + [10] * 10)
    future = _peer(facts, minutes=-15, height='10000', side='LONG')
    assert evaluate(target, (*rows, future), as_of=AT) == evaluate(target, rows, as_of=AT)
    other = replace(rows[0], market=replace(rows[0].market, contract='JM2601'))
    wrong_sign = replace(rows[0], market=replace(rows[0].market, height=-rows[0].market.height))
    wrong_direction = replace(rows[0], side='SHORT')
    partial = evaluate(target, (*rows[1:], other, wrong_sign, wrong_direction), as_of=AT)
    assert len(partial.references) == 19 and partial.geometry == 'UNPROVEN'
    unconfirmed = replace(target, market=replace(target.market, confirmed_at=AT + timedelta(seconds=1)))
    assert evaluate(unconfirmed, rows, as_of=AT).reason == 'COMPLETED_SIGNED_CROSS_REQUIRED'

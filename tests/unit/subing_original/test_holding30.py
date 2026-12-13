from dataclasses import replace
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_holding30 as rule
from guiyi_quant.subing_original.decision import DecisionFrame
from guiyi_quant.subing_original_jm_research_v3 import ConfirmedRangeLower
from scripts.research import subing_original_holding30 as study
from tests.unit.subing_original.test_break_ledger import at
from tests.unit.subing_original.test_holding22 import opened
from tests.unit.subing_original.test_jm_research import CONTRACT, START, TICK, fill, observation


def _step(state, bar, **options):
    return rule.advance_jm_research(state, DecisionFrame(bar.confirmed_at, exit=bar), **options).decision


def _death(bar, height):
    return rule.old.GoldenCross(CONTRACT, bar.frequency, bar.bar_end, bar.confirmed_at, bar.previous_bar_end,
                                height + 1, height, height - 1, height, 'strict-completed-cross')


def _fill(step, i):
    exit = step.exit
    return rule.apply_jm_research_fill(step.state, fill(exit.intent_id, at(i), exit.action, exit.quantity))


@pytest.mark.parametrize('height', (-20.0, 0.0, 0.125, 22.0))
def test_death_cross_does_not_use_zero_axis_or_pivot_qualification(height):
    bar = observation(15, 0, close='104', low='103', ema='101')
    options = dict(adverse_macd=_death(bar, height), previous_confirmed_at=START + TICK)
    step = _step(opened(), bar, **options)
    assert (step.exit.action, step.exit.quantity, step.exit.reasons) == ('REDUCE', 1, (rule.DEATH_REDUCE,))
    assert _fill(step, 16).quantity == 3

    last = _step(opened(1), bar, **options)
    assert last.exit is None and rule.old.WAIT_LAST in last.reasons

    off_basis = replace(bar, frequency='30m')
    assert _step(opened(), off_basis, adverse_macd=_death(off_basis, height),
                 previous_confirmed_at=START + TICK).exit is None
    shape_only = replace(bar, raw_macd_cross=True, divergence=True)
    assert _step(opened(), shape_only).exit is None


def test_already_proven_range_and_ema_protection_keep_single_same_bar_obligation():
    initial = opened()
    bar = observation(15, 0, close='104', low='102', ema='101')
    proof = ConfirmedRangeLower('jm', CONTRACT, '15m', 'earlier-confirmed-range', START, START, D(105))
    options = dict(previous_close=D(106), range_lower=proof, adverse_macd=_death(bar, 20.0),
                   previous_confirmed_at=START + TICK)
    step = _step(initial, bar, **options)
    assert (step.exit.action, step.exit.quantity, step.exit.reasons) == (
        'REDUCE', 1, ('ACTIVE_BASIS_CONFIRMED_RANGE_LOWER',))
    assert rule.old.KEEP_EXIT in step.reasons
    assert _fill(step, 16).quantity == 3

    breached = replace(bar, ema21=D(105))
    clear = _step(initial, breached, **options)
    assert clear.exit.action == 'CLEAR' and clear.exit.quantity == 4
    assert 'ACTIVE_BASIS_EMA21' in clear.exit.reasons and rule.old.KEEP_EXIT in clear.reasons
    assert _fill(clear, 16).quantity == 0

    next_bar = observation(30, 15, close='104', low='102', ema='101')
    waiting = _step(step.state, next_bar, adverse_macd=_death(next_bar, -10.0),
                    previous_confirmed_at=bar.confirmed_at)
    assert (waiting.status, waiting.exit) == ('EXIT_PENDING', step.exit)


def _b16_chain():
    first = _step(opened(), observation(15, 0, close='104', low='105', ema='101'))
    paid = _fill(first, 16)
    held = _step(paid, observation(30, 15, close='106', low='105', ema='101')).state
    second_bar = observation(45, 30, close='104', low='105', ema='101')
    return _step(held, second_bar, b16_separation=rule.prior.B16Separation(second_bar, D('102'), 'exact-b16'),
                 owner_sha=rule.prior.OWNER_SHA), second_bar


def test_b20_uses_paid_second_break_and_preserves_strong_existing_exit():
    second, second_bar = _b16_chain()
    assert second.exit.reasons == (rule.prior.B16,)
    third_bar = observation(60, 45, close='103', low='104', ema='101')
    unpaid = _step(second.state, third_bar)
    assert unpaid.exit == second.exit
    late = _fill(unpaid, 61)
    fourth = _step(late, observation(75, 60, close='103', low='104', ema='101'))
    assert fourth.exit is None
    paid = _fill(second, 46)
    third = _step(paid, third_bar, adverse_macd=_death(third_bar, 0.0),
                  previous_confirmed_at=second_bar.confirmed_at)
    assert (third.exit.action, third.exit.quantity, third.exit.reasons) == ('CLEAR', 2, (rule.B20_CLEAR,))
    assert third.state.b16_execution.fill_id in third.exit.evidence_ids
    assert rule.old.KEEP_EXIT in third.reasons and _fill(third, 61).quantity == 0

    below_ema = _step(paid, replace(third_bar, ema21=D(105)))
    assert 'ACTIVE_BASIS_EMA21' in below_ema.exit.reasons
    touched = _step(paid, replace(third_bar, ema21=third_bar.close))
    assert touched.exit is None


def test_later_chart_answer_cannot_enter_strategy_decision():
    bar = observation(15, 0, close='104', low='103', ema='101')
    adverse = _death(bar, 20.0)
    evidence = rule.old.FarCrossEvidence(adverse, 20.0, 'LONG', at(60), rule.OWNER_SHA)
    with pytest.raises(ValueError, match=rule.prior.RETROSPECTIVE_REVIEW):
        _step(opened(), bar, adverse_macd=adverse, previous_confirmed_at=START + TICK, far_evidence=evidence)


def test_real_approved_crosses_b20_receipts_and_restart():
    report = study.replay()
    assert report['independent_score'] is None and report['autonomous_entries'] == 0
    for code, qty, price in (('B17', 3, D('1222.5')), ('B18', 3, D('1138'))):
        path = report['approved_crosses'][code]
        assert path['terminal_quantity'] == qty and path['owner_geometry']['post_hoc']
        assert D(path['owner_geometry']['execution']['price']) == price
        assert path['owner_geometry']['geometry']['status'] == rule.old.DIVERGENCE
    b20 = report['long_b20']
    assert b20['terminal_quantity'] == 0 and [fill['quantity'] for fill in b20['fills']] == [4, 1, 1, 2]
    assert tuple(study.DT(time) for time in b20['restart_at']) == (study.prior.B16_TRIGGER, study.B20_TRIGGER)
    assert D(b20['fills'][-1]['price']) == D('1124')

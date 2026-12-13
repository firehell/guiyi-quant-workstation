from dataclasses import replace
from decimal import Decimal as D

from guiyi_quant import subing_original_holding31 as rule
from guiyi_quant.subing_original.decision import DecisionFrame
from scripts.research import subing_original_holding31 as study
from tests.unit.subing_original.test_break_ledger import at, b
from tests.unit.subing_original.test_holding22 import _after_30m, opened
from tests.unit.subing_original.test_holding27 import _frame, _open
from tests.unit.subing_original.test_holding30 import _death
from tests.unit.subing_original.test_jm_research import START, TICK, fill, observation


def _step(state, bar, **options):
    return rule.advance_jm_research(state, DecisionFrame(bar.confirmed_at, exit=bar), **options).decision


def test_exact_long_ema_only_at_completed_active_close_and_protects_final_lot():
    observed = observation(15, 0, close='104', low='103', ema='104')
    equal = _step(opened(1), observed, adverse_macd=_death(observed, 20.0), previous_confirmed_at=START + TICK)
    assert equal.exit is None and rule.longs.old.WAIT_LAST in equal.reasons
    lower = replace(observed, ema21=D('104.000001'))
    clear = _step(opened(1), lower, adverse_macd=_death(lower, 20.0), previous_confirmed_at=START + TICK)
    assert (clear.exit.action, clear.exit.quantity, clear.exit.reasons) == ('CLEAR', 1, (rule.LONG_EMA, rule.B19))
    assert rule.apply_jm_research_fill(clear.state, fill(clear.exit.intent_id, at(16), 'CLEAR', 1)).quantity == 0
    incomplete = replace(observed, ema21=None)
    assert _step(opened(1), incomplete).exit is None


def test_b19_replaces_unfilled_reduce_and_keeps_existing_clear_through_repetition():
    first_bar = observation(15, 0, close='104', low='105', ema='102')
    first = _step(opened(), first_bar)
    assert first.exit.action == 'REDUCE'
    second_bar = observation(30, 15, close='104', low='103', ema='104.01')
    now = _step(first.state, second_bar)
    assert (now.exit.action, now.exit.quantity) == ('CLEAR', 4)
    assert rule.B19 in now.exit.reasons and now.state.quantity == 4
    echo = _step(now.state, replace(second_bar, confirmed_at=second_bar.confirmed_at + TICK))
    assert echo.exit == now.exit
    later = _step(echo.state, observation(45, 30, close='103', low='102', ema='105'))
    assert later.exit == now.exit and later.state.quantity == 4


def test_ema_uses_handed_over_frequency_and_short_exact_opposite_direction():
    handed = _after_30m()
    stale = observation(105, 90, close='103', low='102', ema='110')
    assert _step(handed, stale).exit is None
    first = b(120, ema='106')
    result = _step(handed, first)
    assert rule.B19 in result.exit.reasons and result.exit.quantity == 4

    short = rule.shorts.prior._promote(_open('30m'))
    equal = _frame('30m', 30, 0, close='105', high='109', ema='105')
    assert rule.advance_short(short, equal).exit is None
    higher = replace(equal, bar=replace(equal.bar, ema21=D('104.999999')))
    result = rule.advance_short(short, higher)
    assert (result.exit.action, result.exit.quantity, result.exit.reasons) == ('CLEAR', 4, (rule.SHORT_EMA, rule.B19))
    used = rule.advance_short(short, replace(higher, coverage_ok=False))
    assert used.exit is None


def test_open_first_archived_position_replays_exact_close_without_rescoring():
    report = study.replay()
    episode = report['first_answered_position']
    assert report['independent_score'] is None and report['autonomous_entries'] == 0
    assert episode['historical']['conditional'] == {'MATCH': 4, 'DIFFERENCE': 1}
    assert episode['historical']['independent'] == {'NO_MODEL_POSITION': 5}
    original, strict = episode['historical']['fills'], episode['counterfactual']['fills']
    assert [(fill['action'], fill['quantity']) for fill in original] == [
        ('OPEN', 4), ('REDUCE', 1), ('REDUCE', 1), ('CLEAR', 2)]
    assert [(fill['action'], fill['quantity']) for fill in strict] == [('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3)]
    assert study.DT(strict[-1]['fill_at']) == study.DT('2026-04-14T10:31:00+08:00')
    assert study.DT(original[-1]['fill_at']) == study.DT('2026-04-14T10:46:00+08:00')
    assert episode['counterfactual']['terminal_quantity'] == 0
    checks = report['training_regressions']
    assert checks['longs']['B20']['terminal_quantity'] == 0
    assert sum(len(path['transfers']) for path in checks['shorts'].values()) >= 2

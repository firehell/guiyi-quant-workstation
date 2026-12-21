from dataclasses import replace
from decimal import Decimal as D
from datetime import timedelta
from types import SimpleNamespace

import pytest

from guiyi_quant import subing_original_holding28 as rule
from guiyi_quant.subing_original.decision import DecisionFrame
from scripts.research import subing_original_holding28 as study
from tests.unit.subing_original.test_break_ledger import at, b
from tests.unit.subing_original.test_holding22 import _after_30m, _gold, opened
from tests.unit.subing_original.test_holding27 import _frame, _open
from tests.unit.subing_original.test_jm_research import CONTRACT, TICK, fill, observation


def _short_fill(decision, at):
    obligation = decision.exit
    return rule.apply_short_fill(decision.state, SimpleNamespace(
        action=obligation.action, side='SHORT', fill_at=at, bar_end=at, contract=CONTRACT,
        quantity=obligation.quantity, decision_id=obligation.intent_id, fill_id=f'{obligation.intent_id}:ack',
    ))


def _short_first():
    state = rule._promote(_open('30m'))
    return rule.advance_short(state, _frame('30m', 30, 0, close='105', high='104'))


def _far(cross, side='SHORT'):
    point = rule.cross_point((cross.previous_dif, cross.previous_dea), cross.dif, cross.dea)
    return rule.FarCrossEvidence(cross, point.height, side, cross.known_at + timedelta(days=1), 'exact-owner-card')


def test_s5_receipts_third_once_and_single_strong_clear():
    first = _short_first()
    second_frame = _frame('30m', 60, 30, close='107', high='106')
    early = rule.advance_short(first.state, second_frame)
    assert early.exit == first.exit
    paid = _short_fill(first, first.exit.confirmed_at - TICK + timedelta(minutes=1))
    second = rule.advance_short(paid, second_frame, adverse_macd=_gold(second_frame), far_evidence=_far(_gold(second_frame)))
    assert second.exit.reasons == (rule.S5_SECOND,) and second.exit.quantity == 1
    assert second.reasons[-2:] == (rule.DIVERGENCE, rule.KEEP_EXIT)
    assert second.state.position.decision.quantity == 3
    third_frame = _frame('30m', 90, 60, close='108', high='107')
    unsettled = rule.advance_short(second.state, third_frame)
    assert unsettled.exit == second.exit and unsettled.state.third_observed
    late = _short_fill(unsettled, third_frame.bar.bar_end + timedelta(minutes=1))
    fourth = rule.advance_short(late, _frame('30m', 120, 90, close='109', high='108'))
    assert fourth.exit is None
    paid_second = _short_fill(second, second.exit.confirmed_at - TICK + timedelta(minutes=1))
    third = rule.advance_short(paid_second, third_frame)
    assert (third.exit.action, third.exit.quantity, third.exit.reasons) == ('CLEAR', 2, (rule.S5_THIRD,))
    same_bar_ema = replace(third_frame, bar=replace(third_frame.bar, ema21=D(107)))
    stronger = rule.advance_short(paid_second, same_bar_ema, adverse_macd=_gold(third_frame))
    assert stronger.exit.reasons == (rule.long22.SHORT_EMA,) and stronger.exit.quantity == 2
    assert rule.KEEP_EXIT in stronger.reasons


@pytest.mark.parametrize('frequency', ('15m', '30m'))
@pytest.mark.parametrize('gap', (1, 3, 4))
def test_b15_requires_three_completed_guards_actual_first_fill_and_keeps_old_long_gap(frequency, gap):
    def evaluate(state, obs):
        return rule.advance_jm_research(state, DecisionFrame(obs.confirmed_at, exit=obs)).decision

    if frequency == '15m':
        initial, start, width = opened(), 15, 15

        def make_bar(index, broken=False):
            return observation(index, index - width, close='104', low='105' if broken else '102', ema='101')
    else:
        initial, start, width = _after_30m(), 120, 30
        make_bar = b

    first = evaluate(initial, make_bar(start, broken=True))
    paid = rule.apply_jm_research_fill(first.state, fill(first.exit.intent_id, at(start + 1), 'REDUCE', 1))
    unpaid = first.state
    for i in range(1, gap + 1):
        held = make_bar(start + width * i)
        paid = evaluate(paid, held).state
        unpaid = evaluate(unpaid, held).state
    second = make_bar(start + width * (gap + 1), broken=True)
    done = evaluate(paid, second)
    assert done.state.quantity == 3
    if gap == 1:
        assert done.exit is None and done.reasons == (rule.B15_WAIT,)
    if gap == 3:
        assert (done.exit.action, done.exit.quantity) == ('CLEAR', 3) and rule.B15_CLEAR in done.reasons
        assert evaluate(unpaid, second).exit == first.exit
        touch = evaluate(paid, replace(second, ema21=second.close))
        assert touch.exit is None and touch.reasons == (rule.B15_WAIT,)
    if gap == 4:
        assert (done.exit.action, done.exit.quantity) == ('REDUCE', 1)


def test_completed_cross_uses_height_but_no_implicit_far_cutoff():
    state = rule._promote(_open('30m'))
    frame = _frame('30m', 30, 0)
    low = replace(_gold(frame), previous_dif=-101, previous_dea=-100, dif=-99, dea=-100)
    shape = rule.long22.short.BottomDivergence(CONTRACT, '30m', frame.bar.bar_end, frame.bar.confirmed_at, 'old-pivot')
    assert rule.advance_short(state, replace(frame, bottom_divergence=shape)).exit is None
    unclassified = rule.advance_short(state, frame, adverse_macd=low)
    assert unclassified.exit.quantity == 1 and rule.FAR_UNKNOWN in unclassified.reasons
    assert unclassified.exit.reasons == (rule.short27.A20,)
    verified = rule.advance_short(state, frame, adverse_macd=low, far_evidence=_far(low))
    assert verified.exit.quantity == 1 and verified.exit.reasons == (rule.short27.A20, rule.DIVERGENCE)
    with pytest.raises(ValueError, match='CROSS_SOURCE'):
        rule.advance_short(state, frame, adverse_macd=replace(low, previous_bar_end=at(1)))
    for wrong in (replace(_far(low), height=-99), replace(_far(low), position_side='LONG'),
                  replace(_far(low), reviewed_at=low.known_at - TICK),
                  replace(_far(low), cross=replace(low, source_identity='other-market-source')),
                  replace(_far(low), cross=replace(low, contract='JM2609')),
                  replace(_far(low), cross=replace(low, frequency='60m')),
                  replace(_far(low), cross=replace(low, bar_end=low.bar_end + timedelta(minutes=30)))):
        with pytest.raises(ValueError, match='FAR_EVIDENCE_IDENTITY'):
            rule.advance_short(state, frame, adverse_macd=low, far_evidence=wrong)
    high = replace(low, previous_dif=99, previous_dea=100, dif=101, dea=100)
    with pytest.raises(ValueError, match='FAR_EVIDENCE_SIDE'):
        rule.advance_short(state, frame, adverse_macd=high, far_evidence=_far(high))


def test_high_death_cross_reduces_long_once_and_waits_on_last_lot():
    bar = observation(15, 0, close='105', low='102', ema='103')
    adverse = rule.GoldenCross(CONTRACT, '15m', bar.bar_end, bar.confirmed_at, bar.previous_bar_end,
                               21.0, 20.0, 19.0, 20.0, 'verified-high-cross')
    options = dict(adverse_macd=adverse, previous_confirmed_at=bar.previous_bar_end + TICK,
                   far_evidence=_far(adverse, 'LONG'))
    output = rule.advance_jm_research(opened(), DecisionFrame(bar.confirmed_at, exit=bar), **options).decision
    assert output.exit.quantity == 1 and output.exit.reasons == (rule.short27.A20, rule.DIVERGENCE)
    last = rule.advance_jm_research(opened(1), DecisionFrame(bar.confirmed_at, exit=bar), **options).decision
    assert last.exit is None and rule.WAIT_LAST in last.reasons
    broke = replace(bar, ema21=D(106))
    clear = rule.advance_jm_research(opened(1), DecisionFrame(bar.confirmed_at, exit=broke), **options).decision
    assert clear.exit.action == 'CLEAR' and clear.exit.quantity == 1 and rule.KEEP_EXIT in clear.reasons


def test_last_short_lot_waits_for_management_ema_even_when_far():
    first = _short_first()
    paid = _short_fill(first, first.exit.confirmed_at - TICK + timedelta(minutes=1))
    pull = rule.advance_short(paid, _frame('30m', 60, 30, close='103', high='106'))
    second = rule.advance_short(pull.state, _frame('30m', 90, 60, close='107', high='106'))
    last_lot = _short_fill(second, second.exit.confirmed_at - TICK + timedelta(minutes=1))
    quiet = _frame('30m', 120, 90)
    crossed = rule.advance_short(last_lot, quiet, adverse_macd=_gold(quiet), far_evidence=_far(_gold(quiet)))
    assert crossed.exit is None and crossed.state.position.decision.quantity == 1 and rule.WAIT_LAST in crossed.reasons
    broke = replace(quiet, bar=replace(quiet.bar, ema21=D(104)))
    clear = rule.advance_short(last_lot, broke, adverse_macd=_gold(broke), far_evidence=_far(_gold(broke)))
    assert clear.exit.reasons == (rule.long22.SHORT_EMA,) and clear.exit.quantity == 1


def test_review12_opened_replays_bind_owner_chart_and_execution():
    report = study.replay()
    assert report['independent_score'] is None and report['autonomous_entries'] == 0
    assert report['h6'] == 'MISSING_CONFIRMED_FAR_ADVERSE_CROSS_AND_EXECUTION'
    assert report['shape_replay']['S7']['simultaneous_cross'] == 'NONE'
    short = report['shorts']['S5_without_other_box']
    assert [row['quantity'] for row in short['fills']] == [4, 1, 1, 2]
    assert short['restart_checks']['s5_second_pending']
    s6 = report['shorts']['S6_confirmed_box']
    assert any(rule.long22.SHORT_BOX_INSIDE in row['reasons'] for row in s6['management'])
    assert [row['quantity'] for row in report['long_b15']['fills']] == [4, 1, 3]
    assert report['long_b15']['terminal_quantity'] == 0
    cards = study.cross_cards()
    assert tuple(card['code'] for card in cards) == ('S8', 'S9')
    assert [card['quantity'] for card in cards] == [4, 2]
    assert all(card['height'] < 0 and card['close'] < min(card['ema21'], card['previous_high'])
               and card['image'].startswith('data:image/svg+xml;base64,') for card in cards)

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_holding29 as rule
from guiyi_quant.subing_original.decision import DecisionFrame
from scripts.research import subing_original_holding29 as study
from tests.unit.subing_original.test_break_ledger import at, b
from tests.unit.subing_original.test_holding22 import _after_30m, _gold, opened
from tests.unit.subing_original.test_holding27 import _frame, _open
from tests.unit.subing_original.test_jm_research import CONTRACT, TICK, fill, observation


def _step(state, obs, **options):
    return rule.advance_jm_research(state, DecisionFrame(obs.confirmed_at, exit=obs), **options).decision


@pytest.mark.parametrize('frequency', ('15m', '30m'))
def test_b16_needs_same_bar_separation_and_paid_first_without_duplicating_reverse(frequency):
    if frequency == '15m':
        initial, start, width = opened(), 15, 15

        def bar(minute, *, broken=False):
            return observation(minute, minute - width, close='104', low='105' if broken else '102', ema='101')
    else:
        initial, start, width = _after_30m(), 120, 30
        bar = b

    first = _step(initial, bar(start, broken=True))
    paid = rule.apply_jm_research_fill(first.state, fill(first.exit.intent_id, at(start + 1), 'REDUCE', 1))
    keep = bar(start + width)
    held, unpaid = _step(paid, keep).state, _step(first.state, keep).state
    second = bar(start + 2 * width, broken=True)
    low = (second.ema21 + second.close) / 2
    proof = rule.B16Separation(second, low, 'verified-market-bar')
    options = dict(b16_separation=proof, owner_sha=rule.OWNER_SHA)
    absent = _step(held, second)
    assert absent.exit is None and rule.B16_UNPROVEN in absent.reasons
    assert _step(unpaid, second, **options).exit == first.exit
    with pytest.raises(ValueError, match='B16_SEPARATION_IDENTITY'):
        _step(held, second, **{**options, 'b16_separation': replace(proof, observation=keep)})
    touch = replace(second, ema21=second.close)
    unknown = _step(held, touch, b16_separation=replace(proof, observation=touch), owner_sha=rule.OWNER_SHA)
    assert unknown.exit is None and rule.prior.B15_WAIT in unknown.reasons
    ema = replace(second, ema21=second.close + D(1))
    clear = _step(held, ema, b16_separation=replace(proof, observation=ema), owner_sha=rule.OWNER_SHA)
    assert (clear.exit.action, clear.exit.quantity) == ('CLEAR', 3)
    assert 'ACTIVE_BASIS_EMA21' in clear.reasons
    adverse = rule.prior.GoldenCross(CONTRACT, frequency, second.bar_end, second.confirmed_at, second.previous_bar_end,
                                    21.0, 20.0, 19.0, 20.0, 'completed-cross')
    decision = _step(held, second, adverse_macd=adverse, previous_confirmed_at=keep.confirmed_at, **options)
    assert (decision.exit.action, decision.exit.quantity, decision.exit.reasons) == ('REDUCE', 1, (rule.B16,))
    assert decision.state.quantity == 3 and rule.prior.KEEP_EXIT in decision.reasons
    receipt = fill(decision.exit.intent_id, at(start + 2 * width + 1), 'REDUCE', 1)
    updated = rule.apply_jm_research_fill(decision.state, receipt)
    assert updated.quantity == 2 and updated.exit_state.reduced_again_on_previous_low
    assert updated.exit_state.pending is None
    with pytest.raises(ValueError):
        rule.apply_jm_research_fill(updated, receipt)


def test_short_management_rejects_later_owner_review_before_issuing_action():
    state = rule.prior._promote(_open('30m'))
    observed = _frame('30m', 30, 0)
    cross = _gold(observed)
    height = rule.prior.cross_point((cross.previous_dif, cross.previous_dea), cross.dif, cross.dea).height
    later = rule.prior.FarCrossEvidence(cross, height, 'SHORT', cross.known_at + timedelta(days=1), rule.OWNER_SHA)
    with pytest.raises(ValueError, match=rule.RETROSPECTIVE_REVIEW):
        rule.advance_short(state, observed, adverse_macd=cross, far_evidence=later)
    decided = rule.advance_short(state, observed, adverse_macd=cross)
    assert decided.exit.reasons == (rule.prior.short27.A20,)
    assert rule.prior.FAR_UNKNOWN in decided.reasons


def test_long_management_does_not_forward_later_owner_review_from_options():
    state = opened()
    bar = observation(15, 0, close='105', low='102', ema='103')
    cross = rule.prior.GoldenCross(CONTRACT, '15m', bar.bar_end, bar.confirmed_at, bar.previous_bar_end,
                                   21.0, 20.0, 19.0, 20.0, 'verified-high-cross')
    later = rule.prior.FarCrossEvidence(cross, 20.0, 'LONG', cross.known_at + timedelta(days=1), rule.OWNER_SHA)
    observed = {'adverse_macd': cross, 'previous_confirmed_at': bar.previous_bar_end + TICK}
    with pytest.raises(ValueError, match=rule.RETROSPECTIVE_REVIEW):
        _step(state, bar, **(observed | {'far_evidence': later}))
    decision = _step(state, bar, **observed)
    assert decision.exit.reasons == (rule.prior.short27.A20,)
    assert rule.prior.FAR_UNKNOWN in decision.reasons


def test_opened_review13_action_receipts_and_given_long_cards():
    report = study.replay()
    assert report['independent_score'] is None and report['autonomous_entries'] == 0
    assert report['h6'] == 'MATCHED_OWNER_CALIBRATION_AND_GIVEN_POSITION_EXECUTION'
    assert report['h2'] == 'MISSING_OWNER_APPROVED_LONG_HIGH_DEATH_CROSS'
    for code, remaining in (('S8', 3), ('S9', 1)):
        path = report['shorts'][code]
        proof = path['reviewed_reduction']
        assert proof['label']['code'] == code and proof['label']['post_hoc']
        assert proof['remaining'] == remaining and proof['execution']['quantity'] == 1
        assert proof['label']['established_exit_id'] == proof['execution']['decision_id']
        assert path['restart_checks'][f'{code}_reduction_pending']
    assert report['long_b15']['terminal_quantity'] == 0
    assert report['long_b16']['terminal_quantity'] == 2
    cards = study.cross_cards()
    assert tuple(card['code'] for card in cards) == ('B17', 'B18')
    assert all(card['height'] > 0 and card['close'] > max(card['ema21'], card['previous_low'])
               and card['quantity'] == 4 and card['image'].startswith('data:image/svg+xml;base64,') for card in cards)

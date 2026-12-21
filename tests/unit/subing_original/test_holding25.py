from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_holding25 as rule
from scripts.research import subing_original_holding25 as study
from tests.unit.subing_original.test_holding22 import _gold, short_fill, short_open
from tests.unit.subing_original.test_subing_original_short_holding import CONTRACT, frame


def _box(state):
    opening = state.position.opened_at
    return rule.reviewed.short.RangeReentry(CONTRACT, '15m', D(101), D(107), opening - timedelta(hours=2),
                                           opening - timedelta(hours=1), D(100), 'given-box')


def test_unknown_s1_keeps_s2_inside_and_golden_as_one_unsettled_review():
    initial = short_open()
    box = _box(initial)
    first = rule.advance_short(initial, replace(frame(close='104', previous_high='103', ema='110'),
                                                range_reentry=box))
    assert first.exit.intent_id == first.state.first_high_intent
    assert rule.POLICY in first.exit.evidence_ids
    formed = replace(frame(30, close='105', previous_high='104', ema='110'), range_reentry=box)
    bottom = rule.reviewed.short.BottomDivergence(CONTRACT, '15m', formed.bar.bar_end, formed.bar.confirmed_at,
                                                 'independent-bottom')
    second = rule.advance_short(short_fill(first), replace(formed, bottom_divergence=bottom))
    assert second.state.unresolved_high_protection and second.exit is None
    crossed = replace(frame(45, close='105', previous_high='106', ema='110'), range_reentry=box)
    wait = rule.advance_short(second.state, crossed, golden=_gold(crossed))
    assert wait.status == 'WAIT_EVIDENCE' and wait.exit is None
    assert wait.state.position.decision.quantity == 3
    assert wait.state.position.decision.exit_state.pending is None
    assert wait.state.safe_handover_run == 0 and wait.state.box_inside_consumed
    review, = wait.state.unresolved_structure
    assert review.reasons == (rule.reviewed.SHORT_BOX_INSIDE, rule.reviewed.SHORT_BOTTOM)
    assert 'independent-bottom' in review.evidence_ids and 'archive-golden' in review.evidence_ids
    with pytest.raises(ValueError, match='HOLDING25_SHORT_HANDOVER_UNRESOLVED_PROTECTION'):
        rule.record_short_handover(wait.state)
    cursor, handover = study.Study.__new__(study.Study)._check_handover(wait.state, wait, 6, None, crossed)
    assert cursor is wait.state and handover['status'] == 'BLOCKED_UNRESOLVED_SHORT_PROTECTION'
    later = rule.advance_short(wait.state, replace(frame(60, close='105', previous_high='106', ema='110'),
                                                   range_reentry=box))
    assert later.exit is None and later.state.unresolved_structure == (review,)
    clear = rule.advance_short(later.state, replace(frame(75, close='108', previous_high='109', ema='110'),
                                                    range_reentry=box))
    assert clear.exit.action == 'CLEAR' and clear.exit.quantity == 3
    assert rule.reviewed.SHORT_BOX_TOP in clear.exit.reasons
    assert short_fill(clear).position.decision.quantity == 0


def test_pending_s1_is_not_canceled_by_unknown_size_or_duplicated():
    initial = short_open()
    box = _box(initial)
    first = rule.advance_short(initial, replace(frame(close='104', previous_high='103', ema='110'),
                                                range_reentry=box))
    wait = rule.advance_short(first.state, replace(frame(30, close='105', previous_high='104', ema='110'),
                                                   range_reentry=box))
    both = rule.advance_short(wait.state, replace(frame(45, close='105', previous_high='106', ema='110'),
                                                   range_reentry=box))
    assert both.status == 'EXIT_PENDING' and both.exit == first.exit
    assert both.state.position.decision.quantity == 4 and len(both.state.unresolved_structure) == 1
    paid = short_fill(both, minute=46)
    assert paid.position.decision.quantity == 3 and paid.unresolved_high_protection
    assert paid.unresolved_structure == both.state.unresolved_structure
    clear = rule.advance_short(paid, frame(60, close='109', previous_high='110', ema='108'))
    assert (clear.exit.action, clear.exit.quantity, clear.exit.reasons) == ('CLEAR', 3, (rule.reviewed.SHORT_EMA,))


def test_real_replay_only_defers_jan15_reduction_and_preserves_handover_restart():
    report = study.replay()
    assert report['autonomous_entries'] == 0 and report['independent_score'] is None
    assert len(report['origins']) == 7 and all(row['given_short'] for row in report['origins'])
    lanes = [lane for row in report['origins'] for lane in (row['p6_p7'], row['if_given_handover']) if lane]
    assert len(lanes) == 9
    assert all(lane['status'] == 'FLAT_AFTER_EXECUTION' and lane['quantity'] == 0
               and lane['restart_checks']['opening_pending'] for lane in lanes)
    changed, = [lane for lane in lanes if lane['fills_changed']]
    review, = [row for row in changed['management'] if rule.WAIT_PRIOR_HIGH in row['reasons']]
    assert datetime.fromisoformat(review['at']) == datetime.fromisoformat('2026-01-15T21:30:00+08:00')
    assert review['quantity'] == 3
    assert review['status'] == 'WAIT_EVIDENCE' and review['exit'] is None
    assert review['unresolved_s1'] is True and len(review['unresolved_reductions']) == 1
    assert 'unresolved_size_review' in changed['restart_checks']
    assert [(row['action'], row['quantity']) for row in changed['prior_b24']['fills']] == [
        ('OPEN', 4), ('REDUCE', 1), ('REDUCE', 1), ('CLEAR', 2)]
    assert [(row['action'], row['quantity']) for row in changed['fills']] == [
        ('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3)]
    assert datetime.fromisoformat(changed['fills'][-1]['at']) == datetime.fromisoformat('2026-01-16T09:31:00+08:00')
    given_handover = [lane for lane in lanes if lane['handover']]
    assert len(given_handover) == 2
    for lane in given_handover:
        transfer = lane['handover']
        assert transfer['given_approval'] and not transfer['owner_signed']
        assert transfer['observed_first_upper_end'] == transfer['required_first_upper_end']
        assert 'given_handover' in lane['restart_checks']

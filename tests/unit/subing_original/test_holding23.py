from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_holding23 as study
from guiyi_quant.subing_original.exits import ExitObligation
from tests.unit.subing_original.test_holding22 import frame, short_open


DT = datetime.fromisoformat


@pytest.fixture(scope='module')
def opened_report():
    return study.replay()


def test_box_inventory_distinguishes_market_overlap_and_real_earlier_flat(opened_report):
    report = opened_report
    assert (report['days'], report['minutes']) == (43, 14715)
    assert report['autonomous_entries'] == 0 and report['independent_score'] is None
    assert report['box_status_counts'] == {'POSITION_CLEARED_BEFORE_TARGET': 4}
    for case in report['box_cases']:
        first_at, close, ema = case['first_top']
        assert DT(first_at) > DT(case['observed_reentry_at'])
        assert D(close) > D(ema)
        assert case['isolated_top'] is False and case['owner_attested_box'] is False
        result = case['result']
        assert result['on_target'] is None
        received = result['clear_fills'][-1]
        assert DT(result['preceding_clear']['at']) < DT(received['fill_at']) < DT(first_at)
        assert 'S1_MANAGEMENT_CLOSE_ABOVE_EMA21' in result['preceding_clear']['reasons']
        assert case['path']['restart_checked'] is True


def test_both_bottom_candidates_are_unattested_and_after_existing_full_exit(opened_report):
    assert opened_report['bottom_status_counts'] == {'POSITION_CLEARED_BEFORE_TARGET': 2}
    for case in opened_report['bottom_cases']:
        candidate = case['path']['plan']['bottom']
        target = DT(case['measured_golden_at'])
        assert DT(candidate['known_at']) < target
        assert DT(case['result']['clear_fills'][-1]['fill_at']) < target
        assert case['owner_attested_bottom'] is False
        assert not any(row['hypothetical_bottom'] for row in case['path']['management'])
        assert all('S2_CONFIRMED_BOTTOM_THEN_GOLDEN_REDUCE_ONE' not in row['reasons']
                   for row in case['path']['management'])


def test_given_handover_requires_strict_earlier_upper_and_wholly_post_transfer_bucket(opened_report):
    for lower, upper in (('15m', '30m'), ('30m', '60m')):
        pair = opened_report['handover'][lower]
        assert pair['first_checked'][-1]['eligible'] and pair['owner_approved'] is False
        early = pair['base']['handover']
        assert early['before'] == early['default_active'] == lower and int(early['qualifying_run']) >= 6
        assert DT(early['upper_known']) < DT(early['last_confirmed_at'])
        assert early['given_approval_used'] is False and D(early['gross']) > 0
        conditional = pair['if_independently_approved']
        applied = conditional['handover']
        assert applied['given_basis_after'] == upper and applied['counter_after'] == 0
        assert DT(early['examined_at']) <= DT(applied['examined_at'])
        full = conditional['first_full_upper']
        assert DT(applied['last_confirmed_at']) <= DT(full['start']) < DT(full['end'])
        first = next(row for row in conditional['management'] if row['period'] == upper)
        assert first['at'] == full['end']
        assert all(row['period'] == lower for row in pair['base']['management'])
    blocked = opened_report['handover']['15m']['earlier_aligned_blocked']
    assert blocked['handover'] is None
    assert any(row['at'] == '2025-12-08T15:00:00+00:00' and row['action'] == 'REDUCE'
               and row['handover_run'] == 0 for row in blocked['management'])


def test_raw_account_prefix_matches_full_replay_through_earlier_clear():
    data, points = study._load()
    first_30m_bottom = next(point for point in points['30m'].values() if point.later_golden_cross is not None)
    box = next(point.box_break for point in points['30m'].values()
               if point.bar_end == DT('2026-01-15T11:30:00+08:00'))
    plan = study.Plan('prefix-check', '30m', box.bar_end, first_30m_bottom.bar_end, box,
                      first_30m_bottom.later_golden_cross)
    full = study._replay(data, plan)
    found = study._target_summary(full, plan.target)
    cutoff = found['preceding_clear']['at']
    prefix = study._replay(data, plan, stop=cutoff)
    assert prefix['management'] == [item for item in full['management'] if item['at'] <= cutoff]
    assert prefix['fills'] == [item for item in full['fills'] if item['fill_at'] <= cutoff]
    assert prefix['position_remaining'] == 2
    assert prefix['account']['pending_exits']['JM2605']['remaining'] == 2
    assert full['position_remaining'] == 0


def test_native_clear_resets_handover_and_an_unchanged_counter_cannot_trigger():
    cursor = short_open()
    for edge in (15, 30, 45, 60, 75):
        safe = study.rule.advance_short(cursor, frame(edge, close='102', previous_high='106', ema='110'))
        cursor = safe.state
    next_frame = frame(90, close='102', previous_high='106', ema='110')
    sixth = study.rule.advance_short(cursor, next_frame)
    assert study._handover_ready(sixth, 5)
    assert not study._handover_ready(sixth, 6)
    state = cursor.position.decision
    held = state.exit_state
    native = ExitObligation('native-clear', held.position_id, held.contract, 'CLEAR', 4, 4,
                            next_frame.bar.bar_end, ('RESEARCH_DAY_LOSS_LIMIT',), ('original-account',))
    protected = replace(cursor.position, decision=replace(state, exit_state=replace(held, pending=native)))
    # The old cursor preserves its run while an existing CLEAR is working. The
    # new research projection must not treat that count as a new observation.
    old_sixth = study.rule.advance_short(replace(cursor, position=protected, safe_handover_run=6), next_frame)
    assert old_sixth.state.safe_handover_run == 6 and old_sixth.status == 'EXIT_PENDING'
    assert not study._handover_ready(old_sixth, 5)
    bound = study._account_clear(cursor, protected)
    assert bound.safe_handover_run == 0 and bound.position.decision.exit_state.pending == native
    still_waiting = study.rule.advance_short(bound, next_frame)
    assert not study._handover_ready(still_waiting, 0)

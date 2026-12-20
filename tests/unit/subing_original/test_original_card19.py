from dataclasses import replace
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_card19 as card


def test_short_teaching_counterexample_does_not_create_any_open_or_stop_order():
    study = card._negative()
    assert study['table_status_counts'] == {'NO': 7, 'NOT_APPLICABLE': 1, 'HYPOTHETICAL_NOTE_ONLY': 1}
    assert study['teacher_entry_review'] == 'DO_NOT_OPEN' and study['model_action'] is None
    assert study['table'][5]['card_state'] == 'NOT_APPLICABLE'
    assert study['screen_readouts']['below_displayed_ma21'] == ['30m', '60m', '120m']
    assert study['screen_readouts']['shared_quote_minus_displayed_ma21']['5m'] == '2.05'
    stop = study['hypothetical_stop']
    assert stop['price'] == '995' and stop['difference_from_displayed_quote_points'] == '36.5'
    assert all(stop[key] is None for key in ('basis_confirmed_at', 'planned_entry', 'entry_fill', 'stop_order',
                                           'approved_risk_budget', 'position_quantity', 'per_lot_loss'))


def test_cursor_ohlcv_clock_and_quote_arithmetic():
    by_market_time = sorted(card.CURSORS, key=lambda row: row.start)
    facts = [row.project() for row in by_market_time]
    assert [row['frame_second'] for row in facts] == [211, 186]
    assert [row['bar_end_beijing'] for row in facts] == ['2023-11-15T10:10:00+08:00', '2023-11-15T11:25:00+08:00']
    assert [row['close_minus_displayed_ma21'] for row in facts] == ['-5.76', '2.43']
    with pytest.raises(ValueError, match='INVALID_SCREEN_OHLCV'):
        replace(by_market_time[0], close=D('1000')).project()


def test_report_reextracts_original_frames_and_reproduces_without_sizing_or_scoring():
    path = card.OUTPUT / 'report.json'
    if not path.exists() or not card.VIDEO.exists():
        pytest.skip('local teaching evidence is unavailable')
    result = card.replay(extract=True)
    assert card.encoded(result) == path.read_bytes()
    assert set(result['source']['frames']) == set(map(str, card.FRAME_SHA256))
    assert result['source']['clips']['hypothetical_short']['clip_seconds'] == [997, 1038]
    risk = result['exit_and_position_size']
    assert risk['lesson_candidates']['oral_buffer_examples_points'] == [1, 2, 3, 4]
    assert risk['lesson_candidates']['universal_number'] is None and risk['computed_executable_lots'] is None
    assert [x['ratio'] for x in risk['oral_far_cross_size_examples']] == ['0.7', '0.4']
    grade = result['assessment']
    assert not grade['R5_new_score'] and not grade['R6_new_score']
    assert grade['teacher_numeric_score'] is None and grade['ledger_consistency_score'] is None


def test_staged_stop_does_not_invent_intermediate_fills_or_replace_owner_rounding():
    from scripts.research import subing_original_stop19 as stop

    for quantity, expected, difference in [(1, "103590", "410"), (2, "103680", "320")]:
        result = stop.illustration(quantity)
        assert result["average_if_only_two_exits"] == expected
        assert result["difference_from_1000_point_example"] == difference
    for invalid in (True, 0, 3, 5, 10):
        with pytest.raises(ValueError, match="UNDOCUMENTED"):
            stop.illustration(invalid)
    if stop.REPORT.exists():
        report = stop.replay()
        assert not report["updates_owner_P3"]
        assert all(report[key] is None for key in ("admissible_quantity", "actual_average", "order", "score"))
        assert stop.encoded(report) == stop.REPORT.read_bytes()

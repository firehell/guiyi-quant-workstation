from decimal import Decimal as D

import pytest

from scripts.research import subing_candidate_analysis102 as report


def example():
    at = '2025-01-03T02:15:00+00:00'
    prev = '2025-01-03T02:00:00+00:00'
    known = '2025-01-03T02:00:00.000001+00:00'
    p = dict(at=prev, confirmed_at=known, source='local', angle=-5, direction='NEUTRAL',
             regime='RANGE', phase='SEARCHING', box=None)
    q = dict(p, angle=-5.01, direction='DOWN', regime='TREND_DOWN', phase='RANGE_ACTIVE',
             box=dict(confirmed_at=prev, lower='1000', upper='1020'))
    return dict(at=at,confirmed_at='2025-01-03T02:15:00.000001+00:00',side='SHORT',close='1020',
                evidence30=p,evidence60=q,raw30='NEUTRAL',raw60='DOWN',state30='RANGE',state60='TREND_DOWN',
                at30=prev,at60=prev,inside60=True,allow={v:v!='V4' for v in report.VERSIONS})


def test_direction_at_boundary_and_active_box_upper_edge():
    row = example()
    assert report.admitted(row) == row['allow']
    row['allow']['V4'] = True
    with pytest.raises(ValueError,match='FILTER'):
        report.admitted(row)


def test_simultaneous_or_late_higher_evidence_is_rejected():
    row = example()
    row['evidence60']['confirmed_at'] = row['at']
    with pytest.raises(ValueError,match='FUTURE'):
        report.admitted(row)


def test_no_open_round_in_win_rate_and_no_optimistic_zero_fallback():
    assert report.closed_stats([])['win_rate'] is None
    stats = report.closed_stats([D(8),D(-4),D(0),D(-1)])
    assert stats['wins'] == 1 and stats['closed'] == 4 and stats['win_rate'] == 25
    assert stats['mean'] == D('.75') and stats['factor'] == D('1.6')


def test_signal_drift_on_non_open_bar_is_rejected():
    original = dict(signal_decisions=[dict(action='WAIT_EVIDENCE')])
    changed = dict(signal_decisions=[dict(action='DO_NOT_OPEN')])
    with pytest.raises(ValueError,match='SIGNAL_DRIFT'):
        report.verify_stream('V2',[example()],original,changed,{})


def test_only_final_archive_can_be_inspected():
    with pytest.raises(ValueError, match='ARCHIVE_ONLY'):
        report.analyze('0' * 64)


def test_archived_fill_requires_exactly_one_corresponding_event():
    stamp = '2025-01-03T02:16:00+00:00'
    event = dict(decision_id='d', contract='JM2505', status='FILLED', reason='OPEN', at=stamp)
    fill = dict(decision_id='d', contract='JM2505', fill_id='f', action='OPEN', fill_at=stamp,
                bar_end=stamp, bar_source='bar', execution_source='terms', quantity=4)
    report.check_fill_events(dict(order_events=[event], fills=[fill]))
    for events, fills in (([], [fill]), ([event, event], [fill]), ([event], []),
                          ([event], [fill, fill]), ([event], [dict(fill, action='CLEAR')])):
        with pytest.raises(ValueError, match='FILL'):
            report.check_fill_events(dict(order_events=events, fills=fills))

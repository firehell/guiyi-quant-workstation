from datetime import datetime, timedelta

import pytest

from app.market_data.aggregation import SessionWindow
from scripts.research import subing_original_entry24 as study


def test_bucket_duration_uses_legal_short_session_tail():
    start = datetime.fromisoformat('2026-01-09T02:30:00+00:00')
    day = '2026-01-09'
    sessions = {day: (SessionWindow(start, start + timedelta(minutes=20)),)}
    row = {'trading_day': day, 'bar_end': (start + timedelta(minutes=20)).isoformat()}
    assert study._bucket(row, sessions)['minutes'] == 5
    with pytest.raises(ValueError, match='NOT_AT_COMPLETED_ENDPOINT'):
        study._bucket({**row, 'bar_end': (start + timedelta(minutes=19)).isoformat()}, sessions)


def test_opened_charts_keep_actual_counterfactual_and_latest_vetoes_separate():
    report = study.replay()
    rows = report['charts']
    assert set(rows) == {'A4', 'A9', 'J1', 'J2', 'J3'} and report['independent_score'] is None
    a4, j3 = rows['A4']['cells']['90'], rows['J3']['cells']['actual']
    assert (a4['strict']['counterfactual'], j3['strict']['counterfactual']) == (True, False)
    assert (a4['diagnostic_rate_ratio'], j3['diagnostic_rate_ratio']) == ('47713/53014', '21038/23589')
    assert (a4['gap_minutes'], j3['gap_minutes']) == (15, 0)
    assert rows['A4']['facts']['local_low_minus_ema21'] == '1.962123000000000000'
    assert rows['J3']['facts']['local_low_minus_ema21'] == '-0.516580000000000000'
    expected = {'A9': 'A16_STRICT_PRIOR_30M_AND_60M_SLOPES_OPPOSE', 'J2': 'J2_LOCAL_EMA21_MUST_RISE'}
    for case, row in rows.items():
        for cell in row['cells'].values():
            assert [bucket['minutes'] for bucket in cell['buckets']] == [15, 15]
            assert cell['intent'] is None and cell['actionable_volume_threshold'] is None
            if case in expected:
                assert cell['strict']['status'] == 'DO_NOT_OPEN' and expected[case] in cell['strict']['reasons']
            else:
                assert cell['strict']['status'] == 'WAIT_EVIDENCE'
    assert rows['A9']['same_endpoint_upper_excluded'] == {'30m': True, '60m': False}


def test_inspection_refuses_april_before_parsing_market_context():
    chart = {'context': ({'trading_day': '2026-04-01'},), 'daily_context': ()}
    with pytest.raises(ValueError, match='OUTSIDE_OPENED_HISTORY'):
        study.inspect_chart(chart, source={}, sessions={}, upper=(), expected_prior=(), allowed_through='2026-03-17')

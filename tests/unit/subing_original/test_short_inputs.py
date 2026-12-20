from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.market_data.research_inputs import _wire
from scripts.research import subing_original_short_inputs as study
from scripts.research.subing_phase2_signals import FactorFrame


AT = datetime.fromisoformat('2023-01-09T10:30:00+08:00')
DAY = date(2023, 1, 9)
PRIOR = date(2023, 1, 6)
SEGMENT = 'jm:JM2305:2023-01-03'


def frame(at, freq='30m', day=DAY, *, dif=3.0, dea=2.0, volume=100, contract='JM2305'):
    cross = 'DEATH' if dif < dea else 'NONE'
    return FactorFrame(
        'jm', contract, SEGMENT, freq, day, at, at, True, 0,
        D(110), D(115), D(100), D(109), D(volume), D(115), D(100), D(111), D(3), 0.0, 'FLAT',
        dif, dea, 2 * (dif - dea), cross, D('2.0') if cross == 'DEATH' else None,
        cross == 'DEATH', True, D(2), 'NORMAL', 'UNKNOWN', 'UNKNOWN', None, None, None,
    )


def example():
    prior = frame(AT - timedelta(minutes=30))
    current = frame(AT, dif=1.0, volume=200)
    same_endpoint = frame(AT, '60m')
    prior_upper = frame(AT - timedelta(hours=1), '60m')
    prior_d1 = frame(datetime.fromisoformat('2023-01-06T15:00:00+08:00'), '1d', PRIOR)
    same_trading_day_d1 = frame(AT - timedelta(minutes=5), '1d', DAY)
    later = frame(AT + timedelta(minutes=30))
    archive = _wire({
        'event_id': study._id(current), 'product': 'jm', 'contract': current.contract,
        'frequency': current.frequency, 'side': 'SHORT', 'segment_id': SEGMENT,
        'trading_day': DAY, 'observed_at': AT, 'factor_frame': asdict(current),
        'higher_context': [asdict(prior_upper), asdict(same_trading_day_d1)],
    })
    blocks, clocks = study._blocks((prior, current, later, prior_upper, same_endpoint, prior_d1, same_trading_day_d1))
    return archive, blocks, clocks


def test_prior_open_day_comes_from_authoritative_calendar_and_unknown_gap():
    calendar = [
        (PRIOR, True), (date(2023, 1, 7), False), (date(2023, 1, 8), False), (DAY, True),
    ]
    assert study._prior_open_days(calendar) == {PRIOR: None, DAY: PRIOR}
    assert study._prior_open_days([calendar[0], calendar[-1]])[DAY] is None
    with pytest.raises(ValueError, match='CALENDAR_ORDER'):
        study._prior_open_days([calendar[-1], calendar[0]])


def test_cutoff_excludes_later_local_same_end_upper_and_same_day_daily():
    archive, blocks, clocks = example()
    result = study.capture_event(archive, blocks, clocks, {DAY: PRIOR})
    assert result['observed_at'] == result['context'][-1]['bar_end'] == AT.isoformat()
    assert len(result['context']) == 2
    assert [r['bar_end'] for r in result['higher']['60m']] == [(AT - timedelta(hours=1)).isoformat()]
    assert [r['trading_day'] for r in result['higher']['1d']] == [str(PRIOR)]
    assert result['prior_trading_day'] == str(PRIOR)
    assert result['facts']['height_points'] == '2.0' and D(result['facts']['volume_ratio']) == 2
    assert result['qualification']['daily_on_prior_trading_day'] is True
    assert result['qualification']['gaps'] == [
        'local:PARTIAL_HISTORY', '1d:PARTIAL_HISTORY', '60m:PARTIAL_HISTORY',
    ]


def test_calendar_unknown_cannot_be_substituted_by_a_daily_bar():
    archive, blocks, clocks = example()
    result = study.capture_event(archive, blocks, clocks, {})
    assert result['prior_trading_day'] is None and result['higher']['1d'] == []
    assert '1d:PRIOR_TRADING_DAY_UNPROVEN' in result['qualification']['gaps']


def test_cross_and_same_contract_are_rechecked():
    archive, blocks, clocks = example()
    archive['factor_frame']['crossing_height'] = '0.0'
    with pytest.raises(ValueError, match='MDS_EVENT_DRIFT'):
        study.capture_event(archive, blocks, clocks, {DAY: PRIOR})
    archive, blocks, clocks = example()
    result = study.capture_event(archive, blocks, clocks, {DAY: PRIOR})
    same_upper = frame(AT, '60m')
    with pytest.raises(ValueError, match='ROW_SCOPE_OR_CLOCK'):
        study._validate_rows(result, [study._bar(same_upper)], '60m', upper=True)
    wrong = replace(frame(AT - timedelta(hours=1), '60m'), contract='JM2309')
    with pytest.raises(ValueError, match='ROW_SCOPE_OR_CLOCK'):
        study._validate_rows(result, [study._bar(wrong)], '60m', upper=True)


@pytest.mark.skipif(not Path(study.OUTPUT, study.SEAL_NAME).exists(), reason='2023 local Short 09 seal not present')
def test_archived_capture_rebuilds_all_three_cohorts_without_market_access():
    data = study.load()
    assert data['cohorts'] == study.COHORTS
    assert len(data['events']) == 265
    assert all(e['qualification']['cross_rebuilt'] for e in data['events'].values())
    assert all('decisions' not in e and 'answer' not in e for e in data['events'].values())
    with pytest.raises(ValueError, match='SEAL_MISMATCH'):
        study.load(expected_sha256='0' * 64)

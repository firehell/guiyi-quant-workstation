from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal as D
import json
from types import SimpleNamespace

import pytest

from app.market_data.research_inputs import ResearchInputError
from scripts.research import subing_original_shared_inputs as shared


DAY = shared.DAYS[0]
OPEN = datetime.fromisoformat('2026-02-03T21:00:00+08:00')


class Calendar:
    def __init__(self, calendar):
        self.calendar = calendar

    def previous_trading_day(self, symbol, day):
        assert symbol == 'jm' and day == DAY
        return DAY - timedelta(days=1)

    def calendar_day_facts(self, *, symbol, since, through):
        assert symbol == 'jm' and since == DAY - timedelta(days=1) and through == DAY
        return self.calendar


def test_authoritative_prior_day_fails_if_calendar_does_not_bind_predecessor():
    previous = DAY - timedelta(days=1)
    correct = Calendar(((previous, True), (DAY, True)))
    found, proof = shared._previous_day(correct, 'jm', DAY)
    assert found == previous and proof['source'] == 'MDS_CALENDAR'
    with pytest.raises(ValueError, match='PREVIOUS_TRADING_DAY'):
        shared._previous_day(Calendar(((DAY, True),)), 'jm', DAY)
    missing_weekend = Calendar(((DAY - timedelta(days=3), True), (DAY, True)))
    missing_weekend.previous_trading_day = lambda symbol, day: day - timedelta(days=3)
    missing_weekend.calendar_day_facts = lambda **kwargs: missing_weekend.calendar
    with pytest.raises(ValueError, match='PREVIOUS_TRADING_DAY'):
        shared._previous_day(missing_weekend, 'jm', DAY)


def test_reaggregation_uses_independent_short_tails_across_sessions():
    openings = (OPEN, OPEN + timedelta(hours=12))
    windows = [{'start': at.isoformat(), 'end': (at + timedelta(minutes=2)).isoformat()} for at in openings]
    proofs = [{'day': str(DAY), 'sessions': windows}]
    minutes = []
    for index, start in enumerate(openings):
        for offset in (1, 2):
            at, amount = start + timedelta(minutes=offset), D(10 + index * 10 + offset)
            b = SimpleNamespace(open=amount, high=amount + 1, low=amount - 1, close=amount, volume=D(2))
            minutes.append(SimpleNamespace(received_at=at, execution=SimpleNamespace(bar=b)))
    targets = [
        {'bar_end': w['end'], 'trading_day': str(DAY), 'open': str(11 + i * 10), 'high': str(13 + i * 10),
         'low': str(10 + i * 10), 'close': str(12 + i * 10), 'volume': '4'}
        for i, w in enumerate(windows)
    ]
    grouped = {('jm', DAY): minutes}
    assert shared._check_target_bars('jm', '15m', proofs, targets, grouped) == 'ORIGINAL_WITNESS_1M_EXACT_OHLCV'
    with pytest.raises(ResearchInputError, match='SHARED_INPUT_MINUTE_AGGREGATION_DRIFT'):
        shared._check_target_bars('jm', '15m', proofs, [{**targets[0], 'volume': '8'}, targets[1]], grouped)


def test_seal_cannot_override_the_fixed_market_archive(tmp_path):
    (tmp_path / shared.SEAL_NAME).write_text(json.dumps({'archive_sha256': '0' * 64}))
    with pytest.raises(ValueError, match='MARKET_IDENTITY'):
        shared.load(tmp_path)


@pytest.mark.skipif(not (shared.OUTPUT / shared.SEAL_NAME).exists(), reason='Shared12 market capture is local')
def test_archived_readback_proves_markets_with_facts_only_and_retains_missing_bounds():
    data = shared.load()
    assert data['gaps'] == {} and len(data['minutes']) == 1110
    assert {cmd['kind'] for cmd in data['minutes']} == {'MinuteBatch'}
    assert sum(len(cmd['value']['rows']) for cmd in data['minutes']) == 9810
    assert Counter(d['execution_status'] for days in data['days'].values() for d in days) == {
        'ARCHIVED_TERMS_WITH_BOUNDS': 24, 'ORDER_BOUNDS_UNPROVEN': 6,
    }
    first, second = data['days']['jm']
    assert [first['prior_trading_day'], second['prior_trading_day']] == ['2026-02-03', '2026-02-04']
    assert first['prior_day_proof']['jm_training_prior_day']['source_sha256']
    assert all(len(frequencies) == 4 for frequencies in data['rows'].values())
    invalid = list(data['minutes'])
    invalid[0] = {'kind': 'SubmitOpenings', 'value': {'requests': []}}
    with pytest.raises(ValueError, match='UNEXPECTED_ACCOUNT_COMMAND'):
        shared._group_minutes(invalid)

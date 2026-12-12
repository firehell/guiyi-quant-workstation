from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.market_data.domain import BarFrequency
from app.market_data.market_data_service import MarketDataError
from scripts.research import subing_original_roll_check as roll


DAY = date(2023, 4, 14)
FIRST = datetime.fromisoformat('2023-04-13T21:01:00+08:00')
LAST = FIRST + timedelta(minutes=1)


class ExactDay:
    def __init__(self, contract='JM2305', *, missing=False, shifted_window=False):
        self.contract = contract
        self.missing = missing
        self.shifted_window = shifted_window

    def expected_contract_replay_endpoints(self, **kwargs):
        assert kwargs == dict(
            symbol='jm', contract=self.contract, frequency=BarFrequency.M1,
            since=DAY, trading_day=DAY, cutoff=LAST,
        )
        return (FIRST, DAY), (LAST, DAY)

    def query_contract_trading_days(self, request):
        assert (request.symbol, request.contract, request.frequency, request.since, request.through) == (
            'jm', self.contract, BarFrequency.M1, DAY, DAY,
        )
        if self.missing:
            raise MarketDataError('DATASET_OR_PARTITION_MISSING')
        bars = tuple(
            SimpleNamespace(bar_end=at, trading_day=DAY, close=Decimal(1), low=Decimal(1), volume=vol,
                            as_record=lambda at=at, vol=vol: (at, DAY, vol))
            for at, vol in ((FIRST, 0), (LAST, 1))
        )
        return SimpleNamespace(
            bars=bars, coverage=(FIRST, LAST),
            request_identity={'symbol': 'jm', 'series_kind': 'contract', 'contract': self.contract, 'frequency': '1m'},
            requested_trading_day_window=(DAY, DAY - timedelta(days=1) if self.shifted_window else DAY),
        )


def test_exact_day_and_physical_leg_must_both_match():
    old = roll.assess_minutes(ExactDay(missing=True), 'jm', 'JM2305', DAY, LAST)
    new = roll.assess_minutes(ExactDay('JM2309'), 'jm', 'JM2309', DAY, LAST)
    wrong = roll.assess_minutes(ExactDay(shifted_window=True), 'jm', 'JM2305', DAY, LAST)
    assert old['status'] == 'DATA_INSUFFICIENT' and old['expected_count'] == 2
    assert old['diagnostic']['code'] == 'DATASET_OR_PARTITION_MISSING'
    assert old.get('actual_count') is None and old.get('source_sha256') is None
    assert new['status'] == 'VERIFIED' and new['actual_count'] == 2
    assert new['zero_volume_bars'] == 1 and len(new['source_sha256']) == 64
    assert wrong['diagnostic']['code'] == 'ROLL_PHYSICAL_WINDOW_MISMATCH'


def fill(at, contract, action, quantity, *, identity='A'):
    return dict(product='jm', contract=contract, position_id=identity, fill_at=at.isoformat(),
                action=action, quantity=quantity, id=f'{identity}-{action}-{quantity}')


def test_rolled_quantity_uses_fills_strictly_before_the_first_minute():
    a_minute = timedelta(minutes=1)
    rows = [
        fill(FIRST - 3 * a_minute, 'JM2305', 'OPEN', 4),
        fill(FIRST - 2 * a_minute, 'JM2305', 'REDUCE', 1),
        fill(FIRST, 'JM2305', 'CLEAR', 3),
        fill(FIRST + a_minute, 'JM2309', 'OPEN', 3, identity='B'),
    ]
    assert roll.holding_before(rows, FIRST) == {('jm', 'JM2305', 'A'): (3, 'A-OPEN-4')}
    assert roll.holding_before(rows, FIRST + a_minute) == {}
    assert roll.holding_before(rows, FIRST + 2 * a_minute) == {('jm', 'JM2309', 'B'): (3, 'B-OPEN-3')}


def test_old_leg_fill_cannot_reduce_a_new_leg():
    a_minute = timedelta(minutes=1)
    rows = [
        fill(FIRST - 2 * a_minute, 'JM2305', 'OPEN', 4),
        fill(FIRST - a_minute, 'JM2309', 'REDUCE', 1),
    ]
    with pytest.raises(ValueError, match='ROLL_FILL_CHAIN_INVALID'):
        roll.holding_before(rows, FIRST)


@pytest.mark.skipif(not all(path.exists() for path in roll.PINNED), reason='2023 local research archives required')
def test_opened_2023_archives_preserve_unknowns_and_simulated_impact(monkeypatch):
    def fail_live_read(*args):
        pytest.fail('offline mode tried the Catalog')

    monkeypatch.setattr(roll, 'read_current', fail_live_read)
    result = roll.report(offline=True)
    assert result['summary']['roll_days'] == 46
    assert result['summary']['historic_gaps_current_status'] == {'UNVERIFIED': 40}
    assert result['summary']['roll_days_with_s05_stop'] == 6
    assert result['summary']['s05_stopped_paths'] == 43
    assert all(row['broker_position'].startswith('UNKNOWN') for row in result['rows'])
    assert all(row['archive_current_first_minute_match'] is None for row in result['rows'])
    for row in result['rows']:
        impacts = row['s05_simulation']
        assert impacts['reached'] + impacts['not_reached'] == 95
        assert all(Path(trace['run']).name == trace['run'] for trace in impacts['stopped_on_old_leg'])

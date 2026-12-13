from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.market_data.domain import BarFrequency, CanonicalBar, MarketSeriesResult
from scripts.research import subing_original_market94 as market


FIRST, LAST = market.HISTORICAL
ONE_DAY = timedelta(days=1)


def _weekdays(first, last):
    return [first + i * ONE_DAY for i in range((last - first).days + 1) if (first + i * ONE_DAY).weekday() < 5]


class SmallMarket:
    """Synthetic MDS endpoint contract for failure and rollover mechanics only."""

    listed = date(2025, 12, 5)

    def __init__(self):
        self.catalog = self
        self.calls = []
        self.gap = None

    def calendar_day_facts(self, *, symbol, since, through):
        self.calls.append(('calendar', symbol, since, through))
        return tuple((day, True) for day in _weekdays(since, through))

    def contract_fact(self, product, contract):
        self.calls.append(('lifecycle', product, contract))
        return SimpleNamespace(listed_date=self.listed, expired_date=date(2026, 10, 1))

    def session_windows(self, *, symbol, trading_day):
        return (SimpleNamespace(end=self.end(trading_day)),)

    @staticmethod
    def end(day):
        return datetime.combine(day, time(7), UTC)

    def expected_contract_replay_endpoints(self, *, symbol, contract, frequency, trading_day, cutoff, since):
        self.calls.append(('endpoints', symbol, contract, frequency, since, trading_day))
        return tuple((self.end(day), day) for day in _weekdays(since, trading_day))

    def _bars(self, symbol, contract, frequency, since, through):
        self.calls.append(('bars', symbol, contract, frequency, since, through))
        bars = []
        for day in _weekdays(since, through):
            if self.gap == (frequency, day):
                continue
            price = Decimal(1200 + (day - self.listed).days % 13)
            bars.append(CanonicalBar(self.end(day), day, price, price + 1, price - 1, price,
                                     Decimal(100), price * 100, None))
        return tuple(bars)

    def query_contract_trading_days(self, query):
        bars = self._bars(query.symbol, query.contract, query.frequency, query.since, query.through)
        return MarketSeriesResult(dict(symbol=query.symbol, series_kind='contract', contract=query.contract,
                                      frequency=query.frequency.value), bars, (bars[0].bar_end, bars[-1].bar_end), ())

    def query_contract_replay_quality_union(self, *, symbol, contract, through, cutoff, since):
        return self._bars(symbol, contract, BarFrequency.D1, since, through), ()


def test_mds_queries_keep_old_leg_and_new_leg_separate_with_prefix_invariance():
    source = SmallMarket()
    next_day = FIRST + ONE_DAY
    rows = market.build(source, {FIRST: 'JM2605', next_day: 'JM2609'})
    old, new = rows.values()
    assert list(rows) == ['JM2605', 'JM2609']
    assert old.identity != new.identity
    assert all(b[-1]['trading_day'] == str(FIRST) for b in old.data.values())
    assert all(b[-1]['trading_day'] == str(next_day) and b[-2]['phase'] == 'LISTING_PREFIX'
               for b in new.data.values())
    assert {(c[2], c[-1]) for c in source.calls if c[0] == 'bars'} == {
        ('JM2605', FIRST), ('JM2609', next_day)}

    full = market.build(SmallMarket(), {FIRST: 'JM2605', next_day: 'JM2605'})['JM2605']
    for f in market.FREQUENCIES:
        assert old.data[f] == full.data[f][:-1]
        assert old.item['crossings'][f] == [x for x in full.item['crossings'][f] if x['trading_day'] == str(FIRST)]


def test_reselection_keeps_own_physical_prices_without_signalling_off_rank1():
    days = FIRST, FIRST + ONE_DAY, FIRST + 2 * ONE_DAY
    parts = market.build(SmallMarket(), dict(zip(days, ('JM2605', 'JM2609', 'JM2605'), strict=True)))
    for frequency, bars in parts['JM2605'].data.items():
        assert [row['phase'] for row in bars[-3:]] == ['OWNED', 'RANK1_OTHER', 'OWNED']
        assert all(x['trading_day'] != str(days[1]) for x in parts['JM2605'].item['crossings'][frequency])


@pytest.mark.parametrize('frequency', [BarFrequency.M15, BarFrequency.D1])
def test_mds_gaps_include_listing_warmup_and_block_output(frequency):
    source = SmallMarket()
    source.gap = frequency, source.listed + 3 * ONE_DAY
    with pytest.raises(market.MissingMarketEvidence, match='CANONICAL_READ|SOURCE_QUALITY_OR_MISSING_BAR'):
        market.build(source, {FIRST: 'JM2605'})


def test_active_day_omission_between_roll_legs_fails_before_bar_reads():
    source = SmallMarket()
    with pytest.raises(market.MissingMarketEvidence, match='CALENDAR_OWNERSHIP'):
        market.build(source, {FIRST: 'JM2605', FIRST + 2 * ONE_DAY: 'JM2609'})
    assert [c[0] for c in source.calls] == ['calendar']


def test_future_window_stops_before_any_catalog_call(monkeypatch):
    class BeforeForward(datetime):
        @classmethod
        def now(cls, tz):
            return cls(2026, 12, 14, 10, tzinfo=tz)

    monkeypatch.setattr(market, 'datetime', BeforeForward)
    source = SmallMarket()
    with pytest.raises(market.MissingMarketEvidence, match='UNFINISHED_TRADING_DAY'):
        market.build(source, {market.FORWARD[0]: 'JM2705'})
    assert not source.calls
    with pytest.raises(market.MissingMarketEvidence, match='WINDOW'):
        market.archived({market.FORWARD[0]: 'JM2705'})


def test_pinned_march_archive_has_actual_bars_crosses_and_prefix_equivalence():
    days = _weekdays(FIRST, LAST)
    full = market.archived(dict.fromkeys(days, 'JM2605'))['JM2605']
    shorter = market.archived(dict.fromkeys(days[:6], 'JM2605'))['JM2605']
    stop = str(days[5])
    assert full.item['market_source']['mode'] == 'OFFLINE_ARCHIVE50'
    expected = {'15m': (4821, 276, 16), '30m': (2516, 144, 10), '60m': (1469, 84, 5), '1d': (211, 12, 1)}
    for f, rows in full.data.items():
        events = full.item['crossings'][f]
        assert (len(rows), sum(r['phase'] == 'OWNED' for r in rows), len(events)) == expected[f]
        assert shorter.data[f] == [r for r in rows if r['trading_day'] <= stop]
        assert shorter.item['crossings'][f] == [x for x in events if x['trading_day'] <= stop]
    with pytest.raises(market.MissingMarketEvidence, match='ARCHIVE_OWNERSHIP'):
        market.archived(dict.fromkeys(days, 'JM2609'))

"""Check the cross-period read boundary using the real indicator kernels."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.market_data.chart_indicators import OwnedChartBar, chart_scope
from app.market_data.chart_study_live import peer_evidence
from app.market_data.chart_subing import History, attach_display, peer_ranges, read_peers
from app.market_data.chart_subing_factors import Frame
from app.market_data.domain import BarFrequency, CanonicalBar, SeriesKind, SeriesPageQuery
from app.market_data.market_data_service import MarketDataError
from app.schemas.market import MarketChartStudyDisplayOut


OPEN = datetime(2026, 12, 21, 1, tzinfo=UTC)
PREVIOUS = OPEN - timedelta(days=3)
SCOPE = SeriesPageQuery(SeriesKind.ACTUAL_DOMINANT, "jm", BarFrequency.H1, limit=1)
CONTRACT = "JM2705"
OWNER = "JM2705:2026-12-01"


def bar(end, price):
    price = Decimal(price)
    return CanonicalBar(end, end.date(), price, price, price, price, Decimal(10), None, None)


def cross(minutes, owner=OWNER):
    row = OwnedChartBar(bar(OPEN + timedelta(minutes=minutes), 130), CONTRACT, owner)
    return Frame(row, 2, 1, "GOLDEN", Decimal(5))


def project(market, targets, *, live=False):
    peers = read_peers(market, SCOPE, targets, OPEN, lambda: None, reader=market if live else None, now=targets[-1].end)
    response = MarketChartStudyDisplayOut(**chart_scope(SCOPE, targets[-1].end), source_revision="a" * 64,
                                          segments=[], unavailable_reason=None)
    result = attach_display(response, targets, peers, OPEN, lambda: None)
    return result.subing_cross_volume.events, peers


class PeerMarket:
    def __init__(self):
        self.prefix = tuple(bar(PREVIOUS - timedelta(minutes=i * 15), 100) for i in range(38, 0, -1))
        self.prior = (bar(PREVIOUS, 101),)
        self.current = tuple(bar(OPEN + timedelta(minutes=i), 105 + i) for i in (15, 30, 45, 60, 75))
        self.expected = self.prior + self.current
        self.revision = "partition1"
        self.catalog = SimpleNamespace(partitions=lambda *_: (self.revision,))
        self.contract = CONTRACT

    def previous_trading_day(self, symbol, day):
        assert symbol == "jm" and day == OPEN.date()
        return PREVIOUS.date()

    def expected_contract_replay_endpoints(self, *, contract, frequency, since, cutoff, **_):
        assert contract == CONTRACT and since == PREVIOUS.date()
        if frequency != BarFrequency.M15:
            raise MarketDataError("DATASET_OR_PARTITION_MISSING")
        return tuple((b.bar_end, b.trading_day) for b in self.expected if b.bar_end <= cutoff)

    def query_page_inclusive(self, query):
        assert query.frequency is BarFrequency.M15 and query.contract == CONTRACT
        bars = tuple(b for b in self.prior + self.current if b.bar_end <= query.before)
        return SimpleNamespace(bars=bars[-query.limit:])

    def query_page(self, query):
        assert query.before == PREVIOUS and query.contract == CONTRACT
        return SimpleNamespace(bars=self.prefix, has_more_before=False)

    def display_snapshot(self, query, after, now):
        assert query.frequency is BarFrequency.M15 and after == PREVIOUS
        state = SimpleNamespace(phase="TRADING", frequency="15m", trading_day=OPEN.date())
        return SimpleNamespace(state=state, source="realtime", trading_day=OPEN.date(),
                               contract=self.contract, bars=self.current)

    def historical_metadata_evidence(self, **_):
        return "calendar-v1"


@pytest.mark.parametrize("live", [False, True])
def test_late_gap_preserves_earlier_vote_without_carrying_it_forward(live):
    market = PeerMarket()
    before, _ = project(market, (cross(30),), live=live)
    assert before[0].periods[0].bar_end == OPEN + timedelta(minutes=15)
    assert before[0].same_count == 2
    market.current = tuple(b for i, b in enumerate(market.current) if i != 2)
    after, _ = project(market, (cross(30), cross(75)), live=live)
    assert after[0] == before[0]
    assert after[1].periods[0].direction == "UNKNOWN"
    assert after[1].same_count == 1


def test_no_live_confirmation_for_a_different_contract_or_an_earlier_rank():
    market = PeerMarket()
    market.contract = "JM2701"
    events, _ = project(market, (cross(15), cross(75)), live=True)
    assert events[0].periods[0].bar_end == PREVIOUS
    assert events[1].periods[0].direction == "UNKNOWN"
    market.contract = CONTRACT
    events, _ = project(market, (cross(15, "JM2705:2026-12-21"), cross(30, "JM2705:2026-12-21")), live=True)
    assert events[0].periods[0].direction == "UNKNOWN"
    assert events[1].periods[0].direction == "UP"


def test_peer_only_partition_change_invalidates_history():
    market = PeerMarket()
    targets = (cross(30), cross(75))
    _, peers = project(market, targets)
    ranges = peer_ranges(SCOPE, peers)
    assert len(ranges) == 1 and ranges[0].key.frequency is BarFrequency.M15
    history = History(targets, peers, ranges, peer_evidence(market, ranges), "primary", "full")
    history.verify(market, "primary")
    market.revision = "partition2"
    with pytest.raises(MarketDataError, match="MARKET_CHART_STUDY_WINDOW_MISMATCH"):
        history.verify(market, "primary")

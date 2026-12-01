"""Read one completed Live prefix for the intraday display only."""
from datetime import timedelta

from app.market_data.composition import open_market_read_service
from app.market_data.domain import BarFrequency, SeriesKind, SeriesPageQuery
from app.market_data.market_read_service import MarketObservationSnapshotError


def read_status_live_prefix(*, symbol, contract, trading_day, at, expected):
    if not expected:
        return None
    identity = SeriesPageQuery(SeriesKind.ACTUAL_DOMINANT, symbol, BarFrequency.M1)
    with open_market_read_service() as reader:
        try:
            snapshot = reader.observation_snapshot(identity, expected[0] - timedelta(minutes=1), at)
        except MarketObservationSnapshotError:
            return None
    if (snapshot.source != "realtime" or snapshot.contract != contract or snapshot.trading_day != trading_day
            or tuple(b.bar_end for b in snapshot.bars) != expected
            or any(b.trading_day != trading_day for b in snapshot.bars)):
        return None
    return snapshot.bars

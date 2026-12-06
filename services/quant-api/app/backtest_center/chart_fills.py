"""Locate immutable research executions on the Market chart's time axis."""

from datetime import date, datetime

from sqlalchemy.exc import SQLAlchemyError

from app.backtest_center.errors import BacktestError
from app.db.readonly import readonly_transaction
from app.db.session import SessionLocal
from app.market_data.aggregation import AggregationError, bucket_window_for_bar
from app.market_data.catalog import CatalogError
from app.market_data.composition import build_market_data_service
from app.market_data.domain import INTRADAY_DERIVED_FREQUENCIES
from app.market_data.market_data_service import MarketDataError


def read_chart_sessions(product: str, days: set[date]):
    with SessionLocal() as session, readonly_transaction(session, timeout_seconds=5):
        market = build_market_data_service(session)
        return {day: market.session_windows(symbol=product, trading_day=day) for day in sorted(days)}


def anchor_chart_fills(page: dict) -> dict:
    frequency = page["signal_frequency"]
    if frequency not in INTRADAY_DERIVED_FREQUENCIES:
        raise BacktestError("BACKTEST_FILL_CHART_FREQUENCY_UNSUPPORTED")
    if not page["items"]:
        return page
    try:
        fills = [
            (row, date.fromisoformat(row["trading_day"]), datetime.fromisoformat(row["native_fill_at"]))
            for row in page["items"]
        ]
        sessions = read_chart_sessions(page["product"], {day for _, day, _ in fills})
        items = []
        for row, day, at in fills:
            if at.utcoffset() is None or at.second or at.microsecond:
                raise ValueError("Invalid execution minute")
            windows = [window for window in sessions[day] if window.start < at <= window.end]
            if len(windows) != 1:
                raise ValueError("Execution minute has no unique session")
            bucket = bucket_window_for_bar(windows[0], frequency, at)
            items.append({**row, "chart_bar_end": bucket.end.isoformat()})
    except (KeyError, TypeError, ValueError, AggregationError, CatalogError, MarketDataError, SQLAlchemyError):
        raise BacktestError("BACKTEST_FILL_CHART_ANCHOR_UNAVAILABLE") from None
    return {**page, "items": items}

"""Locate immutable research executions on the Market chart's time axis."""

from datetime import date, datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError

from app.backtest_center.errors import BacktestError
from app.db.readonly import readonly_transaction
from app.db.session import SessionLocal
from app.market_data.aggregation import AggregationError, bucket_window_for_bar
from app.market_data.catalog import CatalogError
from app.market_data.composition import build_market_data_service
from app.market_data.domain import BarFrequency, ContractTradingDayQuery, INTRADAY_DERIVED_FREQUENCIES
from app.market_data.market_data_service import MarketDataError


_PERIOD_BAR_UNAVAILABLE = {
    "DATASET_OR_PARTITION_MISSING", "CONTRACT_ACTIVE_WINDOW_MISSING",
    "TRADING_CALENDAR_MISSING", "TRADING_SESSION_MISSING",
}


def read_chart_sessions(product: str, days: set[date]):
    with SessionLocal() as session, readonly_transaction(session, timeout_seconds=5):
        market = build_market_data_service(session)
        return {day: market.session_windows(symbol=product, trading_day=day) for day in sorted(days)}


def _period_bar_ends(market, product: str, contract: str, frequency: BarFrequency, days: set[date]):
    if not days:
        return {}

    def read(since, through):
        return market.query_contract_trading_days(ContractTradingDayQuery(
            product, contract, frequency, since, through,
        )).bars

    try:
        bars = read(min(days), max(days))
    except MarketDataError as exc:
        if exc.reason not in _PERIOD_BAR_UNAVAILABLE and exc.code != "PRICE_UNAVAILABLE":
            raise
        if len(days) == 1:
            return {}
        # A missing endpoint should not hide another completed bar on the same page.
        return {day: end for expected in sorted(days)
                for day, end in _period_bar_ends(market, product, contract, frequency, {expected}).items()}
    by_day = {bar.trading_day: bar.bar_end for bar in bars}
    if len(by_day) != len(bars):
        raise ValueError("More than one Canonical endpoint for a trading day")
    return by_day


def _period_chart_anchors(market, product: str, contract: str, frequency: BarFrequency, days: set[date]):
    if frequency is BarFrequency.D1:
        endpoints = {day: day for day in days}
    else:
        weeks = {day: day - timedelta(days=day.weekday()) for day in days}
        trading_weeks = {}
        for monday in set(weeks.values()):
            try:
                facts = market.calendar_week_facts(symbol=product, week_monday=monday)
            except MarketDataError as exc:
                if exc.code != "TRADING_CALENDAR_MISSING":
                    raise
                continue
            trading_weeks[monday] = tuple(day for day, traded in facts if traded)
        endpoints = {}
        for day, monday in weeks.items():
            if monday not in trading_weeks:
                continue
            trading_days = trading_weeks[monday]
            if day not in trading_days:
                raise ValueError("Execution is outside the exchange trading week")
            endpoints[day] = trading_days[-1]
    by_day = _period_bar_ends(market, product, contract, frequency, set(endpoints.values()))
    return {day: by_day[endpoint] for day, endpoint in endpoints.items() if endpoint in by_day}


def read_period_chart_anchors(product: str, contract: str, frequency: BarFrequency, days: set[date]):
    with SessionLocal() as session, readonly_transaction(session, timeout_seconds=5):
        market = build_market_data_service(session)
        sessions = {}
        for day in sorted(days):
            try:
                sessions[day] = market.session_windows(symbol=product, trading_day=day)
            except MarketDataError as exc:
                if exc.code not in {"TRADING_CALENDAR_MISSING", "TRADING_SESSION_MISSING"}:
                    raise
        return sessions, _period_chart_anchors(market, product, contract, frequency, set(sessions))


def anchor_chart_fills(page: dict) -> dict:
    try:
        frequency = BarFrequency(page["signal_frequency"])
    except ValueError:
        raise BacktestError("BACKTEST_FILL_CHART_FREQUENCY_UNSUPPORTED") from None
    intraday = frequency in INTRADAY_DERIVED_FREQUENCIES
    if not intraday and frequency not in (BarFrequency.D1, BarFrequency.W1):
        raise BacktestError("BACKTEST_FILL_CHART_FREQUENCY_UNSUPPORTED")
    if not page["items"]:
        return page
    try:
        fills = [
            (row, date.fromisoformat(row["trading_day"]), datetime.fromisoformat(row["native_fill_at"]))
            for row in page["items"]
        ]
        days = {day for _, day, _ in fills}
        if intraday:
            sessions = read_chart_sessions(page["product"], days)
        else:
            sessions, endpoints = read_period_chart_anchors(page["product"], page["contract"], frequency, days)
        items = []
        for row, day, at in fills:
            if not intraday and day not in endpoints:
                items.append(row)
                continue
            if at.utcoffset() is None or at.second or at.microsecond:
                raise ValueError("Invalid execution minute")
            windows = [window for window in sessions[day] if window.start < at <= window.end]
            if len(windows) != 1:
                raise ValueError("Execution minute has no unique session")
            bar_end = bucket_window_for_bar(windows[0], frequency, at).end if intraday else endpoints[day]
            if bar_end < at:
                raise ValueError("Canonical endpoint precedes execution")
            items.append({**row, "chart_bar_end": bar_end.isoformat()})
    except (KeyError, TypeError, ValueError, AggregationError, CatalogError, MarketDataError, SQLAlchemyError):
        raise BacktestError("BACKTEST_FILL_CHART_ANCHOR_UNAVAILABLE") from None
    return {**page, "items": items}

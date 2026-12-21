"""Read-only futures display input for daily and weekly status cards."""
from datetime import datetime, timedelta
from decimal import Decimal
from math import ceil

from sqlalchemy import select
from guiyi_quant.newow.models import NewowDailyBar
from guiyi_quant.newow.product_identity import source_classification_version
from guiyi_quant.newow.profile import NEWOW_TREND_D1_PAGE_V2
from guiyi_quant.newow.trend_band import calculate_trend_band

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.catalog import CatalogError
from app.market_data.domain import BarFrequency, CanonicalBar, SeriesKind, SeriesQuery
from app.market_data.market_data_service import MarketDataError
from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
from app.market_data.session_clock import SHANGHAI, resolved_session_windows_for_trading_day
from app.models import TradingCalendar

from .product_release import candidate_input_quality_policy


VERSION = "guiyi_futures_completed_minute_cross_v1"


def _clock(at, day, windows, phase, civil_is_session_day):
    if not windows or phase is MarketPhase.UNKNOWN:
        return {"phase": "unknown"}
    near = max(windows[-1].start, windows[-1].end - timedelta(minutes=30))
    if phase is MarketPhase.TRADING:
        if not any(w.start <= at < w.end for w in windows):
            return {"phase": "unknown"}
        return {"phase": "near_close" if at >= near else "open",
                "minutesToConfirm": max(0, ceil((near - at).total_seconds() / 60))}
    if phase is MarketPhase.BREAK:
        return {"phase": "break"}
    today = at.astimezone(SHANGHAI).date()
    if not civil_is_session_day:
        return {"phase": "closed"}
    if today == day and at < windows[0].start:
        return {"phase": "pre", "minutesToOpen": ceil((windows[0].start - at).total_seconds() / 60)}
    if windows[0].start <= at < windows[-1].end:
        return {"phase": "break"}
    return {"phase": "post" if today == day and at >= windows[-1].end else "closed"}


def _line(bars, symbol, contract, segment_start):
    # Reuse the released page kernel. Its second output is the slow B line.
    converted = tuple(NewowDailyBar(
        symbol, contract, segment_start.isoformat(), b.trading_day, b.bar_end,
        b.open, b.high, b.low, b.close, int(b.volume), None, "canonical:D1", True, True,
    ) for b in bars)
    value = calculate_trend_band(converted, profile=NEWOW_TREND_D1_PAGE_V2)[-1].c_value
    return Decimal(str(value)) if value is not None else None


def _cross(market, symbol, contract, day, at, windows, owner, phase, *, live_reader=None):
    previous = market.previous_trading_day(symbol, day)
    bars, gaps = market.query_physical_daily_quality_as_of(
        symbol=symbol, contract=contract, trading_day=previous, limit=10,
    )
    if (gaps or len(bars) != 10 or bars[0].trading_day < owner.start_trading_day
            or bars[-1].trading_day != previous or bars[-1].bar_end >= windows[0].start
            or any(min(b.open, b.high, b.low, b.close) <= 0 for b in bars)):
        raise MarketDataError("STATUS_DAILY_BASE_MISSING")
    line = _line(bars, symbol, contract, owner.start_trading_day)
    if line is None or line <= 0:
        raise MarketDataError("STATUS_DAILY_BASE_MISSING")
    expected = tuple(end for end in expected_intraday_ends(windows, BarFrequency.M1) if end <= at)
    price = bars[-1].close
    fields = {"trendLine": str(line), "baseBarEnd": bars[-1].bar_end, "buyToday": None, "reason": None}
    if not expected:
        return {**fields, "buyToday": False}
    try:
        minute_bars = market.query(SeriesQuery(
            SeriesKind.CONTRACT, symbol, BarFrequency.M1, windows[0].start, expected[-1], contract=contract,
        )).bars
    except MarketDataError as exc:
        if (not live_reader or phase not in {"open", "near_close", "break"}
                or exc.code not in {"DATASET_OR_PARTITION_MISSING", "PHYSICAL_DATA_MISSING"}):
            return {**fields, "reason": exc.code}
        minute_bars = live_reader(symbol=symbol, contract=contract, trading_day=day, at=at, expected=expected)
        if minute_bars is None:
            return {**fields, "reason": "STATUS_LIVE_PREFIX_UNAVAILABLE"}
        fields["minuteSource"] = "completed_live"
    else:
        fields["minuteSource"] = "canonical"
    if any(b.trading_day != day for b in minute_bars):
        return {**fields, "reason": "STATUS_MINUTE_COVERAGE_MISSING"}
    ends = tuple(b.bar_end for b in minute_bars)
    if ends != expected:
        present = set(ends)
        return {**fields, "reason": "STATUS_MINUTE_COVERAGE_MISSING",
                "missingMinuteEnds": [end for end in expected if end not in present]}
    crossed = False
    observed = []
    for minute in minute_bars:
        if minute.is_strict_no_trade:
            continue
        if min(minute.high, minute.low, minute.open, minute.close) <= 0:
            return {**fields, "reason": "STATUS_MINUTE_PRICE_INVALID"}
        crossed |= price < line <= minute.close
        price = minute.close
        observed.append(minute)
    signal = None
    if observed and phase in ("open", "near_close", "break"):
        # The provisional D1 is scoped to this display read. Its final,
        # as-yet-unobserved high, low and close never enter the input.
        current = CanonicalBar(
            observed[-1].bar_end, day, observed[0].open, max(b.high for b in observed),
            min(b.low for b in observed), price, sum(b.volume for b in observed), None, None,
        )
        current_line = _line((*bars[1:], current), symbol, contract, owner.start_trading_day)
        if current_line is not None:
            held = bars[-1].close >= line
            signal = ("hold" if held else "buy") if price >= current_line else ("sell" if held else "wait")
    return {**fields, "buyToday": crossed, "price": str(price) if observed else None,
            "priceAt": observed[-1].bar_end if observed else None, "previewDailySignal": signal}


def _weekly_cross(market, symbol, contract, day, at, owner, phase, live_reader=None):
    """Weekly preview only. Rebuild the latch from completed minutes, even after restart."""
    monday = day - timedelta(days=day.weekday())
    previous = market.previous_trading_day(symbol, monday)
    closed = market.completed_calendar_week(symbol=symbol, week_monday=monday, as_of=at)
    days = [d for d, trades in market.calendar_week_facts(symbol=symbol, week_monday=monday)
            if trades and d <= day]
    if not days or days[-1] != day or (closed and closed[0] != day):
        raise MarketDataError("STATUS_WEEK_CALENDAR_MISSING")
    policy = candidate_input_quality_policy(symbol, "1w", candidate_weekly=False)
    sessions = market.session_windows(symbol=symbol, trading_day=previous)
    if not sessions or sessions[-1].end >= at:
        raise MarketDataError("STATUS_WEEK_CALENDAR_MISSING")
    base_end = sessions[-1].end
    bars, gaps = market.query_contract_weekly_replay_quality(
        symbol=symbol, contract=contract, through=previous, cutoff=base_end,
        classification_version=source_classification_version("1w", policy),
    )
    # Only the exact preceding ten valid W1 bars may set the fixed trigger.
    base = bars[-10:]
    if (len(base) != 10 or base[-1].trading_day != previous or base[-1].bar_end != base_end
            or any(g.bar_end >= base[0].bar_end for g in gaps)
            or any(b.bar_end >= at or min(b.open, b.close, b.low, b.high) <= 0 for b in base)
            or any(left.bar_end >= right.bar_end for left, right in zip(base, base[1:]))):
        raise MarketDataError("STATUS_WEEKLY_BASE_MISSING")
    line = _line(base, symbol, contract, owner.start_trading_day)
    if line is None or line <= 0 or days[0] < owner.start_trading_day:
        raise MarketDataError("STATUS_WEEKLY_BASE_MISSING")
    price, price_at = base[-1].close, base[-1].bar_end
    first = None
    sources = set()
    for trading_day in days:
        windows = market.session_windows(symbol=symbol, trading_day=trading_day)
        if not windows or windows[0].start <= price_at or (trading_day < day and windows[-1].end > at):
            raise MarketDataError("STATUS_WEEK_CALENDAR_MISSING")
        expected = tuple(end for end in expected_intraday_ends(windows, BarFrequency.M1) if end <= at)
        if not expected:
            if trading_day != day or at >= windows[-1].end:
                raise MarketDataError("STATUS_MINUTE_COVERAGE_MISSING")
            continue
        try:
            minutes = market.query(SeriesQuery(
                SeriesKind.CONTRACT, symbol, BarFrequency.M1, windows[0].start, expected[-1], contract=contract,
            )).bars
        except MarketDataError as exc:
            if (not live_reader or trading_day != day or phase not in {"open", "near_close", "break"}
                    or exc.code not in {"DATASET_OR_PARTITION_MISSING", "PHYSICAL_DATA_MISSING"}):
                raise
            minutes = live_reader(symbol=symbol, contract=contract, trading_day=day, at=at, expected=expected)
            sources.add("completed_live")
        else:
            sources.add("canonical")
        if not minutes or tuple(m.bar_end for m in minutes) != expected:
            raise MarketDataError("STATUS_MINUTE_COVERAGE_MISSING")
        for minute in minutes:
            if minute.trading_day != trading_day:
                raise MarketDataError("STATUS_MINUTE_COVERAGE_MISSING")
            if minute.is_strict_no_trade:
                continue
            if min(minute.open, minute.close, minute.high, minute.low) <= 0:
                raise MarketDataError("STATUS_MINUTE_PRICE_INVALID")
            if first is None and price < line <= minute.close:
                first = minute.bar_end
            price, price_at = minute.close, minute.bar_end
    return {"weekVersion": "newow_week_cross_futures_v1", "weekKey": monday.isoformat(),
            "minuteSource": "+".join(sorted(sources)) or None,
            "weekDistancePct": format((line / price - 1) * 100, ".2f"),
            "weekClosed": closed is not None, "buyThisWeek": first is not None, "weekTriggeredAt": first,
            "baseBarEnd": base[-1].bar_end, "trendLine": str(line), "price": str(price), "priceAt": price_at}


def _eligible_chart_day(market, symbol, day, chart_day, at, weekly):
    if not weekly:
        return chart_day == day or chart_day == market.previous_trading_day(symbol, day)
    monday = day - timedelta(days=day.weekday())
    completed = market.completed_calendar_week(symbol=symbol, week_monday=monday, as_of=at)
    if completed is None:
        previous = market.previous_trading_day(symbol, monday)
        completed = market.completed_calendar_week(
            symbol=symbol, week_monday=previous - timedelta(days=previous.weekday()), as_of=at,
        )
    return bool(completed and completed[0] == chart_day)


def status_observation(session, market, *, symbol, contract, chart_day, at: datetime, trend: bool,
                       weekly=False, allow_live=False):
    resolver = MarketPhaseResolver(session)
    current = resolver.resolve(symbol, at)
    result = {"version": VERSION, "symbol": symbol, "contract": contract, "chartDay": chart_day,
              "asOf": at, "tradingDay": None, "phase": "unknown", "buyToday": None, "reason": None}
    if current.phase is MarketPhase.UNKNOWN:
        return {**result, "reason": "STATUS_CLOCK_MISSING"}
    # CLOSED carries the civil date, which is not necessarily the owner after
    # a cross-midnight or Friday-night close. Before a day-only open use today.
    day = current.trading_day
    if current.phase is MarketPhase.CLOSED:
        last_started = resolver.completed_observation_trading_day(symbol, at)
        day = max(filter(None, (day, last_started)), default=None)
    if day is None:
        return {**result, "reason": "STATUS_CLOCK_MISSING"}
    exchange = market.catalog.exchange_for_symbol(symbol)
    calendar = session.scalar(select(TradingCalendar).where(
        TradingCalendar.exchange_code == exchange, TradingCalendar.trade_date == day,
        TradingCalendar.is_trading_day.is_(True),
    ))
    if not calendar:
        return {**result, "reason": "STATUS_CLOCK_MISSING"}
    windows = tuple(item.window for item in resolved_session_windows_for_trading_day(
        session, exchange=exchange, symbol=symbol, trading_day=day,
    ) if not item.is_night or calendar.has_night_session)
    result["tradingDay"] = day
    clock = _clock(at, day, windows, current.phase, current.trading_day is not None)
    if clock["phase"] == "unknown":
        return {**result, "reason": "STATUS_CLOCK_MISSING"}
    try:
        owner = market.dominant_segment_for_day(symbol, day)
        if (owner.contract != contract or chart_day < owner.start_trading_day
                or not _eligible_chart_day(market, symbol, day, chart_day, at, weekly)):
            return {**result, "reason": "STATUS_CHART_OWNER_MISMATCH"}
    except (MarketDataError, CatalogError) as exc:
        return {**result, "reason": exc.code}
    if not weekly and clock["phase"] == "post" and chart_day != day:
        return {**result, "reason": "STATUS_CLOSE_NOT_IN_CHART"}
    result.update(clock, tradingDay=day, sessionCloseAt=windows[-1].end)
    if trend:
        try:
            live_reader = None
            if allow_live:
                from .status_live_prefix import read_status_live_prefix
                live_reader = read_status_live_prefix
            if weekly:
                result.update(_weekly_cross(market, symbol, contract, day, at, owner, clock["phase"], live_reader))
            else:
                result.update(_cross(market, symbol, contract, day, at, windows, owner, clock["phase"], live_reader=live_reader))
        except MarketDataError as exc:
            result["reason"] = exc.code
    return result

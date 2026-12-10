from __future__ import annotations

from datetime import date, datetime, time

import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
from app.market_data.session_clock import (
    SHANGHAI,
    resolved_session_windows_for_trading_day,
    session_windows_for_trading_day,
)
from app.models import Exchange, Instrument, TradingCalendar, TradingSession


def _now(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2025, 1, day, hour, minute, second, tzinfo=SHANGHAI)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            (
                Exchange(code="DCE", name="DCE"),
                Exchange(code="CZCE", name="CZCE"),
                Exchange(code="SHFE", name="SHFE"),
                Instrument(symbol="j", name="J", exchange_code="DCE", is_active=True),
                Instrument(symbol="jm", name="JM", exchange_code="DCE", is_active=True),
                Instrument(symbol="ap", name="AP", exchange_code="CZCE", is_active=True),
                Instrument(symbol="ag", name="AG", exchange_code="SHFE", is_active=True),
            )
        )
        for exchange in ("DCE", "CZCE", "SHFE"):
            session.add_all(
                (
                    TradingCalendar(
                        exchange_code=exchange,
                        trade_date=date(2025, 1, 2),
                        is_trading_day=True,
                        has_night_session=True,
                    ),
                    TradingCalendar(
                        exchange_code=exchange,
                        trade_date=date(2025, 1, 3),
                        is_trading_day=True,
                        has_night_session=False,
                    ),
                    TradingCalendar(
                        exchange_code=exchange,
                        trade_date=date(2025, 1, 4),
                        is_trading_day=False,
                    ),
                    TradingCalendar(
                        exchange_code=exchange,
                        trade_date=date(2025, 1, 5),
                        is_trading_day=False,
                    ),
                    TradingCalendar(
                        exchange_code=exchange,
                        trade_date=date(2025, 1, 6),
                        is_trading_day=True,
                        has_night_session=True,
                    ),
                    TradingCalendar(
                        exchange_code=exchange,
                        trade_date=date(2025, 1, 7),
                        is_trading_day=True,
                        has_night_session=True,
                    ),
                    TradingCalendar(
                        exchange_code=exchange,
                        trade_date=date(2025, 1, 8),
                        is_trading_day=False,
                    ),
                )
            )
        for exchange, symbol in (("DCE", "j"), ("DCE", "jm"), ("CZCE", "ap"), ("SHFE", "ag")):
            session.add_all(
                (
                    TradingSession(
                        exchange_code=exchange,
                        instrument_symbol=symbol,
                        session_name="morning_1",
                        start_time=time(9),
                        end_time=time(10, 15),
                        effective_from=date(2025, 1, 1),
                        crosses_midnight=False,
                        is_active=True,
                    ),
                    TradingSession(
                        exchange_code=exchange,
                        instrument_symbol=symbol,
                        session_name="morning_2",
                        start_time=time(10, 30),
                        end_time=time(11, 30),
                        effective_from=date(2025, 1, 1),
                        crosses_midnight=False,
                        is_active=True,
                    ),
                    TradingSession(
                        exchange_code=exchange,
                        instrument_symbol=symbol,
                        session_name="afternoon",
                        start_time=time(13, 30),
                        end_time=time(15),
                        effective_from=date(2025, 1, 1),
                        crosses_midnight=False,
                        is_active=True,
                    ),
                )
            )
        session.add_all(
            (
                TradingSession(
                    exchange_code="DCE",
                    instrument_symbol="jm",
                    session_name="night",
                    start_time=time(21),
                    end_time=time(23),
                    effective_from=date(2025, 1, 1),
                    crosses_midnight=False,
                    is_active=True,
                ),
                TradingSession(
                    exchange_code="SHFE",
                    instrument_symbol="ag",
                    session_name="night",
                    start_time=time(21),
                    end_time=time(2, 30),
                    effective_from=date(2025, 1, 1),
                    crosses_midnight=True,
                    is_active=True,
                ),
            )
        )
        session.commit()
        yield session


@pytest.mark.parametrize(
    ("now", "expected"),
    (
        (_now(6, 9), MarketPhase.TRADING),
        (_now(6, 10, 14, 59), MarketPhase.TRADING),
        (_now(6, 10, 15), MarketPhase.BREAK),
        (_now(6, 10, 20), MarketPhase.BREAK),
        (_now(6, 10, 29, 59), MarketPhase.BREAK),
        (_now(6, 10, 30), MarketPhase.TRADING),
        (_now(6, 11, 30), MarketPhase.BREAK),
        (_now(6, 13, 30), MarketPhase.TRADING),
        (_now(6, 15), MarketPhase.CLOSED),
    ),
)
def test_dce_phase_boundaries_are_fact_derived(
    session: Session,
    now: datetime,
    expected: MarketPhase,
) -> None:
    result = MarketPhaseResolver(session).resolve("j", now)

    assert result.phase is expected
    assert result.trading_day == date(2025, 1, 6)


@pytest.mark.parametrize("symbol", ("ap", "ag"))
def test_czce_and_shfe_use_their_own_date_scoped_session_facts(
    session: Session, symbol: str
) -> None:
    result = MarketPhaseResolver(session).resolve(symbol, _now(6, 10, 20))

    assert result.phase is MarketPhase.BREAK
    assert result.trading_day == date(2025, 1, 6)


def test_night_session_is_anchored_to_its_next_trading_day(session: Session) -> None:
    result = MarketPhaseResolver(session).resolve("jm", _now(3, 21))

    assert result.phase is MarketPhase.TRADING
    assert result.trading_day == date(2025, 1, 6)


def test_cross_midnight_session_keeps_the_same_trading_day_identity(session: Session) -> None:
    result = MarketPhaseResolver(session).resolve("ag", _now(4, 0, 30))

    assert result.phase is MarketPhase.TRADING
    assert result.trading_day == date(2025, 1, 6)


def test_resolved_session_metadata_projects_to_existing_windows(session: Session) -> None:
    resolved = resolved_session_windows_for_trading_day(
        session,
        exchange="SHFE",
        symbol="ag",
        trading_day=date(2025, 1, 6),
    )

    assert [(item.name, item.is_night) for item in resolved] == [
        ("night", True),
        ("morning_1", False),
        ("morning_2", False),
        ("afternoon", False),
    ]
    assert session_windows_for_trading_day(
        session,
        exchange="SHFE",
        symbol="ag",
        trading_day=date(2025, 1, 6),
    ) == tuple(item.window for item in resolved)


def test_weekend_and_exchange_holiday_are_closed(session: Session) -> None:
    resolver = MarketPhaseResolver(session)

    assert resolver.resolve("j", _now(4, 12)).phase is MarketPhase.CLOSED
    assert resolver.resolve("j", _now(8, 12)).phase is MarketPhase.CLOSED


def test_missing_calendar_facts_are_unknown(session: Session) -> None:
    session.execute(
        delete(TradingCalendar).where(TradingCalendar.exchange_code == "CZCE")
    )
    session.commit()

    assert MarketPhaseResolver(session).resolve("ap", _now(6, 10)).phase is MarketPhase.UNKNOWN


def test_missing_intermediate_calendar_fact_cannot_shift_friday_night_to_tuesday(
    session: Session,
) -> None:
    session.execute(
        delete(TradingCalendar).where(
            TradingCalendar.exchange_code == "DCE",
            TradingCalendar.trade_date == date(2025, 1, 6),
        )
    )
    session.commit()

    assert MarketPhaseResolver(session).resolve("jm", _now(3, 21)).phase is MarketPhase.UNKNOWN


def test_missing_next_trading_day_calendar_fact_is_unknown_for_friday_night(
    session: Session,
) -> None:
    session.execute(
        delete(TradingCalendar).where(
            TradingCalendar.exchange_code == "DCE",
            TradingCalendar.trade_date > date(2025, 1, 3),
        )
    )
    session.commit()

    assert MarketPhaseResolver(session).resolve("jm", _now(3, 21)).phase is MarketPhase.UNKNOWN


def test_missing_session_facts_are_unknown(session: Session) -> None:
    session.execute(
        delete(TradingSession).where(TradingSession.instrument_symbol == "ap")
    )
    session.commit()

    assert MarketPhaseResolver(session).resolve("ap", _now(6, 10)).phase is MarketPhase.UNKNOWN


def test_missing_current_day_session_facts_are_not_hidden_by_trading_window(
    session: Session,
) -> None:
    for template in session.scalars(
        select(TradingSession).where(TradingSession.instrument_symbol == "ap")
    ):
        template.effective_to = date(2025, 1, 5)
    session.commit()

    assert MarketPhaseResolver(session).resolve("ap", _now(6, 10)).phase is MarketPhase.UNKNOWN


@pytest.mark.parametrize(
    ("now", "expected"),
    (
        (_now(6, 10), MarketPhase.TRADING),
        (_now(6, 10, 20), MarketPhase.BREAK),
    ),
)
def test_current_day_session_does_not_require_missing_next_day_snapshot(
    session: Session,
    now: datetime,
    expected: MarketPhase,
) -> None:
    """完整的当前日日盘不因下一交易日 Calendar/Session 缺失而降级。"""
    session.execute(
        delete(TradingCalendar).where(
            TradingCalendar.exchange_code == "DCE",
            TradingCalendar.trade_date > date(2025, 1, 6),
        )
    )
    for template in session.scalars(
        select(TradingSession).where(TradingSession.instrument_symbol == "j")
    ):
        template.effective_to = date(2025, 1, 6)
    session.commit()

    result = MarketPhaseResolver(session).resolve("j", now)

    assert result.phase is expected
    assert result.trading_day == date(2025, 1, 6)


def test_current_evening_night_remains_unknown_without_next_day_snapshot(
    session: Session,
) -> None:
    """当前交易日晚间必须同时有下一交易日的 Calendar 与 Session 事实。"""
    session.execute(
        delete(TradingCalendar).where(
            TradingCalendar.exchange_code == "DCE",
            TradingCalendar.trade_date > date(2025, 1, 6),
        )
    )
    for template in session.scalars(
        select(TradingSession).where(TradingSession.instrument_symbol == "jm")
    ):
        template.effective_to = date(2025, 1, 6)
    session.commit()

    assert MarketPhaseResolver(session).resolve("jm", _now(6, 21)).phase is MarketPhase.UNKNOWN


def test_friday_night_remains_unknown_without_next_trading_day_sessions(
    session: Session,
) -> None:
    """周五晚间即使 Calendar 已知，缺少周一 Session 事实也不可推测开盘。"""
    for template in session.scalars(
        select(TradingSession).where(TradingSession.instrument_symbol == "jm")
    ):
        template.effective_to = date(2025, 1, 3)
    session.commit()

    assert MarketPhaseResolver(session).resolve("jm", _now(3, 21)).phase is MarketPhase.UNKNOWN


@pytest.mark.parametrize(("symbol", "now", "day"), (
    ("jm", _now(3, 23, 10), date(2025, 1, 6)),
    ("ag", _now(4, 2, 40), date(2025, 1, 6)),
    ("j", _now(6, 10, 20), date(2025, 1, 6)),
    ("j", _now(6, 15, 10), date(2025, 1, 6)),
    ("jm", _now(6, 23, 10), date(2025, 1, 7)),
))
def test_completed_observation_day_retains_real_session_identity_after_close(session, symbol, now, day):
    assert MarketPhaseResolver(session).completed_observation_trading_day(symbol, now) == day


def test_completed_observation_day_fails_closed_without_next_snapshot(session):
    session.execute(delete(TradingSession).where(TradingSession.instrument_symbol == "jm"))
    session.commit()
    assert MarketPhaseResolver(session).completed_observation_trading_day("jm", _now(6, 23, 10)) is None


@pytest.mark.parametrize('symbol, expected', [('ap', date(2025, 1, 6)), ('jm', date(2025, 1, 7))])
def test_midnight_completed_observation_uses_previous_authoritative_session(session, symbol, expected):
    session.add(TradingCalendar(exchange_code='CZCE' if symbol == 'ap' else 'DCE', trade_date=date(2025, 1, 9), is_trading_day=True))
    session.commit()
    resolver = MarketPhaseResolver(session)
    assert resolver.completed_observation_trading_day(symbol, _now(7, 0, 14)) == expected


def test_midnight_previous_session_missing_fails_closed(session):
    session.add(TradingCalendar(exchange_code='CZCE', trade_date=date(2025, 1, 9), is_trading_day=True))
    for row in session.scalars(select(TradingSession).where(TradingSession.instrument_symbol == 'ap')):
        row.effective_from = date(2025, 1, 7)
    session.commit()
    assert MarketPhaseResolver(session).completed_observation_trading_day('ap', _now(7, 0, 14)) is None


def test_midnight_missing_intermediate_calendar_cannot_skip_to_older_session(session):
    session.add(TradingCalendar(exchange_code='CZCE', trade_date=date(2025, 1, 9), is_trading_day=True))
    session.execute(delete(TradingCalendar).where(TradingCalendar.exchange_code == 'CZCE', TradingCalendar.trade_date == date(2025, 1, 6)))
    session.commit()
    assert MarketPhaseResolver(session).completed_observation_trading_day('ap', _now(7, 0, 14)) is None


def test_minute_session_reads_monday_night_from_friday_and_rejects_missing_calendar(session):
    from fastapi import HTTPException
    from starlette.requests import Request
    from app.api.market import market_minute_session

    request = Request({"type": "http", "query_string": b""})
    monday = date(2025, 1, 6)
    facts = market_minute_session(request, monday, "ag", session)
    assert facts["previous_trading_day"] == date(2025, 1, 3)
    assert facts["windows"] == [
        {"start": _now(3, 21), "end": _now(4, 2, 30)},
        {"start": _now(6, 9), "end": _now(6, 10, 15)},
        {"start": _now(6, 10, 30), "end": _now(6, 11, 30)},
        {"start": _now(6, 13, 30), "end": _now(6, 15)},
    ]
    with pytest.raises(HTTPException) as closed:
        market_minute_session(request, date(2025, 1, 5), "ag", session)
    assert closed.value.detail["code"] == "TRADING_DAY_UNAVAILABLE"
    session.execute(delete(TradingCalendar).where(TradingCalendar.trade_date == date(2025, 1, 5)))
    with pytest.raises(HTTPException) as missing:
        market_minute_session(request, monday, "ag", session)
    assert missing.value.detail["code"] == "TRADING_CALENDAR_MISSING"


@pytest.mark.parametrize(("symbol", "when", "expected_day", "expected_phase"), [
    ("ag", _now(3, 21, 10), 6, "open"),   # Friday night belongs to Monday
    ("ag", _now(4, 1), 6, "open"),        # cross-midnight active session
    ("ag", _now(4, 3), 6, "closed"),      # Saturday after the night session
    ("j", _now(6, 8), 6, "pre"),
    ("ag", _now(6, 8), 6, "break"),       # the same trade day already opened on Friday
    ("ag", _now(6, 10, 20), 6, "break"),
    ("ag", _now(6, 14, 29), 6, "open"),
    ("ag", _now(6, 14, 30), 6, "near_close"),
    ("ag", _now(6, 15), 6, "post"),
    ("ag", _now(6, 21, 10), 7, "open"),
])
def test_status_clock_uses_rank1_calendar_and_session_at_observation(session, symbol, when, expected_day, expected_phase):
    from types import SimpleNamespace
    from app.market_data.composition import build_market_data_service
    from app.market_data.newow.status_observation import status_observation

    market = build_market_data_service(session)
    contract = f"{symbol.upper()}2503"
    market.dominant_segment_for_day = lambda *_: SimpleNamespace(contract=contract, start_trading_day=date(2025, 1, 2))
    result = status_observation(session, market, symbol=symbol, contract=contract, chart_day=date(2025, 1, expected_day), at=when, trend=False)
    assert (result["tradingDay"], result["phase"]) == (date(2025, 1, expected_day), expected_phase)
    if expected_phase == "post":
        prior = status_observation(session, market, symbol=symbol, contract=contract, chart_day=date(2025, 1, 3), at=when, trend=False)
        assert prior["tradingDay"] == date(2025, 1, expected_day)
        assert (prior["phase"], prior["reason"]) == ("unknown", "STATUS_CLOSE_NOT_IN_CHART")


def test_status_preserves_calendar_day_without_dominant_mapping(session):
    from app.market_data.composition import build_market_data_service
    from app.market_data.newow.status_observation import status_observation

    result = status_observation(session, build_market_data_service(session), symbol="ag", contract="AG2503",
                                chart_day=date(2025, 1, 3), at=_now(6, 15), trend=True)
    assert result["tradingDay"] == date(2025, 1, 6)
    assert result["phase"] == "unknown" and result["buyToday"] is None and result["reason"]


def test_status_requested_cutoff_cannot_exceed_fixed_preview(session):
    from fastapi import HTTPException
    from starlette.requests import Request
    from app.api.market import market_minute_session

    request = Request({"type": "http"})
    request.state.candidate_preview_as_of = _now(6, 9)
    with pytest.raises(HTTPException) as beyond:
        market_minute_session(request, date(2025, 1, 6), "ag", session, _now(6, 10).isoformat(), "AG2503", "trend")
    assert beyond.value.detail["code"] == "STATUS_CUTOFF_INVALID"

from __future__ import annotations

import inspect
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session

from app.db.base import Base
from app.market_data.catalog import CatalogError, ContractFact, MarketCatalog
from app.market_data.composition import build_database_coverage_source
from app.market_data.domain import (
    ActualDominantTradingDayQuery,
    BarFrequency,
    CanonicalBar,
    ContractTradingDayQuery,
    DatasetKey,
    ResolvedContractSegment,
    SeriesQuery,
    SeriesPageQuery,
)
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.market_data.storage import CanonicalMonthlyStore, PublishRequest
from app.market_data.source_quality import (
    NonpositiveCloseFact,
    PriceUnavailableFact,
    source_quality_fact_from_record,
)
from app.models import (
    Contract,
    Exchange,
    Instrument,
    MainContractMap,
    MarketPartition,
    TradingCalendar,
    TradingSession,
)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            (
                Exchange(code="DCE", name="DCE"),
                Instrument(symbol="jm", name="JM", exchange_code="DCE", is_active=True),
                TradingSession(
                    exchange_code="DCE",
                    instrument_symbol="jm",
                    session_name="day",
                    start_time=time(9),
                    end_time=time(15),
                    effective_from=date(2025, 1, 1),
                    is_active=True,
                ),
            )
        )
        session.commit()
        yield session


def _bar(day: int, close: int, *, month: int = 1, hour: int = 7) -> CanonicalBar:
    value = Decimal(close)
    return CanonicalBar(
        datetime(2025, month, day, hour, tzinfo=UTC),
        date(2025, month, day),
        value,
        value + 1,
        value - 1,
        value,
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )


def test_overlap_reuses_exchange_fact_within_one_catalog_query(session, tmp_path, monkeypatch):
    session.add_all([
        TradingCalendar(exchange_code="DCE", trade_date=date(2025, 1, 1), is_trading_day=False),
        TradingCalendar(exchange_code="DCE", trade_date=date(2025, 1, 2), is_trading_day=True),
    ])
    session.commit()
    catalog = MarketCatalog(session, tmp_path)
    original = catalog.exchange_for_symbol
    calls = []

    def exchange(symbol):
        calls.append(symbol)
        return original(symbol)

    monkeypatch.setattr(catalog, "exchange_for_symbol", exchange)
    result = catalog.session_windows_overlapping_window(
        "jm", datetime(2025, 1, 2, 1, tzinfo=UTC), datetime(2025, 1, 2, 7, tzinfo=UTC),
    )
    assert result[0][0] == date(2025, 1, 2)
    assert calls == ["jm"]


def _publish(
    catalog: MarketCatalog,
    store: CanonicalMonthlyStore,
    key: DatasetKey,
    bars: tuple[CanonicalBar, ...],
) -> None:
    partition = store.publish(
        PublishRequest(
            key,
            bars[0].trading_day.year,
            bars[0].trading_day.month,
            bars,
            tuple(bar.bar_end for bar in bars),
        )
    )
    catalog.register_partition(partition)


def _query(kind: str, frequency: str = "1d") -> SeriesQuery:
    return SeriesQuery(
        kind,
        "jm",
        frequency,
        datetime(2025, 1, 1, 7, tzinfo=UTC),
        datetime(2025, 1, 3, 7, tzinfo=UTC),
    )


def _add_page_contract(session: Session, *, listed: date = date(2025, 1, 2)) -> None:
    session.add(Contract(
        contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
        listed_date=listed, expired_date=date(2025, 12, 1), provider="rqdata",
    ))


def test_contract_month_coverage_uses_trading_day_and_finds_interior_minute_gap(session, tmp_path):
    monday = date(2025, 1, 6)
    with_session = date(2025, 1, 7)
    session.delete(session.scalar(select(TradingSession)))
    _add_page_contract(session)
    session.add(Contract(
        contract_code="JM2510", instrument_symbol="jm", exchange_code="DCE",
        listed_date=monday, expired_date=date(2025, 12, 1), provider="rqdata",
    ))
    session.add(Contract(contract_code="JM99", instrument_symbol="jm", exchange_code="DCE", provider="rqdata"))
    session.add(Contract(contract_code="JM889", instrument_symbol="jm", exchange_code="DCE", provider="rqdata"))
    session.add_all(TradingCalendar(
        exchange_code="DCE", trade_date=monday + timedelta(days=offset),
        is_trading_day=0 <= offset < 5,
    ) for offset in range(-1, 7))
    session.add(TradingSession(
        exchange_code="DCE", instrument_symbol="jm", session_name="day",
        start_time=time(9), end_time=time(9, 3), effective_from=with_session,
        effective_to=with_session, is_active=True, provider="rqdata",
    ))
    session.commit()
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2509", "1m")
    first = _bar(7, 100, hour=1)
    _publish(catalog, store, key, tuple(
        replace(first, bar_end=first.bar_end + timedelta(minutes=minute)) for minute in (1, 3)
    ))
    service = MarketDataService(catalog, store)
    args = dict(symbol="jm", contract="JM2509", month=date(2025, 1, 1),
                as_of=datetime(2025, 1, 31, tzinfo=UTC))
    overview = service.contract_month_coverage(
        **args, coverage=build_database_coverage_source(session, reuse_session_windows=True),
    )
    cells = {row["day"]: row["cells"] for row in overview["days"]}
    minute = cells[with_session]["1m"]
    assert minute["state"] == "missing"
    assert len(minute["expected"]) == 3 and len(minute["verified"]) == 2
    assert minute["first_missing"] == first.bar_end + timedelta(minutes=2)
    assert cells[with_session]["5m"]["reason"] == "PARTITION_NOT_REGISTERED"
    assert cells[with_session]["1w"]["state"] == "not_applicable"
    assert cells[monday]["1m"]["state"] == "unknown"
    assert cells[date(2025, 1, 12)]["1m"]["state"] == "not_applicable"
    assert cells[date(2025, 1, 13)]["1m"]["reason"] == "TRADING_CALENDAR_MISSING"
    assert overview["partitions"]["1m"]["rows"] == 2
    assert service.contract_month_coverage(**args, coverage=None)["days"] == []

    partition = catalog.month_partition(key, 2025, 1)
    assert partition is not None
    partition.file_path.unlink()
    overview = service.contract_month_coverage(
        **args, coverage=build_database_coverage_source(session, reuse_session_windows=True),
    )
    unavailable = next(row["cells"]["1m"] for row in overview["days"] if row["day"] == with_session)
    assert unavailable["state"] == "unknown"
    assert unavailable["reason"] == "PARTITION_INTEGRITY_INVALID"

    page = catalog.contract_metadata_page("jm", before=None, limit=1)
    assert page["items"][0]["contract"] == page["next_before"] == "JM2510"
    page = catalog.contract_metadata_page("jm", before=page["next_before"], limit=1)
    assert page["items"][0]["contract"] == "JM2509"
    assert page["next_before"] is None


def test_actual_dominant_rejects_missing_intraday_endpoints_in_query_and_page(
    session, tmp_path
) -> None:
    session.scalar(select(TradingSession)).end_time = time(9, 5)
    day = date(2025, 1, 2)
    _add_page_contract(session)
    session.add(TradingCalendar(
        exchange_code="DCE", trade_date=day, is_trading_day=True,
    ))
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2509", "1m")
    first = CanonicalBar(
        datetime(2025, 1, 2, 1, 1, tzinfo=UTC), day,
        Decimal(100), Decimal(101), Decimal(99), Decimal(100),
        Decimal(1), Decimal(100), Decimal(20),
    )
    last = CanonicalBar(
        datetime(2025, 1, 2, 1, 5, tzinfo=UTC), day,
        Decimal(100), Decimal(101), Decimal(99), Decimal(100),
        Decimal(1), Decimal(100), Decimal(20),
    )
    _publish(catalog, store, key, (first, last))
    catalog.upsert_main_contracts((("jm", day, "JM2509"),))
    session.commit()
    service = MarketDataService(catalog, store)

    with pytest.raises(MarketDataError, match="MAPPED_CONTRACT_DATASET_MISSING"):
        service.query(SeriesQuery(
            "actual_dominant", "jm", "1m",
            datetime(2025, 1, 2, 1, tzinfo=UTC),
            datetime(2025, 1, 2, 1, 5, tzinfo=UTC),
        ))
    with pytest.raises(MarketDataError, match="MAPPED_CONTRACT_DATASET_MISSING"):
        service.query_page(SeriesPageQuery(
            "actual_dominant", "jm", "1m", limit=5,
        ))
    with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
        service.query(SeriesQuery(
            "contract", "jm", "1m",
            datetime(2025, 1, 2, 1, tzinfo=UTC),
            datetime(2025, 1, 2, 1, 5, tzinfo=UTC),
            contract="JM2509",
        ))
    with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
        service.query_page(SeriesPageQuery(
            "contract", "jm", "1m", limit=5, contract="JM2509",
        ))


def test_physical_night_page_does_not_require_prelisting_day_session(
    session, tmp_path
) -> None:
    listing_day = date(2025, 1, 3)
    prior_day = date(2025, 1, 2)
    session.add_all((
        TradingCalendar(exchange_code="DCE", trade_date=prior_day, is_trading_day=True),
        TradingCalendar(exchange_code="DCE", trade_date=listing_day, is_trading_day=True),
        Contract(
            contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
            listed_date=listing_day, expired_date=date(2025, 9, 1), provider="rqdata",
        ),
    ))
    template = session.scalar(select(TradingSession))
    template.start_time = time(21)
    template.end_time = time(22)
    template.effective_from = listing_day
    template.effective_to = listing_day
    session.commit()
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    bar = CanonicalBar(
        datetime(2025, 1, 2, 14, tzinfo=UTC), listing_day,
        Decimal(100), Decimal(101), Decimal(99), Decimal(100),
        Decimal(1), Decimal(100), Decimal(20),
    )
    _publish(catalog, store, DatasetKey("contract", "jm", "JM2509", "60m"), (bar,))
    catalog.upsert_main_contracts((("jm", listing_day, "JM2509"),))
    session.commit()
    service = MarketDataService(catalog, store)

    result = service.query_page(SeriesPageQuery(
        "contract", "jm", "60m", limit=5, contract="JM2509",
    ))
    assert result.bars == (bar,)

    template.is_active = False
    session.commit()
    with pytest.raises(MarketDataError, match="TRADING_SESSION_MISSING"):
        service.query_page(SeriesPageQuery(
            "contract", "jm", "60m", limit=5, contract="JM2509",
        ))


def test_page_cursor_rejects_missing_bar_immediately_before_cursor(session, tmp_path) -> None:
    session.scalar(select(TradingSession)).end_time = time(9, 5)
    day = date(2025, 1, 2)
    _add_page_contract(session)
    session.add(TradingCalendar(exchange_code="DCE", trade_date=day, is_trading_day=True))
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    bars = tuple(CanonicalBar(
        datetime(2025, 1, 2, 1, minute, tzinfo=UTC), day,
        Decimal(100), Decimal(101), Decimal(99), Decimal(100),
        Decimal(1), Decimal(100), Decimal(20),
    ) for minute in (1, 2, 3, 5))
    _publish(catalog, store, DatasetKey("contract", "jm", "JM2509", "1m"), bars)
    catalog.upsert_main_contracts((("jm", day, "JM2509"),))
    session.commit()
    service = MarketDataService(catalog, store)
    for kind, contract in (("contract", "JM2509"), ("actual_dominant", None)):
        with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING|MAPPED_CONTRACT_DATASET_MISSING"):
            service.query_page(SeriesPageQuery(
                kind, "jm", "1m", before=bars[-1].bar_end,
                limit=2, contract=contract,
            ))


def test_physical_page_rejects_whole_missing_first_listed_trading_day(session, tmp_path) -> None:
    session.scalar(select(TradingSession)).end_time = time(9, 1)
    _add_page_contract(session)
    session.add_all(TradingCalendar(
        exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True,
    ) for day in (2, 3))
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    bar = CanonicalBar(
        datetime(2025, 1, 3, 1, 1, tzinfo=UTC), date(2025, 1, 3),
        Decimal(100), Decimal(101), Decimal(99), Decimal(100),
        Decimal(1), Decimal(100), Decimal(20),
    )
    _publish(catalog, store, DatasetKey("contract", "jm", "JM2509", "1m"), (bar,))
    session.commit()

    with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
        MarketDataService(catalog, store).query_page(SeriesPageQuery(
            "contract", "jm", "1m", limit=5, contract="JM2509",
        ))


def test_physical_as_of_page_does_not_include_future_contract_bars(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    _add_page_contract(session)
    session.add_all(tuple(
        TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, day),
            is_trading_day=True,
        ) for day in (2, 3, 4)
    ))
    _publish(catalog, store, key, (_bar(2, 100), _bar(3, 101), _bar(4, 102)))
    session.commit()

    bars = MarketDataService(catalog, store).query_physical_bars_as_of(
        symbol="jm", contract="JM2509", frequency="1d",
        trading_day=date(2025, 1, 3), limit=3,
    )

    assert tuple(bar.trading_day for bar in bars) == (
        date(2025, 1, 2), date(2025, 1, 3),
    )


def test_physical_daily_as_of_does_not_require_prelisting_sessions(session, tmp_path) -> None:
    session.scalar(select(TradingSession)).effective_from = date(2025, 9, 15)
    session.add_all((
        TradingCalendar(exchange_code="DCE", trade_date=date(2025, 9, 12), is_trading_day=True),
        TradingCalendar(exchange_code="DCE", trade_date=date(2025, 9, 15), is_trading_day=True),
    ))
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    _add_page_contract(session, listed=date(2025, 9, 15))
    bar = _bar(15, 100, month=9)
    _publish(catalog, store, key, (bar,))
    session.commit()

    assert MarketDataService(catalog, store).query_physical_bars_as_of(
        symbol="jm", contract="JM2509", frequency="1d",
        trading_day=date(2025, 9, 15), limit=5,
    ) == (bar,)


def test_physical_weekly_range_rejects_missing_middle_week(session, tmp_path) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2509", "1w")
    _add_page_contract(session)
    session.add_all(tuple(
        TradingCalendar(
            exchange_code="DCE",
            trade_date=date(2025, 1, day),
            is_trading_day=date(2025, 1, day).weekday() < 5,
        ) for day in range(1, 18)
    ))
    _publish(catalog, store, key, (_bar(3, 100), _bar(17, 102)))
    session.commit()

    with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
        MarketDataService(catalog, store).query(SeriesQuery(
            "contract", "jm", "1w",
            datetime(2025, 1, 3, 7, tzinfo=UTC) - timedelta(microseconds=1),
            datetime(2025, 1, 17, 7, tzinfo=UTC),
            contract="JM2509",
        ))
    with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
        MarketDataService(catalog, store).query_page(SeriesPageQuery(
            "contract", "jm", "1w", limit=2, contract="JM2509",
        ))


def test_catalog_registers_minimal_month_partition(session, tmp_path) -> None:
    key = DatasetKey("continuous", "jm", "MAIN", "1d")
    bar = _bar(2, 1)
    store = CanonicalMonthlyStore(tmp_path)
    partition = store.publish(PublishRequest(key, 2025, 1, (bar,), (bar.bar_end,)))
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(partition)
    session.commit()

    row = catalog.all_partitions(key)[0]
    assert row.file_path == partition.parquet_path
    assert row.row_count == 1
    assert not hasattr(row, "manifest_path")


def test_month_publication_requires_exact_valid_or_source_exception_coverage(
    session, tmp_path
) -> None:
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    valid = _bar(2, 100)
    missing_at = datetime(2025, 1, 3, 7, tzinfo=UTC)
    exception = PriceUnavailableFact(
        bar_end=missing_at, trading_day=date(2025, 1, 3),
        open=Decimal(0), high=Decimal(0), low=Decimal(0),
        close=Decimal(100), volume=Decimal(2), turnover=Decimal(200),
        open_interest=Decimal(10),
        request_sha256="a" * 64, response_sha256="b" * 64,
        observed_at=datetime(2026, 9, 15, tzinfo=UTC),
    )
    store = CanonicalMonthlyStore(tmp_path)
    request = PublishRequest(
        key, 2025, 1, (valid,), (valid.bar_end, missing_at),
        price_unavailable=(exception,),
    )
    published = store.publish(request)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(published)
    session.commit()
    partition = catalog.all_partitions(key)[0]
    bars, unavailable = store.read_catalog_partition_quality(partition)
    assert bars == (valid,)
    assert unavailable == (exception,)
    assert partition.row_count == 1
    assert partition.coverage_end == valid.bar_end
    with pytest.raises(MarketDataError, match="PRICE_UNAVAILABLE"):
        MarketDataService(catalog, store).query(SeriesQuery(
            "contract", "jm", "1d",
            datetime(2025, 1, 1, 7, tzinfo=UTC), missing_at,
            contract="JM2509",
        ))


def test_source_exception_cannot_cover_unknown_or_overlapping_bar(session, tmp_path):
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    valid = _bar(2, 100)
    exception = PriceUnavailableFact(
        bar_end=valid.bar_end, trading_day=valid.trading_day,
        open=Decimal(0), high=Decimal(0), low=Decimal(0),
        close=Decimal(100), volume=Decimal(2), turnover=Decimal(200),
        open_interest=Decimal(10), request_sha256="a" * 64,
        response_sha256="b" * 64,
        observed_at=datetime(2026, 9, 15, tzinfo=UTC),
    )
    store = CanonicalMonthlyStore(tmp_path)
    with pytest.raises(Exception, match="SOURCE_QUALITY_COVERAGE_INVALID"):
        store.publish(PublishRequest(
            key, 2025, 1, (valid,), (valid.bar_end,),
            price_unavailable=(exception,),
        ))


def test_nonpositive_close_fact_is_typed_and_round_trips_without_becoming_no_trade():
    fact = NonpositiveCloseFact(
        bar_end=datetime(2025, 1, 3, 7, tzinfo=UTC),
        trading_day=date(2025, 1, 3),
        open=Decimal(0), high=Decimal(0), low=Decimal(0), close=Decimal(0),
        volume=Decimal(0), turnover=Decimal(0), open_interest=Decimal(0),
        request_sha256="a" * 64, response_sha256="b" * 64,
        observed_at=datetime(2026, 9, 19, tzinfo=UTC),
    )

    assert source_quality_fact_from_record(fact.to_record()) == fact
    assert fact.classification == "NONPOSITIVE_CLOSE"
    assert "NO_TRADE" not in fact.to_record().values()
    with pytest.raises(ValueError, match="SOURCE_QUALITY_PRICE_INVALID"):
        NonpositiveCloseFact(
            bar_end=fact.bar_end, trading_day=fact.trading_day,
            open=Decimal(1), high=Decimal(1), low=Decimal(1), close=Decimal(1),
            volume=Decimal(0), turnover=Decimal(0), open_interest=Decimal(0),
            request_sha256="a" * 64, response_sha256="b" * 64,
            observed_at=fact.observed_at,
        )


def test_subing_d1_quality_union_is_exact_and_existing_quality_reader_rejects_new_type(
    session, tmp_path,
):
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    valid = _bar(2, 100)
    break_at = datetime(2025, 1, 3, 7, tzinfo=UTC)
    interruption = NonpositiveCloseFact(
        bar_end=break_at, trading_day=date(2025, 1, 3),
        open=Decimal(0), high=Decimal(0), low=Decimal(0), close=Decimal(0),
        volume=Decimal(0), turnover=Decimal(0), open_interest=Decimal(10),
        request_sha256="c" * 64, response_sha256="d" * 64,
        observed_at=datetime(2026, 9, 19, tzinfo=UTC),
    )
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(store.publish(PublishRequest(
        key, 2025, 1, (valid,), (valid.bar_end, break_at),
        nonpositive_close=(interruption,),
    )))
    session.commit()
    market = MarketDataService(catalog, store)
    query = SeriesQuery(
        "contract", "jm", "1d",
        datetime(2025, 1, 1, 7, tzinfo=UTC), break_at,
        contract="JM2509",
    )

    with pytest.raises(MarketDataError, match="SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED"):
        market.read_physical_daily_quality(query)
    bars, facts = market.read_physical_daily_quality_union(query)
    assert bars == (valid,)
    assert facts == (interruption,)


@pytest.mark.parametrize(
    ("kind", "contract"),
    (("contract", "JM2509"), ("actual_dominant", None)),
)
def test_strict_d1_pages_reject_nonpositive_close_quality_fact(
    session, tmp_path, kind, contract,
) -> None:
    _add_page_contract(session, listed=date(2025, 1, 1))
    for day in (date(2025, 1, 2), date(2025, 1, 3)):
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=day, is_trading_day=True,
        ))
        session.add(MainContractMap(
            symbol="jm", trade_date=day, contract_code="JM2509",
            rank=1, rule="volume_open_interest",
        ))
    valid = _bar(2, 100)
    break_at = datetime(2025, 1, 3, 7, tzinfo=UTC)
    interruption = NonpositiveCloseFact(
        bar_end=break_at, trading_day=date(2025, 1, 3),
        open=Decimal(0), high=Decimal(0), low=Decimal(0), close=Decimal(0),
        volume=Decimal(0), turnover=Decimal(0), open_interest=Decimal(10),
        request_sha256="c" * 64, response_sha256="d" * 64,
        observed_at=datetime(2026, 9, 19, tzinfo=UTC),
    )
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(store.publish(PublishRequest(
        DatasetKey("contract", "jm", "JM2509", "1d"),
        2025,
        1,
        (valid,),
        (valid.bar_end, break_at),
        nonpositive_close=(interruption,),
    )))
    session.commit()

    with pytest.raises(
        MarketDataError, match="SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED",
    ):
        MarketDataService(catalog, store).query_page(SeriesPageQuery(
            kind, "jm", "1d", limit=2, contract=contract,
        ))


def test_all_price_unavailable_month_has_no_fake_price_coverage(session, tmp_path):
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    unavailable_at = datetime(2025, 1, 2, 7, tzinfo=UTC)
    exception = PriceUnavailableFact(
        bar_end=unavailable_at, trading_day=date(2025, 1, 2),
        open=Decimal(0), high=Decimal(0), low=Decimal(0),
        close=Decimal(100), volume=Decimal(2), turnover=Decimal(200),
        open_interest=Decimal(10), request_sha256="a" * 64,
        response_sha256="b" * 64, observed_at=datetime(2026, 9, 15, tzinfo=UTC),
    )
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(store.publish(PublishRequest(
        key, 2025, 1, (), (unavailable_at,), price_unavailable=(exception,),
    )))
    session.commit()
    partition = catalog.all_partitions(key)[0]
    assert partition.coverage_start is None
    assert partition.coverage_end is None
    assert partition.row_count == 0
    assert store.read_catalog_partition_quality(partition) == ((), (exception,))


def test_quality_read_rejects_catalog_source_window_mismatch(session, tmp_path):
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    unavailable_at = datetime(2025, 1, 2, 7, tzinfo=UTC)
    exception = PriceUnavailableFact(
        bar_end=unavailable_at, trading_day=date(2025, 1, 2),
        open=Decimal(0), high=Decimal(0), low=Decimal(0),
        close=Decimal(100), volume=Decimal(2), turnover=Decimal(200),
        open_interest=Decimal(10), request_sha256="a" * 64,
        response_sha256="b" * 64, observed_at=datetime(2026, 9, 15, tzinfo=UTC),
    )
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(store.publish(PublishRequest(
        key, 2025, 1, (), (unavailable_at,), price_unavailable=(exception,),
    )))
    partition = catalog.all_partitions(key)[0]
    from dataclasses import replace
    from app.market_data.storage import StorageError
    with pytest.raises(StorageError, match="SOURCE_QUALITY_COVERAGE_INVALID"):
        store.read_catalog_partition_quality(replace(
            partition, source_coverage_end=unavailable_at + timedelta(days=1),
        ))


def test_actual_dominant_d1_quality_read_proves_every_owner_day(
    session, tmp_path, monkeypatch
):
    session.scalar(select(TradingSession)).is_active = False
    session.add(Contract(
        contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
        listed_date=date(2025, 1, 1), expired_date=date(2025, 12, 1),
        provider="rqdata",
    ))
    session.add(TradingCalendar(
        exchange_code="DCE", trade_date=date(2025, 1, 1), is_trading_day=False,
    ))
    for day in (2, 3):
        session.add(TradingSession(
            exchange_code="DCE", instrument_symbol="jm", session_name="day",
            start_time=time(9), end_time=time(15),
            effective_from=date(2025, 1, day), effective_to=date(2025, 1, day),
            is_active=True, provider="rqdata",
        ))
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True,
        ))
        session.add(MainContractMap(
            symbol="jm", trade_date=date(2025, 1, day), contract_code="JM2509",
            rank=1, rule="volume_open_interest",
        ))
    session.commit()
    valid = _bar(2, 100)
    missing_at = datetime(2025, 1, 3, 7, tzinfo=UTC)
    exception = PriceUnavailableFact(
        missing_at, date(2025, 1, 3), Decimal(0), Decimal(0), Decimal(0),
        Decimal(100), Decimal(2), Decimal(200), Decimal(10),
        "a" * 64, "b" * 64, datetime(2026, 9, 15, tzinfo=UTC),
    )
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(store.publish(PublishRequest(
        key, 2025, 1, (valid,), (valid.bar_end, missing_at),
        price_unavailable=(exception,),
    )))
    session.commit()
    result, unavailable = MarketDataService(catalog, store).query_actual_dominant_trading_days_quality(
        ActualDominantTradingDayQuery("jm", "1d", date(2025, 1, 2), date(2025, 1, 3))
    )
    assert result.bars == (valid,)
    assert unavailable == (("JM2509", exception),)
    assert result.resolved_contract_segments[0].contract == "JM2509"
    market = MarketDataService(catalog, store)
    original_window = market._trading_day_window

    def night_anchored_window(*, symbol, since, through):
        start, end = original_window(symbol=symbol, since=since, through=through)
        return start - timedelta(days=2), end

    # An overnight first session can precede the first daily partition's
    # synthetic coverage_start without implying a missing trading-day Bar.
    monkeypatch.setattr(market, "_trading_day_window", night_anchored_window)
    prefix_bars, prefix_gaps = market.query_contract_replay_quality(
        symbol="jm", contract="JM2509", through=date(2025, 1, 3),
        cutoff=missing_at,
    )
    assert prefix_bars == (valid,)
    assert prefix_gaps == (exception,)
    monkeypatch.setattr(
        market, "read_physical_daily_quality",
        lambda *_args, **_kwargs: ((valid,), ()),
    )
    with pytest.raises(MarketDataError, match="CONTRACT_REPLAY_COVERAGE_UNAVAILABLE"):
        market.query_contract_replay_quality(
            symbol="jm", contract="JM2509", through=date(2025, 1, 3),
            cutoff=missing_at,
        )


def test_contract_weekly_quality_read_has_no_bar_for_proven_price_gap(session, tmp_path):
    session.scalar(select(TradingSession)).is_active = False
    session.add(Contract(
        contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
        listed_date=date(2025, 1, 1), expired_date=date(2025, 12, 1),
        provider="rqdata",
    ))
    session.add(TradingCalendar(
        exchange_code="DCE", trade_date=date(2025, 1, 1), is_trading_day=False,
    ))
    for day in (2, 3):
        session.add(TradingSession(
            exchange_code="DCE", instrument_symbol="jm", session_name="day",
            start_time=time(9), end_time=time(15),
            effective_from=date(2025, 1, day), effective_to=date(2025, 1, day),
            is_active=True, provider="rqdata",
        ))
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True,
        ))
        session.add(MainContractMap(
            symbol="jm", trade_date=date(2025, 1, day), contract_code="JM2509",
            rank=1, rule="volume_open_interest",
        ))
    session.commit()
    valid = _bar(2, 100)
    gap_end = datetime(2025, 1, 3, 7, tzinfo=UTC)
    exception = PriceUnavailableFact(
        gap_end, date(2025, 1, 3), Decimal(0), Decimal(0), Decimal(0),
        Decimal(100), Decimal(2), Decimal(200), Decimal(10),
        "a" * 64, "b" * 64, datetime(2026, 9, 15, tzinfo=UTC),
    )
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(store.publish(PublishRequest(
        key, 2025, 1, (valid,), (valid.bar_end, gap_end),
        price_unavailable=(exception,),
    )))
    session.commit()
    market = MarketDataService(catalog, store)
    bars, interruptions = market.query_contract_weekly_replay_quality(
        symbol="jm", contract="JM2509", through=date(2025, 1, 3), cutoff=gap_end,
    )
    assert bars == ()
    assert len(interruptions) == 1
    assert interruptions[0].week_end == gap_end
    assert interruptions[0].unavailable_days == (date(2025, 1, 3),)
    actual, actual_gaps = market.query_actual_dominant_trading_days_quality(
        ActualDominantTradingDayQuery("jm", "1w", date(2025, 1, 2), date(2025, 1, 3)),
    )
    assert actual.bars == ()
    assert len(actual_gaps) == 1
    assert actual_gaps[0][0] == "JM2509"
    assert actual_gaps[0][1] == interruptions[0]
    incomplete, incomplete_gaps = market.query_actual_dominant_trading_days_quality(
        ActualDominantTradingDayQuery("jm", "1w", date(2025, 1, 2), date(2025, 1, 2)),
    )
    assert incomplete.bars == ()
    assert incomplete_gaps == ()
    with pytest.raises(MarketDataError):
        market.query_contract_trading_days(ContractTradingDayQuery(
            "jm", "JM2509", "1w", date(2025, 1, 2), date(2025, 1, 3),
        ))

    # A stored weekly Bar and a proved D1 price gap cannot represent the same
    # complete week, even when the stored row itself is structurally valid.
    weekly_key = DatasetKey("contract", "jm", "JM2509", "1w")
    catalog.register_partition(store.publish(PublishRequest(
        weekly_key, 2025, 1, (_bar(3, 100),), (gap_end,),
    )))
    session.commit()
    with pytest.raises(MarketDataError, match="WEEKLY_SOURCE_BAR_CONFLICT"):
        market.query_contract_weekly_replay_quality(
            symbol="jm", contract="JM2509", through=date(2025, 1, 3),
            cutoff=gap_end,
        )


@pytest.mark.parametrize(
    ("frequency", "quality_kind", "policy"),
    (
        ("1d", "price", "newow_input_quality_v1"),
        ("1d", "nonpositive", "newow_daily_input_quality_v2"),
        ("1w", "price", "newow_input_quality_v1"),
        ("1w", "nonpositive", "newow_weekly_input_quality_v2"),
    ),
)
def test_published_reference_endpoint_accepts_only_proven_quality_tail(
    session, tmp_path, frequency, quality_kind, policy,
):
    session.scalar(select(TradingSession)).is_active = False
    _add_page_contract(session, listed=date(2025, 1, 1))
    for day in (date(2024, 12, 30), date(2024, 12, 31), date(2025, 1, 1),
                date(2025, 1, 4), date(2025, 1, 5)):
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=day, is_trading_day=False,
        ))
    for day in (2, 3):
        trade_date = date(2025, 1, day)
        session.add(TradingSession(
            exchange_code="DCE", instrument_symbol="jm", session_name="day",
            start_time=time(9), end_time=time(15),
            effective_from=trade_date, effective_to=trade_date,
            is_active=True, provider="rqdata",
        ))
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=trade_date, is_trading_day=True,
        ))
        session.add(MainContractMap(
            symbol="jm", trade_date=trade_date, contract_code="JM2509",
            rank=1, rule="volume_open_interest",
        ))
    session.commit()
    end = datetime(2025, 1, 3, 7, tzinfo=UTC)
    if quality_kind == "price":
        gap = PriceUnavailableFact(
            end, date(2025, 1, 3), Decimal(0), Decimal(0), Decimal(0),
            Decimal(100), Decimal(2), Decimal(200), Decimal(10),
            "a" * 64, "b" * 64, datetime(2026, 9, 15, tzinfo=UTC),
        )
        quality = {"price_unavailable": (gap,)}
    else:
        gap = NonpositiveCloseFact(
            end, date(2025, 1, 3), Decimal(0), Decimal(0), Decimal(0),
            Decimal(0), Decimal(0), Decimal(0), Decimal(10),
            "c" * 64, "d" * 64, datetime(2026, 9, 15, tzinfo=UTC),
        )
        quality = {"nonpositive_close": (gap,)}
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    valid = _bar(2, 100)
    catalog.register_partition(store.publish(PublishRequest(
        DatasetKey("contract", "jm", "JM2509", "1d"),
        2025, 1, (valid,), (valid.bar_end, end), **quality,
    )))
    session.commit()
    market = MarketDataService(catalog, store)
    assert market.published_reference_endpoint(
        symbol="jm", frequency=BarFrequency(frequency),
        as_of=end + timedelta(microseconds=1), quality_policy=policy,
    ) == (end, date(2025, 1, 3))

    if frequency == "1d":
        # A later published interruption must not conceal a usable earlier price.
        assert market.published_reference_endpoint(
            symbol="jm", frequency=frequency, as_of=end - timedelta(microseconds=1),
            quality_policy=policy,
        ) == (valid.bar_end, valid.trading_day)
        assert market.published_reference_endpoint(
            symbol="jm", frequency=frequency, as_of=end, quality_policy=policy,
        ) == (end, date(2025, 1, 3))


@pytest.mark.parametrize("missing_day", (False, True))
def test_reference_daily_endpoint_includes_cutoff_and_proves_intervening_days(
    session, tmp_path, missing_day,
):
    _add_page_contract(session)
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    days = [date(2025, 1, day) for day in (2, 3, 6)]
    for day in days:
        session.add(TradingCalendar(exchange_code="DCE", trade_date=day, is_trading_day=True))
        session.add(MainContractMap(symbol="jm", trade_date=day, contract_code="JM2509",
                                    rank=1, rule="volume_open_interest"))
    bars = tuple(_bar(day.day, 100) for day in days if not missing_day or day != days[1])
    _publish(catalog, store, DatasetKey("contract", "jm", "JM2509", "1d"), bars)
    session.commit()
    market = MarketDataService(catalog, store)

    def endpoint(at):
        return market.published_reference_endpoint(
            symbol="jm", frequency="1d", as_of=at, quality_policy="newow_input_quality_v1",
        )

    middle = datetime(2025, 1, 3, 7, tzinfo=UTC)
    assert endpoint(middle - timedelta(microseconds=1)) == (bars[0].bar_end, days[0])
    if missing_day:
        with pytest.raises(MarketDataError, match="MAPPED_CONTRACT_DATASET_MISSING"):
            endpoint(middle)
    else:
        assert endpoint(middle) == endpoint(middle + timedelta(hours=3)) == (middle, days[1])
        assert endpoint(bars[-1].bar_end) == (bars[-1].bar_end, days[-1])


def test_weekly_reference_endpoint_keeps_latest_price_contract(
    session, tmp_path, monkeypatch,
):
    from types import SimpleNamespace
    market = MarketDataService(MarketCatalog(session, tmp_path), CanonicalMonthlyStore(tmp_path))
    latest = _bar(3, 100)

    def latest_page(query):
        assert query.before is None
        return SimpleNamespace(bars=(latest,))

    monkeypatch.setattr(market, "query_page", latest_page)
    with pytest.raises(MarketDataError, match="AUTHORITATIVE_ENDPOINT_UNAVAILABLE"):
        market.published_reference_endpoint(symbol="jm", frequency="1w",
            as_of=latest.bar_end - timedelta(microseconds=1), quality_policy="newow_input_quality_v1")


@pytest.mark.parametrize("frequency", ("5m", "15m", "30m", "60m"))
def test_intraday_reference_endpoint_uses_authoritative_receipt_cutoff(
    session, tmp_path, monkeypatch, frequency,
):
    from types import SimpleNamespace

    market = MarketDataService(MarketCatalog(session, tmp_path), CanonicalMonthlyStore(tmp_path))
    completed, latest = _bar(2, 100), _bar(3, 102)
    queries = []

    def page(query):
        queries.append(query)
        bars = (latest,) if query.before is None else (completed,)
        return SimpleNamespace(bars=bars)

    monkeypatch.setattr(market, "query_page", page)
    assert market.published_reference_endpoint(
        symbol="jm", frequency=frequency, as_of=completed.bar_end,
        quality_policy="newow_input_quality_v1",
    ) == (completed.bar_end, completed.trading_day)
    assert [query.before for query in queries] == [None, completed.bar_end + timedelta(microseconds=1)]


def test_published_reference_endpoint_rejects_unpublished_calendar_tail(session, tmp_path):
    _add_page_contract(session, listed=date(2025, 1, 1))
    for day in (2, 3):
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True,
        ))
        session.add(MainContractMap(
            symbol="jm", trade_date=date(2025, 1, day), contract_code="JM2509",
            rank=1, rule="volume_open_interest",
        ))
    session.commit()
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    valid = _bar(2, 100)
    catalog.register_partition(store.publish(PublishRequest(
        DatasetKey("contract", "jm", "JM2509", "1d"),
        2025, 1, (valid,), (valid.bar_end,),
    )))
    session.commit()
    market = MarketDataService(catalog, store)
    assert market.published_reference_endpoint(
        symbol="jm", frequency=BarFrequency.D1,
        as_of=datetime(2025, 1, 3, 8, tzinfo=UTC),
        quality_policy="newow_daily_input_quality_v2",
    ) == (valid.bar_end, valid.trading_day)

def test_contract_weekly_quality_v2_opt_in_accepts_proven_nonpositive_close(session, tmp_path):
    session.scalar(select(TradingSession)).is_active = False
    session.add(Contract(
        contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
        listed_date=date(2025, 1, 1), expired_date=date(2025, 12, 1),
        provider="rqdata",
    ))
    session.add(TradingCalendar(
        exchange_code="DCE", trade_date=date(2025, 1, 1), is_trading_day=False,
    ))
    for day in (2, 3):
        session.add(TradingSession(
            exchange_code="DCE", instrument_symbol="jm", session_name="day",
            start_time=time(9), end_time=time(15),
            effective_from=date(2025, 1, day), effective_to=date(2025, 1, day),
            is_active=True, provider="rqdata",
        ))
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True,
        ))
        session.add(MainContractMap(
            symbol="jm", trade_date=date(2025, 1, day), contract_code="JM2509",
            rank=1, rule="volume_open_interest",
        ))
    session.commit()
    gap_end = datetime(2025, 1, 3, 7, tzinfo=UTC)
    fact = NonpositiveCloseFact(
        gap_end, date(2025, 1, 3), Decimal(100), Decimal(100), Decimal(0),
        Decimal(0), Decimal(2), Decimal(200), Decimal(10), "a" * 64, "b" * 64,
        datetime(2026, 9, 15, tzinfo=UTC),
    )
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(store.publish(PublishRequest(
        key, 2025, 1, (_bar(2, 100),), (_bar(2, 100).bar_end, gap_end),
        nonpositive_close=(fact,),
    )))
    session.commit()
    market = MarketDataService(catalog, store)

    with pytest.raises(MarketDataError, match="SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED"):
        market.query_actual_dominant_trading_days_quality(
            ActualDominantTradingDayQuery("jm", "1d", date(2025, 1, 2), date(2025, 1, 3)),
        )
    actual, gaps = market.query_actual_dominant_trading_days_quality_union(
        ActualDominantTradingDayQuery("jm", "1d", date(2025, 1, 2), date(2025, 1, 3)),
    )
    assert actual.bars == (_bar(2, 100),)
    assert gaps == (("JM2509", fact),)

    with pytest.raises(MarketDataError, match="SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED"):
        market.query_contract_weekly_replay_quality(
            symbol="jm", contract="JM2509", through=date(2025, 1, 3), cutoff=gap_end,
        )
    bars, interruptions = market.query_contract_weekly_replay_quality(
        symbol="jm", contract="JM2509", through=date(2025, 1, 3), cutoff=gap_end,
        classification_version="weekly-d1-quality-v2",
    )
    assert bars == ()
    assert len(interruptions) == 1
    assert interruptions[0].quality_classifications == ("NONPOSITIVE_CLOSE",)


@pytest.mark.parametrize("mismatch", [None, "close", "turnover", "mixed_no_trade"])
def test_contract_weekly_quality_read_validates_stored_normal_week(
    session, tmp_path, mismatch,
):
    session.scalar(select(TradingSession)).is_active = False
    session.add(Contract(
        contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
        listed_date=date(2025, 1, 1), expired_date=date(2025, 12, 1),
        provider="rqdata",
    ))
    session.add(TradingCalendar(
        exchange_code="DCE", trade_date=date(2025, 1, 1), is_trading_day=False,
    ))
    for day in (2, 3):
        session.add(TradingSession(
            exchange_code="DCE", instrument_symbol="jm", session_name="day",
            start_time=time(9), end_time=time(15),
            effective_from=date(2025, 1, day), effective_to=date(2025, 1, day),
            is_active=True, provider="rqdata",
        ))
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True,
        ))
    session.commit()
    first, second = _bar(2, 100), _bar(3, 101)
    if mismatch == "mixed_no_trade":
        first = replace(
            first, open=Decimal(0), high=Decimal(0), low=Decimal(0),
            close=Decimal(0), volume=Decimal(0), turnover=Decimal(0),
        )
    weekly = CanonicalBar(
        second.bar_end, second.trading_day,
        Decimal(100) if mismatch == "mixed_no_trade" else first.open,
        second.high,
        Decimal(100) if mismatch == "mixed_no_trade" else first.low,
        Decimal(102 if mismatch == "close" else 101),
        Decimal(2), Decimal(21 if mismatch == "turnover" else 20), Decimal(20),
    )
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    _publish(catalog, store, DatasetKey("contract", "jm", "JM2509", "1d"),
             (first, second))
    _publish(catalog, store, DatasetKey("contract", "jm", "JM2509", "1w"),
             (weekly,))
    session.commit()
    market = MarketDataService(catalog, store)
    if mismatch is not None:
        with pytest.raises(MarketDataError, match="WEEKLY_SOURCE_BAR_CONFLICT"):
            market.query_contract_weekly_replay_quality(
                symbol="jm", contract="JM2509", through=date(2025, 1, 3),
                cutoff=second.bar_end,
            )
    else:
        assert market.query_contract_weekly_replay_quality(
            symbol="jm", contract="JM2509", through=date(2025, 1, 3),
            cutoff=second.bar_end,
        ) == ((weekly,), ())


def test_catalog_contract_fact_normalizes_exact_identity(session, tmp_path) -> None:
    session.add(
        Contract(
            contract_code="JM2509",
            instrument_symbol="jm",
            exchange_code="DCE",
            listed_date=date(2025, 1, 2),
            expired_date=date(2025, 9, 25),
            provider="rqdata",
        )
    )
    session.commit()
    catalog = MarketCatalog(session, tmp_path)

    expected = ContractFact(
        symbol="jm",
        contract="JM2509",
        exchange="DCE",
        provider="rqdata",
        listed_date=date(2025, 1, 2),
        expired_date=date(2025, 9, 25),
    )
    assert catalog.contract_fact("jm", "JM2509") == expected
    assert catalog.contract_fact(" JM ", " jm2509 ") == expected


def test_catalog_contract_fact_rejects_unknown_contract(session, tmp_path) -> None:
    with pytest.raises(CatalogError, match="CONTRACT_NOT_FOUND"):
        MarketCatalog(session, tmp_path).contract_fact("jm", "JM2509")


def test_as_of_calendar_seam_maps_real_catalog_error_to_mds_contract(
    session, tmp_path
) -> None:
    """A caller never needs to classify raw CatalogError at the as-of boundary."""
    service = MarketDataService(
        MarketCatalog(session, tmp_path), CanonicalMonthlyStore(tmp_path)
    )

    with pytest.raises(MarketDataError) as raised:
        service.trading_days_overlapping_window(
            symbol="cu",
            start=datetime(2025, 1, 2, tzinfo=UTC),
            end=datetime(2025, 1, 3, tzinfo=UTC),
        )

    assert raised.value.code == "INSTRUMENT_EXCHANGE_MISSING"


@pytest.mark.parametrize(
    ("symbol", "provider", "listed_date", "expired_date", "error_code"),
    [
        ("rb", "rqdata", date(2025, 1, 2), date(2025, 9, 25), "CONTRACT_SYMBOL_MISMATCH"),
        ("jm", "other", date(2025, 1, 2), date(2025, 9, 25), "CONTRACT_PROVIDER_UNSUPPORTED"),
        ("jm", "rqdata", None, date(2025, 9, 25), "CONTRACT_METADATA_MISSING"),
        ("jm", "rqdata", date(2025, 1, 2), None, "CONTRACT_METADATA_MISSING"),
        (
            "jm",
            "rqdata",
            date(2025, 9, 25),
            date(2025, 9, 25),
            "CONTRACT_ACTIVE_WINDOW_MISSING",
        ),
        (
            "jm",
            "rqdata",
            date(2025, 9, 26),
            date(2025, 9, 25),
            "CONTRACT_ACTIVE_WINDOW_MISSING",
        ),
    ],
)
def test_catalog_contract_fact_fails_closed_for_invalid_metadata(
    session,
    tmp_path,
    symbol,
    provider,
    listed_date,
    expired_date,
    error_code,
) -> None:
    session.add(
        Contract(
            contract_code="JM2509",
            instrument_symbol="jm",
            exchange_code="DCE",
            listed_date=listed_date,
            expired_date=expired_date,
            provider=provider,
        )
    )
    session.commit()

    with pytest.raises(CatalogError, match=error_code):
        MarketCatalog(session, tmp_path).contract_fact(symbol, "jm2509")


def test_latest_dominants_uses_repository_display_name_instead_of_provider_code(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    session.add(Instrument(symbol="xx", name="legacy", exchange_code="DCE", is_active=False))
    catalog.upsert_main_contracts(
        (
            ("jm", date(2025, 1, 2), "JM2505"),
            ("xx", date(2025, 1, 2), "XX2505"),
        )
    )
    session.commit()

    items = MarketDataService(catalog, CanonicalMonthlyStore(tmp_path)).list_latest_dominants()

    assert len(items) == 1
    assert items[0].symbol == "jm"
    assert items[0].product_name == "焦煤"
    assert items[0].sector == "black"


def test_product_directory_reads_taxonomy_and_active_instrument_without_mapping(
    session, tmp_path, monkeypatch
) -> None:
    from app.market_data.product_taxonomy import ProductTaxonomyEntry
    from app.market_data.market_data_service import MarketDataError

    monkeypatch.setattr(
        "app.market_data.market_data_service.load_product_taxonomy",
        lambda: {"jm": ProductTaxonomyEntry("焦煤", "black")},
    )
    catalog = MarketCatalog(session, tmp_path)
    service = MarketDataService(catalog, CanonicalMonthlyStore(tmp_path))
    assert [(item.product, item.product_name, item.exchange, item.sector)
            for item in service.list_product_directory()] == [("jm", "焦煤", "DCE", "black")]
    instrument = session.query(Instrument).filter_by(symbol="jm").one()
    instrument.is_active = False
    session.flush()
    with pytest.raises(MarketDataError, match="PRODUCT_DIRECTORY_INCOMPLETE"):
        service.list_product_directory()


def test_latest_directory_loads_only_latest_mapping_rows(session, tmp_path):
    from sqlalchemy import event
    from app.models.market_tables import MainContractMap

    catalog = MarketCatalog(session, tmp_path)
    first = date(2025, 1, 2)
    catalog.upsert_main_contracts(tuple(
        ("jm", first + timedelta(days=offset), "JM2505" if offset < 99 else "JM2509")
        for offset in range(100)
    ))
    session.commit()
    loaded = []
    def capture(_session, instance):
        if isinstance(instance, MainContractMap):
            loaded.append(instance)
    event.listen(session, "loaded_as_persistent", capture)
    items = MarketDataService(catalog, CanonicalMonthlyStore(tmp_path)).list_latest_dominants()
    assert [(item.symbol, item.actual_contract, item.dominant_mapping_date) for item in items] == [
        ("jm", "JM2509", first + timedelta(days=99)),
    ]
    assert len(loaded) == 1


def test_latest_dominant_segment_returns_current_contiguous_rank1_segment(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    for day, contract in ((2, "JM2505"), (3, "JM2505"), (6, "JM2509"), (7, "JM2509")):
        session.add(
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True
            )
        )
        catalog.upsert_main_contracts((("jm", date(2025, 1, day), contract),))
    session.commit()

    segment = MarketDataService(
        catalog, CanonicalMonthlyStore(tmp_path)
    ).latest_dominant_segment("jm")

    assert segment.symbol == "jm"
    assert segment.contract == "JM2509"
    assert segment.start_trading_day == date(2025, 1, 6)
    assert segment.end_trading_day == date(2025, 1, 7)


def test_latest_dominant_segment_fails_closed_for_missing_map_after_known_contract(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    for day in (3, 6, 7):
        session.add(
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True
            )
        )
    catalog.upsert_main_contracts(
        (
            ("jm", date(2025, 1, 3), "JM2505"),
            ("jm", date(2025, 1, 7), "JM2509"),
        )
    )
    session.commit()

    with pytest.raises(MarketDataError, match="MAIN_CONTRACT_MAP_MISSING"):
        MarketDataService(
            catalog, CanonicalMonthlyStore(tmp_path)
        ).latest_dominant_segment("jm")


def test_actual_dominant_segments_returns_full_boundaries_for_intersecting_window(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    trading_days = {2, 3, 6, 7, 8, 9, 10}
    for day in range(1, 11):
        session.add(
            TradingCalendar(
                exchange_code="DCE",
                trade_date=date(2025, 1, day),
                is_trading_day=day in trading_days,
            )
        )
    catalog.upsert_main_contracts(
        tuple(
            (
                "jm",
                date(2025, 1, day),
                "JM2505" if day <= 7 else "JM2509",
            )
            for day in sorted(trading_days)
        )
    )
    session.commit()

    segments = MarketDataService(
        catalog, CanonicalMonthlyStore(tmp_path)
    ).actual_dominant_segments(
        "jm",
        date(2025, 1, 1),
        date(2025, 1, 8),
    )

    assert segments == (
        ResolvedContractSegment(
            "JM2505", date(2025, 1, 2), date(2025, 1, 7)
        ),
        ResolvedContractSegment(
            "JM2509", date(2025, 1, 8), date(2025, 1, 10)
        ),
    )


def test_actual_dominant_segments_nontrading_start_still_requires_first_mapping(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    for day, is_trading_day in ((1, False), (2, True), (3, True)):
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, day),
            is_trading_day=is_trading_day,
        ))
    catalog.upsert_main_contracts((
        ("jm", date(2025, 1, 3), "JM2505"),
    ))
    session.commit()

    with pytest.raises(MarketDataError, match="^MAIN_CONTRACT_MAP_MISSING$"):
        MarketDataService(
            catalog, CanonicalMonthlyStore(tmp_path)
        ).actual_dominant_segments(
            "jm", date(2025, 1, 1), date(2025, 1, 3),
        )


def test_actual_dominant_segments_fails_closed_for_missing_natural_calendar_day(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    for day in (2, 4):
        session.add(
            TradingCalendar(
                exchange_code="DCE",
                trade_date=date(2025, 1, day),
                is_trading_day=True,
            )
        )
        catalog.upsert_main_contracts(
            (("jm", date(2025, 1, day), "JM2505"),)
        )
    session.commit()

    with pytest.raises(MarketDataError, match="^TRADING_CALENDAR_MISSING$"):
        MarketDataService(
            catalog, CanonicalMonthlyStore(tmp_path)
        ).actual_dominant_segments(
            "jm",
            date(2025, 1, 2),
            date(2025, 1, 4),
        )


def test_dominant_segment_for_day_returns_historical_containing_segment(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    contracts = {
        2: "JM2505",
        3: "JM2505",
        6: "JM2509",
        7: "JM2509",
        8: "JM2509",
    }
    for day in range(2, 9):
        session.add(
            TradingCalendar(
                exchange_code="DCE",
                trade_date=date(2025, 1, day),
                is_trading_day=day in contracts,
            )
        )
    catalog.upsert_main_contracts(
        tuple(("jm", date(2025, 1, day), contract) for day, contract in contracts.items())
    )
    session.commit()

    service = MarketDataService(catalog, CanonicalMonthlyStore(tmp_path))

    historical = service.dominant_segment_for_day("jm", date(2025, 1, 3))
    latest = service.latest_dominant_segment("jm")

    assert historical.contract == "JM2505"
    assert historical.start_trading_day == date(2025, 1, 2)
    assert historical.end_trading_day == date(2025, 1, 3)
    assert latest.contract == "JM2509"


def test_dominant_segment_for_day_preserves_normalized_symbol_identity(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    session.add(
        TradingCalendar(
            exchange_code="DCE",
            trade_date=date(2025, 1, 2),
            is_trading_day=True,
        )
    )
    catalog.upsert_main_contracts(
        (("jm", date(2025, 1, 2), "JM2505"),)
    )
    session.commit()

    segment = MarketDataService(
        catalog, CanonicalMonthlyStore(tmp_path)
    ).dominant_segment_for_day(" JM ", date(2025, 1, 2))

    assert segment.symbol == "jm"


def test_dominant_segment_for_day_fails_closed_for_calendar_gap(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    for day, is_trading_day in ((2, True), (3, True), (5, False), (6, True)):
        session.add(
            TradingCalendar(
                exchange_code="DCE",
                trade_date=date(2025, 1, day),
                is_trading_day=is_trading_day,
            )
        )
    catalog.upsert_main_contracts(
        (
            ("jm", date(2025, 1, 2), "JM2505"),
            ("jm", date(2025, 1, 3), "JM2505"),
            ("jm", date(2025, 1, 6), "JM2509"),
        )
    )
    session.commit()

    with pytest.raises(MarketDataError, match="TRADING_CALENDAR_MISSING"):
        MarketDataService(
            catalog, CanonicalMonthlyStore(tmp_path)
        ).dominant_segment_for_day("jm", date(2025, 1, 3))


def test_dominant_segment_for_day_fails_closed_for_mapping_gap(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    for day in range(2, 7):
        session.add(
            TradingCalendar(
                exchange_code="DCE",
                trade_date=date(2025, 1, day),
                is_trading_day=day in (2, 3, 6),
            )
        )
    catalog.upsert_main_contracts(
        (
            ("jm", date(2025, 1, 2), "JM2505"),
            ("jm", date(2025, 1, 6), "JM2509"),
        )
    )
    session.commit()

    with pytest.raises(MarketDataError, match="MAIN_CONTRACT_MAP_MISSING"):
        MarketDataService(
            catalog, CanonicalMonthlyStore(tmp_path)
        ).dominant_segment_for_day("jm", date(2025, 1, 2))


def test_contract_bars_for_trading_day_reads_only_real_contract_dataset(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    session.add_all(
        (
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 2), is_trading_day=True
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 3), is_trading_day=True
            ),
        )
    )
    real_key = DatasetKey("contract", "jm", "JM2505", "1m")
    continuous_key = DatasetKey("continuous", "jm", "MAIN", "1m")
    _publish(catalog, store, real_key, (_bar(2, 200), _bar(3, 201)))
    _publish(catalog, store, continuous_key, (_bar(2, 900),))
    session.commit()

    bars = MarketDataService(catalog, store).contract_bars_for_trading_day(
        symbol="jm",
        contract="JM2505",
        frequency="1m",
        trading_day=date(2025, 1, 2),
    )

    assert tuple(bar.close for bar in bars) == (Decimal("200"),)

    with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
        MarketDataService(catalog, store).contract_bars_for_trading_day(
            symbol="jm",
            contract="JM2509",
            frequency="1m",
            trading_day=date(2025, 1, 2),
        )


def test_contract_bars_for_trading_day_uses_canonical_trading_day_for_night_bar(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    session.add_all(
        (
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 3), is_trading_day=True
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 4), is_trading_day=False
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 5), is_trading_day=False
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 6), is_trading_day=True
            ),
            TradingSession(
                exchange_code="DCE",
                instrument_symbol="jm",
                session_name="night",
                start_time=time(21),
                end_time=time(23),
                effective_from=date(2025, 1, 6),
                effective_to=date(2025, 1, 6),
                is_active=True,
            ),
        )
    )
    night_bar = CanonicalBar(
        datetime(2025, 1, 3, 13, 2, tzinfo=UTC),
        date(2025, 1, 6),
        Decimal("200"),
        Decimal("201"),
        Decimal("199"),
        Decimal("200"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    key = DatasetKey("contract", "jm", "JM2509", "1m")
    _publish(catalog, store, key, (night_bar,))
    session.commit()

    bars = MarketDataService(catalog, store).contract_bars_for_trading_day(
        symbol="jm",
        contract="JM2509",
        frequency="1m",
        trading_day=date(2025, 1, 6),
    )

    assert bars == (night_bar,)


def test_contract_bars_for_trading_day_returns_empty_only_for_formal_nontrading_day(
    session, tmp_path
) -> None:
    session.add(
        TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, 4), is_trading_day=False
        )
    )
    session.commit()

    bars = MarketDataService(
        MarketCatalog(session, tmp_path), CanonicalMonthlyStore(tmp_path)
    ).contract_bars_for_trading_day(
        symbol="jm",
        contract="JM2505",
        frequency="1m",
        trading_day=date(2025, 1, 4),
    )

    assert bars == ()


def test_continuous_and_contract_query_use_catalogued_physical_partitions(
    session, tmp_path
) -> None:
    session.add_all(tuple(
        TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, day),
            is_trading_day=True,
        ) for day in (2, 3)
    ))
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    continuous = DatasetKey("continuous", "jm", "MAIN", "1d")
    contract = DatasetKey("contract", "jm", "JM2505", "1d")
    _publish(catalog, store, continuous, (_bar(2, 100), _bar(3, 101)))
    _publish(catalog, store, contract, (_bar(2, 200), _bar(3, 201)))
    session.commit()

    service = MarketDataService(catalog, store)
    assert [bar.close for bar in service.query(_query("continuous")).bars] == [
        Decimal("100"),
        Decimal("101"),
    ]
    result = service.query(
        SeriesQuery(
            "contract",
            "jm",
            "1d",
            datetime(2025, 1, 1, 7, tzinfo=UTC),
            datetime(2025, 1, 3, 7, tzinfo=UTC),
            "JM2505",
        )
    )
    assert [bar.close for bar in result.bars] == [Decimal("200"), Decimal("201")]
    assert result.requested_trading_day_window is None


def test_query_reads_across_monthly_physical_partitions(session, tmp_path) -> None:
    session.add_all((
        TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, 31),
            is_trading_day=True,
        ),
        TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 2, 1),
            is_trading_day=True,
        ),
    ))
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("continuous", "jm", "MAIN", "1d")
    _publish(catalog, store, key, (_bar(31, 100),))
    _publish(catalog, store, key, (_bar(1, 101, month=2),))
    session.commit()

    result = MarketDataService(catalog, store).query(
        SeriesQuery(
            "continuous",
            "jm",
            "1d",
            datetime(2025, 1, 30, 7, tzinfo=UTC),
            datetime(2025, 2, 1, 7, tzinfo=UTC),
        )
    )

    assert [bar.close for bar in result.bars] == [Decimal("100"), Decimal("101")]


def test_query_fails_closed_for_an_internal_missing_month(session, tmp_path) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("continuous", "jm", "MAIN", "1d")
    _publish(catalog, store, key, (_bar(31, 100),))
    _publish(catalog, store, key, (_bar(1, 101, month=3),))
    session.commit()

    with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
        MarketDataService(catalog, store).query(
            SeriesQuery(
                "continuous",
                "jm",
                "1d",
                datetime(2025, 1, 30, 7, tzinfo=UTC),
                datetime(2025, 3, 1, 7, tzinfo=UTC),
            )
        )


def test_derived_query_reads_derived_partition_without_1m_fallback(
    session, tmp_path
) -> None:
    session.add(TradingCalendar(
        exchange_code="DCE", trade_date=date(2025, 1, 2),
        is_trading_day=True,
    ))
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("continuous", "jm", "MAIN", "15m")
    _publish(catalog, store, key, (_bar(2, 100),))
    session.commit()

    result = MarketDataService(catalog, store).query(
        SeriesQuery(
            "continuous",
            "jm",
            "15m",
            datetime(2025, 1, 2, 6, 45, tzinfo=UTC),
            datetime(2025, 1, 2, 7, tzinfo=UTC),
        )
    )

    assert [bar.close for bar in result.bars] == [Decimal("100")]


def test_actual_dominant_switches_contracts_and_uses_week_last_owner(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    first = DatasetKey("contract", "jm", "JM2505", "1d")
    second = DatasetKey("contract", "jm", "JM2509", "1d")
    _publish(catalog, store, first, (_bar(2, 100), _bar(3, 101)))
    _publish(catalog, store, second, (_bar(6, 200), _bar(7, 201)))
    for day, contract in ((2, "JM2505"), (3, "JM2505"), (6, "JM2509"), (7, "JM2509")):
        session.add(
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True
            )
        )
        catalog.upsert_main_contracts((("jm", date(2025, 1, day), contract),))
    session.commit()

    result = MarketDataService(catalog, store).query(
        SeriesQuery(
            "actual_dominant",
            "jm",
            "1d",
            datetime(2025, 1, 1, 7, tzinfo=UTC),
            datetime(2025, 1, 7, 7, tzinfo=UTC),
        )
    )

    assert [bar.close for bar in result.bars] == [
        Decimal("100"),
        Decimal("101"),
        Decimal("200"),
        Decimal("201"),
    ]
    assert [segment.contract for segment in result.resolved_contract_segments] == [
        "JM2505",
        "JM2509",
    ]


def test_actual_dominant_fails_closed_when_rank1_map_is_incomplete(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2505", "1d")
    _publish(catalog, store, key, (_bar(2, 100), _bar(3, 101)))
    for day in (2, 3):
        session.add(
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True
            )
        )
    catalog.upsert_main_contracts((("jm", date(2025, 1, 2), "JM2505"),))
    session.commit()

    with pytest.raises(MarketDataError, match="MAIN_CONTRACT_MAP_MISSING"):
        MarketDataService(catalog, store).query(_query("actual_dominant"))


def test_actual_dominant_fails_closed_when_a_mapped_day_has_no_bar(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2505", "1d")
    _publish(catalog, store, key, (_bar(2, 100),))
    for day in (2, 3):
        session.add(
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True
            )
        )
        catalog.upsert_main_contracts((("jm", date(2025, 1, day), "JM2505"),))
    session.commit()

    with pytest.raises(MarketDataError, match="MAPPED_CONTRACT_DATASET_MISSING"):
        MarketDataService(catalog, store).query(_query("actual_dominant"))


def test_actual_dominant_uses_the_next_trading_day_for_a_night_session(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    contract = DatasetKey("contract", "jm", "JM2509", "1m")
    _publish(
        catalog,
        store,
        contract,
        (
            CanonicalBar(
                datetime(2025, 1, 3, 13, 2, tzinfo=UTC),
                date(2025, 1, 6),
                Decimal("200"),
                Decimal("201"),
                Decimal("199"),
                Decimal("200"),
                Decimal(1),
                Decimal(10),
                Decimal(20),
            ),
        ),
    )
    session.add_all(
        (
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 3), is_trading_day=True
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 6), is_trading_day=True
            ),
            TradingSession(
                exchange_code="DCE",
                instrument_symbol="jm",
                session_name="night",
                start_time=time(21),
                end_time=time(23),
                effective_from=date(2025, 1, 6),
                effective_to=date(2025, 1, 6),
                is_active=True,
            ),
        )
    )
    catalog.upsert_main_contracts(
        (
            ("jm", date(2025, 1, 3), "JM2505"),
            ("jm", date(2025, 1, 6), "JM2509"),
        )
    )
    session.commit()

    result = MarketDataService(catalog, store).query(
        SeriesQuery(
            "actual_dominant",
            "jm",
            "1m",
            datetime(2025, 1, 3, 13, 1, tzinfo=UTC),
            datetime(2025, 1, 3, 13, 2, tzinfo=UTC),
        )
    )

    assert [bar.close for bar in result.bars] == [Decimal("200")]
    assert [segment.contract for segment in result.resolved_contract_segments] == [
        "JM2509"
    ]


def test_actual_dominant_after_day_close_does_not_require_future_session_facts(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    contract = DatasetKey("contract", "jm", "JM2505", "1d")
    _publish(catalog, store, contract, (_bar(3, 100),))
    session.add_all(
        (
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 3), is_trading_day=True
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 6), is_trading_day=True
            ),
        )
    )
    session.scalar(select(TradingSession)).effective_to = date(2025, 1, 3)
    catalog.upsert_main_contracts((("jm", date(2025, 1, 3), "JM2505"),))
    session.commit()

    result = MarketDataService(catalog, store).query(
        SeriesQuery(
            "actual_dominant",
            "jm",
            "1d",
            datetime(2025, 1, 3, 0, tzinfo=UTC),
            datetime(2025, 1, 3, 7, tzinfo=UTC),
        )
    )

    assert [bar.close for bar in result.bars] == [Decimal("100")]


def test_actual_dominant_trading_day_query_normalizes_and_rejects_invalid_window() -> None:
    query = ActualDominantTradingDayQuery(
        " JM ",
        "1m",
        date(2025, 1, 6),
        date(2025, 1, 6),
    )

    assert query.symbol == "jm"
    with pytest.raises(ValueError):
        ActualDominantTradingDayQuery(
            "jm",
            "1m",
            date(2025, 1, 7),
            date(2025, 1, 6),
        )


def test_contract_trading_day_query_normalizes_identity_and_rejects_invalid_window() -> (
    None
):
    query = ContractTradingDayQuery(
        " JM ",
        " jm2509 ",
        "1m",
        date(2025, 1, 6),
        date(2025, 1, 6),
    )

    assert query.symbol == "jm"
    assert query.contract == "JM2509"
    with pytest.raises(ValueError):
        ContractTradingDayQuery(
            "jm",
            "AG2502",
            "1m",
            date(2025, 1, 6),
            date(2025, 1, 6),
        )
    with pytest.raises(ValueError):
        ContractTradingDayQuery(
            "jm",
            "JM2509",
            "1m",
            date(2025, 1, 7),
            date(2025, 1, 6),
        )


def test_contract_trading_day_query_uses_weekend_night_and_last_session_bounds(
    session, tmp_path
) -> None:
    # The prior trading day anchors Monday's night session; its own Session
    # template is not an input to the requested Monday contract bars.
    session.scalar(select(TradingSession)).effective_from = date(2025, 1, 6)
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    contract = DatasetKey("contract", "jm", "JM2509", "60m")
    friday_night = CanonicalBar(
        datetime(2025, 1, 3, 14, tzinfo=UTC),
        date(2025, 1, 6),
        Decimal("100"),
        Decimal("101"),
        Decimal("99"),
        Decimal("100"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    monday_close = CanonicalBar(
        datetime(2025, 1, 6, 7, tzinfo=UTC),
        date(2025, 1, 6),
        Decimal("101"),
        Decimal("102"),
        Decimal("100"),
        Decimal("101"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    tuesday = CanonicalBar(
        datetime(2025, 1, 7, 7, tzinfo=UTC),
        date(2025, 1, 7),
        Decimal("102"),
        Decimal("103"),
        Decimal("101"),
        Decimal("102"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    from dataclasses import replace
    night_bars = (
        friday_night,
        replace(friday_night, bar_end=datetime(2025, 1, 3, 15, tzinfo=UTC)),
    )
    day_bars = tuple(replace(
        monday_close, bar_end=datetime(2025, 1, 6, hour, tzinfo=UTC)
    ) for hour in range(2, 8))
    _publish(catalog, store, contract, (*night_bars, *day_bars, tuesday))
    session.add_all(
        (
            Contract(
                contract_code="JM2509",
                instrument_symbol="jm",
                exchange_code="DCE",
                listed_date=date(2025, 1, 4),
                expired_date=date(2025, 9, 25),
                status="active",
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 3), is_trading_day=True
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 4), is_trading_day=False
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 5), is_trading_day=False
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 6), is_trading_day=True
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 7), is_trading_day=True
            ),
            TradingSession(
                exchange_code="DCE",
                instrument_symbol="jm",
                session_name="night",
                start_time=time(21),
                end_time=time(23),
                effective_from=date(2025, 1, 6),
                is_active=True,
            ),
        )
    )
    session.commit()

    result = MarketDataService(catalog, store).query_contract_trading_days(
        ContractTradingDayQuery(
            "jm",
            "JM2509",
            "60m",
            date(2025, 1, 4),
            date(2025, 1, 6),
        )
    )

    assert result.bars == (*night_bars, *day_bars)
    assert result.request_identity["start"] == "2025-01-03T13:00:00+00:00"
    assert result.request_identity["end"] == "2025-01-06T07:00:00+00:00"


@pytest.mark.parametrize(
    "present_days",
    ((7, 8), (6, 8)),
    ids=("leading-row-absent", "intermediate-row-absent"),
)
def test_contract_trading_day_query_fails_closed_for_missing_calendar_row(
    session,
    tmp_path,
    present_days,
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    session.add(
        Contract(
            contract_code="JM2509",
            instrument_symbol="jm",
            exchange_code="DCE",
            listed_date=date(2025, 1, 6),
            expired_date=date(2025, 1, 9),
            status="active",
        )
    )
    for day in present_days:
        session.add(
            TradingCalendar(
                exchange_code="DCE",
                trade_date=date(2025, 1, day),
                is_trading_day=True,
            )
        )
    session.commit()

    with pytest.raises(MarketDataError, match="^TRADING_CALENDAR_MISSING$"):
        MarketDataService(catalog, store).query_contract_trading_days(
            ContractTradingDayQuery(
                "jm",
                "JM2509",
                "1d",
                date(2025, 1, 6),
                date(2025, 1, 8),
            )
        )


def test_contract_trading_day_query_requires_expiry_metadata(session, tmp_path) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    session.add(
        Contract(
            contract_code="JM2509",
            instrument_symbol="jm",
            exchange_code="DCE",
            listed_date=date(2025, 1, 6),
            expired_date=None,
            status="active",
        )
    )
    session.commit()

    with pytest.raises(MarketDataError, match="^CONTRACT_METADATA_MISSING$"):
        MarketDataService(catalog, store).query_contract_trading_days(
            ContractTradingDayQuery(
                "jm",
                "JM2509",
                "1d",
                date(2025, 1, 6),
                date(2025, 1, 6),
            )
        )


def test_contract_trading_day_query_preserves_missing_contract_error(
    session, tmp_path
) -> None:
    with pytest.raises(MarketDataError, match="^CONTRACT_METADATA_MISSING$"):
        MarketDataService(
            MarketCatalog(session, tmp_path),
            CanonicalMonthlyStore(tmp_path),
        ).query_contract_trading_days(
            ContractTradingDayQuery(
                "jm",
                "JM2509",
                "1d",
                date(2025, 1, 6),
                date(2025, 1, 6),
            )
        )


def test_contract_trading_day_query_rejects_retired_product(
    session, tmp_path
) -> None:
    with pytest.raises(MarketDataError, match="^PRODUCT_RETIRED$"):
        MarketDataService(
            MarketCatalog(session, tmp_path),
            CanonicalMonthlyStore(tmp_path),
        ).query_contract_trading_days(
            ContractTradingDayQuery(
                "br", "BR2509", "1d", date(2025, 1, 6), date(2025, 1, 6),
            )
        )


def test_contract_trading_day_query_rejects_non_rqdata_contract(
    session, tmp_path
) -> None:
    session.add(
        Contract(
            contract_code="JM2509",
            instrument_symbol="jm",
            exchange_code="DCE",
            listed_date=date(2025, 1, 6),
            expired_date=date(2025, 9, 25),
            provider="other",
        )
    )
    session.commit()

    with pytest.raises(MarketDataError, match="^CONTRACT_PROVIDER_UNSUPPORTED$"):
        MarketDataService(
            MarketCatalog(session, tmp_path),
            CanonicalMonthlyStore(tmp_path),
        ).query_contract_trading_days(
            ContractTradingDayQuery(
                "jm",
                "JM2509",
                "1d",
                date(2025, 1, 6),
                date(2025, 1, 6),
            )
        )


def test_contract_trading_day_query_clamps_to_exclusive_expiry_ceiling(
    session,
    tmp_path,
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    active_bars = (_bar(6, 206), _bar(7, 207))
    expired_bar = _bar(8, 208)
    _publish(catalog, store, key, (*active_bars, expired_bar))
    session.add(
        Contract(
            contract_code="JM2509",
            instrument_symbol="jm",
            exchange_code="DCE",
            listed_date=date(2025, 1, 6),
            expired_date=date(2025, 1, 8),
            status="active",
        )
    )
    for day in (6, 7):
        session.add(
            TradingCalendar(
                exchange_code="DCE",
                trade_date=date(2025, 1, day),
                is_trading_day=True,
            )
        )
    session.commit()

    result = MarketDataService(catalog, store).query_contract_trading_days(
        ContractTradingDayQuery(
            "jm",
            "JM2509",
            "1d",
            date(2025, 1, 6),
            date(2025, 1, 9),
        )
    )

    assert result.bars == active_bars
    assert result.request_identity["end"] == "2025-01-07T07:00:00+00:00"
    assert result.requested_trading_day_window == (
        date(2025, 1, 6),
        date(2025, 1, 7),
    )


def test_contract_trading_day_query_rejects_window_after_expiry(
    session,
    tmp_path,
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    session.add(
        Contract(
            contract_code="JM2509",
            instrument_symbol="jm",
            exchange_code="DCE",
            listed_date=date(2025, 1, 6),
            expired_date=date(2025, 1, 8),
            status="active",
        )
    )
    session.commit()

    with pytest.raises(MarketDataError, match="^CONTRACT_ACTIVE_WINDOW_MISSING$"):
        MarketDataService(catalog, store).query_contract_trading_days(
            ContractTradingDayQuery(
                "jm",
                "JM2509",
                "1d",
                date(2025, 1, 8),
                date(2025, 1, 9),
            )
        )


def test_contract_trading_day_query_clamps_to_contract_active_floor(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    first_available = _bar(6, 209)
    _publish(catalog, store, key, (first_available,))
    session.add(
        Contract(
            contract_code="JM2509",
            instrument_symbol="jm",
            exchange_code="DCE",
            listed_date=date(2025, 1, 6),
            expired_date=date(2025, 9, 25),
            status="active",
        )
    )
    for day in (2, 3, 6):
        session.add(
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True
            )
        )
    session.commit()

    result = MarketDataService(catalog, store).query_contract_trading_days(
        ContractTradingDayQuery(
            "jm",
            "JM2509",
            "1d",
            date(2025, 1, 2),
            date(2025, 1, 6),
        )
    )

    assert result.bars == (first_available,)
    assert result.request_identity["start"] == "2025-01-06T01:00:00+00:00"
    assert result.request_identity["end"] == "2025-01-06T07:00:00+00:00"


def test_contract_trading_day_query_accepts_complete_monday_listing_after_weekend(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    first_bar = _bar(6, 209)
    _publish(catalog, store, DatasetKey("contract", "jm", "JM2509", "1d"), (first_bar,))
    session.add_all((
        Contract(
            contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
            listed_date=date(2025, 1, 6), expired_date=date(2025, 9, 25),
            status="active",
        ),
        TradingCalendar(exchange_code="DCE", trade_date=date(2025, 1, 3), is_trading_day=True),
        TradingCalendar(exchange_code="DCE", trade_date=date(2025, 1, 6), is_trading_day=True),
        TradingSession(
            exchange_code="DCE", instrument_symbol="jm", session_name="night",
            start_time=time(21), end_time=time(23),
            effective_from=date(2025, 1, 6), is_active=True,
        ),
    ))
    session.commit()

    result = MarketDataService(catalog, store).query_contract_trading_days(
        ContractTradingDayQuery("jm", "JM2509", "1d", date(2025, 1, 6), date(2025, 1, 6))
    )

    assert result.bars == (first_bar,)
    assert result.request_identity["start"] == "2025-01-03T13:00:00+00:00"


def test_contract_trading_day_query_fails_closed_for_incomplete_first_session(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract", "jm", "JM2509", "60m")
    late_first_bar = CanonicalBar(
        datetime(2025, 1, 6, 3, tzinfo=UTC),
        date(2025, 1, 6),
        Decimal("100"),
        Decimal("101"),
        Decimal("99"),
        Decimal("100"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    _publish(catalog, store, key, (late_first_bar, _bar(6, 101)))
    session.add_all(
        (
            Contract(
                contract_code="JM2509",
                instrument_symbol="jm",
                exchange_code="DCE",
                listed_date=date(2025, 1, 6),
                expired_date=date(2025, 9, 25),
                status="active",
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 6), is_trading_day=True
            ),
        )
    )
    session.commit()

    with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
        MarketDataService(catalog, store).query_contract_trading_days(
            ContractTradingDayQuery(
                "jm",
                "JM2509",
                "60m",
                date(2025, 1, 6),
                date(2025, 1, 6),
            )
        )


def test_trading_day_query_includes_weekend_night_and_excludes_future_day(
    session, tmp_path
) -> None:
    session.scalar(select(TradingSession)).end_time = time(9, 5)
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    contract = DatasetKey("contract", "jm", "JM2509", "1m")
    friday_night = CanonicalBar(
        datetime(2025, 1, 3, 13, 5, tzinfo=UTC),
        date(2025, 1, 6),
        Decimal("100"),
        Decimal("101"),
        Decimal("99"),
        Decimal("100"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    monday_day = CanonicalBar(
        datetime(2025, 1, 6, 1, 5, tzinfo=UTC),
        date(2025, 1, 6),
        Decimal("101"),
        Decimal("102"),
        Decimal("100"),
        Decimal("101"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    from dataclasses import replace
    night_bars = tuple(replace(
        friday_night,
        bar_end=datetime(2025, 1, 3, 13, minute, tzinfo=UTC),
    ) for minute in range(1, 6))
    day_bars = tuple(replace(
        monday_day,
        bar_end=datetime(2025, 1, 6, 1, minute, tzinfo=UTC),
    ) for minute in range(1, 6))
    _publish(catalog, store, contract, (*night_bars, *day_bars))
    session.add_all(
        (
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 3), is_trading_day=True
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 6), is_trading_day=True
            ),
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, 7), is_trading_day=True
            ),
            TradingSession(
                exchange_code="DCE",
                instrument_symbol="jm",
                session_name="night",
                start_time=time(21),
                end_time=time(21, 5),
                effective_from=date(2025, 1, 6),
                is_active=True,
            ),
        )
    )
    catalog.upsert_main_contracts(
        (("jm", date(2025, 1, 6), "JM2509"),)
    )
    session.commit()

    result = MarketDataService(catalog, store).query_actual_dominant_trading_days(
        ActualDominantTradingDayQuery(
            "jm",
            "1m",
            date(2025, 1, 6),
            date(2025, 1, 6),
        )
    )

    assert result.bars == (*night_bars, *day_bars)
    assert result.request_identity["start"] == "2025-01-03T13:00:00+00:00"
    assert result.request_identity["end"] == "2025-01-06T01:05:00+00:00"
    assert result.requested_trading_day_window == (
        date(2025, 1, 6),
        date(2025, 1, 6),
    )


def test_actual_dominant_week_uses_last_trading_day_owner(session, tmp_path) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    first = DatasetKey("contract", "jm", "JM2505", "1w")
    second = DatasetKey("contract", "jm", "JM2509", "1w")
    _publish(catalog, store, first, (_bar(10, 105),))
    _publish(catalog, store, second, (_bar(10, 209),))
    for day in (6, 7, 8, 9, 10):
        session.add(
            TradingCalendar(
                exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True
            )
        )
        catalog.upsert_main_contracts(
            (("jm", date(2025, 1, day), "JM2505" if day < 8 else "JM2509"),)
        )
    session.commit()

    result = MarketDataService(catalog, store).query(
        SeriesQuery(
            "actual_dominant",
            "jm",
            "1w",
            datetime(2025, 1, 5, tzinfo=UTC),
            datetime(2025, 1, 10, 7, tzinfo=UTC),
        )
    )

    assert [bar.close for bar in result.bars] == [Decimal("209")]
    assert result.resolved_contract_segments[0].contract == "JM2509"


def test_actual_dominant_week_does_not_require_previous_friday_owner_for_night_start(
    session, tmp_path
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    contract = DatasetKey("contract", "jm", "JM2509", "1w")
    weekly_bar = CanonicalBar(
        datetime(2024, 8, 2, 7, tzinfo=UTC),
        date(2024, 8, 2),
        Decimal("209"),
        Decimal("210"),
        Decimal("208"),
        Decimal("209"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    _publish(catalog, store, contract, (weekly_bar,))
    session.execute(update(TradingSession).values(effective_from=date(2024, 7, 26)))
    session.add_all(
        TradingCalendar(
            exchange_code="DCE", trade_date=day, is_trading_day=True
        )
        for day in (
            date(2024, 7, 26),
            date(2024, 7, 29),
            date(2024, 7, 30),
            date(2024, 7, 31),
            date(2024, 8, 1),
            date(2024, 8, 2),
        )
    )
    session.add(
        TradingSession(
            exchange_code="DCE",
            instrument_symbol="jm",
            session_name="night",
            start_time=time(21),
            end_time=time(23),
            effective_from=date(2024, 7, 29),
            is_active=True,
        )
    )
    catalog.upsert_main_contracts(
        tuple(
            ("jm", day, "JM2509")
            for day in (
                date(2024, 7, 29),
                date(2024, 7, 30),
                date(2024, 7, 31),
                date(2024, 8, 1),
                date(2024, 8, 2),
            )
        )
    )
    session.commit()

    result = MarketDataService(catalog, store).query(
        SeriesQuery(
            "actual_dominant",
            "jm",
            "1w",
            datetime(2024, 7, 26, 13, tzinfo=UTC),
            datetime(2024, 8, 2, 7, tzinfo=UTC),
        )
    )

    assert [bar.close for bar in result.bars] == [Decimal("209")]
    assert result.resolved_contract_segments == (
        ResolvedContractSegment(
            contract="JM2509",
            start_trading_day=date(2024, 8, 2),
            end_trading_day=date(2024, 8, 2),
        ),
    )


@pytest.mark.parametrize(
    ("request_end", "last_trading_day"),
    (
        (datetime(2024, 8, 1, 13, 1, tzinfo=UTC), date(2024, 8, 2)),
        (datetime(2024, 8, 2, 3, tzinfo=UTC), date(2024, 8, 2)),
        (datetime(2024, 8, 1, 3, tzinfo=UTC), date(2024, 8, 1)),
    ),
    ids=("thursday-night", "friday-intraday", "holiday-short-week-intraday"),
)
def test_actual_dominant_week_omits_incomplete_tail_week(
    session, tmp_path, request_end, last_trading_day
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    contract = DatasetKey("contract", "jm", "JM2509", "1w")
    completed_bar = CanonicalBar(
        datetime(2024, 7, 26, 7, tzinfo=UTC),
        date(2024, 7, 26),
        Decimal("109"),
        Decimal("110"),
        Decimal("108"),
        Decimal("109"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    tail_bar = CanonicalBar(
        datetime.combine(last_trading_day, time(7), UTC),
        last_trading_day,
        Decimal("209"),
        Decimal("210"),
        Decimal("208"),
        Decimal("209"),
        Decimal(1),
        Decimal(10),
        Decimal(20),
    )
    _publish(catalog, store, contract, (completed_bar,))
    _publish(catalog, store, contract, (tail_bar,))
    session.execute(update(TradingSession).values(effective_from=date(2024, 7, 22)))
    trading_days = tuple(
        day
        for day in (
            date(2024, 7, 22),
            date(2024, 7, 23),
            date(2024, 7, 24),
            date(2024, 7, 25),
            date(2024, 7, 26),
            date(2024, 7, 29),
            date(2024, 7, 30),
            date(2024, 7, 31),
            date(2024, 8, 1),
            date(2024, 8, 2),
        )
        if day <= last_trading_day
    )
    session.add_all(
        TradingCalendar(exchange_code="DCE", trade_date=day, is_trading_day=True)
        for day in trading_days
    )
    session.add(
        TradingCalendar(
            exchange_code="DCE",
            trade_date=date(2024, 7, 19),
            is_trading_day=True,
        )
    )
    if last_trading_day == date(2024, 8, 1):
        session.add(
            TradingCalendar(
                exchange_code="DCE",
                trade_date=date(2024, 8, 2),
                is_trading_day=False,
            )
        )
    session.add(
        TradingSession(
            exchange_code="DCE",
            instrument_symbol="jm",
            session_name="night",
            start_time=time(21),
            end_time=time(23),
            effective_from=date(2024, 7, 22),
            is_active=True,
        )
    )
    catalog.upsert_main_contracts(
        tuple(("jm", day, "JM2509") for day in trading_days)
    )
    session.commit()

    result = MarketDataService(catalog, store).query(
        SeriesQuery(
            "actual_dominant",
            "jm",
            "1w",
            datetime(2024, 7, 21, tzinfo=UTC),
            request_end,
        )
    )

    assert [bar.close for bar in result.bars] == [Decimal("109")]
    assert result.resolved_contract_segments == (
        ResolvedContractSegment(
            contract="JM2509",
            start_trading_day=date(2024, 7, 26),
            end_trading_day=date(2024, 7, 26),
        ),
    )


@pytest.mark.parametrize(
    "failure",
    ("missing_partition", "unreadable", "row_count", "file_path", "coverage"),
)
def test_query_fails_closed_for_missing_or_invalid_physical_partition(
    session, tmp_path, failure
) -> None:
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("continuous", "jm", "MAIN", "1d")
    if failure == "missing_partition":
        with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
            MarketDataService(catalog, store).query(_query("continuous"))
        return
    _publish(catalog, store, key, (_bar(2, 100),))
    session.commit()
    if failure == "unreadable":
        catalog.all_partitions(key)[0].file_path.unlink()
    elif failure == "row_count":
        session.execute(update(MarketPartition).values(row_count=2))
        session.commit()
    elif failure == "file_path":
        alternate = tmp_path / "alternate.parquet"
        alternate.write_bytes(catalog.all_partitions(key)[0].file_path.read_bytes())
        session.execute(update(MarketPartition).values(file_uri="alternate.parquet"))
        session.commit()
    else:
        session.execute(
            update(MarketPartition).values(
                coverage_end=_bar(2, 100).bar_end + timedelta(days=1)
            )
        )
        session.commit()
    with pytest.raises(MarketDataError, match="PARTITION_INTEGRITY_INVALID"):
        MarketDataService(catalog, store).query(
            SeriesQuery(
                "continuous",
                "jm",
                "1d",
                datetime(2025, 1, 1, 7, tzinfo=UTC),
                datetime(2025, 1, 2, 7, tzinfo=UTC),
            )
        )


def test_query_hot_path_has_no_digest_manifest_or_gap_dependency() -> None:
    source = "\n".join(inspect.getsource(method) for method in (
        MarketDataService.query,
        MarketDataService.query_page,
        MarketDataService._read_physical,
        MarketDataService._actual_dominant,
        MarketDataService._actual_dominant_page,
    ))
    assert "sha256" not in source.lower()
    assert "manifest" not in source.lower()
    assert "data_gap" not in source.lower()


@pytest.mark.parametrize("limit", [1, 500])
@pytest.mark.parametrize("frequency", ["1d", "5m", "15m", "30m", "60m", "1w"])
def test_newow_chart_window_uses_bounded_catalog_queries(session, tmp_path, limit, frequency):
    from sqlalchemy import event
    from guiyi_quant.newow.product_contracts import ProductFrequency
    from app.market_data.newow.product_reader import NewowProductReader

    start = date(2023, 1, 2)
    days = tuple(
        start + timedelta(days=i)
        for i in range(1344)
        if (start + timedelta(days=i)).weekday() < 5
    )
    session.execute(update(TradingSession).values(effective_from=start))
    session.add_all(
        TradingCalendar(exchange_code="DCE", trade_date=day, is_trading_day=True)
        for day in days
    )
    session.commit()

    class Coverage:
        def product_start(self, symbol):
            return start

        def latest_complete_day(self, products):
            return days[-1]

    as_of = datetime.combine(days[-1], time(7), UTC)
    mds = MarketDataService(
        MarketCatalog(session, tmp_path), CanonicalMonthlyStore(tmp_path)
    )
    reader = NewowProductReader(
        mds, coverage=Coverage(), active_products=("jm",), now=lambda: as_of
    )
    selects = []

    def count(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", count)
    try:
        window = reader.resolve_chart_window("jm", ProductFrequency(frequency), limit, as_of)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    # The fixture has one uninterrupted 09:00–15:00 Session.
    bars_per_day = 360 // int(frequency[:-1]) if frequency.endswith("m") else 1
    count_days = (limit + bars_per_day - 1) // bars_per_day
    if frequency == "1w":
        count_days *= 7
    assert (window.since, window.through) == (days[max(0, len(days) - count_days)], days[-1])
    print(f"{frequency=} {limit=} SELECTs={len(selects)}")
    assert len(selects) <= 8, f"960 trading days issued {len(selects)} SELECTs"


def test_completed_days_preserve_night_weekend_and_exact_close(session, tmp_path):
    friday, monday = date(2025, 1, 3), date(2025, 1, 6)
    session.add_all(
        [
            TradingCalendar(exchange_code="DCE", trade_date=day, is_trading_day=trading)
            for day, trading in [
                (date(2025, 1, 2), True),
                (friday, True),
                (date(2025, 1, 4), False),
                (monday, True),
            ]
        ]
    )
    session.add(
        TradingSession(
            exchange_code="DCE",
            instrument_symbol="jm",
            session_name="night",
            start_time=time(21),
            end_time=time(2),
            crosses_midnight=True,
            effective_from=date(2025, 1, 1),
            is_active=True,
        )
    )
    session.commit()
    mds = MarketDataService(
        MarketCatalog(session, tmp_path), CanonicalMonthlyStore(tmp_path)
    )
    start = datetime(2025, 1, 3, 0, tzinfo=UTC)
    friday_night = datetime(2025, 1, 3, 14, tzinfo=UTC)
    assert mds.trading_days_overlapping_window(
        symbol="jm", start=start, end=friday_night
    ) == (friday, monday)
    for cutoff, expected in [
        (friday_night, (friday,)),
        (datetime(2025, 1, 4, 4, tzinfo=UTC), (friday,)),
        (datetime(2025, 1, 6, 6, 59, tzinfo=UTC), (friday,)),
        (datetime(2025, 1, 6, 7, tzinfo=UTC), (friday, monday)),
    ]:
        assert (
            mds.completed_trading_days(
                symbol="jm", start=start, as_of=cutoff, latest=monday
            )
            == expected
        )


@pytest.mark.parametrize("fault", ["missing", "prior_missing", "expired"])
def test_completed_days_fail_closed_on_session_facts(session, tmp_path, fault):
    day = date(2025, 1, 3)
    session.add(
        TradingCalendar(exchange_code="DCE", trade_date=day, is_trading_day=True)
    )
    if fault == "missing":
        session.execute(update(TradingSession).values(is_active=False))
    elif fault == "expired":
        session.execute(update(TradingSession).values(effective_to=date(2025, 1, 2)))
    else:
        session.execute(
            update(TradingSession).values(start_time=time(21), end_time=time(23))
        )
    session.commit()
    mds = MarketDataService(
        MarketCatalog(session, tmp_path), CanonicalMonthlyStore(tmp_path)
    )
    code = (
        "PREVIOUS_TRADING_DAY_MISSING"
        if fault == "prior_missing"
        else "TRADING_SESSION_MISSING"
    )
    with pytest.raises(MarketDataError, match=code):
        mds.completed_trading_days(
            symbol="jm",
            start=datetime(2025, 1, 3, tzinfo=UTC),
            as_of=datetime(2025, 1, 3, 8, tzinfo=UTC),
            latest=day,
        )


def test_session_batch_matches_authoritative_single_day_across_template_change(session):
    from app.market_data.session_clock import SessionWindowBatch, session_windows_for_trading_day

    days = (date(2025, 1, 3), date(2025, 1, 6))
    session.add_all(TradingCalendar(exchange_code="DCE", trade_date=day, is_trading_day=True)
                    for day in (date(2025, 1, 2), *days))
    session.execute(update(TradingSession).values(effective_to=days[0]))
    session.add(TradingSession(exchange_code="DCE", instrument_symbol="jm",
        session_name="short_day", start_time=time(9), end_time=time(11),
        effective_from=days[1], is_active=True))
    session.commit()
    batch = SessionWindowBatch(session, exchange="DCE", symbol="jm", trading_days=days)
    for day in days:
        assert batch.windows(day) == session_windows_for_trading_day(
            session, exchange="DCE", symbol="jm", trading_day=day)
    assert batch.windows(days[0])[-1].end == datetime(2025, 1, 3, 7, tzinfo=UTC)
    assert batch.windows(days[1])[-1].end == datetime(2025, 1, 6, 3, tzinfo=UTC)


def test_strict_completed_days_does_not_load_future_mapped_session(session, tmp_path):
    from app.models import MainContractMap
    day = date(2025, 1, 3)
    future = date(2025, 1, 6)
    session.add_all([
        TradingCalendar(exchange_code='DCE', trade_date=day, is_trading_day=True),
        TradingCalendar(exchange_code='DCE', trade_date=future, is_trading_day=True),
        MainContractMap(symbol='jm',trade_date=future,rank=1,contract_code='JM2505'),
    ])
    session.execute(update(TradingSession).values(effective_to=day))
    session.commit()
    mds=MarketDataService(MarketCatalog(session,tmp_path),CanonicalMonthlyStore(tmp_path))
    assert mds.completed_trading_days(symbol='jm',start=datetime(2025,1,3,tzinfo=UTC),as_of=datetime(2025,1,3,7,tzinfo=UTC),latest=day,calendar_since=day)==(day,)


def _listing_market(session, tmp_path, symbol, *, night=False):
    listing = date(2025, 11, 27)
    session.add_all([
        Exchange(code="GFEX", name="GFEX"),
        Instrument(symbol=symbol, name=symbol.upper(), exchange_code="GFEX"),
        *[TradingCalendar(exchange_code="GFEX", trade_date=date(2025, 11, day),
                          is_trading_day=True) for day in (26, 27, 28)],
        TradingSession(exchange_code="GFEX", instrument_symbol=symbol,
                       session_name="day", start_time=time(9), end_time=time(15),
                       effective_from=listing, is_active=True),
    ])
    if night:
        session.add(TradingSession(
            exchange_code="GFEX", instrument_symbol=symbol, session_name="night",
            start_time=time(21), end_time=time(23), effective_from=listing, is_active=True,
        ))
    session.commit()
    return MarketDataService(MarketCatalog(session, tmp_path), CanonicalMonthlyStore(tmp_path))


@pytest.mark.parametrize("symbol", ["ps", "lc"])
def test_reference_listing_lower_bound_does_not_require_prelisting_session(session, tmp_path, symbol):
    from types import SimpleNamespace
    from app.market_data.subing_reference import SubingReferenceQuery, SubingReferenceService

    market = _listing_market(session, tmp_path, symbol)
    service = SubingReferenceService(
        market, coverage=SimpleNamespace(product_start=lambda _: date(2025, 11, 27)),
        active_products=(symbol,),
    )
    assert service._window(
        SubingReferenceQuery(symbol), datetime(2025, 11, 28, 2, tzinfo=UTC)
    ) == (date(2025, 11, 27), date(2025, 11, 27), datetime(2025, 11, 27, 7, tzinfo=UTC))


@pytest.mark.parametrize("symbol", ["ps", "lc"])
@pytest.mark.parametrize("fault,code", [
    (None, None),
    ("next_week_unopened", None),
    ("session", "TRADING_SESSION_MISSING"),
    ("calendar", "TRADING_CALENDAR_MISSING"),
    ("listing_closed", "TRADING_CALENDAR_MISSING"),
    ("cutoff_calendar", "TRADING_CALENDAR_MISSING"),
    ("map", "MAIN_CONTRACT_MAP_MISSING"),
    ("prelisting_map", "MAIN_CONTRACT_MAP_CONFLICT"),
    ("week", "MAPPED_CONTRACT_DATASET_MISSING"),
])
def test_weekly_actual_range_uses_verified_listing_boundary(session, tmp_path, monkeypatch, symbol, fault, code):
    from sqlalchemy import delete
    from app.market_data import market_data_service

    market = _listing_market(session, tmp_path, symbol)
    listing = date(2025, 11, 27)
    config = tmp_path / "data/universe/product_window_starts.csv"
    config.parent.mkdir(parents=True)
    config.write_text(f"product,window_start,note\n{symbol},{listing},exchange_listing_start\n")
    monkeypatch.setattr(market_data_service, "PROJECT_ROOT", tmp_path)
    week_end = date(2025, 11, 28)
    contract = f"{symbol.upper()}2606"
    session.add(Contract(
        contract_code=contract, instrument_symbol=symbol, exchange_code="GFEX",
        listed_date=listing, expired_date=date(2026, 6, 12), provider="rqdata",
    ))
    session.add_all(
        TradingCalendar(exchange_code="GFEX", trade_date=date(2025, 11, day), is_trading_day=False)
        for day in ((29,) if fault == "cutoff_calendar" else (29, 30))
    )
    if fault == "next_week_unopened":
        session.add(TradingCalendar(
            exchange_code="GFEX", trade_date=date(2025, 12, 1), is_trading_day=True,
        ))
    session.add_all(
        MainContractMap(symbol=symbol, trade_date=day, contract_code=contract)
        for day in (listing, week_end) if not (fault == "map" and day == listing)
    )
    if fault == "prelisting_map":
        session.add(MainContractMap(symbol=symbol, trade_date=listing - timedelta(days=1),
                                    contract_code=contract))
    if fault == "session":
        session.execute(update(TradingSession).where(
            TradingSession.instrument_symbol == symbol).values(effective_from=week_end))
    if fault == "calendar":
        session.execute(delete(TradingCalendar).where(
            TradingCalendar.exchange_code == "GFEX", TradingCalendar.trade_date == listing))
    if fault == "listing_closed":
        session.execute(update(TradingCalendar).where(
            TradingCalendar.exchange_code == "GFEX", TradingCalendar.trade_date == listing,
        ).values(is_trading_day=False))
    bar = _bar(28, 100, month=11)
    if fault != "week":
        _publish(market.catalog, market.store, DatasetKey("contract", symbol, contract, "1w"), (bar,))
    session.commit()

    start = datetime(2025, 11, 26, 8, tzinfo=UTC)
    end = (datetime(2025, 11, 30, 16, tzinfo=UTC) if fault == "next_week_unopened"
           else datetime(2025, 11, 28, 8, tzinfo=UTC))
    request = SeriesQuery("actual_dominant", symbol, "1w", start, end)
    if code is not None:
        with pytest.raises(MarketDataError, match=code):
            market.query(request)
        return

    result = market.query(request)
    assert result.bars == (bar,)
    assert result.request_identity["start"] == start.isoformat()
    assert result.request_identity["end"] == end.isoformat()
    assert result.resolved_contract_segments == (ResolvedContractSegment(contract, week_end, week_end),)


def test_session_lower_bound_keeps_first_trading_days_prior_natural_night(session, tmp_path):
    market = _listing_market(session, tmp_path, "ps", night=True)
    listing = date(2025, 11, 27)
    windows = market.catalog.session_windows_overlapping_window(
        "ps", datetime(2025, 11, 26, 13, 30, tzinfo=UTC),
        datetime(2025, 11, 26, 14, tzinfo=UTC), earliest=listing, latest=listing,
    )
    assert len(windows) == 1 and windows[0][0] == listing
    assert windows[0][1][0].start == datetime(2025, 11, 26, 13, tzinfo=UTC)
    assert market.completed_trading_days(
        symbol="ps", start=datetime(2025, 11, 26, 13, 30, tzinfo=UTC),
        as_of=datetime(2025, 11, 26, 14, tzinfo=UTC), latest=listing, calendar_since=listing,
    ) == ()  # The first trading day has not closed yet.


@pytest.mark.parametrize("fault,code", [
    ("session", "TRADING_SESSION_MISSING"),
    ("calendar", "TRADING_CALENDAR_MISSING"),
    ("night_anchor", "PREVIOUS_TRADING_DAY_MISSING"),
])
def test_listing_lower_bound_still_rejects_required_missing_facts(session, tmp_path, fault, code):
    from sqlalchemy import delete

    market = _listing_market(session, tmp_path, "lc", night=fault == "night_anchor")
    if fault == "session":
        session.execute(update(TradingSession).where(
            TradingSession.instrument_symbol == "lc").values(is_active=False))
    else:
        day = date(2025, 11, 26 if fault == "night_anchor" else 27)
        session.execute(delete(TradingCalendar).where(
            TradingCalendar.exchange_code == "GFEX", TradingCalendar.trade_date == day))
    session.commit()
    with pytest.raises(MarketDataError, match=code):
        market.completed_trading_days(
            symbol="lc", start=datetime(2025, 11, 26, 0, tzinfo=UTC),
            as_of=datetime(2025, 11, 28, 2, tzinfo=UTC), latest=date(2025, 11, 28),
            calendar_since=date(2025, 11, 27),
        )


@pytest.mark.parametrize("quality_days", [(), (3,), (2, 3)])
def test_recovery_daily_readback_uses_real_catalog_parquet_and_calendar(
    session, tmp_path, quality_days,
):
    from types import SimpleNamespace
    from scripts.newow_weekly_recovery import _post_commit_readback

    session.scalar(select(TradingSession)).is_active = False
    session.add(Contract(
        contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
        listed_date=date(2025, 1, 2), expired_date=date(2025, 9, 1), provider="rqdata",
    ))
    for day in (2, 3):
        session.add(TradingSession(
            exchange_code="DCE", instrument_symbol="jm", session_name="day",
            start_time=time(9), end_time=time(15), effective_from=date(2025, 1, day),
            effective_to=date(2025, 1, day), is_active=True, provider="rqdata",
        ))
        session.add(TradingCalendar(
            exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True,
        ))
    session.commit()
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    bars = tuple(_bar(day, 100) for day in (2, 3) if day not in quality_days)
    facts = tuple(PriceUnavailableFact(
        bar_end=_bar(day, 100).bar_end, trading_day=date(2025, 1, day),
        open=Decimal(0), high=Decimal(0), low=Decimal(0), close=Decimal(100),
        volume=Decimal(2), turnover=Decimal(200), open_interest=Decimal(10),
        request_sha256="a" * 64, response_sha256="b" * 64,
        observed_at=datetime(2026, 9, 15, tzinfo=UTC),
    ) for day in quality_days)
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(store.publish(PublishRequest(
        key, 2025, 1, bars, tuple(_bar(day, 100).bar_end for day in (2, 3)),
        price_unavailable=facts,
    )))
    session.commit()
    result = _post_commit_readback(SimpleNamespace(catalog=catalog, store=store), {
        "symbol": "jm", "contract": "JM2509", "frequency": "1d", "targets": [{
            "dataset": list(key.as_tuple()), "year": 2025, "month": 1,
            "expected_start": _bar(2, 100).bar_end.isoformat(),
            "expected_end": _bar(3, 100).bar_end.isoformat(), "expected_bar_count": 2,
        }],
    })
    partition = result["catalog_partitions"][0]
    assert partition["mds_endpoint_count"] == 2
    assert partition["mds_price_unavailable_count"] == len(quality_days)
    assert partition["physical_row_count"] == partition["mds_bar_count"] == 2 - len(quality_days)


@pytest.mark.parametrize("gap_days", [(3,), (4,), (2, 3, 4), ()])
def test_home_daily_quality_page_preserves_exact_endpoints(session, tmp_path, gap_days):
    market = _home_quality_market(session, tmp_path, gap_days=gap_days)
    bars, gaps = market.query_physical_daily_quality_as_of(
        symbol="jm", contract="JM2509", trading_day=date(2025, 1, 4), limit=3,
    )
    assert [bar.trading_day.day for bar in bars] == [d for d in (2, 3, 4) if d not in gap_days]
    assert [gap.trading_day.day for gap in gaps] == list(gap_days)
    if gap_days:
        with pytest.raises(MarketDataError, match="PRICE_UNAVAILABLE"):
            market.query_physical_bars_as_of(
                symbol="jm", contract="JM2509", frequency="1d",
                trading_day=date(2025, 1, 4), limit=3,
            )


def test_home_daily_quality_union_preserves_nonpositive_close_facts(session, tmp_path):
    market = _home_quality_market(
        session, tmp_path, nonpositive_days=(3,),
    )

    bars, gaps = market.query_physical_daily_quality_union_as_of(
        symbol="jm", contract="JM2509", trading_day=date(2025, 1, 4), limit=3,
    )

    assert [bar.trading_day.day for bar in bars] == [2, 4]
    assert [(gap.trading_day.day, gap.classification) for gap in gaps] == [
        (3, "NONPOSITIVE_CLOSE"),
    ]
    with pytest.raises(MarketDataError, match="SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED"):
        market.query_physical_daily_quality_as_of(
            symbol="jm", contract="JM2509", trading_day=date(2025, 1, 4), limit=3,
        )


@pytest.mark.parametrize("missing_day", [2, 3, 4])
def test_home_daily_quality_page_rejects_missing_prefix_interior_and_tail(
    session, tmp_path, missing_day,
):
    market = _home_quality_market(session, tmp_path, missing_day=missing_day)
    with pytest.raises(MarketDataError, match="DATASET_OR_PARTITION_MISSING"):
        market.query_physical_daily_quality_as_of(
            symbol="jm", contract="JM2509", trading_day=date(2025, 1, 4), limit=3,
        )


def test_home_daily_quality_page_bounds_quality_to_requested_window(session, tmp_path):
    market = _home_quality_market(session, tmp_path, gap_days=(2, 4))
    bars, gaps = market.query_physical_daily_quality_as_of(
        symbol="jm", contract="JM2509", trading_day=date(2025, 1, 3), limit=1,
    )
    assert [bar.trading_day.day for bar in bars] == [3]
    assert gaps == ()


@pytest.mark.parametrize("corruption", ["duplicate", "overlap", "wrong_day"])
def test_home_daily_quality_page_rejects_conflicting_identities(
    session, tmp_path, monkeypatch, corruption,
):
    from dataclasses import replace
    market = _home_quality_market(session, tmp_path, gap_days=(3,))
    original = market.read_physical_daily_quality
    def corrupt(*args, **kwargs):
        bars, gaps = original(*args, **kwargs)
        if corruption == "duplicate":
            bars = (*bars, bars[0])
        elif corruption == "overlap":
            bars = (bars[0], _bar(3, 100), bars[-1])
        else:
            bars = (replace(bars[0], trading_day=date(2025, 1, 1)), bars[-1])
        return bars, gaps
    monkeypatch.setattr(market, "read_physical_daily_quality", corrupt)
    with pytest.raises(MarketDataError, match="BAR_IDENTITY_CONFLICT"):
        market.query_physical_daily_quality_as_of(
            symbol="jm", contract="JM2509", trading_day=date(2025, 1, 4), limit=3,
        )


def _home_quality_market(
    session, tmp_path, *, gap_days=(), nonpositive_days=(), missing_day=None,
):
    session.scalar(select(TradingSession)).is_active = False
    session.add_all(TradingSession(
        exchange_code="DCE", instrument_symbol="jm", session_name="day",
        start_time=time(9), end_time=time(15),
        effective_from=date(2025, 1, day), effective_to=date(2025, 1, day),
        is_active=True, provider="rqdata",
    ) for day in (2, 3, 4))
    session.add(Contract(
        contract_code="JM2509", instrument_symbol="jm", exchange_code="DCE",
        listed_date=date(2025, 1, 2), expired_date=date(2025, 12, 1), provider="rqdata",
    ))
    session.add_all(TradingCalendar(
        exchange_code="DCE", trade_date=date(2025, 1, day), is_trading_day=True,
    ) for day in (2, 3, 4))
    bars = tuple(_bar(day, 100 + day) for day in (2, 3, 4)
                 if day not in gap_days and day not in nonpositive_days and day != missing_day)
    gaps = tuple(PriceUnavailableFact(
        _bar(day, 100).bar_end, date(2025, 1, day), Decimal(0), Decimal(0), Decimal(0),
        Decimal(100), Decimal(2), Decimal(200), Decimal(10),
        "a" * 64, "b" * 64, datetime(2026, 9, 15, tzinfo=UTC),
    ) for day in gap_days)
    nonpositive = tuple(NonpositiveCloseFact(
        _bar(day, 100).bar_end, date(2025, 1, day), Decimal("-1"), Decimal("-1"),
        Decimal("-1"), Decimal("-1"), Decimal(2), Decimal(0), Decimal(10),
        "c" * 64, "d" * 64, datetime(2026, 9, 15, tzinfo=UTC),
    ) for day in nonpositive_days)
    quality_facts = (*gaps, *nonpositive)
    key = DatasetKey("contract", "jm", "JM2509", "1d")
    store = CanonicalMonthlyStore(tmp_path)
    catalog = MarketCatalog(session, tmp_path)
    catalog.register_partition(store.publish(PublishRequest(
        key, 2025, 1, bars,
        tuple(sorted([bar.bar_end for bar in bars] + [gap.bar_end for gap in quality_facts])),
        price_unavailable=quality_facts,
    )))
    session.commit()
    return MarketDataService(catalog, store)


@pytest.mark.parametrize("quality_kind", ["gap_days", "nonpositive_days"])
def test_actual_daily_range_checks_quality_only_for_requested_rank1_endpoints(
    session, tmp_path, quality_kind,
):
    market = _home_quality_market(session, tmp_path, **{quality_kind: (2, 3)})
    session.add(Contract(
        contract_code="JM2505", instrument_symbol="jm", exchange_code="DCE",
        listed_date=date(2025, 1, 2), expired_date=date(2025, 5, 1), provider="rqdata",
    ))
    second = DatasetKey("contract", "jm", "JM2505", "1d")
    _publish(market.catalog, market.store, second, (_bar(3, 203),))
    market.catalog.upsert_main_contracts(tuple(
        ("jm", date(2025, 1, day), contract)
        for day, contract in ((2, "JM2509"), (3, "JM2505"), (4, "JM2509"))
    ))
    session.commit()

    request = SeriesQuery(
        "actual_dominant", "jm", "1d", datetime(2025, 1, 3, 1, tzinfo=UTC),
        _bar(4, 104).bar_end,
    )
    result = market.query(request)
    assert result.bars == (_bar(3, 203), _bar(4, 104))
    assert [part.contract for part in result.resolved_contract_segments] == ["JM2505", "JM2509"]

    with pytest.raises(MarketDataError, match="PRICE_UNAVAILABLE"):
        market.query(replace(request, start=datetime(2025, 1, 2, 1, tzinfo=UTC)))

    market.catalog.upsert_main_contracts((("jm", date(2025, 1, 3), "JM2509"),))
    with pytest.raises(MarketDataError, match="PRICE_UNAVAILABLE"):
        market.query(request)

    market.catalog.upsert_main_contracts((("jm", date(2025, 1, 3), "JM2505"),))
    quality_partition = session.scalar(select(MarketPartition).where(
        MarketPartition.source_quality_sha256.is_not(None),
    ))
    quality_partition.source_quality_sha256 = "e" * 64
    session.flush()
    with pytest.raises(MarketDataError, match="PARTITION_INTEGRITY_INVALID"):
        market.query(request)


def test_weekly_identity_conflict_is_not_classified_as_missing_history(session, tmp_path):
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    session.add_all(TradingCalendar(
        exchange_code='DCE', trade_date=date(2025, 1, day), is_trading_day=day < 4,
    ) for day in range(1, 6))
    market = MarketDataService(catalog, store)
    with pytest.raises(MarketDataError) as caught:
        market._validate_actual_endpoints(
            'jm', BarFrequency.W1,
            {date(2025, 1, 2): 'JM2509', date(2025, 1, 3): 'JM2509'},
            (_bar(2, 100),), datetime(2025, 1, 1, tzinfo=UTC),
            datetime(2025, 1, 3, 7, tzinfo=UTC), missing_code='DATASET_OR_PARTITION_MISSING',
        )
    assert caught.value.code == 'DATASET_OR_PARTITION_MISSING'
    assert caught.value.reason == 'REPLAY_ENDPOINTS_EXTRA'



def test_exact_first_partition_bar_is_inclusive_without_changing_strict_prefix(session, tmp_path):
    _add_page_contract(session)
    session.add(TradingCalendar(exchange_code="DCE",trade_date=date(2025,1,2),is_trading_day=True))
    session.commit()
    catalog = MarketCatalog(session,tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    key = DatasetKey("contract","jm","JM2509","60m")
    first = _bar(2,100,hour=2)
    _publish(catalog,store,key,(first,))
    # Canonical coverage begins at Bar open, so strict partition lookup correctly
    # includes a partition whose first completed endpoint equals the cursor.
    assert len(catalog.partitions_before(key,first.bar_end)) == 1
    service = MarketDataService(catalog,store)
    proof = service.contract_source_evidence(symbol="jm",contract="JM2509",frequency=BarFrequency.H1,before=first.bar_end)
    assert len(proof['partitions']) == 1
    result = service.query_page_inclusive(SeriesPageQuery("contract","jm","60m",limit=1,
        contract="JM2509",before=first.bar_end))
    assert result.bars == (first,)
    with pytest.raises(MarketDataError,match="QUERY_WINDOW_EMPTY"):
        service.query_page(SeriesPageQuery("contract","jm","60m",limit=1,contract="JM2509",before=first.bar_end))


def test_completed_day_windows_preserve_exact_close_and_prefix(session, tmp_path):
    days = (date(2025, 1, 2), date(2025, 1, 3), date(2025, 1, 6))
    session.add_all(TradingCalendar(exchange_code="DCE", trade_date=day, is_trading_day=True)
                    for day in days)
    session.commit()
    market = MarketDataService(MarketCatalog(session, tmp_path), CanonicalMonthlyStore(tmp_path))
    start = datetime(2025, 1, 1, 0, tzinfo=UTC)
    before_close = datetime(2025, 1, 3, 6, 59, tzinfo=UTC)
    exact_close = datetime(2025, 1, 3, 7, 0, tzinfo=UTC)
    later = datetime(2025, 1, 6, 7, 0, tzinfo=UTC)
    prefix = market.completed_trading_day_windows(symbol="jm", start=start, as_of=before_close,
                                                  latest=days[-1])
    exact = market.completed_trading_day_windows(symbol="jm", start=start, as_of=exact_close,
                                                 latest=days[-1])
    complete = market.completed_trading_day_windows(symbol="jm", start=start, as_of=later,
                                                    latest=days[-1])
    assert tuple(day for day, _ in prefix) == days[:1]
    assert tuple(day for day, _ in exact) == days[:2]
    assert complete[:1] == prefix
    assert complete[:2] == exact
    assert tuple(day for day, _ in complete) == market.completed_trading_days(
        symbol="jm", start=start, as_of=later, latest=days[-1],
    )
    assert all(max(window.end for window in windows) <= exact_close for _, windows in exact)


def test_weekly_replay_snapshot_cache_is_exact_bounded_and_never_caches_failure(monkeypatch):
    market = MarketDataService(object(), object())
    calls = []
    output = ((), ())
    def read(**kwargs):
        calls.append(kwargs)
        if kwargs['contract'] == 'FAIL':
            raise MarketDataError('PARTITION_INTEGRITY_INVALID')
        return output
    monkeypatch.setattr(market, '_query_contract_weekly_replay_quality', read)
    args = dict(symbol='jm', contract='JM2505', through=date(2025, 1, 10),
                cutoff=datetime(2025, 1, 10, 7, tzinfo=UTC))
    market.query_contract_weekly_replay_quality(**args)
    market.query_contract_weekly_replay_quality(**args)
    assert len(calls) == 2  # Every ordinary API read still validates storage.
    market.replay_coverage = object()  # Audit-local immutable snapshot opt-in.
    market.query_contract_weekly_replay_quality(**args)
    market.query_contract_weekly_replay_quality(**args)
    assert len(calls) == 3
    market.query_contract_weekly_replay_quality(**args, since=date(2025, 1, 6))
    assert len(calls) == 4
    market.query_contract_weekly_replay_quality(**args, classification_version='other')
    assert len(calls) == 5
    market.query_contract_weekly_replay_quality(**{**args, 'symbol': 'sc'})
    market.query_contract_weekly_replay_quality(**args)
    assert len(calls) == 7  # Product change releases the earlier physical prefix.
    for _ in range(2):
        with pytest.raises(MarketDataError):
            market.query_contract_weekly_replay_quality(**{**args, 'contract': 'FAIL'})
    assert len(calls) == 9


def test_daily_snapshot_cache_keeps_quality_union_and_window_distinct(monkeypatch):
    market = MarketDataService(object(), object())
    calls = []
    def read(**kwargs):
        calls.append(kwargs)
        if kwargs['contract'] == 'FAIL':
            raise MarketDataError('CONTRACT_REPLAY_COVERAGE_UNAVAILABLE', reason='REPLAY_PREFIX_MISSING')
        return (), ()
    monkeypatch.setattr(market, '_read_contract_replay_quality_union', read)
    args = dict(symbol='jm', contract='JM2505', through=date(2025, 1, 10),
                cutoff=datetime(2025, 1, 10, 7, tzinfo=UTC))
    for _ in range(2):
        market.query_contract_replay_quality_union(**args)
    assert len(calls) == 2
    market.replay_coverage = object()
    for _ in range(2):
        market.query_contract_replay_quality_union(**args)
    assert len(calls) == 3
    market.query_contract_replay_quality(**args)
    market.query_contract_replay_quality_union(**args, since=date(2025, 1, 6))
    assert len(calls) == 5
    for _ in range(2):
        with pytest.raises(MarketDataError):
            market.query_contract_replay_quality_union(**{**args, 'contract': 'FAIL'})
    assert len(calls) == 7


def test_market_session_batch_matches_day_authority_and_does_not_survive_updates(session, tmp_path):
    market = _listing_market(session, tmp_path, 'ps')
    start = datetime(2025, 11, 27, 1, tzinfo=UTC)
    end = datetime(2025, 11, 28, 7, tzinfo=UTC)
    values = market.session_windows_overlapping_window(symbol='ps', start=start, end=end)
    assert tuple(day for day, _ in values) == market.trading_days_overlapping_window(symbol='ps', start=start, end=end)
    assert all(windows == market.session_windows(symbol='ps', trading_day=day) for day, windows in values)
    session.execute(update(TradingSession).where(TradingSession.instrument_symbol == 'ps').values(end_time=time(14)))
    session.commit()
    changed = market.session_windows_overlapping_window(symbol='ps', start=start, end=end)
    assert changed != values
    assert all(windows[-1].end.hour == 6 for _, windows in changed)


def test_actual_day_asof_reads_complete_night_without_requiring_future_day(session,tmp_path):
    session.scalar(select(TradingSession)).end_time=time(9,5)
    session.add_all([
        TradingCalendar(exchange_code='DCE',trade_date=date(2025,1,3),is_trading_day=True),
        TradingCalendar(exchange_code='DCE',trade_date=date(2025,1,6),is_trading_day=True),
        TradingSession(exchange_code='DCE',instrument_symbol='jm',session_name='night',
            start_time=time(21),end_time=time(21,5),effective_from=date(2025,1,6),is_active=True),
    ])
    catalog=MarketCatalog(session,tmp_path)
    store=CanonicalMonthlyStore(tmp_path)
    catalog.upsert_main_contracts((('jm',date(2025,1,6),'JM2509'),))
    bars=tuple(replace(_bar(6,100),bar_end=datetime(2025,1,3,13,m,tzinfo=UTC)) for m in range(1,6))
    _publish(catalog,store,DatasetKey('contract','jm','JM2509','1m'),bars)
    session.commit()
    market=MarketDataService(catalog,store)
    cutoff=bars[-1].bar_end
    result=market.query_actual_dominant_trading_days(ActualDominantTradingDayQuery(
        'jm','1m',date(2025,1,6),date(2025,1,6),as_of=cutoff))
    assert result.bars==bars and result.request_identity['end']==cutoff.isoformat()
    assert result.requested_trading_day_window==(date(2025,1,6),date(2025,1,6))
    with pytest.raises(MarketDataError,match='MAPPED_CONTRACT_DATASET_MISSING'):
        market.query_actual_dominant_trading_days(ActualDominantTradingDayQuery(
            'jm','1m',date(2025,1,6),date(2025,1,6)))
    # A genuinely missing completed minute still fails within the cutoff.
    _publish(catalog,store,DatasetKey('contract','jm','JM2509','1m'),(bars[0],*bars[2:]))
    session.commit()
    with pytest.raises(MarketDataError,match='MAPPED_CONTRACT_DATASET_MISSING'):
        market.query_actual_dominant_trading_days(ActualDominantTradingDayQuery(
            'jm','1m',date(2025,1,6),date(2025,1,6),as_of=cutoff))


@pytest.mark.parametrize('frequency,cutoff', [('1d',datetime(2025,1,6,7,tzinfo=UTC)),('1m',datetime(2025,1,6,7))])
def test_actual_day_asof_rejects_nonintraday_or_naive_cutoff(frequency,cutoff):
    with pytest.raises(ValueError):
        ActualDominantTradingDayQuery('jm',frequency,date(2025,1,6),date(2025,1,6),as_of=cutoff)


def test_physical_contract_directory_requires_matching_registered_months_and_price_coverage(session, tmp_path):
    catalog = MarketCatalog(session, tmp_path)
    store = CanonicalMonthlyStore(tmp_path)
    service = MarketDataService(catalog, store)
    for month, provider, publish in [("JM2505", "rqdata", True), ("JM2509", "rqdata", True),
                                      ("JM2601", "other", True), ("JM2605", "rqdata", False)]:
        session.add(Contract(contract_code=month, instrument_symbol="jm", exchange_code="DCE",
                             listed_date=date(2025, 1, 1), expired_date=date(2026, 10, 1), provider=provider))
        if publish:
            key = DatasetKey("contract", "jm", month, "1d")
            _publish(catalog, store, key, (_bar(2, 100), _bar(3, 103)))
    session.flush()
    assert service.list_physical_contracts("jm") == {"JM2509": ["1d"], "JM2505": ["1d"]}

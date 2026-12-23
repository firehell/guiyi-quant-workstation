"""RQData bars/metadata adapter and lazy provider client."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import (
    MAX_EMAX,
    MIN_EMIN,
    ROUND_DOWN,
    Context,
    Decimal,
    InvalidOperation,
    localcontext,
)
import hashlib
import json
import logging
import os
import re
from typing import Any, Protocol

import pandas as pd  # type: ignore[import-untyped]
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.env import PROJECT_ROOT, load_project_env
from app.market_data.catalog import CatalogError, MarketCatalog
from app.market_data.coverage_source import (
    _calendar_context_start,
    _iso_week_end,
    _product_trading_days,
)
from app.market_data.domain import (
    BarFrequency,
    CanonicalBar,
    DatasetKey,
    DatasetKind,
    sum_decimal_exact,
)
from app.market_data.errors import InfrastructureError
from app.market_data.historical_data_manager import BarBatch, BarFetchRequest
from app.market_data.metadata import (
    MetadataSnapshot,
    calendar_night_fact,
    calendar_session_index,
)
from app.market_data.session_clock import SHANGHAI
from app.market_data.source_quality import PriceUnavailableFact
from app.market_data.approved_ohlc_correction import correct_approved_minute_row
from app.market_data.approved_turnover import approved_minute
from app.models import Instrument, MainContractMap, TradingCalendar


_SESSION = re.compile(r"(?P<start>\d{1,2}:\d{2})\s*[-~]\s*(?P<end>\d{1,2}:\d{2})")
WEEKLY_AGGREGATION_VERSION = "exchange-daily-no-trade-v2"
RQDATA_TURNOVER_NORMALIZATION_VERSION = "rqdata-turnover-truncate-18-v1"

RQDATA_PROVIDER_SETTINGS = frozenset(
    {
        "RQDATAC2_CONF",
        "RQDATAC_CONF",
        "RQDATA_LICENSE_KEY",
        "RQDATA_USERNAME",
        "RQDATA_PASSWORD",
        "RQDATA_ADDR",
    }
)


@dataclass(frozen=True, slots=True)
class ExchangeDailySourceRequest:
    contract: str
    start: date
    end: date
    expected_dates: tuple[date, ...]


class ExchangeDailySourceObserver(Protocol):
    """Optional audit seam around one physical exchange-daily provider call."""

    def before_request(self, request: ExchangeDailySourceRequest) -> None: ...

    def after_response(
        self,
        request: ExchangeDailySourceRequest,
        response: tuple[dict[str, Any], ...],
    ) -> None: ...


def _bar_fetch_order_key(
    request: BarFetchRequest,
    original_index: int,
) -> tuple[int, int]:
    """Keep source preflight and execution on the same W1-first cache order."""
    priority = (
        0
        if request.key.frequency is BarFrequency.W1
        else 1
        if request.key.frequency is BarFrequency.D1
        else 2
    )
    return priority, original_index


def runtime_provider_settings(
    settings: Mapping[str, str],
    *,
    required: bool = False,
) -> dict[str, str]:
    """Copy the supported provider settings without returning/logging an identity."""

    result = {
        key: value
        for key, value in settings.items()
        if key in RQDATA_PROVIDER_SETTINGS and value
    }
    configured = bool(
        result.get("RQDATAC2_CONF")
        or result.get("RQDATAC_CONF")
        or result.get("RQDATA_LICENSE_KEY")
        or (
            result.get("RQDATA_USERNAME")
            and result.get("RQDATA_PASSWORD")
        )
    )
    if required and not configured:
        raise ValueError("RQDATA_CREDENTIALS_MISSING")
    return result


class RQDataMarketAdapter:
    """固定 RQData 适配器：bars 拉取与 metadata snapshot（实现 BarSource / MetadataPort）。"""

    def __init__(
        self,
        *,
        session: Session,
        client: Any | None = None,
        provider_settings: Mapping[str, str] | None = None,
        source_observer: ExchangeDailySourceObserver | None = None,
    ) -> None:
        self.session = session
        self.catalog = MarketCatalog(session, PROJECT_ROOT)
        self._client = client
        self._source_observer = source_observer
        self._provider_settings = (
            runtime_provider_settings(provider_settings, required=True)
            if provider_settings is not None
            else None
        )

    def exchange_daily_source_requests(
        self,
        requests: tuple[BarFetchRequest, ...],
    ) -> tuple[ExchangeDailySourceRequest, ...]:
        """Describe native exchange-daily bounds without constructing a client."""
        if not requests:
            raise InfrastructureError("PROVIDER_WINDOW_EMPTY")
        result: list[ExchangeDailySourceRequest] = []
        covered: set[tuple[str, date]] = set()
        order = sorted(
            range(len(requests)),
            key=lambda index: _bar_fetch_order_key(requests[index], index),
        )
        for index in order:
            item = requests[index]
            if not item.expected:
                raise InfrastructureError("PROVIDER_WINDOW_EMPTY")
            if item.key.frequency is BarFrequency.W1:
                days = self._weekly_source_trading_days(item.key, item.expected)
            elif item.key.frequency is BarFrequency.D1:
                days = tuple(
                    value.astimezone(SHANGHAI).date() for value in item.expected
                )
            else:
                continue
            requested: dict[str, list[date]] = {}
            for trading_day, contract in self._contracts_by_day(item.key, days).items():
                if (contract, trading_day) not in covered:
                    requested.setdefault(contract, []).append(trading_day)
            for contract, contract_days in requested.items():
                result.append(ExchangeDailySourceRequest(
                    contract=contract,
                    start=min(contract_days),
                    end=max(contract_days),
                    expected_dates=tuple(sorted(contract_days)),
                ))
                covered.update((contract, trading_day) for trading_day in contract_days)
        return tuple(result)

    def matches_provider_settings(self, settings: Mapping[str, str]) -> bool:
        """Compare the private pinned configuration without exposing its values."""

        return self._provider_settings == runtime_provider_settings(
            settings,
            required=True,
        )

    @property
    def client(self) -> Any:
        """仅在 apply 路径首次需要行情时初始化 rqdatac，dry-run 不触网。"""
        if self._client is None:
            self._client = (
                RQDataClient()
                if self._provider_settings is None
                else RQDataClient(settings=self._provider_settings)
            )
        return self._client

    def fetch_many(
        self,
        requests: tuple[BarFetchRequest, ...],
    ) -> tuple[BarBatch, ...]:
        """同批日/周请求复用按真实合约和交易日索引的临时日行情快照。"""
        if not requests:
            raise InfrastructureError("PROVIDER_WINDOW_EMPTY")
        cache: dict[tuple[str, date], dict[str, Any]] = {}
        source_proof: dict[tuple[str, date], tuple[str, str, datetime]] = {}
        batches: dict[int, BarBatch] = {}
        order = sorted(
            range(len(requests)),
            key=lambda index: _bar_fetch_order_key(requests[index], index),
        )
        for index in order:
            request = requests[index]
            key = request.key
            expected = request.expected
            if not expected:
                raise InfrastructureError("PROVIDER_WINDOW_EMPTY")
            if key.frequency is BarFrequency.D1:
                daily = self._daily_bars(
                    key, expected, cache=cache, source_proof=source_proof
                )
                batches[index] = BarBatch(
                    daily.bars, daily.price_unavailable, key, expected
                )
                continue
            elif key.frequency is BarFrequency.W1:
                bars = self._weekly_bars(key, expected, cache=cache, source_proof=source_proof)
            else:
                bars = self._minute_bars(key, expected, request.expected_trading_days)
            batches[index] = BarBatch(bars, source_key=key, requested_ends=expected)
        return tuple(batches[index] for index in range(len(requests)))

    def _minute_bars(
        self,
        key: DatasetKey,
        expected: tuple[datetime, ...],
        expected_trading_days: tuple[date, ...] | None,
    ) -> tuple[CanonicalBar, ...]:
        """1m 保持 get_price；期货日/周线另走交易所日行情。"""
        order_book_id = (
            f"{key.symbol.upper()}88"
            if key.kind is DatasetKind.CONTINUOUS
            else key.series_or_contract
        )
        if expected_trading_days is None:
            raise InfrastructureError("PROVIDER_TRADING_DAY_MISSING")
        if len(expected_trading_days) != len(expected):
            raise InfrastructureError("PROVIDER_TRADING_DAY_INVALID")
        expected_by_end = dict(zip(expected, expected_trading_days, strict=True))
        if len(expected_by_end) != len(expected):
            raise InfrastructureError("PROVIDER_WINDOW_INVALID")
        try:
            rows = _records(
                self.client.price(
                    order_book_id,
                    min(expected_trading_days),
                    max(expected_trading_days),
                    key.frequency.value,
                )
            )
        except Exception as exc:  # noqa: BLE001 - normalize provider boundary
            if _is_rqdata_quota_error(exc):
                raise InfrastructureError("PROVIDER_QUOTA_EXHAUSTED") from exc
            raise
        bars: list[CanonicalBar] = []
        seen: set[datetime] = set()
        first_day, last_day = min(expected_trading_days), max(expected_trading_days)
        for row in rows:
            if row.get("order_book_id") != order_book_id:
                raise InfrastructureError("RQDATA_SOURCE_CONTRACT_MISMATCH")
            bar_end = _row_datetime(row)
            trading_day = _row_date(row)
            if not first_day <= trading_day <= last_day:
                raise InfrastructureError("RQDATA_SOURCE_TRADING_DAY_MISMATCH")
            if bar_end in seen:
                raise InfrastructureError("RQDATA_SOURCE_BAR_DUPLICATE")
            seen.add(bar_end)
            if bar_end in expected_by_end:
                if trading_day != expected_by_end[bar_end]:
                    raise InfrastructureError("RQDATA_SOURCE_TRADING_DAY_MISMATCH")
                corrected_row = correct_approved_minute_row(row, key, bar_end, trading_day)
                corrected_row = approved_minute(corrected_row, key, bar_end, trading_day)
                bars.append(_canonical_bar(corrected_row, bar_end, trading_day))
        return tuple(sorted(bars, key=lambda item: item.bar_end))

    def _daily_bars(
        self,
        key: DatasetKey,
        expected: tuple[datetime, ...],
        *,
        cache: dict[tuple[str, date], dict[str, Any]] | None = None,
        source_proof: dict[tuple[str, date], tuple[str, str, datetime]] | None = None,
    ) -> BarBatch:
        """期货日线取交易所日行情；continuous 按交易日 rank1 合约拼接。"""
        expected_by_day = {
            value.astimezone(SHANGHAI).date(): value for value in expected
        }
        proofs = source_proof if source_proof is not None else {}
        rows = self._exchange_daily_rows(
            key, tuple(expected_by_day), cache=cache, source_proof=proofs,
            allow_price_unavailable=key.kind is DatasetKind.CONTRACT,
        )
        bars: list[CanonicalBar] = []
        exceptions: list[PriceUnavailableFact] = []
        contracts = self._contracts_by_day(key, tuple(expected_by_day))
        limits = {}
        if key.kind is DatasetKind.CONTRACT:
            read_limits = getattr(self.client, "daily_price_limits", None)
            if callable(read_limits):
                try:
                    limits = read_limits(key.series_or_contract, tuple(expected_by_day))
                except Exception as exc:
                    # Display-only enrichment must not block valid exchange OHLCV.
                    logging.getLogger(__name__).warning("RQDATA_DAILY_LIMITS_UNAVAILABLE %s", type(exc).__name__)
        for trading_day, row in sorted(rows.items()):
            if trading_day not in expected_by_day:
                continue
            if classify_exchange_daily_price_unavailable(row):
                proof = proofs.get((contracts[trading_day], trading_day))
                if proof is None:
                    raise InfrastructureError("RQDATA_SOURCE_PROOF_MISSING")
                exceptions.append(PriceUnavailableFact(
                    bar_end=expected_by_day[trading_day], trading_day=trading_day,
                    open=_decimal(row, "open"), high=_decimal(row, "high"),
                    low=_decimal(row, "low"), close=_decimal(row, "close"),
                    volume=_decimal(row, "volume"),
                    turnover=_decimal(row, "turnover") if "turnover" in row else
                    _decimal(row, "total_turnover") if "total_turnover" in row else _decimal(row, "amount"),
                    open_interest=_optional_decimal(_row_value(row, "open_interest", "open_oi", "close_oi", required=False)),
                    request_sha256=proof[0], response_sha256=proof[1], observed_at=proof[2],
                ))
            else:
                bar = _canonical_bar(row, expected_by_day[trading_day], trading_day)
                pair = limits.get(trading_day)
                bars.append(replace(bar, limit_up=pair[0], limit_down=pair[1]) if pair else bar)
        return BarBatch(tuple(bars), tuple(exceptions))

    def _weekly_bars(
        self,
        key: DatasetKey,
        expected: tuple[datetime, ...],
        *,
        cache: dict[tuple[str, date], dict[str, Any]] | None = None,
        source_proof: dict[tuple[str, date], tuple[str, str, datetime]] | None = None,
    ) -> tuple[CanonicalBar, ...]:
        """期货周线仅由同一交易所日行情在完整 ISO 周内聚合。"""
        expected_by_week = {
            _iso_week(value.astimezone(SHANGHAI).date()): value for value in expected
        }
        source_days = self._weekly_source_trading_days(key, expected)
        rows = self._exchange_daily_rows(
            key, source_days, cache=cache, source_proof=source_proof
        )
        if any(classify_exchange_daily_price_unavailable(row) for row in rows.values()):
            raise InfrastructureError("RQDATA_ZERO_OHL_INVALID")
        required_by_week: dict[tuple[int, int], set[date]] = {}
        for trading_day in source_days:
            iso = _iso_week(trading_day)
            if iso in expected_by_week:
                required_by_week.setdefault(iso, set()).add(trading_day)
        grouped: dict[tuple[int, int], list[tuple[date, dict[str, Any]]]] = {}
        for trading_day, row in rows.items():
            iso = _iso_week(trading_day)
            if iso in expected_by_week:
                grouped.setdefault(iso, []).append((trading_day, row))
        return tuple(
            _aggregate_daily_rows(tuple(sorted(rows)), bar_end=expected_by_week[iso])
            for iso, rows in sorted(grouped.items())
            if {trading_day for trading_day, _ in rows} == required_by_week[iso]
        )

    def _weekly_source_trading_days(
        self,
        key: DatasetKey,
        expected: tuple[datetime, ...],
    ) -> tuple[date, ...]:
        """Resolve complete ISO-week source days through the shared Calendar path."""
        if not expected:
            raise InfrastructureError("PROVIDER_WINDOW_EMPTY")
        mondays = tuple(
            _iso_monday(value.astimezone(SHANGHAI).date()) for value in expected
        )
        target_weeks = {_iso_week(value.astimezone(SHANGHAI).date()) for value in expected}
        return tuple(day for day in self._source_trading_days(
            key,
            min(mondays),
            max(mondays) + timedelta(days=6),
        ) if _iso_week(day) in target_weeks)

    def _exchange_daily_rows(
        self,
        key: DatasetKey,
        days: tuple[date, ...],
        *,
        cache: dict[tuple[str, date], dict[str, Any]] | None = None,
        source_proof: dict[tuple[str, date], tuple[str, str, datetime]] | None = None,
        allow_price_unavailable: bool = False,
    ) -> dict[date, dict[str, Any]]:
        """按真实合约分组读取交易所日线；每个交易日只接受一行。"""
        active_cache = cache if cache is not None else {}
        contracts_by_day = self._contracts_by_day(key, days)
        requested: dict[str, list[date]] = {}
        for trading_day, contract in contracts_by_day.items():
            requested.setdefault(contract, []).append(trading_day)
        result: dict[date, dict[str, Any]] = {}
        for contract, contract_days in requested.items():
            missing_days = tuple(
                trading_day
                for trading_day in contract_days
                if (contract, trading_day) not in active_cache
            )
            if missing_days:
                source_request = ExchangeDailySourceRequest(
                    contract=contract,
                    start=min(missing_days),
                    end=max(missing_days),
                    expected_dates=tuple(sorted(missing_days)),
                )
                if self._source_observer is not None:
                    self._source_observer.before_request(source_request)
                try:
                    rows = _records(
                        self.client.exchange_daily(
                            contract, source_request.start, source_request.end
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - normalize provider boundary
                    if _is_rqdata_quota_error(exc):
                        raise InfrastructureError("PROVIDER_QUOTA_EXHAUSTED") from exc
                    raise
                if self._source_observer is not None:
                    self._source_observer.after_response(source_request, rows)
                observed_at = datetime.now(UTC)
                request_sha = hashlib.sha256(json.dumps({
                    "contract": contract,
                    "start": source_request.start.isoformat(),
                    "end": source_request.end.isoformat(),
                    "expected_dates": tuple(day.isoformat() for day in source_request.expected_dates),
                }, sort_keys=True).encode()).hexdigest()
                response_sha = hashlib.sha256(json.dumps(
                    rows, sort_keys=True, default=str, separators=(",", ":")
                ).encode()).hexdigest()
                allowed = set(missing_days)
                seen: set[date] = set()
                for row in rows:
                    if row.get("order_book_id") != contract:
                        raise InfrastructureError("RQDATA_SOURCE_CONTRACT_MISMATCH")
                    trading_day = _row_date(row)
                    if trading_day in seen:
                        raise InfrastructureError("RQDATA_EXCHANGE_DAILY_DUPLICATE")
                    seen.add(trading_day)
                    if not source_request.start <= trading_day <= source_request.end:
                        raise InfrastructureError("RQDATA_SOURCE_TRADING_DAY_MISMATCH")
                    if trading_day not in allowed:
                        continue
                    active_cache[(contract, trading_day)] = (
                        row if allow_price_unavailable and classify_exchange_daily_price_unavailable(row)
                        else _normalize_exchange_daily_zero_volume_row(row)
                    )
                    if source_proof is not None:
                        source_proof[(contract, trading_day)] = (
                            request_sha, response_sha, observed_at
                        )
            for trading_day in contract_days:
                cached_row = active_cache.get((contract, trading_day))
                if cached_row is None:
                    continue
                if not allow_price_unavailable and classify_exchange_daily_price_unavailable(cached_row):
                    raise InfrastructureError("RQDATA_ZERO_OHL_INVALID")
                if trading_day in result:
                    raise InfrastructureError("RQDATA_EXCHANGE_DAILY_DUPLICATE")
                result[trading_day] = cached_row
        return result

    def _contracts_by_day(
        self, key: DatasetKey, days: tuple[date, ...]
    ) -> dict[date, str]:
        """continuous 使用已同步的 rank1 映射，contract 保持物理身份。"""
        normalized = tuple(sorted(dict.fromkeys(days)))
        if key.kind is DatasetKind.CONTRACT:
            return {trading_day: key.series_or_contract for trading_day in normalized}
        mapped = {
            item.trade_date: item.contract_code
            for item in self.session.scalars(
                select(MainContractMap).where(
                    MainContractMap.symbol == key.symbol,
                    MainContractMap.trade_date.in_(normalized),
                )
            )
        }
        if any(day not in mapped for day in normalized):
            raise InfrastructureError("MAIN_CONTRACT_MAP_MISSING")
        return mapped

    def _source_trading_days(
        self, key: DatasetKey, start: date, end: date
    ) -> tuple[date, ...]:
        """周线聚合的交易日集合，真实合约仅纳入挂牌且未到期区间。"""
        try:
            fact = (
                self.catalog.contract_fact(key.symbol, key.series_or_contract)
                if key.kind is DatasetKind.CONTRACT
                else None
            )
            exchange = (
                fact.exchange
                if fact is not None
                else self.catalog.exchange_for_symbol(key.symbol)
            )
        except CatalogError as exc:
            raise InfrastructureError(exc.code) from exc
        statement = select(TradingCalendar.trade_date).where(
            TradingCalendar.exchange_code == exchange,
            TradingCalendar.trade_date >= start,
            TradingCalendar.trade_date <= end,
            TradingCalendar.is_trading_day.is_(True),
        )
        days = tuple(self.session.scalars(statement.order_by(TradingCalendar.trade_date)))
        if fact is not None:
            return tuple(
                day
                for day in days
                if fact.listed_date <= day < fact.expired_date
            )
        return days

    def fetch_metadata(
        self,
        products: tuple[str, ...],
        through: date,
        starts: Mapping[str, date],
    ) -> MetadataSnapshot:
        """规划 metadata 拉取起点：兼顾映射缺口与近端刷新窗口，再调 RQData snapshot。"""
        requested_starts: dict[str, date] = {}
        for symbol in products:
            floor = starts[symbol]
            current = self.session.scalar(
                select(func.max(MainContractMap.trade_date)).where(
                    MainContractMap.symbol == symbol
                )
            )
            # 默认从最近映射日前 14 天刷新，映射缺口则前推到首个缺失日。
            refresh_start = (
                max(floor, current - timedelta(days=14)) if current else floor
            )
            exchange = self.session.scalar(
                select(Instrument.exchange_code).where(Instrument.symbol == symbol)
            )
            if exchange is not None:
                first_map_day = self.session.scalar(
                    select(func.min(MainContractMap.trade_date)).where(
                        MainContractMap.symbol == symbol,
                        MainContractMap.trade_date >= floor,
                        MainContractMap.trade_date <= through,
                    )
                )
                map_floor = first_map_day or floor
                # Return this requested lower bound in main_contract_starts.
                # MetadataSynchronizer proves complete coverage of that window
                # before replacing Sessions and preserves facts outside it,
                # including contract warm-up history before the active floor.
                refresh_start = map_floor
                calendar_days = _product_trading_days(
                    self.session,
                    symbol,
                    exchange,
                    map_floor,
                    through,
                )
                mapped_days = set(
                    self.session.scalars(
                        select(MainContractMap.trade_date).where(
                            MainContractMap.symbol == symbol,
                            MainContractMap.trade_date >= map_floor,
                            MainContractMap.trade_date <= through,
                        )
                    )
                )
                missing_map = next(
                    (day for day in calendar_days if day not in mapped_days), None
                )
                if missing_map is not None:
                    refresh_start = min(refresh_start, missing_map)
            requested_starts[symbol] = refresh_start
        return self.client.metadata_snapshot(products, through, requested_starts)

    def fetch_current_day_metadata(
        self,
        products: tuple[str, ...],
        trading_day: date,
    ) -> MetadataSnapshot:
        """只请求指定交易日的 Runtime metadata，不扩展历史 refresh window。"""
        return self.client.current_day_metadata_snapshot(products, trading_day)


class RQDataClient:
    """rqdatac 薄封装：凭证初始化与 price / metadata 高层调用。"""

    def __init__(self, *, settings: Mapping[str, str] | None = None) -> None:
        if settings is None:
            load_project_env()
            configured: Mapping[str, str] = os.environ
        else:
            configured = runtime_provider_settings(settings, required=True)
        try:
            import rqdatac  # type: ignore[import-not-found, import-untyped]
        except ImportError as exc:
            raise InfrastructureError("RQDATA_NOT_INSTALLED") from exc
        uri = configured.get("RQDATAC2_CONF") or configured.get("RQDATAC_CONF")
        license_key = configured.get("RQDATA_LICENSE_KEY")
        username = configured.get("RQDATA_USERNAME")
        password = configured.get("RQDATA_PASSWORD")
        if uri:
            rqdatac.init(uri=uri)
        elif license_key:
            rqdatac.init("license", license_key)
        elif username and password:
            rqdatac.init(
                username,
                password,
                configured.get("RQDATA_ADDR", "rqdatad-pro.ricequant.com:16011"),
            )
        else:
            raise InfrastructureError("RQDATA_CREDENTIALS_MISSING")
        self.api = rqdatac

    def price(self, order_book_id: str, start: date, end: date, frequency: str):
        """调用 get_price；adjust_type=none 保持与 canonical 未复权语义一致。"""
        return self.api.get_price(
            order_book_id,
            start_date=start,
            end_date=end,
            frequency=frequency,
            adjust_type="none",
        )

    def exchange_daily(self, order_book_id: str, start: date, end: date):
        """调用期货交易所日行情，保留 close 与 settlement 的独立事实。"""
        return self.api.futures.get_exchange_daily(
            order_book_id,
            start_date=start,
            end_date=end,
            market="cn",
        )

    def daily_price_limits(self, contract: str, trading_days: tuple[date, ...]) -> dict[date, tuple[Decimal, Decimal]]:
        """Read RQData's unadjusted limits for physical D1 only."""
        days = set(trading_days)
        first, last = min(days), max(days)
        rows = _records(self.api.get_price(contract, start_date=first, end_date=last,
                                          frequency="1d", fields=["limit_up", "limit_down"], adjust_type="none"))
        result: dict[date, tuple[Decimal, Decimal]] = {}
        seen: set[date] = set()
        for row in rows:
            day = _row_date(row)
            if row.get("order_book_id") != contract or not first <= day <= last or day in seen:
                raise InfrastructureError("RQDATA_PRICE_LIMIT_IDENTITY_INVALID")
            seen.add(day)
            upper = _optional_decimal(row.get("limit_up"))
            lower = _optional_decimal(row.get("limit_down"))
            if day in days and upper is not None and lower is not None:
                if not upper.is_finite() or not lower.is_finite() or not 0 < lower < upper:
                    raise InfrastructureError("RQDATA_PRICE_LIMIT_INVALID")
                result[day] = (upper, lower)
        return result

    @property
    def client_version(self) -> str:
        """Installed client version only; never probes the provider."""
        value = getattr(self.api, "__version__", "unknown")
        return str(value).strip() or "unknown"


    def is_future_data_ready(self, trading_day: date) -> bool:
        """确认日线与分钟线均已由 RQData 标记为可用。"""
        categories = ("future_daybar", "future_minbar")
        frame = self.api.is_data_ready(
            categories=list(categories),
            expected_date=trading_day,
            market="cn",
        )
        if (
            not isinstance(frame, pd.DataFrame)
            or not isinstance(frame.index, pd.MultiIndex)
            or tuple(frame.index.names) != ("market", "category")
            or not frame.index.is_unique
            or "ready" not in frame.columns
        ):
            raise InfrastructureError("RQDATA_READY_RESPONSE_INVALID")
        required_keys = tuple(("cn", category) for category in categories)
        if any(key not in frame.index for key in required_keys):
            raise InfrastructureError("RQDATA_READY_RESPONSE_INVALID")
        required = frame.loc[list(required_keys), "ready"]
        if (
            tuple(required.index.tolist()) != required_keys
            or not pd.api.types.is_bool_dtype(required.dtype)
            or bool(required.isna().any())
        ):
            raise InfrastructureError("RQDATA_READY_RESPONSE_INVALID")
        return bool(required.all())

    def dominant_for_day(self, symbol: str, trading_day: date) -> str:
        """返回指定交易日唯一的 rank=1 主力合约；异常结果显式拒绝。"""
        frame = _frame(
            self.api.futures.get_dominant(
                symbol.upper(),
                start_date=trading_day,
                end_date=trading_day,
                rule=2,
                rank=1,
            )
        )
        values = tuple(
            _row_text(
                row,
                "dominant",
                "order_book_id",
                "contract",
                "dominant_contract",
                0,
                "0",
            ).strip().upper()
            for row in frame.to_dict("records")
        )
        normalized = tuple(value for value in values if value)
        if len(normalized) != 1:
            raise InfrastructureError("RQDATA_DOMINANT_INVALID")
        return normalized[0]

    def metadata_snapshot(
        self,
        products: tuple[str, ...],
        through: date,
        starts: Mapping[str, date],
        *,
        current_day_only: bool = False,
    ) -> MetadataSnapshot:
        """组装 MetadataSnapshot：合约、日历、按日会话、主力 rank1 映射。"""
        frame = _frame(self.api.all_instruments(type="Future"))
        product_set = {item.upper() for item in products}
        if "underlying_symbol" not in frame.columns:
            raise InfrastructureError("RQDATA_INSTRUMENT_SCHEMA_INVALID")
        exchange_contracts = tuple(frame.to_dict("records"))
        frame = frame[
            frame["underlying_symbol"].astype(str).str.upper().isin(product_set)
        ]
        exchanges: dict[str, dict[str, object]] = {}
        instruments: dict[str, dict[str, object]] = {}
        contracts: list[dict[str, object]] = []
        for row in frame.to_dict("records"):
            symbol = str(row["underlying_symbol"]).lower()
            exchange = str(row.get("exchange", row.get("exchange_code", ""))).upper()
            contract = str(row.get("order_book_id", "")).upper()
            if not exchange or not contract:
                continue
            listed = _optional_date(row.get("listed_date"))
            exchanges[exchange] = {"code": exchange, "name": exchange}
            instruments[symbol] = {
                "symbol": symbol,
                "name": str(row.get("underlying_symbol", symbol)),
                "exchange_code": exchange,
                "is_active": True,
            }
            contracts.append(
                {
                    "contract_code": contract,
                    "instrument_symbol": symbol,
                    "exchange_code": exchange,
                    "name": str(row.get("symbol", contract)),
                    "contract_multiplier": _optional_int(
                        row.get("contract_multiplier")
                    ),
                    "listed_date": listed,
                    "expired_date": _optional_date(row.get("de_listed_date")),
                    "maturity_date": _optional_date(row.get("maturity_date")),
                    "trading_hours": _optional_text(row.get("trading_hours")),
                    "provider": "rqdata",
                }
            )
        # Fetch one week past the bar watermark so a holiday-short ISO week can
        # still be proven complete without storing a second calendar watermark.
        # Calendar may start one natural month before the earliest effective_start
        # for previous-day / night-session / first ISO-week context only.
        # 日历向后多取一周：短假周仍可证明 ISO 周完整，无需第二套 calendar watermark。
        if current_day_only:
            calendar_start = min(starts.values())
            calendar_end = max(_iso_week_end(calendar_start), through)
        else:
            earliest = min(starts.values())
            calendar_start = _calendar_context_start(earliest)
            calendar_end = through + timedelta(days=7)
        trading_dates = tuple(
            pd.Timestamp(item).date()
            for item in self.api.get_trading_dates(
                start_date=calendar_start,
                end_date=calendar_end,
            )
        )
        main_contracts: list[tuple[str, date, str]] = []
        for symbol in products:
            values = _frame(
                self.api.futures.get_dominant(
                    symbol.upper(),
                    start_date=starts[symbol],
                    end_date=through,
                    rule=2,
                    rank=1,
                )
            )
            for row in values.to_dict("records"):
                day = _row_date(row)
                contract = _row_text(
                    row,
                    "dominant",
                    "order_book_id",
                    "contract",
                    "dominant_contract",
                    0,
                    "0",
                )
                main_contracts.append((symbol, day, contract.upper()))
        symbol_exchanges = {
            symbol: str(values["exchange_code"])
            for symbol, values in instruments.items()
        }
        # 按主力合约集合拉取按日 trading_periods，用于构建历史会话事实（非当前 trading_hours）。
        # current-day Calendar 写到 ISO 周日；当天 rank1 只证明夜盘，不构成后续交易日主力映射。
        # A newly admitted CFFEX product has no shared Calendar history to
        # reuse. Its own day-only windows cannot establish the exchange fact.
        authority_exchanges = exchanges.keys() if current_day_only else exchanges.keys() & {"CFFEX"}
        contracts_by_exchange = {exchange: [] for exchange in exchanges}
        for row in exchange_contracts:
            exchange = str(row.get("exchange", row.get("exchange_code", ""))).upper()
            if exchange in contracts_by_exchange:
                contracts_by_exchange[exchange].append(row)
        period_end = calendar_end if authority_exchanges else through
        period_source_days = list(main_contracts)
        authority_source_days: list[tuple[str, date, str]] = []
        if current_day_only:
            current_rank1 = {
                symbol: contract
                for symbol, day, contract in main_contracts
                if day == calendar_start
            }
            covered = {(symbol, day) for symbol, day, _ in main_contracts}
            for day in trading_dates:
                if day < calendar_start or day > calendar_end:
                    continue
                for symbol, contract in current_rank1.items():
                    if (symbol, day) not in covered:
                        period_source_days.append((symbol, day, contract))
        # Exchange-wide evidence may include products outside the requested
        # scope. These rows only establish the Calendar fact.
        covered = {(symbol, day) for symbol, day, _ in period_source_days}
        for exchange in sorted(authority_exchanges):
            for day in trading_dates:
                if not calendar_start <= day <= calendar_end:
                    continue
                representatives = _exchange_day_representatives(contracts_by_exchange[exchange], exchange, day)
                for symbol, contract in representatives.items():
                    if (symbol, day) not in covered:
                        authority_source_days.append((symbol, day, contract))
                        symbol_exchanges[symbol] = exchange
        periods = _records(
            self.api.get_trading_periods(
                tuple(sorted({
                    contract for _, _, contract in (*period_source_days, *authority_source_days)
                })),
                start_date=calendar_start,
                end_date=period_end,
                frequency="1m",
            )
        )
        sessions = _historical_session_rows(
            periods,
            period_source_days,
            symbol_exchanges,
            allow_missing_after=(min(starts.values()) if current_day_only else None),
        )
        authority_sessions = ()
        if authority_source_days:
            authority_sessions = _historical_session_rows(
                periods,
                authority_source_days,
                symbol_exchanges,
                # Missing authority context remains UNKNOWN; only operational
                # current-day Session absence is an immediate provider error.
                allow_missing_after=calendar_start - timedelta(days=1),
            )
        # Calendar is shared by exchange: a subset's absent night is not negative evidence.
        trading_day_set = set(trading_dates)
        calendar_rows = []
        session_days = calendar_session_index((*sessions, *authority_sessions))
        for exchange in exchanges:
            for day in _days(calendar_start, calendar_end):
                values = {
                    "exchange_code": exchange,
                    "trade_date": day,
                    "is_trading_day": day in trading_day_set,
                    "provider": "rqdata",
                }
                evidence = session_days.get((exchange, day), ())
                fact = calendar_night_fact(values, evidence)
                if current_day_only or fact is None:
                    values["night_session_products"] = _exchange_day_products(
                        contracts_by_exchange[exchange], exchange, day
                    )
                    fact = calendar_night_fact(values, evidence)
                values["has_night_session"] = fact
                calendar_rows.append(values)
        calendars = tuple(calendar_rows)
        return MetadataSnapshot(
            exchanges=tuple(exchanges.values()),
            instruments=tuple(instruments.values()),
            contracts=tuple(contracts),
            calendars=calendars,
            sessions=(*sessions, *authority_sessions) if current_day_only else sessions,
            main_contracts=tuple(main_contracts),
            main_contract_starts=dict(starts),
            calendar_sessions=() if current_day_only else authority_sessions,
        )

    def current_day_metadata_snapshot(
        self,
        products: tuple[str, ...],
        trading_day: date,
    ) -> MetadataSnapshot:
        """构造当天 rank1、当天/下一交易日 Session、有界 Calendar 及后续交易日夜盘证据。"""
        probe_end = trading_day + timedelta(days=14)
        probe_dates = tuple(
            pd.Timestamp(item).date()
            for item in self.api.get_trading_dates(
                start_date=trading_day,
                end_date=probe_end,
            )
        )
        if (not probe_dates or probe_dates[0] != trading_day
                or tuple(sorted(set(probe_dates))) != probe_dates
                or any(day < trading_day or day > probe_end for day in probe_dates)):
            raise InfrastructureError("RQDATA_TRADING_DATES_INVALID")
        next_trading_day = next(
            (day for day in probe_dates if day > trading_day),
            None,
        )
        if next_trading_day is None:
            raise InfrastructureError("RQDATA_NEXT_TRADING_DAY_MISSING")
        starts = {symbol: trading_day for symbol in products}
        return self.metadata_snapshot(
            products,
            next_trading_day,
            starts,
            current_day_only=True,
        )


def _exchange_day_products(rows, exchange: str, day: date) -> tuple[str, ...]:
    """Complete provider instrument universe before request filtering, bounded by lifecycle.

    Missing lifecycle cannot establish exhaustive day coverage and yields no negative proof.
    """
    products = set()
    for row in rows:
        owner = row.get("exchange", row.get("exchange_code"))
        symbol = row.get("underlying_symbol")
        contract = row.get("order_book_id")
        if (owner not in {"SHFE", "DCE", "CZCE", "CFFEX", "INE", "GFEX"}
                or not isinstance(symbol, str) or not re.fullmatch(r"[A-Z]+(?:_F)?", symbol)
                or not isinstance(contract, str)):
            return ()
        # Same synthetic series excluded by RQData futures instrument inventory;
        # their absent lifecycle is not a missing physical contract fact.
        if contract in {symbol + suffix for suffix in ("88", "99", "888", "889", "88A2", "88A3")}:
            continue
        identity_pattern = (re.escape(symbol[:-2]) + r"\d{3,4}F"
                            if symbol.endswith("_F") else re.escape(symbol) + r"\d{3,4}")
        if not re.fullmatch(identity_pattern, contract):
            return ()
        listed = _optional_date(row.get("listed_date"))
        expired = _optional_date(row.get("de_listed_date"))
        if listed is None or expired is None or listed >= expired:
            return ()
        if owner == exchange and listed <= day < expired:
            products.add(symbol.lower())
    return tuple(sorted(products))


def _exchange_day_representatives(
    rows, exchange: str, day: date,
) -> dict[str, str]:
    """Choose one listed physical contract per proven active exchange product."""
    universe = _exchange_day_products(rows, exchange, day)
    if not universe:
        return {}
    candidates: dict[str, list[tuple[date, str]]] = {symbol: [] for symbol in universe}
    for row in rows:
        if row.get("exchange", row.get("exchange_code")) != exchange:
            continue
        symbol = row.get("underlying_symbol")
        contract = row.get("order_book_id")
        if not isinstance(symbol, str) or symbol.lower() not in candidates:
            continue
        if not isinstance(contract, str) or not re.fullmatch(
            (re.escape(symbol[:-2]) + r"\d{3,4}F"
             if symbol.endswith("_F") else re.escape(symbol) + r"\d{3,4}"),
            contract,
        ):
            continue
        listed = _optional_date(row.get("listed_date"))
        expired = _optional_date(row.get("de_listed_date"))
        if listed is not None and expired is not None and listed <= day < expired:
            candidates[symbol.lower()].append((expired, contract))
    if any(not contracts for contracts in candidates.values()):
        return {}
    return {symbol: min(contracts)[1] for symbol, contracts in candidates.items()}


def _records(value: Any) -> tuple[dict[str, Any], ...]:
    """将 RQData 返回统一为 record 元组。"""
    return tuple(_frame(value).to_dict("records"))


def _frame(value: Any) -> pd.DataFrame:
    """将 Series/DataFrame/其他结构规范为带 RangeIndex 的 DataFrame。"""
    if isinstance(value, pd.DataFrame):
        result = value.copy()
        if not isinstance(result.index, pd.RangeIndex):
            result = result.reset_index()
        return result
    if isinstance(value, pd.Series):
        return value.reset_index()
    return pd.DataFrame(value)


def _row_date(row: dict[str, Any]) -> date:
    """从 provider 行解析 trading_day。"""
    value = _row_value(row, "trading_date", "trade_date", "date", "index")
    parsed = pd.Timestamp(value)
    if pd.isna(parsed):
        raise InfrastructureError("RQDATA_TRADING_DAY_INVALID")
    return parsed.date()


def _row_datetime(row: dict[str, Any]) -> datetime:
    """从 provider 行解析 bar_end，统一转为 UTC。"""
    parsed = pd.Timestamp(_row_value(row, "datetime", "index"))
    if pd.isna(parsed):
        raise InfrastructureError("RQDATA_BAR_END_INVALID")
    if parsed.tzinfo is None:
        parsed = parsed.tz_localize(SHANGHAI)
    return parsed.tz_convert(UTC).to_pydatetime()


def _iso_week(value: date) -> tuple[int, int]:
    """返回 ISO 年/周，避免把日线/周线的分组语义散落在调用点。"""
    iso = value.isocalendar()
    return iso.year, iso.week


def _iso_monday(value: date) -> date:
    """返回 value 所在 ISO 周的周一。"""
    return value - timedelta(days=value.isoweekday() - 1)


def _aggregate_daily_rows(
    values: tuple[tuple[date, dict[str, Any]], ...],
    *,
    bar_end: datetime,
) -> CanonicalBar:
    """从完整交易所日集合聚合周线，按 v2 忽略严格无交易日的价格。"""
    if not values:
        raise InfrastructureError("RQDATA_WEEKLY_SOURCE_EMPTY")
    rows = tuple(row for _, row in values)
    priced_rows: list[dict[str, Any]] = []
    for row in rows:
        prices = tuple(_decimal(row, field) for field in ("open", "high", "low", "close"))
        volume = _decimal(row, "volume")
        turnover = _optional_decimal(
            _row_value(row, "turnover", "total_turnover", "amount", required=False)
        )
        if prices == (Decimal(0),) * 4 and volume == 0 and turnover == 0:
            continue
        if any(price <= 0 for price in prices):
            raise InfrastructureError("RQDATA_WEEKLY_SOURCE_PRICE_INVALID")
        priced_rows.append(row)
    # A complete all-zero week remains a no-trade W1 fact. Newow skips that
    # observation; it must not be replaced with a prior price or omitted.
    price_source = tuple(priced_rows) if priced_rows else rows
    first_row = price_source[0]
    last_day, last_row = values[-1]
    turnovers = tuple(
        _optional_turnover(
            _row_value(row, "turnover", "total_turnover", "amount", required=False)
        )
        for row in rows
    )
    return CanonicalBar(
        bar_end=bar_end,
        trading_day=last_day,
        open=_decimal(first_row, "open"),
        high=max(_decimal(row, "high") for row in price_source),
        low=min(_decimal(row, "low") for row in price_source),
        close=_decimal(price_source[-1], "close"),
        volume=sum_decimal_exact(
            tuple(_decimal(row, "volume") for row in rows)
        ),
        turnover=(
            None
            if all(value is None for value in turnovers)
            else sum_decimal_exact(
                tuple(value or Decimal(0) for value in turnovers)
            )
        ),
        open_interest=_optional_decimal(
            _row_value(last_row, "open_interest", "open_oi", "close_oi", required=False)
        ),
    )


def _canonical_bar(
    row: dict[str, Any], bar_end: datetime, trading_day: date
) -> CanonicalBar:
    """将 provider OHLCV 行映射为 CanonicalBar（Decimal 字段）。"""
    return CanonicalBar(
        bar_end=bar_end,
        trading_day=trading_day,
        open=_decimal(row, "open"),
        high=_decimal(row, "high"),
        low=_decimal(row, "low"),
        close=_decimal(row, "close"),
        volume=_decimal(row, "volume"),
        turnover=_optional_turnover(
            _row_value(row, "turnover", "total_turnover", "amount", required=False)
        ),
        open_interest=_optional_decimal(
            _row_value(row, "open_interest", "open_oi", "close_oi", required=False)
        ),
    )


def _normalize_exchange_daily_zero_volume_row(
    row: dict[str, Any],
) -> dict[str, Any]:
    """将 RQData 零量日的全空 O/H/L 规范为同一行 close，不借用 settlement。"""
    open_value = _optional_decimal(_row_value(row, "open", required=False))
    high_value = _optional_decimal(_row_value(row, "high", required=False))
    low_value = _optional_decimal(_row_value(row, "low", required=False))
    close_value = _optional_decimal(_row_value(row, "close", required=False))
    volume = _optional_decimal(_row_value(row, "volume", required=False))
    missing_ohl = open_value is None and high_value is None and low_value is None
    zero_ohl = open_value == high_value == low_value == Decimal(0)
    has_zero_ohl = any(
        value == Decimal(0) for value in (open_value, high_value, low_value)
    )
    if has_zero_ohl and not zero_ohl:
        raise InfrastructureError("RQDATA_ZERO_OHL_INVALID")
    if zero_ohl:
        if volume == 0 and close_value == 0:
            return row
        if volume != 0 or close_value is None or close_value <= 0:
            raise InfrastructureError("RQDATA_ZERO_OHL_INVALID")
    if volume == 0 and close_value is not None and close_value > 0 and (
        missing_ohl or zero_ohl
    ):
        normalized = dict(row)
        normalized.update(
            open=close_value,
            high=close_value,
            low=close_value,
        )
        return normalized
    return row


def classify_exchange_daily_price_unavailable(row: dict[str, Any]) -> bool:
    """Recognize only the observed traded zero-O/H/L source shape.

    This never turns the row into a CanonicalBar or decides that a source
    request, trading-day identity, or the whole month is complete.
    """
    try:
        values = tuple(_optional_decimal(_row_value(row, name, required=False)) for name in
                       ("open", "high", "low", "close", "volume"))
        turnover = _optional_decimal(
            _row_value(row, "turnover", "total_turnover", "amount", required=False)
        )
        open_interest = _optional_decimal(
            _row_value(row, "open_interest", "open_oi", "close_oi", required=False)
        )
    except (InfrastructureError, TypeError, ValueError):
        return False
    open_, high, low, close, volume = values
    return (
        open_ == high == low == Decimal(0)
        and close is not None and close.is_finite() and close > 0
        and volume is not None and volume.is_finite() and volume > 0
        and turnover is not None and turnover.is_finite() and turnover >= 0
        and (open_interest is None or (open_interest.is_finite() and open_interest >= 0))
    )


def _decimal(row: dict[str, Any], field: str) -> Decimal:
    """必填 Decimal 字段；缺失时 fail-closed。"""
    value = _optional_decimal(_row_value(row, field))
    if value is None:
        raise InfrastructureError("RQDATA_DECIMAL_MISSING")
    return value


def _optional_turnover(value: Any) -> Decimal | None:
    """Validate raw turnover before truncating only excess fractional places."""
    if value is None or pd.isna(value):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise InfrastructureError("RQDATA_TURNOVER_INVALID") from exc
    if not result.is_finite() or result < 0:
        raise InfrastructureError("RQDATA_TURNOVER_INVALID")
    exponent = result.as_tuple().exponent
    assert isinstance(exponent, int)
    if exponent >= -18:
        return result
    # A fresh context isolates precision, exponent bounds, rounding and traps
    # from callers. Integer digits are retained; storage still checks 38,18.
    context = Context(
        prec=max(38, len(result.as_tuple().digits), result.adjusted() + 19),
        rounding=ROUND_DOWN, Emax=MAX_EMAX, Emin=MIN_EMIN,
    )
    with localcontext(context):
        return result.quantize(Decimal("1e-18"), rounding=ROUND_DOWN)


def _optional_decimal(value: Any) -> Decimal | None:
    """可空 Decimal 解析；非法值抛出 RQDATA_DECIMAL_INVALID。"""
    if value is None or pd.isna(value):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise InfrastructureError("RQDATA_DECIMAL_INVALID") from exc


def _row_value(row: dict[str, Any], *fields: Any, required: bool = True) -> Any:
    """按候选字段名取首个非空值；required 时缺失抛 RQDATA_FIELD_MISSING。"""
    for field in fields:
        if field in row and row[field] is not None:
            return row[field]
    if required:
        raise InfrastructureError("RQDATA_FIELD_MISSING")
    return None


def _row_text(row: dict[str, Any], *fields: Any) -> str:
    """解析非空字符串字段。"""
    value = _row_value(row, *fields)
    if not isinstance(value, str) or not value.strip():
        raise InfrastructureError("RQDATA_TEXT_INVALID")
    return value.strip()


def _optional_date(value: Any) -> date | None:
    """可空日期；RQData 占位 0000 日期视为 None。"""
    if value is None or pd.isna(value):
        return None
    if isinstance(value, str) and value.strip().startswith("0000"):
        return None
    return pd.Timestamp(value).date()


def _optional_int(value: Any) -> int | None:
    if value is None or pd.isna(value):
        return None
    return int(value)


def _optional_text(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    result = str(value).strip()
    return result or None


def _historical_session_rows(
    periods: tuple[dict[str, Any], ...],
    main_contracts: list[tuple[str, date, str]],
    symbol_exchanges: Mapping[str, str],
    *,
    allow_missing_after: date | None = None,
) -> tuple[dict[str, object], ...]:
    """Preserve the existing broad snapshot's source mapping semantics."""
    return historical_session_rows(
        periods, main_contracts, symbol_exchanges, allow_missing_after=allow_missing_after,
    )


def historical_session_rows(
    periods: tuple[dict[str, Any], ...],
    source_contract_days: list[tuple[str, date, str]],
    symbol_exchanges: Mapping[str, str],
    *,
    allow_missing_after: date | None = None,
    reject_extra: bool = False,
) -> tuple[dict[str, object], ...]:
    """将 get_trading_periods 的物理合约/日期来源转为按日 TradingSession 行。

    source_contract_days 只标注来源，不创建或代表主力映射。历史快照仍由调用者传入
    主力映射日全集；Runtime 快照可保留
    ``allow_missing_after`` 之后尚未发布的 Session，交由 MetadataSynchronizer
    在先验证当天 rank1 后唯一分类为可重试时点。
    """
    expected: dict[tuple[str, date], str] = {}
    for symbol, day, contract in source_contract_days:
        key = (contract, day)
        if key in expected and allow_missing_after is None:
            raise InfrastructureError("RQDATA_TRADING_SESSIONS_MISSING")
        expected.setdefault(key, symbol)
    values: dict[tuple[str, date], str] = {}
    for row in periods:
        contract = _row_text(row, "order_book_id", "level_0").upper()
        trading_day = _row_date(row)
        key = (contract, trading_day)
        if key not in expected:
            if reject_extra:
                raise InfrastructureError("RQDATA_TRADING_SESSIONS_INVALID")
            continue
        hours = _optional_text(row.get("trading_hours"))
        if hours is None or key in values:
            raise InfrastructureError("RQDATA_TRADING_SESSIONS_MISSING")
        values[key] = hours
    missing = set(expected) - set(values)
    if missing and (
        allow_missing_after is None
        or any(trading_day <= allow_missing_after for _, trading_day in missing)
    ):
        raise InfrastructureError("RQDATA_TRADING_SESSIONS_MISSING")
    rows: list[dict[str, object]] = []
    for contract, trading_day in sorted(values, key=lambda item: (item[1], item[0])):
        symbol = expected[(contract, trading_day)]
        exchange = symbol_exchanges.get(symbol)
        if exchange is None:
            raise InfrastructureError("RQDATA_TRADING_SESSIONS_MISSING")
        normalized_periods = _normalized_historical_session_periods(
            values[(contract, trading_day)]
        )
        for index, (start_time, end_time) in enumerate(normalized_periods, start=1):
            rows.append(
                {
                    "exchange_code": exchange,
                    "instrument_symbol": symbol,
                    "session_name": f"session_{index}",
                    "start_time": start_time,
                    "end_time": end_time,
                    "effective_from": trading_day,
                    "effective_to": trading_day,
                    "crosses_midnight": end_time <= start_time,
                    "is_active": True,
                    "provider": "rqdata",
                }
            )
    return tuple(rows)


def fetch_bounded_metadata_request(api: Any, request: dict) -> list:
    """One frozen metadata request; no broad snapshot, retry or supplementary call."""
    start, end = date.fromisoformat(request["start_date"]), date.fromisoformat(request["end_date"])
    if request["method"] == "get_trading_dates":
        return [_bounded_metadata_date(value) for value in api.get_trading_dates(start_date=start, end_date=end)]
    if request["method"] != "get_trading_periods" or request["frequency"] != "1m" or start != end:
        raise InfrastructureError("RQDATA_METADATA_SCOPE_INVALID")
    rows = _records(api.get_trading_periods((request["contract"],), start_date=start, end_date=end, frequency="1m"))
    result = []
    for row in rows:
        identities = [row[key] for key in ("order_book_id", "level_0") if key in row]
        dates = [_bounded_metadata_date(row[key]) for key in ("trading_date", "trade_date", "date", "index") if key in row]
        if not identities or any(value != request["contract"] for value in identities) or not dates or len(set(dates)) != 1:
            raise InfrastructureError("RQDATA_METADATA_SCOPE_INVALID")
        result.append({"order_book_id": identities[0], "date": dates[0], "trading_hours": row.get("trading_hours")})
    return result


def _bounded_metadata_date(value: Any) -> str:
    if isinstance(value, datetime):
        if value.time() != time(0) or value.tzinfo is not None:
            raise InfrastructureError("RQDATA_TRADING_DAY_INVALID")
        return value.date().isoformat()
    if type(value) is date:
        return value.isoformat()
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value).isoformat()
    raise InfrastructureError("RQDATA_TRADING_DAY_INVALID")


def _normalized_historical_session_periods(
    trading_hours: str,
) -> tuple[tuple[time, time], ...]:
    """Convert RQData first-minute labels into exclusive session boundaries."""
    matches = tuple(_SESSION.finditer(trading_hours))
    if not matches:
        raise InfrastructureError("RQDATA_TRADING_SESSIONS_MISSING")
    cursor = 0
    for match in matches:
        if trading_hours[cursor:match.start()].strip(" ,;"):
            raise InfrastructureError("RQDATA_TRADING_SESSIONS_INVALID")
        cursor = match.end()
    if trading_hours[cursor:].strip(" ,;"):
        raise InfrastructureError("RQDATA_TRADING_SESSIONS_INVALID")
    provider_periods = tuple(
        (
            time.fromisoformat(match.group("start")),
            time.fromisoformat(match.group("end")),
        )
        for match in matches
    )
    if any(start.minute not in {1, 31} for start, _ in provider_periods):
        raise InfrastructureError("RQDATA_TRADING_SESSIONS_INVALID")
    periods = tuple(
        (_previous_minute(start), end) for start, end in provider_periods
    )
    has_night = any(start >= time(18) for start, _ in periods)
    intervals: list[tuple[int, int]] = []
    for start, end in periods:
        # A provider label that normalizes exactly onto the close is not a
        # 24-hour session.  Treat it as malformed instead of expanding one
        # bad row into an entire trading day.
        if start == end:
            raise InfrastructureError("RQDATA_TRADING_SESSIONS_INVALID")
        start_minute = start.hour * 60 + start.minute
        end_minute = end.hour * 60 + end.minute
        if has_night and start < time(18):
            start_minute += 24 * 60
            end_minute += 24 * 60
        elif end_minute <= start_minute:
            end_minute += 24 * 60
        if end_minute <= start_minute:
            raise InfrastructureError("RQDATA_TRADING_SESSIONS_INVALID")
        intervals.append((start_minute, end_minute))
    ordered = sorted(intervals)
    if any(previous[1] > current[0] for previous, current in zip(ordered, ordered[1:])):
        raise InfrastructureError("RQDATA_TRADING_SESSIONS_INVALID")
    return periods


def _previous_minute(value: time) -> time:
    anchor = datetime.combine(date(2000, 1, 2), value)
    return (anchor - timedelta(minutes=1)).time()


def _days(start: date, end: date):
    """闭区间自然日迭代。"""
    for offset in range((end - start).days + 1):
        yield start + timedelta(days=offset)


def _is_rqdata_quota_error(exc: Exception) -> bool:
    """识别 RQData 配额/限流错误，供 fetch 转为可恢复的 PROVIDER_QUOTA_EXHAUSTED。"""
    code = str(getattr(exc, "code", "")).upper()
    if code in {"RQDATA_QUOTA_EXCEEDED", "RQDATA_DAILY_QUOTA_EXCEEDED"}:
        return True
    if not type(exc).__module__.startswith("rqdatac"):
        return False
    text = str(exc).lower()
    return "quota" in text or "rate limit" in text or "daily download limit" in text


class RQDataLiveRecoveryAdapter:
    """Current-day public get_price adapter, instantiated only after a proven gap.

    Query dates use exchange trading day (including its prior-calendar-day night
    session). Session/Calendar-derived endpoints select the completed prefix.
    """

    def __init__(self, client: Any | None = None) -> None:
        self._client = client

    def __call__(self, request) -> tuple[CanonicalBar, ...]:
        try:
            if self._client is None:
                self._client = RQDataClient()
            rows = _records(self._client.price(
                request.contract, request.trading_day, request.trading_day, '1m',
            ))
        except Exception as exc:
            if _is_rqdata_quota_error(exc):
                raise InfrastructureError('PROVIDER_QUOTA_EXHAUSTED') from exc
            text = str(exc).lower()
            if any(term in text for term in ('denied', 'permission', 'not authorized', 'forbidden')):
                raise InfrastructureError('PROVIDER_ACCESS_DENIED') from exc
            raise InfrastructureError('PROVIDER_UNAVAILABLE') from exc
        return normalize_live_recovery_rows(request, rows)


def _validate_captured_numeric_aliases(row: dict[str, Any]) -> None:
    """Every supplied optional numeric alias must be valid and agree in value."""
    for fields in (
        ("turnover", "total_turnover", "amount"),
        ("open_interest", "open_oi", "close_oi"),
    ):
        supplied = []
        for field in fields:
            if row.get(field) is None:
                continue
            value = _optional_decimal(row[field])
            if value is None or not value.is_finite() or value < 0:
                raise InfrastructureError("LIVE_RECOVERY_SOURCE_INVALID")
            supplied.append(value)
        if supplied and any(value != supplied[0] for value in supplied[1:]):
            raise InfrastructureError("LIVE_RECOVERY_SOURCE_INVALID")


def normalize_live_recovery_rows(request, rows, *, strict=False):
    """Pure row conversion shared by provider and bounded captured input."""
    expected = set(request.endpoints())
    bars = []
    for row in rows:
        if not isinstance(row, dict):
            raise InfrastructureError("LIVE_RECOVERY_SOURCE_INVALID")
        # Explicit contract identity is mandatory, never inferred from request.
        if row.get('order_book_id') != request.contract:
            raise InfrastructureError('LIVE_RECOVERY_CONTRACT_INVALID')
        if _row_date(row) != request.trading_day:
            raise InfrastructureError('LIVE_RECOVERY_TRADING_DAY_INVALID')
        if strict:
            _validate_captured_numeric_aliases(row)
            if pd.Timestamp(row.get('datetime')).nanosecond:
                raise InfrastructureError('LIVE_RECOVERY_SESSION_INVALID')
        end = _row_datetime(row)
        # Public day queries can contain the current unfinished minute. Only
        # authoritative completed endpoints are admitted to the recovery batch.
        if end in expected:
            bars.append(_canonical_bar(row, end, request.trading_day))
        elif strict:
            raise InfrastructureError("LIVE_RECOVERY_SESSION_INVALID")
        elif end <= request.cutoff:
            legal_unfinalized = (
                end + timedelta(seconds=2) > request.cutoff
                and end.second == 0 and end.microsecond == 0
                and any(window.start < end <= window.end
                        and (end - window.start).total_seconds() % 60 == 0
                        for window in request.sessions)
            )
            if not legal_unfinalized:
                raise InfrastructureError('LIVE_RECOVERY_SESSION_INVALID')
    return tuple(sorted(bars, key=lambda item: item.bar_end))

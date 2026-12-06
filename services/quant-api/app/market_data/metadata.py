"""RQData 元数据同步（数据核心 V2 八表事实写入）。

``MetadataSynchronizer`` 将 adapter 拉取的交易所、品种、合约、交易日历、
交易时段与主力映射写入 Catalog 所绑定的 SQLAlchemy session。

设计要点：
- 交易时段（``TradingSession``）只替换 snapshot 证明的按品种双边界窗口；
- 主力映射按 ``main_contract_starts`` 窗口先删后插，保证刷新区间与 RQData 一致；
- 单事务 commit，异常 rollback，不向 Parquet 写入任何内容。

``synchronize_current_day`` 是 Runtime canary 使用的受限入口：它只替换指定品种
当天与下一交易日的按日 TradingSession、当天 rank-1 MainContractMap，并补齐当天至
ISO 周日/下一交易日的最小 Calendar 上下文；绝不触碰更早历史 Session/Map、Dataset
或 Parquet。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta, time
from typing import Any, Protocol

from sqlalchemy import delete, or_, select

from app.market_data.catalog import MarketCatalog
from app.market_data.domain import normalize_contract_for_symbol
from app.market_data.errors import InfrastructureError
from app.market_data.product_retirement import assert_products_not_retired
from app.models import (
    Contract,
    Exchange,
    Instrument,
    MainContractMap,
    TradingCalendar,
    TradingSession,
)


@dataclass(frozen=True, slots=True)
class MetadataSnapshot:
    """一次元数据拉取的不可变快照，供 synchronizer 按表 upsert。"""

    exchanges: tuple[Mapping[str, Any], ...]
    instruments: tuple[Mapping[str, Any], ...]
    contracts: tuple[Mapping[str, Any], ...]
    calendars: tuple[Mapping[str, Any], ...]
    sessions: tuple[Mapping[str, Any], ...]
    main_contracts: tuple[tuple[str, date, str], ...]
    main_contract_starts: Mapping[str, date]
    calendar_sessions: tuple[Mapping[str, Any], ...] = ()


class CalendarNightAuthorityError(ValueError):
    """Bounded, source-free identity for an unproven Calendar night fact."""

    code = "CALENDAR_NIGHT_AUTHORITY_MISSING"
    reasons = frozenset({
        "SOURCE_CLAIM_MISMATCH", "UNIVERSE_UNPROVEN", "SESSION_COVERAGE_INCOMPLETE",
    })

    def __init__(self, exchange_code: str, calendar_day: date, reason_code: str) -> None:
        if type(exchange_code) is not str or exchange_code not in {
            "CFFEX", "CZCE", "DCE", "GFEX", "INE", "SHFE"
        }:
            raise ValueError("CALENDAR_EXCHANGE_INVALID")
        if (type(calendar_day) is not date or type(reason_code) is not str
                or reason_code not in self.reasons):
            raise ValueError("CALENDAR_AUTHORITY_REASON_INVALID")
        super().__init__(self.code)
        self.exchange_code = exchange_code
        self.calendar_day = calendar_day
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class PreparedCurrentDayMetadata:
    """Validated current/next-day facts shared by natural sync and recovery.

    ``sessions`` are the only TradingSession writes (today and next trading day).
    ``calendar_sessions`` keep snapshot evidence for Calendar night authority
    through ISO-week context end, including later weekdays that are not written.
    """

    products: tuple[str, ...]
    trading_day: date
    calendars: tuple[dict[str, Any], ...]
    sessions: tuple[dict[str, Any], ...]
    calendar_sessions: tuple[Mapping[str, Any], ...]
    main_contracts: tuple[tuple[str, date, str], ...]
    next_trading_days: Mapping[str, date]


class MetadataAdapter(Protocol):
    """外部元数据来源协议（通常为 RQData 适配器实现）。"""

    def fetch_metadata(
        self,
        products: tuple[str, ...],
        through: date,
        starts: Mapping[str, date],
    ) -> MetadataSnapshot: ...

    def fetch_current_day_metadata(
        self,
        products: tuple[str, ...],
        trading_day: date,
    ) -> MetadataSnapshot: ...


class MetadataSynchronizer:
    """将 RQData 固定元数据面同步为当前数据库事实（八表中的 reference 表）。"""

    def __init__(self, adapter: MetadataAdapter, catalog: MarketCatalog) -> None:
        self.adapter = adapter
        self.catalog = catalog

    def synchronize(
        self,
        products: tuple[str, ...],
        through: date,
        starts: Mapping[str, date] | None = None,
    ) -> date:
        """拉取并写入元数据，成功返回 ``through`` 日期。

        ``starts`` 未提供时各品种默认从 ``through`` 当天开始刷新主力映射；
        ``main_contract_starts`` 与删除窗口不一致时 fail-closed（``ValueError``）。
        """
        normalized = tuple(dict.fromkeys(item.strip().lower() for item in products))
        assert_products_not_retired(normalized)
        floors = dict(starts or {symbol: through for symbol in normalized})
        snapshot = self.adapter.fetch_metadata(normalized, through, floors)
        session = self.catalog.session
        try:
            for values in snapshot.exchanges:
                _upsert(session, Exchange, {"code": values["code"]}, values)
            session.flush()
            for values in snapshot.instruments:
                _upsert(session, Instrument, {"symbol": values["symbol"]}, values)
            session.flush()
            for values in snapshot.contracts:
                _upsert(
                    session,
                    Contract,
                    {"contract_code": values["contract_code"]},
                    values,
                )
            exchanges = _existing_product_exchanges(session, normalized)
            replacement_days = _historical_session_replacement_days(
                snapshot,
                normalized,
                through,
                floors,
                exchanges,
            )
            session_days = calendar_session_index((*snapshot.sessions, *snapshot.calendar_sessions))
            for values in snapshot.calendars:
                _upsert_calendar(
                    session,
                    values,
                    session_days.get(
                        (values["exchange_code"], values["trade_date"]), ()
                    ),
                )
            for symbol in normalized:
                lower = snapshot.main_contract_starts[symbol]
                ambiguous = session.scalar(
                    select(TradingSession.id)
                    .where(
                        TradingSession.instrument_symbol == symbol,
                        or_(
                            TradingSession.effective_to.is_(None),
                            (TradingSession.effective_from < lower)
                            & (TradingSession.effective_to >= lower),
                            (TradingSession.effective_to > through)
                            & (
                                TradingSession.effective_from
                                != TradingSession.effective_to
                            ),
                        ),
                    )
                    .limit(1)
                )
                if ambiguous is not None:
                    raise ValueError("HISTORICAL_SESSION_REPLACEMENT_UNPROVEN")
                session.execute(
                    delete(TradingSession).where(
                        TradingSession.instrument_symbol == symbol,
                        TradingSession.effective_from >= lower,
                        TradingSession.effective_from <= through,
                    )
                )
            for values in snapshot.sessions:
                _upsert(
                    session,
                    TradingSession,
                    {
                        "exchange_code": values["exchange_code"],
                        "instrument_symbol": values["instrument_symbol"],
                        "session_name": values["session_name"],
                        "start_time": values["start_time"],
                        "end_time": values["end_time"],
                        "effective_from": values["effective_from"],
                    },
                    values,
                )
            # Reuse the authoritative clock and aggregation overlap checks;
            # validation sees the replacement plus preserved surrounding facts.
            from app.market_data.aggregation import AggregationError, _validate_sessions
            from app.market_data.session_clock import (
                SessionClockError,
                SessionWindowBatch,
            )

            session.flush()
            try:
                for symbol, days in replacement_days.items():
                    batch = SessionWindowBatch(
                        session,
                        exchange=exchanges[symbol],
                        symbol=symbol,
                        trading_days=days,
                    )
                    for day in days:
                        _validate_sessions(batch.windows(day))
            except (AggregationError, SessionClockError) as exc:
                raise ValueError("HISTORICAL_SESSION_REPLACEMENT_UNPROVEN") from exc
            for symbol in normalized:
                refresh_start = snapshot.main_contract_starts.get(symbol)
                if refresh_start is None or refresh_start > through:
                    raise ValueError("MAIN_CONTRACT_REFRESH_WINDOW_INVALID")
                session.execute(
                    delete(MainContractMap).where(
                        MainContractMap.symbol == symbol,
                        MainContractMap.trade_date >= refresh_start,
                        MainContractMap.trade_date <= through,
                    )
                )
            self.catalog.upsert_main_contracts(snapshot.main_contracts)
            session.commit()
        except Exception:
            session.rollback()
            raise
        return through

    def synchronize_current_day(
        self,
        products: tuple[str, ...],
        trading_day: date,
    ) -> date:
        """受限同步指定品种的当天事实及下一交易日 Session。

        此入口特意不复用 ``synchronize``：后者会替换 snapshot 证明窗口内的历史 TradingSession，
        不适用于 Runtime 启用前补齐有界 metadata 的最小权限范围。Calendar 只允许
        写入当天至 ISO 周日或下一交易日（取较晚者），Session 只写当天与下一交易日；
        rank-1 Map 仍只写当天。事实须完整且与既有 Instrument/Exchange 身份一致，
        否则整个事务回滚。
        """
        snapshot = self.capture_current_day(products, trading_day)
        self.apply_current_day_snapshot(snapshot, products, trading_day)
        return trading_day

    def capture_current_day(
        self,
        products: tuple[str, ...],
        trading_day: date,
    ) -> MetadataSnapshot:
        """Fetch exactly one bounded provider snapshot without any Catalog write."""
        normalized = _normalized_products(products)
        if type(trading_day) is not date:
            raise ValueError("CURRENT_DAY_TRADING_DAY_INVALID")
        assert_products_not_retired(normalized)
        return self.adapter.fetch_current_day_metadata(normalized, trading_day)

    def prepare_current_day_snapshot(
        self,
        snapshot: MetadataSnapshot,
        products: tuple[str, ...],
        trading_day: date,
    ) -> PreparedCurrentDayMetadata:
        """Validate a frozen snapshot against current Catalog identities, without writes."""
        normalized = _normalized_products(products)
        if type(trading_day) is not date:
            raise ValueError("CURRENT_DAY_TRADING_DAY_INVALID")
        assert_products_not_retired(normalized)
        session = self.catalog.session
        exchanges = _existing_product_exchanges(session, normalized)
        main_contracts = _current_day_main_contracts(
            session, snapshot, normalized, trading_day
        )
        calendars, next_trading_days = _current_calendar_context(
            snapshot, trading_day, set(exchanges.values())
        )
        sessions = _current_and_next_sessions(
            snapshot,
            normalized,
            exchanges,
            trading_day,
            next_trading_days,
        )
        return PreparedCurrentDayMetadata(
            products=normalized,
            trading_day=trading_day,
            calendars=calendars,
            sessions=sessions,
            calendar_sessions=tuple(snapshot.sessions),
            main_contracts=main_contracts,
            next_trading_days=next_trading_days,
        )

    def apply_current_day_snapshot(
        self,
        snapshot: MetadataSnapshot,
        products: tuple[str, ...],
        trading_day: date,
        *,
        preserve_equal: bool = False,
    ) -> date:
        """Validate then commit one frozen snapshot using the natural shared writer."""
        session = self.catalog.session
        try:
            prepared = self.prepare_current_day_snapshot(
                snapshot, products, trading_day
            )
            self.write_prepared_current_day(prepared, preserve_equal=preserve_equal)
            session.commit()
        except Exception:
            session.rollback()
            raise
        return trading_day

    def write_prepared_current_day(
        self,
        prepared: PreparedCurrentDayMetadata,
        *,
        preserve_equal: bool,
    ) -> None:
        """Write validated facts into the open transaction without committing."""
        session = self.catalog.session
        session_days = calendar_session_index(prepared.calendar_sessions)
        for values in prepared.calendars:
            _upsert_calendar(
                session,
                values,
                session_days.get((values["exchange_code"], values["trade_date"]), ()),
            )
        if not preserve_equal:
            exchanges = _existing_product_exchanges(session, prepared.products)
            for symbol in prepared.products:
                replacement_days = (
                    prepared.trading_day,
                    prepared.next_trading_days[exchanges[symbol]],
                )
                session.execute(
                    delete(TradingSession).where(
                        TradingSession.instrument_symbol == symbol,
                        TradingSession.effective_from.in_(replacement_days),
                        TradingSession.effective_to.in_(replacement_days),
                        TradingSession.effective_from == TradingSession.effective_to,
                    )
                )
        for values in prepared.sessions:
            _upsert(
                session,
                TradingSession,
                {
                    "exchange_code": values["exchange_code"],
                    "instrument_symbol": values["instrument_symbol"],
                    "session_name": values["session_name"],
                    "start_time": values["start_time"],
                    "end_time": values["end_time"],
                    "effective_from": values["effective_from"],
                },
                values,
            )
        if not preserve_equal:
            session.execute(
                delete(MainContractMap).where(
                    MainContractMap.symbol.in_(prepared.products),
                    MainContractMap.trade_date == prepared.trading_day,
                )
            )
        self.catalog.upsert_main_contracts(prepared.main_contracts)
        session.flush()


def _historical_session_replacement_days(
    snapshot: MetadataSnapshot,
    products: tuple[str, ...],
    through: date,
    floors: Mapping[str, date],
    exchanges: Mapping[str, str],
) -> dict[str, tuple[date, ...]]:
    """Prove the adapter's explicit windows, never infer coverage from returned rows."""
    code = "HISTORICAL_SESSION_REPLACEMENT_UNPROVEN"
    starts = snapshot.main_contract_starts
    if (
        not products
        or type(through) is not date
        or set(starts) != set(products)
        or set(floors) != set(products)
    ):
        raise ValueError(code)
    required_calendar: set[tuple[str, date]] = set()
    for symbol in products:
        lower = starts[symbol]
        if (
            type(lower) is not date
            or type(floors[symbol]) is not date
            or not floors[symbol] <= lower <= through
        ):
            raise ValueError(code)
        required_calendar.update(
            (exchanges[symbol], lower + timedelta(days=offset))
            for offset in range((through - lower).days + 1)
        )
    calendars: dict[tuple[str, date], bool] = {}
    for row in snapshot.calendars:
        key = (row["exchange_code"], row["trade_date"])
        if key not in required_calendar:
            continue  # Previous-month and future ISO-week context remains valid.
        if (
            key in calendars
            or row.get("provider") != "rqdata"
            or type(row.get("is_trading_day")) is not bool
        ):
            raise ValueError(code)
        calendars[key] = row["is_trading_day"]
    if set(calendars) != required_calendar:
        raise ValueError(code)
    expected = {
        (symbol, day)
        for symbol in products
        for (exchange, day), trading in calendars.items()
        if exchange == exchanges[symbol]
        and starts[symbol] <= day <= through
        and trading
    }
    if any(
        not any(candidate == symbol for candidate, _ in expected) for symbol in products
    ):
        raise ValueError(code)
    maps: set[tuple[str, date]] = set()
    for symbol, day, contract in snapshot.main_contracts:
        key = (symbol, day)
        if (
            key not in expected
            or key in maps
            or normalize_contract_for_symbol(symbol, contract) is None
        ):
            raise ValueError(code)
        maps.add(key)
    if maps != expected:
        raise ValueError(code)
    identities: set[tuple[object, ...]] = set()
    covered: set[tuple[str, date]] = set()
    for row in snapshot.sessions:
        session_symbol, session_day = (
            row.get("instrument_symbol"),
            row.get("effective_from"),
        )
        start, end = row.get("start_time"), row.get("end_time")
        if (
            not isinstance(session_symbol, str)
            or type(session_day) is not date
            or (session_symbol, session_day) not in expected
            or row.get("effective_to") != session_day
            or row.get("exchange_code") != exchanges[session_symbol]
            or row.get("provider") != "rqdata"
            or row.get("is_active") is not True
            or not isinstance(row.get("session_name"), str)
            or not row["session_name"].strip()
            or not isinstance(start, time)
            or not isinstance(end, time)
            or start.tzinfo is not None
            or end.tzinfo is not None
            or start == end
            or start.second
            or start.microsecond
            or end.second
            or end.microsecond
            or type(row.get("crosses_midnight")) is not bool
            or row["crosses_midnight"] != (end < start)
        ):
            raise ValueError(code)
        identity = (
            row["exchange_code"],
            session_symbol,
            row["session_name"],
            start,
            end,
            session_day,
        )
        if identity in identities:
            raise ValueError(code)
        identities.add(identity)
        covered.add((session_symbol, session_day))
    if covered != expected:
        raise ValueError(code)
    return {
        symbol: tuple(sorted(day for candidate, day in expected if candidate == symbol))
        for symbol in products
    }


def calendar_session_index(sessions) -> dict[tuple[str, date], list[Mapping[str, Any]]]:
    """Index source evidence once; broad historical snapshots may span many years."""
    result: dict[tuple[str, date], list[Mapping[str, Any]]] = {}
    for row in sessions:
        result.setdefault((row["exchange_code"], row["effective_from"]), []).append(row)
    return result


def calendar_night_fact(values: Mapping[str, Any], sessions) -> bool | None:
    """Resolve an exchange/day only from same-day positive or complete negative evidence.

    night_session_products is the provider's complete active exchange product universe,
    never merely the requested subset. It is transient source evidence, not a DB column.
    """
    if values["is_trading_day"] is False:
        return False
    day = values["trade_date"]
    exact = tuple(
        row
        for row in sessions
        if row["exchange_code"] == values["exchange_code"]
        and row["effective_from"] == day
        and row["effective_to"] == day
        and row.get("is_active") is True
        and row.get("provider") == "rqdata"
    )
    if any(row["start_time"] >= time(18) or row["crosses_midnight"] for row in exact):
        return True
    universe = values.get("night_session_products", ())
    if (
        isinstance(universe, tuple)
        and universe
        and all(isinstance(symbol, str) and symbol for symbol in universe)
        and set(universe) <= {row["instrument_symbol"] for row in exact}
    ):
        return False
    return None


def _upsert_calendar(session, values: Mapping[str, Any], sessions) -> None:
    """Preserve unknown shared facts; reject missing authority and explicit conflicts."""
    identity = {key: values[key] for key in ("exchange_code", "trade_date")}
    row = session.scalar(
        select(TradingCalendar)
        .where(
            *(getattr(TradingCalendar, key) == value for key, value in identity.items())
        )
        .with_for_update()
    )
    fact = calendar_night_fact(values, sessions)
    claimed = values.get("has_night_session")
    if claimed is not None and (type(claimed) is not bool or claimed is not fact):
        raise CalendarNightAuthorityError(
            values["exchange_code"], values["trade_date"], "SOURCE_CLAIM_MISMATCH"
        )
    if row is not None:
        if row.is_trading_day != values["is_trading_day"] or (
            fact is not None and row.has_night_session != fact
        ):
            raise ValueError("CALENDAR_SOURCE_CONFLICT")
        return
    if fact is None:
        universe = values.get("night_session_products")
        reason = (
            "SESSION_COVERAGE_INCOMPLETE"
            if isinstance(universe, tuple) and universe else "UNIVERSE_UNPROVEN"
        )
        raise CalendarNightAuthorityError(
            values["exchange_code"], values["trade_date"], reason
        )
    payload = {
        key: value for key, value in values.items() if key != "night_session_products"
    }
    payload["has_night_session"] = fact
    session.add(TradingCalendar(**payload))


def _upsert(
    session, model, identity: Mapping[str, object], values: Mapping[str, Any]
) -> None:
    """按 identity 字段查找行，存在则更新全部列，否则插入新行。"""
    row = session.scalar(
        select(model).where(
            *(getattr(model, field) == value for field, value in identity.items())
        )
    )
    payload = dict(values)
    if row is None:
        session.add(model(**payload))
        return
    for field, value in payload.items():
        setattr(row, field, value)


def _normalized_products(products: tuple[str, ...]) -> tuple[str, ...]:
    """规范化受限同步的显式品种清单，拒绝空值或非字符串输入。"""
    if not products or any(
        not isinstance(item, str) or not item.strip() for item in products
    ):
        raise ValueError("CURRENT_DAY_PRODUCTS_INVALID")
    return tuple(dict.fromkeys(item.strip().lower() for item in products))


def _existing_product_exchanges(
    session,
    products: tuple[str, ...],
) -> dict[str, str]:
    """受限写入只接受已在 Catalog 中确立身份的 Instrument/Exchange。"""
    rows = tuple(
        session.scalars(select(Instrument).where(Instrument.symbol.in_(products)))
    )
    exchanges = {row.symbol: row.exchange_code for row in rows}
    if set(exchanges) != set(products) or any(
        not value for value in exchanges.values()
    ):
        raise ValueError("CURRENT_DAY_INSTRUMENT_IDENTITY_INVALID")
    return exchanges


def _current_calendar_context(
    snapshot: MetadataSnapshot,
    trading_day: date,
    expected_exchanges: set[str],
) -> tuple[tuple[dict[str, Any], ...], dict[str, date]]:
    """验证当天至 ISO 周日/下一交易日的连续 Calendar 上下文。"""
    week_end = trading_day + timedelta(days=7 - trading_day.isoweekday())
    values_by_key: dict[tuple[str, date], dict[str, Any]] = {}
    for raw in snapshot.calendars:
        day = raw.get("trade_date")
        if type(day) is not date or day < trading_day:
            continue
        exchange = raw.get("exchange_code")
        if not isinstance(exchange, str) or exchange not in expected_exchanges:
            raise ValueError("CURRENT_DAY_CALENDAR_INVALID")
        key = (exchange, day)
        if key in values_by_key:
            raise ValueError("CURRENT_DAY_CALENDAR_INVALID")
        if (
            not isinstance(raw.get("is_trading_day"), bool)
            or (
                raw.get("has_night_session") is not None
                and not isinstance(raw.get("has_night_session"), bool)
            )
            or (day == trading_day and raw["is_trading_day"] is not True)
        ):
            raise ValueError("CURRENT_DAY_CALENDAR_INVALID")
        values_by_key[key] = dict(raw)

    next_trading_days: dict[str, date] = {}
    for exchange in expected_exchanges:
        next_day = next(
            (
                day
                for candidate_exchange, day in sorted(values_by_key)
                if candidate_exchange == exchange
                and day > trading_day
                and values_by_key[(candidate_exchange, day)]["is_trading_day"] is True
            ),
            None,
        )
        if next_day is None:
            raise ValueError("CURRENT_DAY_CALENDAR_INVALID")
        next_trading_days[exchange] = next_day

    context_end = max(week_end, *next_trading_days.values())
    expected_days = tuple(
        trading_day + timedelta(days=offset)
        for offset in range((context_end - trading_day).days + 1)
    )
    expected_keys = {
        (exchange, day) for exchange in expected_exchanges for day in expected_days
    }
    values_by_key = {
        key: values for key, values in values_by_key.items() if key[1] <= context_end
    }
    if set(values_by_key) != expected_keys:
        raise ValueError("CURRENT_DAY_CALENDAR_INVALID")
    return (
        tuple(values_by_key[key] for key in sorted(values_by_key)),
        next_trading_days,
    )


def _current_and_next_sessions(
    snapshot: MetadataSnapshot,
    products: tuple[str, ...],
    exchanges: Mapping[str, str],
    trading_day: date,
    next_trading_days: Mapping[str, date],
) -> tuple[dict[str, Any], ...]:
    """提取当天与下一交易日 Session；半开或跨日 provider 行 fail-closed。"""
    values: list[dict[str, Any]] = []
    seen: set[tuple[object, ...]] = set()
    covered: set[tuple[str, date]] = set()
    expected = set(products)
    expected_days = {
        (symbol, day)
        for symbol in products
        for day in (trading_day, next_trading_days[exchanges[symbol]])
    }
    authority_products = {
        (row["exchange_code"], row["trade_date"]): set(row["night_session_products"])
        for row in snapshot.calendars
        if isinstance(row.get("night_session_products"), tuple)
        and type(row.get("trade_date")) is date
    }
    for raw in snapshot.sessions:
        symbol = raw.get("instrument_symbol")
        effective_from = raw.get("effective_from")
        effective_to = raw.get("effective_to")
        touches_day = any(
            effective_from == day or effective_to == day for _, day in expected_days
        )
        if not isinstance(symbol, str) or symbol not in expected:
            if touches_day:
                # Calendar authority context is source-backed but never enters
                # the operational Session write set.
                if (
                    not isinstance(symbol, str)
                    or type(effective_from) is not date
                    or effective_to != effective_from
                    or symbol not in authority_products.get(
                        (raw.get("exchange_code"), effective_from), set()
                    )
                    or raw.get("provider") != "rqdata"
                    or raw.get("is_active") is not True
                    or not isinstance(raw.get("session_name"), str)
                    or not raw["session_name"].strip()
                    or not isinstance(raw.get("start_time"), time)
                    or not isinstance(raw.get("end_time"), time)
                    or type(raw.get("crosses_midnight")) is not bool
                ):
                    raise ValueError("CURRENT_DAY_TRADING_SESSION_INVALID")
            continue
        if type(effective_from) is not date or type(effective_to) is not date:
            raise ValueError("CURRENT_DAY_TRADING_SESSION_INVALID")
        if (symbol, effective_from) not in expected_days:
            continue
        if effective_to != effective_from:
            raise ValueError("CURRENT_DAY_TRADING_SESSION_INVALID")
        if (
            raw.get("exchange_code") != exchanges[symbol]
            or not isinstance(raw.get("session_name"), str)
            or not raw["session_name"].strip()
            or not isinstance(raw.get("start_time"), time)
            or not isinstance(raw.get("end_time"), time)
            or not isinstance(raw.get("crosses_midnight"), bool)
            or not isinstance(raw.get("is_active"), bool)
        ):
            raise ValueError("CURRENT_DAY_TRADING_SESSION_INVALID")
        identity = (
            raw["exchange_code"],
            symbol,
            raw["session_name"],
            raw["start_time"],
            raw["end_time"],
            effective_from,
        )
        if identity in seen:
            raise ValueError("CURRENT_DAY_TRADING_SESSION_INVALID")
        seen.add(identity)
        covered.add((symbol, effective_from))
        values.append(dict(raw))
    missing = expected_days - covered
    if missing and all(day != trading_day for _, day in missing):
        raise InfrastructureError("NEXT_TRADING_SESSION_NOT_READY")
    if missing:
        raise ValueError("CURRENT_DAY_TRADING_SESSION_INVALID")
    return tuple(values)


def _current_day_main_contracts(
    session,
    snapshot: MetadataSnapshot,
    products: tuple[str, ...],
    trading_day: date,
) -> tuple[tuple[str, date, str], ...]:
    """提取当天唯一 rank-1 映射，并拒绝缺失、重复或非当天 window。"""
    expected = set(products)
    if set(snapshot.main_contract_starts) != expected or any(
        snapshot.main_contract_starts.get(symbol) != trading_day for symbol in products
    ):
        raise ValueError("CURRENT_DAY_MAIN_CONTRACT_MAP_INVALID")
    values: dict[str, tuple[str, date, str]] = {}
    for row in snapshot.main_contracts:
        try:
            raw_symbol, row_day, raw_contract = row
        except (TypeError, ValueError) as exc:
            raise ValueError("CURRENT_DAY_MAIN_CONTRACT_MAP_INVALID") from exc
        if row_day != trading_day:
            continue
        if not isinstance(raw_symbol, str) or not isinstance(raw_contract, str):
            raise ValueError("CURRENT_DAY_MAIN_CONTRACT_MAP_INVALID")
        symbol = raw_symbol.strip().lower()
        contract = raw_contract.strip().upper()
        if symbol not in expected or not contract or symbol in values:
            raise ValueError("CURRENT_DAY_MAIN_CONTRACT_MAP_INVALID")
        values[symbol] = (symbol, trading_day, contract)
    if set(values) != expected:
        raise ValueError("CURRENT_DAY_MAIN_CONTRACT_MAP_INVALID")
    existing_contracts = {
        (row.instrument_symbol, row.contract_code.upper())
        for row in session.scalars(
            select(Contract).where(Contract.instrument_symbol.in_(products))
        )
    }
    if any(
        (symbol, contract) not in existing_contracts
        for symbol, _, contract in values.values()
    ):
        raise ValueError("CURRENT_DAY_MAIN_CONTRACT_MAP_INVALID")
    return tuple(values[symbol] for symbol in products)

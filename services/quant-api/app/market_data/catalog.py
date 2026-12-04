"""八表 Catalog 访问层（数据核心 V2 元数据与分区索引）。

``MarketCatalog`` 封装 PostgreSQL 八表中的市场相关表：
``MarketDataset`` / ``MarketPartition``（物理数据集与月分区索引）、
``MainContractMap``（主力映射）、``Instrument`` / ``TradingCalendar``（交易日语义）。

职责边界：
- 将 ``DatasetKey`` 解析为分区列表与 Parquet 相对 URI（禁止绝对路径与根目录逃逸）；
- 提供维护期 advisory lock，避免并发发布破坏分区一致性；
- 不读取 Parquet 内容（由 ``CanonicalMonthlyStore`` 负责）。
"""

from __future__ import annotations

from app.read_timings import timed

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.market_data.aggregation import SessionWindow
from app.market_data.domain import BarFrequency, DatasetKey, DatasetKind
from app.market_data.session_clock import (
    SessionClockError,
    SessionWindowBatch,
)
from app.market_data.storage import PublishedPartition
from app.market_data.source_quality import SourceQualityFact, source_quality_fact_from_record
from app.models import (
    Contract,
    Instrument,
    MainContractMap,
    MarketDataset,
    MarketPartition,
    TradingCalendar,
)


class CatalogError(RuntimeError):
    """Catalog 层配置或路径类错误（如分区 URI 越界、品种无交易所）。"""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


# 全库唯一的维护 advisory lock 键，与业务数据无关联
_MAINTENANCE_LOCK_KEY = 4_902_608_003_600_001
SHANGHAI = ZoneInfo("Asia/Shanghai")


class MaintenanceLease:
    """维护锁租约：调用方须在任务结束时 ``release()`` 释放 PostgreSQL advisory lock。"""

    def release(self) -> None:
        raise NotImplementedError

    def assert_held(self) -> None:
        raise NotImplementedError


class _NoopMaintenanceLease(MaintenanceLease):
    """非 PostgreSQL 方言下的空实现（测试/SQLite 不持锁）。"""

    def release(self) -> None:
        return None

    def assert_held(self) -> None:
        return None


class _PostgresMaintenanceLease(MaintenanceLease):
    """持有 ``pg_try_advisory_lock`` 的专用连接，释放时解锁并可选择关闭连接。"""

    def __init__(self, connection: Connection, *, close_on_release: bool) -> None:
        self._connection = connection
        self._close_on_release = close_on_release
        self._released = False

    def assert_held(self) -> None:
        if self._released or self._connection.closed or self._connection.invalidated:
            raise RuntimeError('MAINTENANCE_LEASE_LOST')
        held = self._connection.scalar(text(
            "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE locktype='advisory' "
            "AND pid=pg_backend_pid() AND classid::bigint=:high "
            "AND objid::bigint=:low AND objsubid=1 AND granted)"),
            {'high':_MAINTENANCE_LOCK_KEY >> 32, 'low':_MAINTENANCE_LOCK_KEY & 0xffffffff})
        if held is not True:
            raise RuntimeError('MAINTENANCE_LEASE_LOST')

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        try:
            released = self._connection.execute(
                text("SELECT pg_advisory_unlock(:key)"),
                {"key": _MAINTENANCE_LOCK_KEY},
            ).scalar_one()
            if released is not True:
                raise RuntimeError("MAINTENANCE_LEASE_RELEASE_UNVERIFIED")
        except BaseException:
            # A rollback/close alone returns a session-level lock to the pool.
            # Discard the DBAPI connection whenever unlock was not proved.
            self._connection.invalidate()
            raise
        finally:
            if self._close_on_release:
                self._connection.close()


@dataclass(frozen=True, slots=True)
class CatalogPartition:
    """单个月分区在 Catalog 中的解析结果（含 coverage 与物理文件路径）。"""

    dataset: DatasetKey
    year: int
    month: int
    coverage_start: datetime | None
    coverage_end: datetime | None
    file_path: Path
    row_count: int
    source_coverage_start: datetime | None = None
    source_coverage_end: datetime | None = None
    source_quality: tuple[SourceQualityFact, ...] = ()
    source_quality_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class MainMapFact:
    """主力映射只读事实行：品种 + 交易日 + 当日 rank-1 合约代码。"""

    symbol: str
    trade_date: date
    contract: str


@dataclass(frozen=True, slots=True)
class ContractFact:
    """具体合约的只读身份与有效生命周期事实。"""

    symbol: str
    contract: str
    exchange: str
    provider: str
    listed_date: date
    expired_date: date


class MarketCatalog:
    """市场数据 Catalog 门面：数据集注册、分区索引、主力映射与交易日查询。"""

    def __init__(self, session: Session, canonical_root: Path) -> None:
        self.session = session
        self.canonical_root = canonical_root.resolve()
        self.maintenance_caller = "market-catalog"

    def acquire_maintenance_lock(self, *, caller: str | None = None) -> MaintenanceLease | None:
        """尝试获取全局维护锁；未获取到返回 ``None``（另一维护任务进行中）。

        PostgreSQL 使用 session 级 advisory lock；非 PG 方言返回 noop 租约便于单测。
        """
        caller = self.maintenance_caller if caller is None else caller
        if not caller or len(caller) > 40 or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for c in caller):
            raise ValueError("MAINTENANCE_CALLER_INVALID")
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            return _NoopMaintenanceLease()
        connection = bind.connect() if isinstance(bind, Engine) else bind
        close_on_release = isinstance(bind, Engine)
        try:
            if close_on_release:
                connection.execute(text("SELECT set_config('application_name', :name, true)"),
                                   {"name": "guiyi-maintenance:" + caller})
            acquired = connection.execute(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": _MAINTENANCE_LOCK_KEY},
            ).scalar_one()
            if not acquired:
                if close_on_release:
                    connection.close()
                return None
            return _PostgresMaintenanceLease(
                connection,
                close_on_release=close_on_release,
            )
        except BaseException:
            connection.invalidate()
            if close_on_release:
                connection.close()
            raise

    @timed("catalog")
    def dataset_row(
        self, key: DatasetKey, *, create: bool = False
    ) -> MarketDataset | None:
        """按四元组查找 ``MarketDataset``；``create=True`` 时不存在则插入并 flush。"""
        row = self.session.scalar(
            select(MarketDataset).where(
                MarketDataset.kind == key.kind.value,
                MarketDataset.symbol == key.symbol,
                MarketDataset.series_or_contract == key.series_or_contract,
                MarketDataset.frequency == key.frequency.value,
            )
        )
        if row is None and create:
            row = MarketDataset(
                kind=key.kind.value,
                symbol=key.symbol,
                series_or_contract=key.series_or_contract,
                frequency=key.frequency.value,
            )
            self.session.add(row)
            self.session.flush()
        return row

    @timed("catalog")
    def physical_contract_directory(self, symbol: str) -> dict[str, list[str]]:
        """Catalog Datasets with published price coverage, grouped by verified physical identity."""
        rows = self.session.execute(
            select(Contract.contract_code, MarketDataset.frequency)
            .join(MarketDataset, (MarketDataset.symbol == Contract.instrument_symbol)
                  & (MarketDataset.series_or_contract == Contract.contract_code))
            .join(MarketPartition, MarketPartition.dataset_id == MarketDataset.id)
            .join(Instrument, Instrument.symbol == Contract.instrument_symbol)
            .where(
                Contract.instrument_symbol == symbol,
                Contract.provider == "rqdata",
                Contract.exchange_code == Instrument.exchange_code,
                Instrument.is_active.is_(True),
                Contract.listed_date < Contract.expired_date,
                MarketDataset.kind == DatasetKind.CONTRACT.value,
                MarketDataset.frequency.in_(tuple(frequency.value for frequency in BarFrequency)),
                MarketPartition.row_count > 0,
                MarketPartition.coverage_start.is_not(None),
                MarketPartition.coverage_end.is_not(None),
            )
            .distinct()
            .order_by(Contract.contract_code.desc(), MarketDataset.frequency)
        )
        result: dict[str, list[str]] = {}
        for contract, frequency in rows:
            result.setdefault(contract, []).append(frequency)
        return result

    @timed("catalog")
    def contract_fact(self, symbol: str, contract: str) -> ContractFact:
        """解析唯一具体合约身份与 ``[listed_date, expired_date)`` 生命周期。"""
        normalized_symbol = symbol.strip().lower()
        normalized_contract = contract.strip().upper()
        row = self.session.scalar(
            select(Contract).where(Contract.contract_code == normalized_contract)
        )
        if row is None:
            raise CatalogError("CONTRACT_NOT_FOUND")
        if row.instrument_symbol.strip().lower() != normalized_symbol:
            raise CatalogError("CONTRACT_SYMBOL_MISMATCH")
        provider = (row.provider or "").strip().lower()
        if provider != "rqdata":
            raise CatalogError("CONTRACT_PROVIDER_UNSUPPORTED")
        if row.listed_date is None or row.expired_date is None:
            raise CatalogError("CONTRACT_METADATA_MISSING")
        if row.listed_date >= row.expired_date:
            raise CatalogError("CONTRACT_ACTIVE_WINDOW_MISSING")
        return ContractFact(
            symbol=normalized_symbol,
            contract=normalized_contract,
            exchange=row.exchange_code,
            provider=provider,
            listed_date=row.listed_date,
            expired_date=row.expired_date,
        )

    def register_partition(self, partition: PublishedPartition) -> None:
        """将一次成功发布的月分区写入/更新 ``MarketPartition``（coverage、URI、行数）。"""
        dataset = self.dataset_row(partition.dataset, create=True)
        assert dataset is not None
        row = self.session.scalar(
            select(MarketPartition).where(
                MarketPartition.dataset_id == dataset.id,
                MarketPartition.year == partition.year,
                MarketPartition.month == partition.month,
            )
        )
        values = {
            "coverage_start": partition.coverage_start,
            "coverage_end": partition.coverage_end,
            "file_uri": self._relative_uri(partition.parquet_path),
            "row_count": partition.row_count,
            "source_coverage_start": partition.source_coverage_start,
            "source_coverage_end": partition.source_coverage_end,
            "source_quality": [item.to_record() for item in partition.source_quality] if partition.source_quality else None,
            "source_quality_sha256": partition.source_quality_sha256,
        }
        if row is None:
            self.session.add(
                MarketPartition(
                    dataset_id=dataset.id,
                    year=partition.year,
                    month=partition.month,
                    **values,
                )
            )
        else:
            for field, value in values.items():
                setattr(row, field, value)
        self.session.flush()

    @timed("catalog")
    def partitions(
        self,
        key: DatasetKey,
        start: datetime,
        end: datetime,
    ) -> tuple[CatalogPartition, ...]:
        """返回与查询窗口相交的月分区，按年月升序。

        相交条件：``coverage_end > start`` 且 ``coverage_start <= end``（半开窗口友好）。
        数据集未注册时返回空元组，由上层决定视为缺失。
        """
        dataset = self.dataset_row(key)
        if dataset is None:
            return ()
        rows = self.session.scalars(
            select(MarketPartition)
            .where(
                MarketPartition.dataset_id == dataset.id,
                func.coalesce(MarketPartition.source_coverage_end, MarketPartition.coverage_end) > start,
                func.coalesce(MarketPartition.source_coverage_start, MarketPartition.coverage_start) <= end,
            )
            .order_by(MarketPartition.year, MarketPartition.month)
        )
        return tuple(self._partition(key, row) for row in rows)

    @timed("catalog")
    def all_partitions(self, key: DatasetKey) -> tuple[CatalogPartition, ...]:
        """返回某数据集的全部月分区（维护/审计用，不做时间过滤）。"""
        dataset = self.dataset_row(key)
        if dataset is None:
            return ()
        rows = self.session.scalars(
            select(MarketPartition)
            .where(MarketPartition.dataset_id == dataset.id)
            .order_by(MarketPartition.year, MarketPartition.month)
        )
        return tuple(self._partition(key, row) for row in rows)

    def month_partition(self, key: DatasetKey, year: int, month: int) -> CatalogPartition | None:
        """Resolve the registered partition by trading month, including empty price coverage."""
        dataset = self.dataset_row(key)
        if dataset is None:
            return None
        row = self.session.scalar(select(MarketPartition).where(
            MarketPartition.dataset_id == dataset.id,
            MarketPartition.year == year,
            MarketPartition.month == month,
        ))
        return self._partition(key, row) if row is not None else None

    def contract_metadata_page(self, symbol: str, *, before: str | None, limit: int) -> dict:
        exchange = self.exchange_for_symbol(symbol)
        query = select(Contract).where(
            Contract.instrument_symbol == symbol,
            Contract.exchange_code == exchange,
            Contract.provider == "rqdata",
            Contract.contract_code.regexp_match(r"^[A-Z]{1,8}[0-9]{1,2}(0[1-9]|1[0-2])$"),
        )
        if before is not None:
            query = query.where(Contract.contract_code < before)
        rows = self.session.scalars(query.order_by(Contract.contract_code.desc()).limit(limit + 1)).all()
        return {
            "items": [
                {"contract": row.contract_code, "month": row.contract_month,
                 "listed_date": row.listed_date, "expired_date": row.expired_date,
                 "multiplier": row.contract_multiplier}
                for row in rows[:limit]
            ],
            "next_before": rows[limit - 1].contract_code if len(rows) > limit else None,
        }

    @timed("catalog")
    def product_partitions(self, symbol: str) -> tuple[CatalogPartition, ...]:
        """One metadata-only inventory for bounded maintenance; never reads files."""
        rows = self.session.execute(
            select(MarketDataset, MarketPartition)
            .join(MarketPartition, MarketPartition.dataset_id == MarketDataset.id)
            .where(MarketDataset.symbol == symbol.strip().lower())
            .order_by(MarketPartition.year, MarketPartition.month)
        )
        return tuple(
            self._partition(DatasetKey(
                DatasetKind(dataset.kind), dataset.symbol,
                dataset.series_or_contract, BarFrequency(dataset.frequency),
            ), partition)
            for dataset, partition in rows
        )

    @timed("catalog")
    def partitions_before(
        self,
        key: DatasetKey,
        before: datetime | None,
    ) -> tuple[CatalogPartition, ...]:
        """返回游标前可能含目标 bars 的物理分区，按最新月份优先。"""
        dataset = self.dataset_row(key)
        if dataset is None:
            return ()
        statement = select(MarketPartition).where(MarketPartition.dataset_id == dataset.id)
        if before is not None:
            statement = statement.where(func.coalesce(MarketPartition.source_coverage_start, MarketPartition.coverage_start) < before)
        rows = self.session.scalars(
            statement.order_by(MarketPartition.year.desc(), MarketPartition.month.desc())
        )
        return tuple(self._partition(key, row) for row in rows)

    @timed("catalog")
    def contract_partitions_before(
        self,
        symbol: str,
        frequency: BarFrequency,
        before: datetime | None,
    ) -> tuple[CatalogPartition, ...]:
        """返回品种的具体合约分区，按最新月份优先且仅经 Catalog 定位。"""
        return tuple(self.iter_contract_partitions_before(symbol, frequency, before))

    def iter_contract_partitions_before(
        self, symbol: str, frequency: BarFrequency, before: datetime | None,
    ):
        """Decode partition metadata in month order as the reader needs it."""
        statement = (
            select(MarketDataset, MarketPartition)
            .join(MarketPartition, MarketPartition.dataset_id == MarketDataset.id)
            .where(
                MarketDataset.kind == DatasetKind.CONTRACT.value,
                MarketDataset.symbol == symbol.strip().lower(),
                MarketDataset.frequency == frequency.value,
            )
        )
        if before is not None:
            statement = statement.where(func.coalesce(MarketPartition.source_coverage_start, MarketPartition.coverage_start) < before)
        rows = self.session.execute(
            statement.order_by(MarketPartition.year.desc(), MarketPartition.month.desc())
        )
        try:
            for dataset, partition in rows:
                yield self._partition(
                    DatasetKey(
                        kind=DatasetKind.CONTRACT,
                        symbol=dataset.symbol,
                        series_or_contract=dataset.series_or_contract,
                        frequency=frequency,
                    ),
                    partition,
                )
        finally:
            rows.close()

    def upsert_main_contracts(self, rows: Iterable[tuple[str, date, str]]) -> None:
        """批量写入主力映射：按 (symbol, trade_date) 幂等更新合约代码与规则字段。"""
        for symbol_value, trade_date, contract in rows:
            symbol = symbol_value.strip().lower()
            contract_code = contract.strip().upper()
            row = self.session.scalar(
                select(MainContractMap).where(
                    MainContractMap.symbol == symbol,
                    MainContractMap.trade_date == trade_date,
                )
            )
            if row is None:
                self.session.add(
                    MainContractMap(
                        symbol=symbol,
                        trade_date=trade_date,
                        contract_code=contract_code,
                        rank=1,
                        rule="volume_open_interest",
                    )
                )
            else:
                row.contract_code = contract_code
                row.rank = 1
                row.rule = "volume_open_interest"
        self.session.flush()

    @timed("mapping")
    def main_map(self, symbol: str, start: date, end: date) -> tuple[MainMapFact, ...]:
        """查询日期闭区间内的主力映射，按交易日升序。"""
        rows = self.session.scalars(
            select(MainContractMap)
            .where(
                MainContractMap.symbol == symbol.strip().lower(),
                MainContractMap.trade_date >= start,
                MainContractMap.trade_date <= end,
                MainContractMap.rank == 1,
            )
            .order_by(MainContractMap.trade_date)
        )
        return tuple(
            MainMapFact(row.symbol, row.trade_date, row.contract_code) for row in rows
        )

    @timed("mapping")
    def main_map_before(
        self,
        symbol: str,
        before: datetime | None,
    ) -> tuple[MainMapFact, ...]:
        """读取游标当日及以前的正式 rank-1 主力映射事实。"""
        symbol = symbol.strip().lower()
        statement = select(MainContractMap.trade_date, MainContractMap.contract_code).where(
            MainContractMap.symbol == symbol,
            MainContractMap.rank == 1,
        )
        if before is not None:
            statement = statement.where(
                MainContractMap.trade_date <= before.astimezone(SHANGHAI).date()
            )
        rows = self.session.execute(statement.order_by(MainContractMap.trade_date))
        return tuple(
            MainMapFact(symbol, day, contract) for day, contract in rows
        )

    @timed("catalog")
    def exchange_for_symbol(self, symbol: str) -> str:
        """解析品种所属交易所代码；无活跃 ``Instrument`` 时 ``INSTRUMENT_EXCHANGE_MISSING``。"""
        exchange = self.session.scalar(
            select(Instrument.exchange_code).where(
                Instrument.symbol == symbol.strip().lower(),
                Instrument.is_active.is_(True),
            )
        )
        if exchange is None:
            raise CatalogError("INSTRUMENT_EXCHANGE_MISSING")
        return exchange

    @timed("session")
    def trading_days(self, symbol: str, start: date, end: date) -> tuple[date, ...]:
        """经品种反查交易所后，返回区间内 ``is_trading_day=True`` 的日期列表。"""
        exchange = self.exchange_for_symbol(symbol)
        return self._exchange_trading_days(exchange, start, end)

    def _exchange_trading_days(self, exchange: str, start: date, end: date) -> tuple[date, ...]:
        return tuple(
            self.session.scalars(
                select(TradingCalendar.trade_date)
                .where(
                    TradingCalendar.exchange_code == exchange,
                    TradingCalendar.trade_date >= start,
                    TradingCalendar.trade_date <= end,
                    TradingCalendar.is_trading_day.is_(True),
                )
                .order_by(TradingCalendar.trade_date)
            )
        )

    @timed("session")
    def calendar_days(
        self,
        symbol: str,
        start: date,
        end: date,
        *,
        provider: str | None = None,
    ) -> tuple[tuple[date, bool], ...]:
        """返回正式交易日历事实，含非交易日，供 coverage 缺口校验。"""
        exchange = self.exchange_for_symbol(symbol)
        query = select(TradingCalendar.trade_date, TradingCalendar.is_trading_day).where(
            TradingCalendar.exchange_code == exchange,
            TradingCalendar.trade_date >= start,
            TradingCalendar.trade_date <= end,
        )
        if provider is not None:
            query = query.where(TradingCalendar.provider == provider)
        rows = self.session.execute(query.order_by(TradingCalendar.trade_date))
        return tuple(rows.tuples().all())

    @timed("session")
    def trading_days_overlapping_window(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
    ) -> tuple[date, ...]:
        """返回实际 Session 与 ``(start, end]`` 相交的交易日。

        夜盘虽发生在前一自然日，但身份属于下一交易日；因此候选范围额外纳入
        ``end`` 自然日后的首个交易日，再以历史 Session 事实精确筛选。
        """
        return tuple(
            day
            for day, _ in self.session_windows_overlapping_window(symbol, start, end)
        )

    @timed("session")
    def session_windows_overlapping_window(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
        *,
        earliest: date | None = None,
        latest: date | None = None,
    ) -> tuple[tuple[date, tuple[SessionWindow, ...]], ...]:
        """Resolve Calendar/Session once and retain windows for completion checks."""
        exchange = self.exchange_for_symbol(symbol)
        start_day = start.astimezone(SHANGHAI).date()
        end_day = end.astimezone(SHANGHAI).date()
        candidates = list(self._exchange_trading_days(exchange, start_day, end_day))
        next_day = self.session.scalar(
            select(TradingCalendar.trade_date)
            .where(
                TradingCalendar.exchange_code == exchange,
                TradingCalendar.trade_date > end_day,
                TradingCalendar.is_trading_day.is_(True),
            )
            .order_by(TradingCalendar.trade_date)
            .limit(1)
        )
        if next_day is not None:
            candidates.append(next_day)
        # Bounds apply to trading-day identity, not the natural date of its night session.
        # Filter before requiring Session facts outside the requested Calendar horizon.
        candidate_days = tuple(
            day for day in dict.fromkeys(candidates)
            if (earliest is None or day >= earliest) and (latest is None or day <= latest)
        )
        batch = SessionWindowBatch(
            self.session, exchange=exchange, symbol=symbol, trading_days=candidate_days
        )
        result: list[tuple[date, tuple[SessionWindow, ...]]] = []
        for trading_day in candidate_days:
            try:
                windows = batch.windows(trading_day)
            except SessionClockError as exc:
                if (
                    trading_day > end_day
                    and self.session.scalar(
                        select(MainContractMap.id)
                        .where(
                            MainContractMap.symbol == symbol.strip().lower(),
                            MainContractMap.trade_date == trading_day,
                        )
                        .limit(1)
                    )
                    is None
                ):
                    continue
                raise CatalogError(exc.code) from exc
            if any(window.start < end and start < window.end for window in windows):
                result.append((trading_day, windows))
        return tuple(result)

    def missing_main_map_days(
        self, symbol: str, start: date, end: date
    ) -> tuple[date, ...]:
        """返回交易日历中存在但 ``MainContractMap`` 缺失的日期（actual_dominant 前置检查）。"""
        expected = self.trading_days(symbol, start, end)
        mapped = {item.trade_date for item in self.main_map(symbol, start, end)}
        return tuple(day for day in expected if day not in mapped)

    def _partition(self, key: DatasetKey, row: MarketPartition) -> CatalogPartition:
        """将 ORM 行转为值对象，并将 DB 中的 coverage 规范为 UTC aware。"""
        return CatalogPartition(
            dataset=key,
            year=row.year,
            month=row.month,
            coverage_start=_aware(row.coverage_start) if row.coverage_start is not None else None,
            coverage_end=_aware(row.coverage_end) if row.coverage_end is not None else None,
            file_path=self._resolve_uri(row.file_uri),
            row_count=row.row_count,
            source_coverage_start=_aware(row.source_coverage_start) if row.source_coverage_start is not None else None,
            source_coverage_end=_aware(row.source_coverage_end) if row.source_coverage_end is not None else None,
            source_quality=tuple(source_quality_fact_from_record(item) for item in row.source_quality or ()),
            source_quality_sha256=row.source_quality_sha256,
        )

    def _relative_uri(self, path: Path) -> str:
        """绝对路径必须位于 ``canonical_root`` 下，存库为 POSIX 相对 URI。"""
        resolved = path
        if ".." in path.parts or any(parent.is_symlink() for parent in (path, *path.parents)):
            raise CatalogError("PARTITION_URI_ESCAPE")
        try:
            return resolved.relative_to(self.canonical_root).as_posix()
        except ValueError as exc:
            raise CatalogError("PARTITION_OUTSIDE_CANONICAL_ROOT") from exc

    def _resolve_uri(self, uri: str) -> Path:
        """解析库内相对 URI 为绝对路径；禁止绝对 URI 与 ``..`` 逃逸 canonical 根。"""
        if Path(uri).is_absolute():
            raise CatalogError("ABSOLUTE_PARTITION_URI_FORBIDDEN")
        if ".." in Path(uri).parts:
            raise CatalogError("PARTITION_URI_ESCAPE")
        path = self.canonical_root / uri
        if self.canonical_root not in path.parents:
            raise CatalogError("PARTITION_URI_ESCAPE")
        return path


def _aware(value: datetime) -> datetime:
    """naive datetime 视为 UTC；已有偏移则归一化到 UTC。"""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)

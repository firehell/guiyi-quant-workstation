"""历史 canonical 数据的维护编排层（update / refresh / audit）。

本模块是「写路径」的应用服务，把 Catalog、月分区 Store、Coverage 期望、元数据同步与
RQData 拉取组装成可审计的维护流程。消费者（MarketDataService、Web）只读已发布分区；
任何缺口补齐、分区重写或 derived 聚合都必须经过这里的门禁。

职责边界
--------
HistoricalDataManager
    唯一维护入口：规划目标月分区、区分经 BarSource 获取的 base/weekly 目标与日内 1m 派生目标、
    调用 store.publish 完成校验与不可变候选安装，再 register_partition
    并 strict_verify 读回；普通 Catalog commit 是单分区可见点，显式合约 W1 可统一激活 D1/W1。
    apply=False 时只返回 planned 窗口，不写库与文件。

CoverageSource（Protocol，实现见 coverage_source.DatabaseCoverageSource）
    从交易所日历、会话模板与品种窗口推导「应有 bar_end」序列；不读 Parquet、不拉行情。
    maintenance 用它判断缺口、会话窗口与 metadata 是否齐备；缺口不得在此层静默填充。

BarSource / MetadataPort（Protocol，RQData 适配在 infrastructure）
    仅在 apply 路径向 RQData 请求 bars 或 metadata snapshot；配额耗尽等边界错误在此归一化，
    由 manager 决定 partial 停止或按 family 隔离失败。

维护 lease
    apply 的 update/refresh 必须先 acquire_maintenance_lock，避免并发写分区与 Catalog 行。
    拿不到锁时 fail-closed 返回 blocked，不降级为无锁写入。

fail-closed
    元数据/会话事实不齐、主力映射缺口、发布校验失败、全局存储错误或 strict 读回不一致
    均中止或隔离；不得用旧分区、跨频回退或静默截断窗口替代。
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
import hashlib
import json
import sys
from time import monotonic
from typing import Literal, Protocol, cast

from sqlalchemy.exc import SQLAlchemyError

from app.market_data.aggregation import AggregationError, SessionWindow, aggregate_from_1m
from app.market_data.catalog import CatalogPartition, ContractFact, MaintenanceLease, MarketCatalog
from app.market_data.domain import (
    INTRADAY_DERIVED_FREQUENCIES,
    PROVIDER_FETCH_FREQUENCIES,
    BarFrequency,
    CanonicalBar,
    DatasetKey,
    DatasetKind,
    SeriesKind,
    SeriesQuery,
)
from app.market_data.errors import InfrastructureError
from app.market_data.product_retirement import assert_products_not_retired
from app.market_data.operational_universe import load_active_products
from app.market_data.session_clock import SHANGHAI
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.market_data.storage import (
    CanonicalMonthlyStore,
    PublishRequest,
    StorageError,
)
from app.market_data.source_quality import (
    NonpositiveCloseFact,
    PriceUnavailableFact,
    SourceQualityFact,
)
from app.market_data.weekly_quality import (
    WEEKLY_SOURCE_CLASSIFICATION_VERSION,
    WEEKLY_SOURCE_CLASSIFICATION_VERSION_V2,
    classify_weekly_source,
    weekly_daily_revision_sha256,
)


class CoverageSource(Protocol):
    """期望 bar 边界与交易日会话的只读来源；实现通常绑定 DB 日历/会话/品种窗口。"""

    def product_start(self, symbol: str) -> date: ...
    def latest_complete_day(self, products: tuple[str, ...]) -> date: ...
    def latest_metadata_day(self, products: tuple[str, ...]) -> date: ...
    def metadata_complete(self, products: tuple[str, ...], through: date) -> bool: ...
    def require_historical_session_facts(
        self, products: tuple[str, ...], through: date
    ) -> None: ...
    def expected_bar_ends(
        self,
        key: DatasetKey,
        year: int,
        month: int,
        start: date,
        end: date,
    ) -> tuple[datetime, ...]: ...
    def expected_bar_ends_for_trading_days(
        self,
        key: DatasetKey,
        trading_days: tuple[date, ...],
    ) -> tuple[datetime, ...]: ...
    def trading_days_for_bar_ends(
        self,
        key: DatasetKey,
        ends: tuple[datetime, ...],
    ) -> tuple[date, ...]: ...
    def contract_trading_days(
        self,
        fact: ContractFact,
        start: date,
        end: date,
    ) -> tuple[date, ...]: ...
    def contract_expected_bar_ends(
        self,
        key: DatasetKey,
        fact: ContractFact,
        year: int,
        month: int,
        through: date,
    ) -> tuple[datetime, ...]: ...
    def contract_session_windows(
        self, key: DatasetKey, trading_day: date,
    ) -> tuple[SessionWindow, ...]: ...

    def sessions(
        self,
        key: DatasetKey,
        year: int,
        month: int,
        through: date | None = None,
    ): ...


class MetadataPort(Protocol):
    """元数据同步端口：在 coverage 判定不齐时从 provider 拉 snapshot 并落库。"""

    def synchronize(
        self,
        products: tuple[str, ...],
        through: date,
        starts: Mapping[str, date],
    ) -> date: ...

    def synchronize_current_day(
        self,
        products: tuple[str, ...],
        trading_day: date,
    ) -> date: ...


class BarSource(Protocol):
    """行情拉取端口：同批请求共享 provider 日行情快照。"""

    def fetch_many(
        self,
        requests: tuple[BarFetchRequest, ...],
    ) -> tuple[BarBatch, ...]: ...


@dataclass(frozen=True, slots=True)
class BarBatch:
    """单次 provider 拉取归一化后的 bar 批次。"""

    bars: tuple[CanonicalBar, ...]
    price_unavailable: tuple[PriceUnavailableFact, ...] = ()
    source_key: DatasetKey | None = None
    requested_ends: tuple[datetime, ...] | None = None


@dataclass(frozen=True, slots=True)
class BarFetchRequest:
    """一次 provider 逻辑请求；同一 fetch_many 调用内可复用底层日行情。"""

    key: DatasetKey
    expected: tuple[datetime, ...]
    expected_trading_days: tuple[date, ...] | None = None


@dataclass(frozen=True, slots=True)
class UpdateRequest:
    """批量增量更新：多品种、可选 since，through 缺省为最近完整交易日。"""

    products: tuple[str, ...]
    since: date | None
    through: date | None
    apply: bool = False
    sync_current_day_metadata: bool = False
    mode: Literal["full", "daily"] = "full"
    require_source_ready: bool = False


@dataclass(frozen=True, slots=True)
class MaintenanceProgressEvent:
    """Bounded, credential-free progress; counters never determine maintenance scope."""

    phase: Literal["planning", "reading", "provider", "publishing", "aggregation"]
    state: Literal["started", "completed", "failed", "interrupted"]
    symbol: str | None
    dataset: tuple[str, str, str, str] | None
    year: int | None
    month: int | None
    completed: int
    total: int | None
    elapsed_seconds: float


MaintenanceObserver = Callable[[MaintenanceProgressEvent], None]


class _ObserverFailure(RuntimeError):
    """Status persistence failure must escape family-level failure isolation."""


@dataclass(frozen=True, slots=True)
class RefreshRequest:
    """单品种强制重写窗口：无视现有缺口语义，按 force 规划整月 expected。"""

    symbol: str
    since: date
    through: date
    apply: bool = False


@dataclass(frozen=True, slots=True)
class AuditRequest:
    """只读审计请求：检查主力映射与分区完整性，不触发 provider 与写入。"""

    products: tuple[str, ...]
    through: date | None = None


@dataclass(frozen=True, slots=True)
class ContractWarmupRequest:
    symbol: str
    contract: str
    through: date
    expected_plan_sha256: str | None = None
    apply: bool = False
    frequency: str | BarFrequency | None = None


@dataclass(frozen=True, slots=True)
class ContractWarmupPlan:
    symbol: str
    contract: str
    provider: str
    listed_date: date
    expired_date: date
    requested_through: date
    effective_through: date
    target_windows: tuple[Mapping[str, object], ...]
    direct_target_count: int
    derived_target_count: int
    expected_bar_count: int
    provider_request_count: int
    plan_sha256: str
    frequency: str | None = None
    dependency_frequencies: tuple[str, ...] = ()
    frequencies: tuple[str, ...] = ()
    scope_diagnostics: tuple[Mapping[str, object], ...] = ()


@dataclass(frozen=True, slots=True)
class ContractWarmupResult:
    status: str
    readonly: bool
    plan: ContractWarmupPlan
    applied: int
    blocked: int
    failed: int
    provider_requests: int
    failures: tuple[Mapping[str, object], ...] = ()


@dataclass(frozen=True, slots=True)
class AuditFinding:
    """审计发现项：编码 + 数据集四元组 + 问题所在年月。"""

    code: str
    category: str
    dataset: tuple[str, str, str, str]
    year: int | None
    month: int | None


@dataclass(frozen=True, slots=True)
class AuditProgressEvent:
    """审计单品种进度的结构化 observer 值，不含 CLI 输出语义。"""

    state: str
    completed: int
    total: int
    symbol: str
    finding_count: int | None


AuditObserver = Callable[[AuditProgressEvent], None]


@dataclass(frozen=True, slots=True)
class MaintenanceResult:
    """维护动作统一结果：供 CLI/API 序列化与运维观测。"""

    action: str
    status: str
    through: date | None
    planned: int
    applied: int
    blocked: int
    failed: int
    provider_requests: int
    stop_reason: str | None = None
    findings: tuple[AuditFinding, ...] = ()
    failures: tuple[Mapping[str, object], ...] = ()
    target_windows: tuple[Mapping[str, object], ...] = ()

    def as_payload(self) -> dict[str, object]:
        """转为 schema_version=1 的 JSON 友好字典。"""
        return {
            "schema_version": 1,
            "action": self.action,
            "status": self.status,
            "through": self.through.isoformat() if self.through else None,
            "planned": self.planned,
            "applied": self.applied,
            "blocked": self.blocked,
            "failed": self.failed,
            "provider_requests": self.provider_requests,
            "stop_reason": self.stop_reason,
            "targets": [dict(item) for item in self.target_windows],
            "finding_count": len(self.findings),
            "findings": [
                {
                    "code": item.code,
                    "category": item.category,
                    "dataset": item.dataset,
                    "year": item.year,
                    "month": item.month,
                }
                for item in self.findings
            ],
            "failures": [dict(item) for item in self.failures],
        }


@dataclass(frozen=True, slots=True)
class DailyRecoveryResult:
    """Exact dry-run plan plus the literal outcome of one bounded recovery attempt."""

    maintenance: MaintenanceResult
    plan_sha256: str
    target_windows: tuple[Mapping[str, object], ...]
    readonly: bool

    @property
    def status(self) -> str:
        return self.maintenance.status

    @property
    def through(self) -> date | None:
        return self.maintenance.through

    @property
    def provider_requests(self) -> int:
        return self.maintenance.provider_requests

    def as_payload(self) -> dict[str, object]:
        payload = self.maintenance.as_payload()
        payload.update(
            {
                "command": "data.daily-recovery",
                "readonly": self.readonly,
                "plan_sha256": self.plan_sha256,
                "targets": [dict(item) for item in self.target_windows],
            }
        )
        return payload


def _daily_recovery_plan_sha256(
    target_windows: tuple[Mapping[str, object], ...],
) -> str:
    """Hash exactly the canonical target-window JSON required by the recovery CAS."""

    return hashlib.sha256(
        json.dumps(
            target_windows,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()


def _maintenance_locked(action: str, through: date) -> MaintenanceResult:
    """另一维护任务已持有 lease 时的标准 blocked 响应，避免无锁写入。"""
    return MaintenanceResult(
        action=action,
        status="blocked",
        through=through,
        planned=0,
        applied=0,
        blocked=1,
        failed=0,
        provider_requests=0,
        stop_reason="maintenance_locked",
    )


@dataclass(frozen=True, slots=True)
class _Target:
    """单个待处理月分区：期望序列、缺口子集与已有 bar（用于合并发布）。"""

    key: DatasetKey
    year: int
    month: int
    expected: tuple[datetime, ...]
    missing: tuple[datetime, ...]
    existing: tuple[CanonicalBar, ...]


@dataclass(frozen=True, slots=True)
class _DailyRecoveryGroup:
    """One frozen family-month unit, including any weekly D1 companions."""

    family: tuple[str, str, str]
    targets: tuple[_Target, ...]
    fetched: tuple[_Target, ...]
    intraday_derived: tuple[_Target, ...]
    fetch_groups: tuple[tuple[_Target, ...], ...]
    target_windows: tuple[Mapping[str, object], ...]


@dataclass(frozen=True, slots=True)
class _DailyRecoveryPlan:
    """Immutable target set used for both CAS identity and execution."""

    groups: tuple[_DailyRecoveryGroup, ...]
    target_windows: tuple[Mapping[str, object], ...]
    planned_targets: tuple[_Target, ...]


@dataclass(frozen=True, slots=True)
class _ContractPartitionClassification:
    """Mapped required 与 lifecycle-valid persisted 的单一分区分类结果。"""

    expected: tuple[datetime, ...]
    refresh_expected: tuple[datetime, ...]
    missing_mapped: tuple[datetime, ...]
    outside_lifecycle: bool


# 规划顺序：先日/周再 1m，使日内派生能在同族 1m 补齐后尽快触发。
_FREQUENCY_ORDER = (
    BarFrequency.D1,
    BarFrequency.W1,
    BarFrequency.M1,
    BarFrequency.M5,
    BarFrequency.M15,
    BarFrequency.M30,
    BarFrequency.H1,
)


def _contract_warmup_scope(
    requested: str | BarFrequency | None,
) -> tuple[str | None, tuple[str, ...], tuple[str, ...], tuple[BarFrequency, ...]]:
    """将显式 warm-up 范围收敛为唯一可验证的频率依赖闭包。"""
    if requested is None:
        return None, (), tuple(item.value for item in _FREQUENCY_ORDER), _FREQUENCY_ORDER
    try:
        frequency = BarFrequency(requested)
    except (TypeError, ValueError) as exc:
        raise ValueError("CONTRACT_WARMUP_FREQUENCY_INVALID") from exc
    planned: tuple[BarFrequency, ...]
    if frequency in (BarFrequency.M1, BarFrequency.D1):
        planned = (frequency,)
        dependencies: tuple[str, ...] = ()
    elif frequency is BarFrequency.W1:
        planned = (BarFrequency.D1, BarFrequency.W1)
        dependencies = (BarFrequency.D1.value,)
    elif frequency in (BarFrequency.M5, BarFrequency.M15, BarFrequency.M30, BarFrequency.H1):
        planned = (BarFrequency.M1, frequency)
        dependencies = (BarFrequency.M1.value,)
    else:
        raise ValueError("CONTRACT_WARMUP_FREQUENCY_INVALID")
    return (
        frequency.value,
        dependencies,
        tuple(item.value for item in planned),
        planned,
    )

_AUDIT_METADATA_CATEGORIES = {
    "HISTORICAL_SESSION_FACT_MISSING": ("metadata_session", "session"),
    "TRADING_SESSION_MISSING": ("metadata_session", "session"),
    "PREVIOUS_TRADING_DAY_MISSING": ("metadata_session", "session"),
    "TRADING_CALENDAR_MISSING": ("metadata_calendar", "calendar"),
    "COMPLETE_TRADING_DAY_MISSING": ("metadata_calendar", "calendar"),
    "PRODUCT_WINDOW_START_MISSING": ("metadata_window", "window"),
    "INSTRUMENT_EXCHANGE_MISSING": ("metadata_window", "exchange"),
}


def _audit_metadata_finding(exc: Exception, symbol: str) -> AuditFinding | None:
    """将已知只读 metadata 缺口转为 finding；未知异常保持 fail-closed。"""
    code = getattr(exc, "code", None)
    if not isinstance(code, str):
        return None
    classification = _AUDIT_METADATA_CATEGORIES.get(code)
    if classification is None:
        return None
    category, series = classification
    return AuditFinding(code, category, ("metadata", symbol, series, "1d"), None, None)


class ContractWarmupPlanner:
    """Read-only exact planner shared by maintenance and dependency diagnostics."""

    def __init__(
        self, *, catalog: MarketCatalog, store: CanonicalMonthlyStore,
        coverage: CoverageSource, check_budget: Callable[[], None] | None = None,
    ) -> None:
        self.catalog = catalog
        self.store = store
        self.coverage = coverage
        self._planning_check = check_budget or (lambda: None)

    def plan(self, request: ContractWarmupRequest) -> ContractWarmupPlan:
        if request.apply or request.expected_plan_sha256 is not None:
            raise ValueError("READONLY_PLAN_REQUIRED")
        return self._contract_warmup_plan(request)[0]

    def _contract_warmup_plan(
        self,
        request: ContractWarmupRequest,
    ) -> tuple[ContractWarmupPlan, tuple[_Target, ...]]:
        """只读构建 exact physical-contract 目标及稳定 plan identity。"""
        self._planning_check()
        symbol = request.symbol.strip().lower()
        contract = request.contract.strip().upper()
        assert_products_not_retired((symbol,))
        if symbol not in load_active_products():
            raise ValueError("CONTRACT_WARMUP_SYMBOL_INACTIVE")
        fact = self.catalog.contract_fact(symbol, contract)
        latest_complete = self.coverage.latest_complete_day((symbol,))
        if request.through > latest_complete:
            raise ValueError("CONTRACT_WARMUP_THROUGH_INCOMPLETE")
        effective_through = min(
            request.through,
            fact.expired_date - timedelta(days=1),
        )
        if fact.listed_date > effective_through:
            raise ValueError("CONTRACT_ACTIVE_WINDOW_MISSING")

        frequency, dependency_frequencies, frequencies, planned_frequencies = _contract_warmup_scope(
            request.frequency
        )
        targets: list[_Target] = []
        diagnostics: dict[tuple[DatasetKey, int, int], dict[str, object]] = {}
        weekly_quality_exclusions: list[tuple[str, str]] = []
        weekly_daily_partitions = (
            self.catalog.all_partitions(DatasetKey(
                DatasetKind.CONTRACT, symbol, contract, BarFrequency.D1,
            ))
            if BarFrequency.W1 in planned_frequencies else ()
        )
        daily_by_day: dict[date, CanonicalBar] = {}
        if BarFrequency.W1 in planned_frequencies:
            for partition in weekly_daily_partitions:
                bars, _ = self.store.read_catalog_partition_quality(partition)
                for bar in bars:
                    if bar.trading_day in daily_by_day:
                        raise StorageError("WEEKLY_DAILY_SOURCE_DUPLICATE")
                    daily_by_day[bar.trading_day] = bar
        for target_frequency in planned_frequencies:
            key = DatasetKey(
                DatasetKind.CONTRACT,
                symbol,
                contract,
                target_frequency,
            )
            for year, month in _months(fact.listed_date, effective_through):
                self._planning_check()
                expected = tuple(
                    item.astimezone(UTC)
                    for item in self.coverage.contract_expected_bar_ends(
                        key,
                        fact,
                        year,
                        month,
                        effective_through,
                    )
                )
                if not expected:
                    continue
                existing, physical_reason = self._existing_partition(key, year, month)
                quality_exclusions: dict[datetime, str] = {}
                if target_frequency is BarFrequency.W1:
                    for week_end in expected:
                        proof = self._weekly_price_interruption(
                            key, fact, week_end, weekly_daily_partitions,
                        )
                        if proof is not None:
                            if any(bar.bar_end == week_end for bar in existing):
                                raise ValueError("WEEKLY_SOURCE_BAR_CONFLICT")
                            quality_exclusions[week_end] = proof
                            weekly_quality_exclusions.append((week_end.isoformat(), proof))
                    expected = tuple(
                        end for end in expected if end not in quality_exclusions
                    )
                if physical_reason is not None:
                    diagnostics[key, year, month] = self._scope_diagnostic(
                        key, year, month, existing, physical_reason=physical_reason,
                        quality_exclusion_count=len(quality_exclusions),
                    )
                    if quality_exclusions:
                        diagnostics[key, year, month]["weekly_quality_interruptions"] = tuple(
                            {"week_end": end.isoformat(), "source_identity": proof}
                            for end, proof in sorted(quality_exclusions.items())
                        )
                    if expected:
                        targets.append(_Target(key, year, month, expected, expected, ()))
                    continue
                classification = self._classify_contract_partition(
                    key,
                    year,
                    month,
                    expected,
                    existing,
                    effective_through,
                )
                diagnostics[key, year, month] = self._scope_diagnostic(
                    key, year, month, existing, classification=classification,
                    quality_exclusion_count=len(quality_exclusions),
                )
                numeric_conflicts: tuple[datetime, ...] = ()
                if target_frequency is BarFrequency.W1:
                    numeric_conflicts = self._weekly_numeric_conflicts(
                        fact, existing, expected, daily_by_day,
                    )
                    if numeric_conflicts:
                        diagnostics[key, year, month]["reason_codes"] = (
                            *cast(tuple[str, ...], diagnostics[key, year, month]["reason_codes"]),
                            "WEEKLY_DAILY_VALUE_CONFLICT",
                        )
                if quality_exclusions:
                    diagnostics[key, year, month]["weekly_quality_interruptions"] = tuple(
                        {"week_end": end.isoformat(), "source_identity": proof}
                        for end, proof in sorted(quality_exclusions.items())
                    )
                if classification.outside_lifecycle:
                    targets.append(
                        _Target(
                            key,
                            year,
                            month,
                            classification.expected,
                            classification.expected,
                            (),
                        )
                    )
                elif classification.missing_mapped:
                    targets.append(
                        _Target(
                            key,
                            year,
                            month,
                            classification.expected,
                            tuple(sorted(set(classification.missing_mapped).union(numeric_conflicts))),
                            existing,
                        )
                    )
                elif numeric_conflicts:
                    targets.append(_Target(
                        key, year, month, classification.expected, numeric_conflicts, existing,
                    ))

        targets = self._with_contract_weekly_daily_context(
            targets,
            fact,
            effective_through,
            diagnostics,
        )
        target_windows = tuple(_contract_warmup_target_payload(item) for item in targets)
        weekly_input_revisions = ()
        if BarFrequency.W1 in planned_frequencies:
            weekly_key = DatasetKey(DatasetKind.CONTRACT, symbol, contract, BarFrequency.W1)
            weekly_input_revisions = tuple(
                self._partition_revision(partition)
                for partition in (*weekly_daily_partitions, *self.catalog.all_partitions(weekly_key))
            )
        plan_identity: Mapping[str, object] = {
            "schema_version": 2,
            "command": "data.contract-warmup",
            "symbol": symbol,
            "contract": contract,
            "provider": fact.provider,
            "listed_date": fact.listed_date.isoformat(),
            "expired_date": fact.expired_date.isoformat(),
            "requested_window": {
                "start": fact.listed_date.isoformat(),
                "through": request.through.isoformat(),
            },
            "effective_window": {
                "start": fact.listed_date.isoformat(),
                "through": effective_through.isoformat(),
            },
            "frequency": frequency,
            "dependency_frequencies": dependency_frequencies,
            "frequencies": frequencies,
            "targets": tuple(
                _contract_warmup_hash_target_payload(target) for target in targets
            ),
        }
        if weekly_input_revisions:
            plan_identity = {**plan_identity, "schema_version": 4,
                             "weekly_input_revisions": weekly_input_revisions}
        if weekly_quality_exclusions:
            plan_identity = {
                **plan_identity,
                "schema_version": 4 if weekly_input_revisions else 3,
                "weekly_quality_exclusions": tuple(weekly_quality_exclusions),
            }
        plan_sha256 = hashlib.sha256(
            json.dumps(
                plan_identity,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        direct_target_count = sum(
            target.key.frequency in PROVIDER_FETCH_FREQUENCIES for target in targets
        )
        target_keys = {(target.key, target.year, target.month) for target in targets}
        self._planning_check()
        return (
            ContractWarmupPlan(
                symbol=symbol,
                contract=contract,
                provider=fact.provider,
                listed_date=fact.listed_date,
                expired_date=fact.expired_date,
                requested_through=request.through,
                effective_through=effective_through,
                target_windows=target_windows,
                direct_target_count=direct_target_count,
                derived_target_count=len(targets) - direct_target_count,
                expected_bar_count=sum(len(target.expected) for target in targets),
                provider_request_count=direct_target_count,
                plan_sha256=plan_sha256,
                frequency=frequency,
                dependency_frequencies=dependency_frequencies,
                frequencies=frequencies,
                scope_diagnostics=tuple(
                    {**diagnostic, "planned": key in target_keys}
                    for key, diagnostic in diagnostics.items()
                ),
            ),
            tuple(targets),
        )

    def _weekly_numeric_conflicts(
        self,
        fact: ContractFact,
        existing: tuple[CanonicalBar, ...],
        expected: tuple[datetime, ...],
        daily_by_day: Mapping[date, CanonicalBar],
    ) -> tuple[datetime, ...]:
        """Treat a complete old W1 Bar that disagrees with active D1 as a repair target."""
        from app.market_data.rqdata_adapter import _aggregate_daily_rows

        required = set(expected)
        conflicts: list[datetime] = []
        for bar in existing:
            if bar.bar_end not in required:
                continue
            last_day = bar.trading_day
            monday = last_day - timedelta(days=last_day.isoweekday() - 1)
            days = self.coverage.contract_trading_days(
                fact, monday, monday + timedelta(days=6),
            )
            if not days or days[-1] != last_day or any(day not in daily_by_day for day in days):
                continue  # Missing D1 is handled by normal coverage and source-quality checks.
            rows = tuple((day, {
                field: getattr(daily_by_day[day], field)
                for field in ("open", "high", "low", "close", "volume", "turnover", "open_interest")
            }) for day in days)
            if _aggregate_daily_rows(rows, bar_end=bar.bar_end) != bar:
                conflicts.append(bar.bar_end)
        return tuple(sorted(conflicts))

    @staticmethod
    def _partition_revision(partition: CatalogPartition) -> tuple[object, ...]:
        name = partition.file_path.name
        if not (name.startswith("part.") and name.endswith(".parquet") and len(name) == 77):
            name = hashlib.sha256(partition.file_path.read_bytes()).hexdigest()
        return (partition.dataset.as_tuple(), partition.year, partition.month, name,
                partition.row_count, partition.source_quality_sha256)

    @staticmethod
    def _scope_diagnostic(
        key: DatasetKey, year: int, month: int, existing: tuple[CanonicalBar, ...],
        *, physical_reason: str | None = None,
        classification: _ContractPartitionClassification | None = None,
        quality_exclusion_count: int = 0,
    ) -> dict[str, object]:
        """Bounded read evidence only; does not change maintenance targets or hash."""
        reasons: list[str] = []
        if physical_reason is not None:
            reasons.append("DATA_INTEGRITY_INVALID")
        if classification is not None:
            if classification.outside_lifecycle:
                reasons.append("REPLAY_ENDPOINTS_EXTRA")
            if classification.missing_mapped:
                reasons.append("REPLAY_ENDPOINTS_MISSING")
        if quality_exclusion_count:
            reasons.append("WEEKLY_SOURCE_PRICE_UNAVAILABLE")
        if any(not price.is_finite() or price <= 0 for bar in existing
               for price in (bar.open, bar.high, bar.low, bar.close)):
            reasons.append("SOURCE_NONPOSITIVE_PRICE")
        return {"dataset": key.as_tuple(), "year": year, "month": month,
                "reason_codes": tuple(reasons)}

    def _weekly_price_interruption(
        self, key: DatasetKey, fact: ContractFact, week_end: datetime,
        daily_partitions: tuple[CatalogPartition, ...],
    ) -> str | None:
        """Return a pinned D1 proof only when every day in the week is explained."""
        last_day = week_end.astimezone(SHANGHAI).date()
        monday = last_day - timedelta(days=last_day.isoweekday() - 1)
        days = self.coverage.contract_trading_days(
            fact, monday, monday + timedelta(days=6),
        )
        daily_key = DatasetKey(
            DatasetKind.CONTRACT, key.symbol, key.series_or_contract, BarFrequency.D1,
        )
        by_month: dict[tuple[int, int], list[CatalogPartition]] = {}
        for partition in daily_partitions:
            by_month.setdefault((partition.year, partition.month), []).append(partition)
        months = {(day.year, day.month) for day in days}
        if not any(
            item.trading_day in days
            for month in months
            for partition in by_month.get(month, ())
            for item in partition.source_quality
        ):
            return None
        ends = self.coverage.expected_bar_ends_for_trading_days(daily_key, days)
        if not days or len(ends) != len(days) or ends[-1] != week_end:
            raise ValueError("WEEKLY_SOURCE_WEEK_INVALID")
        expected = tuple(zip(ends, days, strict=True))
        bars: list[CanonicalBar] = []
        gaps: list[SourceQualityFact] = []
        revisions: list[tuple[str, str | None]] = []
        for month in sorted(months):
            partitions = by_month.get(month, ())
            if len(partitions) != 1:
                raise ValueError("WEEKLY_SOURCE_DAILY_PARTITION_INVALID")
            partition = partitions[0]
            normal, unavailable = self.store.read_catalog_partition_quality(partition)
            bars.extend(bar for bar in normal if bar.trading_day in days)
            relevant = tuple(item for item in unavailable if item.trading_day in days)
            if any(
                not isinstance(item, (PriceUnavailableFact, NonpositiveCloseFact))
                for item in relevant
            ):
                raise ValueError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
            gaps.extend(relevant)
            revisions.append((partition.file_path.name, partition.source_quality_sha256))
        sorted_bars = tuple(sorted(bars, key=lambda bar: bar.bar_end))
        revision_sha256 = weekly_daily_revision_sha256(tuple(revisions), sorted_bars)
        sorted_gaps = tuple(sorted(gaps, key=lambda item: item.bar_end))
        coverage = classify_weekly_source(
            product=key.symbol,
            physical_contract=key.series_or_contract,
            expected_daily_endpoints=expected,
            daily_bars=sorted_bars,
            price_unavailable=sorted_gaps,
            daily_revision_sha256=revision_sha256,
            classification_version=(
                WEEKLY_SOURCE_CLASSIFICATION_VERSION_V2
                if any(isinstance(item, NonpositiveCloseFact) for item in sorted_gaps)
                else WEEKLY_SOURCE_CLASSIFICATION_VERSION
            ),
        )
        if coverage.interruption is None:
            raise ValueError("WEEKLY_SOURCE_QUALITY_PROOF_INVALID")
        return coverage.interruption.source_identity

    def _classify_contract_partition(
        self,
        key: DatasetKey,
        year: int,
        month: int,
        required_mapped: tuple[datetime, ...],
        existing: tuple[CanonicalBar, ...],
        through: date,
    ) -> _ContractPartitionClassification:
        """应用 mapped ⊆ persisted ⊆ lifecycle-valid 的唯一 contract 判定。"""
        fact = self.catalog.contract_fact(key.symbol, key.series_or_contract)
        quality_facts = tuple(
            item
            for row in self.catalog.all_partitions(key)
            if (row.year, row.month) == (year, month)
            for item in row.source_quality
        )
        quality_ends = {item.bar_end.astimezone(UTC) for item in quality_facts}
        observed_days = [bar.trading_day for bar in existing]
        observed_days.extend(item.trading_day for item in quality_facts)
        lifecycle_valid = (
            {
                item.astimezone(UTC)
                for item in self.coverage.contract_expected_bar_ends(
                    key,
                    fact,
                    year,
                    month,
                    max(observed_days),
                )
            }
            if observed_days
            else set()
        )
        required = {item.astimezone(UTC) for item in required_mapped}
        persisted = tuple(bar.bar_end.astimezone(UTC) for bar in existing) + tuple(quality_ends)
        persisted_set = set(persisted)
        valid_persisted = persisted_set.intersection(lifecycle_valid)
        refresh_persisted = {
            bar.bar_end.astimezone(UTC)
            for bar in existing
            if bar.trading_day <= through
            and bar.bar_end.astimezone(UTC) in lifecycle_valid
        }
        refresh_persisted.update(
            item.bar_end.astimezone(UTC)
            for item in quality_facts
            if item.trading_day <= through
            and item.bar_end.astimezone(UTC) in lifecycle_valid
        )
        return _ContractPartitionClassification(
            expected=tuple(sorted(required.union(valid_persisted))),
            refresh_expected=tuple(sorted(required.union(refresh_persisted))),
            missing_mapped=tuple(sorted(required - persisted_set)),
            outside_lifecycle=(
                len(persisted) != len(persisted_set)
                or not persisted_set.issubset(lifecycle_valid)
            ),
        )

    def _with_contract_weekly_daily_context(
        self,
        targets: list[_Target],
        fact: ContractFact,
        through: date,
        diagnostics: dict[tuple[DatasetKey, int, int], dict[str, object]],
    ) -> list[_Target]:
        """将缺失周线需要的 exact-lifecycle 日线刷新并入 warm-up 计划。"""
        refresh_by_partition: dict[
            tuple[DatasetKey, int, int], set[datetime]
        ] = {}
        for weekly in tuple(targets):
            self._planning_check()
            if weekly.key.frequency is not BarFrequency.W1:
                continue
            daily_key = DatasetKey(
                DatasetKind.CONTRACT,
                weekly.key.symbol,
                weekly.key.series_or_contract,
                BarFrequency.D1,
            )
            for weekly_end in weekly.missing:
                trading_day = weekly_end.astimezone(SHANGHAI).date()
                monday = trading_day - timedelta(days=trading_day.isoweekday() - 1)
                sunday = min(monday + timedelta(days=6), through)
                trading_days = self.coverage.contract_trading_days(
                    fact,
                    monday,
                    sunday,
                )
                for item in self.coverage.expected_bar_ends_for_trading_days(
                    daily_key,
                    trading_days,
                ):
                    bar_end = item.astimezone(UTC)
                    local_day = bar_end.astimezone(SHANGHAI).date()
                    refresh_by_partition.setdefault(
                        (daily_key, local_day.year, local_day.month), set()
                    ).add(bar_end)

        by_partition = {
            (target.key, target.year, target.month): target for target in targets
        }
        for (key, year, month), refresh in refresh_by_partition.items():
            target = by_partition.get((key, year, month))
            if target is None:
                existing, physical_reason = self._existing_partition(key, year, month)
                if (key, year, month) not in diagnostics:
                    classification = None if physical_reason else self._classify_contract_partition(
                        key, year, month, tuple(sorted(refresh)), existing, through,
                    )
                    diagnostics[key, year, month] = self._scope_diagnostic(
                        key, year, month, existing, physical_reason=physical_reason,
                        classification=classification,
                    )
                if physical_reason is not None:
                    expected = tuple(sorted(refresh))
                    target = _Target(key, year, month, expected, expected, ())
                else:
                    present = {bar.bar_end.astimezone(UTC) for bar in existing}
                    target = _Target(
                        key,
                        year,
                        month,
                        tuple(sorted(present.union(refresh))),
                        tuple(sorted(refresh)),
                        existing,
                    )
            else:
                target = _Target(
                    key,
                    year,
                    month,
                    tuple(sorted(set(target.expected).union(refresh))),
                    tuple(sorted(set(target.missing).union(refresh))),
                    target.existing,
                )
            by_partition[(key, year, month)] = target
            diagnostic = diagnostics[key, year, month]
            diagnostic["reason_codes"] = (*cast(tuple[str, ...], diagnostic["reason_codes"]), "WEEKLY_DAILY_CONTEXT")
        frequency_order = {
            frequency: index for index, frequency in enumerate(_FREQUENCY_ORDER)
        }
        return sorted(
            by_partition.values(),
            key=lambda target: (
                frequency_order[target.key.frequency],
                target.year,
                target.month,
            ),
        )

    def _existing_partition(
        self,
        key: DatasetKey,
        year: int,
        month: int,
    ) -> tuple[tuple[CanonicalBar, ...], str | None]:
        """检查 Catalog 指针与对应 Parquet 一致性；返回物理问题码以支持 audit 分类。"""
        rows = tuple(
            item
            for item in self.catalog.all_partitions(key)
            if item.year == year and item.month == month
        )
        if not rows:
            return (), None
        row = rows[0]
        if len(rows) != 1:
            return (), "PARTITION_CATALOG_MISMATCH"
        try:
            if row.source_quality:
                values, _ = self.store.read_catalog_partition_quality(row)
            else:
                values = self.store.read_catalog_partition(row)
        except StorageError as exc:
            return (), getattr(exc, "code", "PARTITION_UNREADABLE")
        return values, None


class HistoricalDataManager(ContractWarmupPlanner):
    """历史 canonical 维护编排器：update / refresh / audit 的唯一应用服务入口。"""

    def __init__(
        self,
        *,
        catalog: MarketCatalog,
        store: CanonicalMonthlyStore,
        coverage: CoverageSource,
        metadata: MetadataPort,
        provider: BarSource,
    ) -> None:
        self.catalog = catalog
        self.store = store
        self.coverage = coverage
        self.metadata = metadata
        self._planning_check = lambda: None
        self._maintenance_check = lambda: None
        self.provider = provider
        self._ready_batches: dict[BarFetchRequest, BarBatch] | None = None
        # 同进程内已同步过的 (products, through) 不再重复拉 metadata，减少 RQData 调用。
        self._metadata_watermarks: set[tuple[tuple[str, ...], date]] = set()
        self.publication_evidence: list[dict[str, object]] = []
        self._publication_observer: Callable[[list[dict[str, object]]], None] | None = None
        self._observer: MaintenanceObserver | None = None
        self._progress_counts: dict[str, int] = {}
        self._source_cache: dict[tuple[DatasetKey, int, int, str], tuple[CanonicalBar, ...]] | None = None

    def update(
        self,
        request: UpdateRequest,
        *,
        before_apply: Callable[[], None] | None = None,
        observer: MaintenanceObserver | None = None,
        before_daily_apply: Callable[[int, int], None] | None = None,
        publication_observer: Callable[[list[dict[str, object]]], None] | None = None,
    ) -> MaintenanceResult:
        if request.mode not in {"full", "daily"}:
            raise ValueError("UPDATE_MODE_INVALID")
        if request.mode == "daily" and request.since is not None:
            raise ValueError("DAILY_UPDATE_SINCE_UNSUPPORTED")
        self._observer = observer
        self._publication_observer = publication_observer
        self._progress_counts = {}
        self.publication_evidence = []
        try:
            return self._update(request, before_apply=before_apply, before_daily_apply=before_daily_apply)
        finally:
            self._publication_observer = None
            self._observer = None
            self._source_cache = None
            self._ready_batches = None

    def daily_recovery(
        self,
        request: UpdateRequest,
        *,
        expected_plan_sha256: str | None = None,
        before_apply: Callable[[], None] | None = None,
        verify_identity: Callable[[], None] | None = None,
        observer: MaintenanceObserver | None = None,
        before_daily_apply: Callable[[int, int], None] | None = None,
    ) -> DailyRecoveryResult:
        """Plan or execute one fixed daily recovery without widening its metadata scope."""

        if (
            request.mode != "daily"
            or request.since is not None
            or request.through is None
            or request.sync_current_day_metadata
        ):
            raise ValueError("DAILY_RECOVERY_REQUEST_INVALID")
        if not request.apply and expected_plan_sha256 is not None:
            raise ValueError("DAILY_RECOVERY_PLAN_HASH_UNEXPECTED")
        if request.apply and (
            not isinstance(expected_plan_sha256, str)
            or len(expected_plan_sha256) != 64
            or any(
                character not in "0123456789abcdef"
                for character in expected_plan_sha256
            )
        ):
            raise ValueError("DAILY_RECOVERY_PLAN_HASH_INVALID")
        self._observer = observer
        self._progress_counts = {}
        try:
            if request.apply:
                self.publication_evidence = []
                if expected_plan_sha256 is None:
                    raise ValueError("DAILY_RECOVERY_PLAN_HASH_INVALID")
                lease = self.catalog.acquire_maintenance_lock()
                if lease is None:
                    return DailyRecoveryResult(
                        maintenance=_maintenance_locked("update", request.through),
                        plan_sha256=expected_plan_sha256,
                        target_windows=(),
                        readonly=False,
                    )
                try:
                    if verify_identity is not None:
                        verify_identity()
                    locked_plan = self._plan_daily_recovery(
                        request.products,
                        request.through,
                    )
                    locked_target_windows = _daily_recovery_target_windows(
                        locked_plan
                    )
                    locked_sha256 = _daily_recovery_plan_sha256(
                        locked_target_windows
                    )
                    if locked_sha256 != expected_plan_sha256:
                        raise ValueError("DAILY_RECOVERY_PLAN_CHANGED")
                    if verify_identity is not None:
                        verify_identity()
                    if before_daily_apply is not None:
                        before_daily_apply(*_daily_publication_capacity(locked_plan))
                    if before_apply is not None:
                        before_apply()
                    if request.require_source_ready:
                        self._prepare_daily_sources(locked_plan)
                    maintenance = self._execute_daily_recovery_plan(
                        locked_plan,
                        request.through,
                        console_progress=False,
                    )
                    return DailyRecoveryResult(
                        maintenance=maintenance,
                        plan_sha256=locked_sha256,
                        target_windows=locked_target_windows,
                        readonly=False,
                    )
                finally:
                    _release_maintenance_lease(lease)
            if verify_identity is not None:
                verify_identity()
            plan = self._plan_daily_recovery(
                request.products,
                request.through,
            )
            target_windows = _daily_recovery_target_windows(plan)
            if verify_identity is not None:
                verify_identity()
            maintenance = self._daily_recovery_plan_result(plan, request.through)
            return DailyRecoveryResult(
                maintenance=maintenance,
                plan_sha256=_daily_recovery_plan_sha256(target_windows),
                target_windows=target_windows,
                readonly=True,
            )
        finally:
            self._observer = None
            self._source_cache = None
            self._ready_batches = None

    @contextmanager
    def _progress(self, phase, key=None, year=None, month=None, *, symbol=None):
        self._maintenance_check()  # Safe boundary only; never interrupt an active call.
        started = monotonic()

        def emit(state):
            if self._observer is not None:
                try:
                    self._observer(MaintenanceProgressEvent(
                        phase, state, key.symbol if key else symbol,
                        key.as_tuple() if key else None, year, month,
                        self._progress_counts.get(phase, 0), None,
                        max(0.0, monotonic() - started),
                    ))
                except Exception as exc:
                    raise _ObserverFailure("MAINTENANCE_OBSERVER_FAILED") from exc

        emit("started")
        try:
            yield
        except BaseException as exc:
            emit("interrupted" if isinstance(exc, KeyboardInterrupt) else "failed")
            raise
        else:
            self._progress_counts[phase] = self._progress_counts.get(phase, 0) + 1
            emit("completed")

    def _update(
        self, request: UpdateRequest, *, before_apply: Callable[[], None] | None,
        before_daily_apply: Callable[[int, int], None] | None = None,
    ) -> MaintenanceResult:
        """增量更新：缺省 through 为各品种最近完整交易日；apply 时持锁并先补齐元数据再写分区。"""
        assert_products_not_retired(request.products)
        if (
            request.since is not None
            and request.through is not None
            and request.since > request.through
        ):
            raise ValueError("UPDATE_WINDOW_INVALID")
        if request.apply:
            metadata_through = request.through or self.coverage.latest_metadata_day(
                request.products
            )
            # apply 路径必须持 maintenance lease，防止与 refresh/另一 update 并发写分区。
            lease = self.catalog.acquire_maintenance_lock()
            if lease is None:
                return _maintenance_locked("update", metadata_through)
            try:
                if before_apply is not None:
                    before_apply()
                if request.sync_current_day_metadata:
                    self.metadata.synchronize_current_day(
                        request.products,
                        metadata_through,
                    )
                if request.mode == "daily":
                    through = request.through or self.coverage.latest_complete_day(request.products)
                    if request.require_source_ready or before_daily_apply is not None:
                        plan = self._plan_daily_recovery(request.products, through)
                        if before_daily_apply is not None:
                            before_daily_apply(*_daily_publication_capacity(plan))
                        if request.require_source_ready:
                            self._prepare_daily_sources(plan)
                        return self._execute_daily_recovery_plan(plan, through, console_progress=False)
                    return self._execute_daily(request.products, through, apply=True)
                watermark = (request.products, metadata_through)
                # 日历/会话/主力映射不齐时先 synchronize；失败则不会进入拉 bar。
                if (
                    watermark not in self._metadata_watermarks
                    and not self.coverage.metadata_complete(request.products, metadata_through)
                ):
                    self.metadata.synchronize(
                        request.products,
                        metadata_through,
                        {symbol: self.coverage.product_start(symbol) for symbol in request.products},
                    )
                    self._metadata_watermarks.add(watermark)
                through = request.through or self.coverage.latest_complete_day(request.products)
                if request.since is not None and request.since > through:
                    raise ValueError("UPDATE_WINDOW_INVALID")
                # 要求每个历史交易日均有 provider 会话事实，禁止用当前 trading_hours 回填旧日。
                self.coverage.require_historical_session_facts(request.products, through)
                # streaming：先 direct 再 derived，1m 补齐后同事族当月 derived 立即聚合。
                return self._execute_streaming(
                    "update",
                    request.products,
                    request.since,
                    through,
                )
            finally:
                _release_maintenance_lease(lease)
        through = request.through or self.coverage.latest_complete_day(request.products)
        if request.since is not None and request.since > through:
            raise ValueError("UPDATE_WINDOW_INVALID")
        if request.mode == "daily":
            return self._execute_daily(request.products, through, apply=False)
        targets = self._plan(request.products, request.since, through)
        return self._execute("update", targets, through, apply=False)

    def refresh(
        self,
        request: RefreshRequest,
        *,
        before_apply: Callable[[], None] | None = None,
    ) -> MaintenanceResult:
        """强制重写单品种窗口：要求主力映射连续；apply 时持锁并全量 expected 重拉/重聚合。"""
        if request.since > request.through:
            raise ValueError("REFRESH_WINDOW_INVALID")
        products = (request.symbol.strip().lower(),)
        assert_products_not_retired(products)
        if request.apply:
            lease = self.catalog.acquire_maintenance_lock()
            if lease is None:
                return _maintenance_locked("refresh", request.through)
            try:
                if before_apply is not None:
                    before_apply()
                if not self.coverage.metadata_complete(products, request.through):
                    self.metadata.synchronize(
                        products,
                        request.through,
                        {request.symbol: self.coverage.product_start(request.symbol)},
                    )
                self.coverage.require_historical_session_facts(products, request.through)
                # refresh 覆盖 contract 序列，主力映射缺口会导致 expected 与物理路径不一致。
                if self.catalog.missing_main_map_days(
                    request.symbol,
                    request.since,
                    request.through,
                ):
                    raise ValueError("MAIN_CONTRACT_MAP_MISSING")
                targets = tuple(
                    self._iter_targets(
                        products,
                        request.since,
                        request.through,
                        force=True,
                    )
                )
                return self._execute("refresh", targets, request.through, apply=True)
            finally:
                _release_maintenance_lease(lease)
        targets = tuple(
            self._iter_targets(
                products,
                request.since,
                request.through,
                force=True,
            )
        )
        return self._execute("refresh", targets, request.through, apply=request.apply)

    def contract_warmup(
        self, request: ContractWarmupRequest, *,
        before_apply: Callable[[], None] | None = None,
        check_budget: Callable[[], None] | None = None,
    ) -> ContractWarmupResult:
        """Native warm-up with an optional admission deadline at safe boundaries."""
        previous_plan, previous_maintenance = self._planning_check, self._maintenance_check
        check = check_budget or (lambda: None)
        self._planning_check = self._maintenance_check = check
        try:
            return self._contract_warmup(request, before_apply=before_apply)
        finally:
            self._planning_check, self._maintenance_check = previous_plan, previous_maintenance

    def _contract_warmup(
        self,
        request: ContractWarmupRequest,
        *,
        before_apply: Callable[[], None] | None = None,
    ) -> ContractWarmupResult:
        """规划或执行单一真实合约的默认七周期或显式频率 warm-up。"""
        self.publication_evidence = []
        plan, _targets = self._contract_warmup_plan(request)
        if not request.apply:
            return ContractWarmupResult(
                status="planned",
                readonly=True,
                plan=plan,
                applied=0,
                blocked=0,
                failed=0,
                provider_requests=0,
            )
        expected_hash = request.expected_plan_sha256
        if expected_hash is None:
            raise ValueError("CONTRACT_WARMUP_PLAN_HASH_REQUIRED")
        if not isinstance(expected_hash, str) or len(expected_hash) != 64 or any(
            character not in "0123456789abcdef" for character in expected_hash
        ):
            raise ValueError("CONTRACT_WARMUP_PLAN_HASH_INVALID")
        lease = self.catalog.acquire_maintenance_lock()
        if lease is None:
            return ContractWarmupResult(
                status="blocked",
                readonly=False,
                plan=plan,
                applied=0,
                blocked=1,
                failed=0,
                provider_requests=0,
                failures=({"reason_code": "maintenance_locked"},),
            )
        try:
            locked_plan, locked_targets = self._contract_warmup_plan(request)
            if locked_plan.plan_sha256 != expected_hash:
                raise ValueError("CONTRACT_WARMUP_PLAN_CHANGED")
            if before_apply is not None:
                before_apply()
            maintenance = self._execute_apply(
                "contract_warmup",
                tuple(
                    target
                    for target in locked_targets
                    if target.key.frequency in PROVIDER_FETCH_FREQUENCIES
                ),
                tuple(
                    target
                    for target in locked_targets
                    if target.key.frequency in INTRADAY_DERIVED_FREQUENCIES
                ),
                request.through,
                weekly_daily_companions=False,
                fail_stop=locked_plan.frequency is not None,
            )
            return ContractWarmupResult(
                status=maintenance.status,
                readonly=False,
                plan=locked_plan,
                applied=maintenance.applied,
                blocked=maintenance.blocked,
                failed=maintenance.failed,
                provider_requests=maintenance.provider_requests,
                failures=maintenance.failures,
            )
        finally:
            _release_maintenance_lease(lease)


    def contract_session_repair(self, request, *, now=None, before_apply=None):
        """Repair only an authoritative, fully closed night into historical data."""
        from app.market_data.session_repair import run_session_repair

        return run_session_repair(self, request, now=now, before_apply=before_apply)

    def audit(
        self,
        request: AuditRequest,
        *,
        observer: AuditObserver | None = None,
    ) -> MaintenanceResult:
        """只读审计：不拉 RQData、不写分区；对照 catalog 与 coverage 期望发现缺口/损坏。"""
        products = tuple(symbol.strip().lower() for symbol in request.products)
        assert_products_not_retired(products)
        findings: list[AuditFinding] = []
        throughs: list[date] = []
        total = len(products)
        for completed, symbol in enumerate(products):
            if observer is not None:
                observer(
                    AuditProgressEvent(
                        state="started",
                        completed=completed,
                        total=total,
                        symbol=symbol,
                        finding_count=None,
                    )
                )
            finding_start = len(findings)
            try:
                through = request.through or self.coverage.latest_complete_day((symbol,))
                throughs.append(through)
                start = self.coverage.product_start(symbol)
                # Full audit validates the authoritative Calendar/Session domain,
                # including days absent from both Calendar and rank1 partition selection.
                self.coverage.require_historical_session_facts((symbol,), through)
                missing_map = self.catalog.missing_main_map_days(symbol, start, through)
                if missing_map:
                    first = missing_map[0]
                    findings.append(
                        AuditFinding(
                            "MAIN_CONTRACT_MAP_MISSING",
                            "main_contract_map",
                            ("metadata", symbol, "rank1", "1d"),
                            first.year,
                            first.month,
                        )
                    )
                for key, year, month, expected, _mapped_days in self._desired_months(
                    (symbol,), through
                ):
                    if not expected and key.kind is not DatasetKind.CONTRACT:
                        continue
                    existing, physical_reason = self._existing_partition(key, year, month)
                    if physical_reason is not None:
                        findings.append(
                            AuditFinding(
                                physical_reason,
                                "physical",
                                key.as_tuple(),
                                year,
                                month,
                            )
                        )
                        continue
                    if key.kind is DatasetKind.CONTRACT:
                        classification = self._classify_contract_partition(
                            key,
                            year,
                            month,
                            expected,
                            existing,
                            through,
                        )
                        if classification.outside_lifecycle:
                            findings.append(
                                AuditFinding(
                                    "CONTRACT_PARTITION_OUTSIDE_LIFECYCLE",
                                    "partition",
                                    key.as_tuple(),
                                    year,
                                    month,
                                )
                            )
                        missing_mapped = classification.missing_mapped
                        if key.frequency is BarFrequency.W1 and missing_mapped:
                            fact = self.catalog.contract_fact(key.symbol, key.series_or_contract)
                            daily_key = DatasetKey(
                                DatasetKind.CONTRACT, key.symbol, key.series_or_contract,
                                BarFrequency.D1,
                            )
                            daily_partitions = self.catalog.all_partitions(daily_key)
                            unexplained: list[datetime] = []
                            for week_end in missing_mapped:
                                try:
                                    proof = self._weekly_price_interruption(
                                        key, fact, week_end, daily_partitions,
                                    )
                                except (ValueError, StorageError):
                                    proof = None  # Invalid D1 cannot explain away a W1 gap.
                                if proof is None:
                                    unexplained.append(week_end)
                            missing_mapped = tuple(unexplained)
                        if missing_mapped:
                            findings.append(
                                AuditFinding(
                                    "EXPECTED_PARTITION_MISSING",
                                    "partition",
                                    key.as_tuple(),
                                    year,
                                    month,
                                )
                            )
                        continue
                    if tuple(bar.bar_end for bar in existing) != expected:
                        findings.append(
                            AuditFinding(
                                "EXPECTED_PARTITION_MISSING",
                                "partition",
                                key.as_tuple(),
                                year,
                                month,
                            )
                        )
            except Exception as exc:  # noqa: BLE001 - recognized metadata gaps isolate one product
                finding = _audit_metadata_finding(exc, symbol)
                if finding is None:
                    raise
                findings.append(finding)
            if observer is not None:
                observer(
                    AuditProgressEvent(
                        state="completed",
                        completed=completed + 1,
                        total=total,
                        symbol=symbol,
                        finding_count=len(findings) - finding_start,
                    )
                )
        return MaintenanceResult(
            action="audit",
            status="passed" if not findings else "failed",
            through=min(throughs) if throughs else None,
            planned=0,
            applied=0,
            blocked=0,
            failed=len(findings),
            provider_requests=0,
            findings=tuple(findings),
        )

    def _daily_groups(self, products: tuple[str, ...], through: date):
        """Select from Catalog edges, not file contents or a last-success checkpoint.

        Old interior corruption intentionally belongs to full update/audit. Missing
        months and short mapped tails remain discoverable after arbitrarily long downtime.
        """
        for symbol in dict.fromkeys(item.strip().lower() for item in products):
            with self._progress("planning", symbol=symbol):
                partitions = self.catalog.product_partitions(symbol)
                baseline = {
                    row.dataset.frequency for row in partitions
                    if row.dataset.kind is DatasetKind.CONTINUOUS
                    and row.dataset.series_or_contract == "MAIN"
                    and row.row_count > 0
                    and (row.year, row.month) <= (through.year, through.month)
                }
                if not {BarFrequency.D1, BarFrequency.M1}.issubset(baseline):
                    raise ValueError("HISTORICAL_MAINTENANCE_REQUIRED")
                start = self.coverage.product_start(symbol)
                mapping = self.catalog.main_map(symbol, start, through)
                calendar_end = through + timedelta(days=7 - through.isoweekday())
                days = (
                    self.coverage.maintenance_trading_days(symbol, start, calendar_end)
                    if hasattr(self.coverage, "maintenance_trading_days")
                    else self.catalog.trading_days(symbol, start, calendar_end)
                )
                if not mapping or tuple(row.trade_date for row in mapping) != tuple(
                    day for day in days if day <= through
                ):
                    raise ValueError("HISTORICAL_MAINTENANCE_REQUIRED")
                by_identity = {
                    (row.dataset, row.year, row.month): row for row in partitions
                }
                # A persisted D1 quality fact makes a price W1 for that physical
                # contract and ISO week impossible. Daily must not turn that
                # known interruption into a provider repair (or D1 companion).
                interrupted_weeks = {
                    (row.dataset.series_or_contract, fact.trading_day.isocalendar().year,
                     fact.trading_day.isocalendar().week)
                    for row in partitions
                    if row.dataset.kind is DatasetKind.CONTRACT
                    and row.dataset.frequency is BarFrequency.D1
                    for fact in row.source_quality
                    if isinstance(fact, (PriceUnavailableFact, NonpositiveCloseFact))
                }
                last_week_days = {
                    (day.isocalendar().year, day.isocalendar().week): day for day in days
                }
                mapped: dict[tuple[str, int, int], list[date]] = {}
                for row in mapping:
                    mapped.setdefault(
                        (row.contract, row.trade_date.year, row.trade_date.month), []
                    ).append(row.trade_date)
                candidates = []
                for frequency in _FREQUENCY_ORDER:
                    key = DatasetKey(DatasetKind.CONTINUOUS, symbol, "MAIN", frequency)
                    lower = self.coverage.dataset_start(key) if hasattr(
                        self.coverage, "dataset_start"
                    ) else start
                    for year, month in _months(lower, through):
                        candidates.append((key, year, month, tuple(
                            day for day in days
                            if lower <= day <= through and (day.year, day.month) == (year, month)
                        )))
                checked_contracts = set()
                for (contract, year, month), mapped_days in mapped.items():
                    # New rank1 contracts use only proven mapped days, never lifecycle bootstrap.
                    if contract not in checked_contracts:
                        self.catalog.contract_fact(symbol, contract)
                        checked_contracts.add(contract)
                    for frequency in _FREQUENCY_ORDER:
                        key = DatasetKey(DatasetKind.CONTRACT, symbol, contract, frequency)
                        lower = self.coverage.dataset_start(key) if hasattr(
                            self.coverage, "dataset_start"
                        ) else start
                        candidates.append((key, year, month, tuple(
                            day for day in mapped_days if day >= lower
                        )))
                # Existing warm-up-only months do not create a daily repair obligation.
                boundary_days: dict[BarFrequency, set[date]] = {}
                eligible = []
                for key, year, month, required_days in candidates:
                    if key.kind is DatasetKind.CONTRACT and key.frequency is BarFrequency.W1:
                        required_days = tuple(
                            day for day in required_days
                            if (key.series_or_contract, day.isocalendar().year,
                                day.isocalendar().week) not in interrupted_weeks
                        )
                    endpoint_days = required_days
                    if key.frequency is BarFrequency.W1:
                        endpoint_days = tuple(day for day in required_days if last_week_days.get(
                            (day.isocalendar().year, day.isocalendar().week)
                        ) == day)
                    if endpoint_days:
                        boundary_days.setdefault(key.frequency, set()).update(
                            (endpoint_days[0], endpoint_days[-1])
                        )
                        eligible.append((key, year, month, required_days, endpoint_days))
                # Resolve both exact endpoint instants in seven bounded batch queries,
                # not one Session query per historical date or one full minute expansion.
                edges: dict[tuple[BarFrequency, date], tuple[datetime, datetime]] = {}
                for frequency, dates in boundary_days.items():
                    key = DatasetKey(DatasetKind.CONTINUOUS, symbol, "MAIN", frequency)
                    ordered = tuple(sorted(dates))
                    try:
                        pairs = (
                            self.coverage.expected_bar_end_pairs_for_trading_days(key, ordered)
                            if hasattr(self.coverage, "expected_bar_end_pairs_for_trading_days")
                            else tuple((end, end.astimezone(SHANGHAI).date()) for end in
                                self.coverage.expected_bar_ends_for_trading_days(key, ordered))
                        )
                    except InfrastructureError as exc:
                        raise ValueError("HISTORICAL_MAINTENANCE_REQUIRED") from exc
                    for end, day in pairs:
                        identity = (frequency, day)
                        stamp = end.astimezone(UTC)
                        previous = edges.get(identity, (stamp, stamp))
                        edges[identity] = (min(previous[0], stamp), max(previous[1], stamp))
                groups: dict[tuple[tuple[str, str, str], int, int], list] = {}
                for key, year, month, required_days, endpoint_days in eligible:
                    first = edges.get((key.frequency, endpoint_days[0]))
                    last = edges.get((key.frequency, endpoint_days[-1]))
                    if first is None or last is None:
                        raise ValueError("HISTORICAL_MAINTENANCE_REQUIRED")
                    partition_row = by_identity.get((key, year, month))
                    selected = (
                        (year, month) == (through.year, through.month)
                        or partition_row is None or partition_row.row_count <= 0
                        or partition_row.coverage_start.astimezone(UTC) > first[0]
                        or partition_row.coverage_end.astimezone(UTC) < last[1]
                    )
                    if selected:
                        groups.setdefault((_family(key), year, month), []).append(
                            (key, year, month, required_days)
                        )
            for (_family_id, year, month), descriptors in sorted(groups.items()):
                if hasattr(self.coverage, "require_session_facts_window"):
                    self.coverage.require_session_facts_window(
                        symbol, date(year, month, 1), min(through, _month_last(year, month))
                    )
                yield tuple(descriptors)

    def _plan_daily_recovery(
        self,
        products: tuple[str, ...],
        through: date,
    ) -> _DailyRecoveryPlan:
        """Resolve every target once so the hash and writer share one exact plan."""

        groups: list[_DailyRecoveryGroup] = []
        windows: list[Mapping[str, object]] = []
        planned_targets: list[_Target] = []
        for descriptors in self._daily_groups(products, through):
            self._source_cache = {}
            desired = (
                (
                    key,
                    year,
                    month,
                    tuple(
                        end.astimezone(UTC)
                        for end in self.coverage.expected_bar_ends_for_trading_days(
                            key, days
                        )
                    ),
                    days,
                )
                for key, year, month, days in descriptors
            )
            targets = tuple(
                self._iter_targets(
                    products,
                    None,
                    through,
                    desired_months=desired,
                )
            )
            fetched = tuple(
                target
                for target in targets
                if target.key.frequency in PROVIDER_FETCH_FREQUENCIES
            )
            intraday_derived = tuple(
                target
                for target in targets
                if target.key.frequency in INTRADAY_DERIVED_FREQUENCIES
            )
            fetch_groups = tuple(
                (
                    (*self._weekly_daily_companions(target, through), target)
                    if target.key.frequency is BarFrequency.W1
                    else (target,)
                )
                for target in fetched
            )
            expanded: list[_Target] = []
            pending_fetch_groups = iter(fetch_groups)
            for target in targets:
                if target.key.frequency in PROVIDER_FETCH_FREQUENCIES:
                    expanded.extend(next(pending_fetch_groups))
                else:
                    expanded.append(target)
            target_windows = tuple(
                _target_payload(target) for target in expanded
            )
            groups.append(
                _DailyRecoveryGroup(
                    family=_family(descriptors[0][0]),
                    targets=targets,
                    fetched=fetched,
                    intraday_derived=intraday_derived,
                    fetch_groups=fetch_groups,
                    target_windows=target_windows,
                )
            )
            windows.extend(target_windows)
            planned_targets.extend(expanded)
            self._source_cache = None
        return _DailyRecoveryPlan(
            tuple(groups),
            tuple(windows),
            tuple(planned_targets),
        )

    @staticmethod
    def _daily_recovery_plan_result(
        plan: _DailyRecoveryPlan,
        through: date,
    ) -> MaintenanceResult:
        planned = len(plan.target_windows)
        return MaintenanceResult(
            "update",
            "planned" if planned else "noop",
            through,
            planned,
            0,
            0,
            0,
            0,
            target_windows=plan.target_windows,
        )

    def _fetch_many(self, requests: tuple[BarFetchRequest, ...]) -> tuple[BarBatch, ...]:
        if self._ready_batches is None:
            return self.provider.fetch_many(requests)
        try:
            return tuple(self._ready_batches[item] for item in requests)
        except KeyError:
            raise StorageError("SOURCE_PREFLIGHT_PLAN_CHANGED") from None

    def _prepare_daily_sources(self, plan: _DailyRecoveryPlan) -> None:
        """Validate every source window before any historical publication.

        Frozen response batches are reused by the exact writer, never refetched.
        Only absent endpoints mean late data; malformed/quality failures stay closed.
        """
        if sum(len(target.missing) for group in plan.groups for targets in group.fetch_groups
               for target in targets) > 250_000:
            raise StorageError("SOURCE_PREFLIGHT_BUDGET_EXCEEDED")
        buffered: dict[BarFetchRequest, BarBatch] = {}
        for group in plan.groups:
            for targets in group.fetch_groups:
                requests = tuple(BarFetchRequest(
                    target.key, target.missing,
                    self.coverage.trading_days_for_bar_ends(target.key, target.missing)
                    if target.key.frequency is BarFrequency.M1 else None,
                ) for target in targets)
                batches = self.provider.fetch_many(requests)
                if len(batches) != len(targets):
                    raise StorageError("PROVIDER_BATCH_COUNT_MISMATCH")
                for target, request, batch in zip(targets, requests, batches, strict=True):
                    try:
                        bars, facts, expected = self._merged_publish_payload(target, (batch,))
                        self.store.validate(PublishRequest(
                            target.key, target.year, target.month, bars, expected,
                            tuple(fact for fact in facts if isinstance(fact, PriceUnavailableFact)),
                            tuple(fact for fact in facts if isinstance(fact, NonpositiveCloseFact)),
                        ))
                    except StorageError as exc:
                        if exc.code == "TARGET_WINDOW_INCOMPLETE":
                            raise InfrastructureError("RQDATA_NOT_READY") from None
                        raise
                    if request in buffered and buffered[request] != batch:
                        raise StorageError("PROVIDER_BATCH_CONFLICT")
                    buffered[request] = batch
        self._ready_batches = buffered

    def _execute_daily_recovery_plan(
        self,
        plan: _DailyRecoveryPlan,
        through: date,
        *,
        console_progress: bool,
    ) -> MaintenanceResult:
        """Execute only the frozen target objects whose windows produced the CAS."""

        totals = dict(planned=0, applied=0, blocked=0, failed=0, provider_requests=0)
        failures: list[Mapping[str, object]] = []
        failed_families = set()
        for group in plan.groups:
            # Source rows live only for this family-month. Pointer identity is rechecked
            # on every reuse; no cross-run or cross-product Parquet cache exists.
            self._source_cache = {}
            if group.family in failed_families:
                totals["planned"] += len(group.targets)
                totals["blocked"] += len(group.targets)
                continue
            result = self._execute_apply(
                "update",
                group.fetched,
                group.intraday_derived,
                through,
                weekly_daily_companions=False,
                preplanned_fetch_groups=group.fetch_groups,
                console_progress=console_progress,
            )
            self._source_cache = None
            for name in totals:
                totals[name] += getattr(result, name)
            failures.extend(result.failures)
            if result.failed:
                failed_families.add(group.family)
            if result.stop_reason:
                return MaintenanceResult(
                    action="update",
                    status="partial",
                    through=through,
                    planned=totals["planned"],
                    applied=totals["applied"],
                    blocked=totals["blocked"],
                    failed=totals["failed"],
                    provider_requests=totals["provider_requests"],
                    stop_reason=result.stop_reason,
                    failures=tuple(failures),
                )
        status = "noop" if not totals["planned"] else (
            "failed" if totals["failed"] or totals["blocked"] else "passed"
        )
        return MaintenanceResult(
            action="update",
            status=status,
            through=through,
            planned=totals["planned"],
            applied=totals["applied"],
            blocked=totals["blocked"],
            failed=totals["failed"],
            provider_requests=totals["provider_requests"],
            failures=tuple(failures),
            target_windows=plan.target_windows,
        )

    def _execute_daily(
        self,
        products: tuple[str, ...],
        through: date,
        *,
        apply: bool,
    ) -> MaintenanceResult:
        totals = dict(
            planned=0,
            applied=0,
            blocked=0,
            failed=0,
            provider_requests=0,
        )
        failures: list[Mapping[str, object]] = []
        windows: list[Mapping[str, object]] = []
        failed_families: set[tuple[str, str, str]] = set()
        for descriptors in self._daily_groups(products, through):
            # Source rows live only for this family-month. Pointer identity is
            # rechecked on every reuse; no cross-run or cross-product cache exists.
            self._source_cache = {}
            desired = (
                (
                    key,
                    year,
                    month,
                    tuple(
                        end.astimezone(UTC)
                        for end in self.coverage.expected_bar_ends_for_trading_days(
                            key, days
                        )
                    ),
                    days,
                )
                for key, year, month, days in descriptors
            )
            targets = tuple(
                self._iter_targets(
                    products,
                    None,
                    through,
                    desired_months=desired,
                )
            )
            family = _family(descriptors[0][0])
            if family in failed_families and apply:
                totals["planned"] += len(targets)
                totals["blocked"] += len(targets)
                continue
            if not apply:
                expanded: list[_Target] = []
                for target in targets:
                    if target.key.frequency is BarFrequency.W1:
                        expanded.extend(
                            self._weekly_daily_companions(target, through)
                        )
                    expanded.append(target)
                result = self._execute(
                    "update",
                    tuple(expanded),
                    through,
                    apply=False,
                )
            else:
                result = self._execute_apply(
                    "update",
                    tuple(
                        target
                        for target in targets
                        if target.key.frequency in PROVIDER_FETCH_FREQUENCIES
                    ),
                    tuple(
                        target
                        for target in targets
                        if target.key.frequency in INTRADAY_DERIVED_FREQUENCIES
                    ),
                    through,
                    weekly_daily_companions=True,
                )
            self._source_cache = None
            for name in totals:
                totals[name] += getattr(result, name)
            failures.extend(result.failures)
            windows.extend(result.target_windows)
            if result.failed:
                failed_families.add(family)
            if result.stop_reason:
                return MaintenanceResult(
                    action="update",
                    status="partial",
                    through=through,
                    planned=totals["planned"],
                    applied=totals["applied"],
                    blocked=totals["blocked"],
                    failed=totals["failed"],
                    provider_requests=totals["provider_requests"],
                    stop_reason=result.stop_reason,
                    failures=tuple(failures),
                )
        status = "noop" if not totals["planned"] else (
            "failed"
            if totals["failed"] or totals["blocked"]
            else "passed"
            if apply
            else "planned"
        )
        return MaintenanceResult(
            action="update",
            status=status,
            through=through,
            planned=totals["planned"],
            applied=totals["applied"],
            blocked=totals["blocked"],
            failed=totals["failed"],
            provider_requests=totals["provider_requests"],
            failures=tuple(failures),
            target_windows=tuple(windows),
        )

    def _plan(
        self,
        products: tuple[str, ...],
        since: date | None,
        through: date,
    ) -> tuple[_Target, ...]:
        """dry-run 规划：显式展示缺失周线会带动的完整同周日线刷新。"""
        planned: list[_Target] = []
        for target in self._iter_targets(products, since, through):
            if target.key.frequency is BarFrequency.W1:
                planned.extend(self._weekly_daily_companions(target, through))
            planned.append(target)
        return tuple(planned)

    def _iter_targets(
        self,
        products: tuple[str, ...],
        since: date | None,
        through: date,
        *,
        frequencies: frozenset[BarFrequency] | None = None,
        force: bool = False,
        desired_months=None,
    ):
        """遍历应处理的月分区；force 时 missing=整段 expected（refresh 重写语义）。"""
        latest_complete_by_symbol: dict[str, date] = {}
        desired = desired_months if desired_months is not None else self._desired_months(
            products,
            through,
            frequencies=frequencies,
        )
        for key, year, month, expected, mapped_days in desired:
            if not expected and key.kind is not DatasetKind.CONTRACT:
                continue
            with self._progress("reading", key, year, month):
                existing, physical_reason = self._existing_partition(key, year, month)
            if physical_reason is not None:
                if not expected:
                    continue
                # 分区元数据损坏：按整月 expected 重拉，避免在残缺文件上增量合并。
                yield _Target(key, year, month, expected, expected, ())
                continue
            existing_by_end = {bar.bar_end: bar for bar in existing}
            present = set(existing_by_end)
            if key.kind is DatasetKind.CONTRACT:
                classification = self._classify_contract_partition(
                    key,
                    year,
                    month,
                    expected,
                    existing,
                    through,
                )
                eligible_mapped = classification.missing_mapped
                if since is not None:
                    required_since = {
                        item.astimezone(UTC)
                        for item in self.coverage.expected_bar_ends_for_trading_days(
                            key,
                            tuple(day for day in mapped_days if day >= since),
                        )
                    }
                    eligible_mapped = tuple(
                        item
                        for item in classification.missing_mapped
                        if item in required_since
                    )
                missing = eligible_mapped
                if force:
                    if classification.refresh_expected and (
                        since is None
                        or (year, month) >= (since.year, since.month)
                    ):
                        refresh_set = set(classification.refresh_expected)
                        publish_set = set(classification.expected)
                        retained = tuple(
                            bar
                            for bar in existing
                            if bar.bar_end.astimezone(UTC) in publish_set
                            and bar.bar_end.astimezone(UTC) not in refresh_set
                        )
                        yield _Target(
                            key,
                            year,
                            month,
                            classification.expected,
                            classification.refresh_expected,
                            retained,
                        )
                elif classification.outside_lifecycle:
                    yield _Target(
                        key,
                        year,
                        month,
                        classification.expected,
                        classification.expected,
                        (),
                    )
                elif missing:
                    yield _Target(
                        key,
                        year,
                        month,
                        classification.expected,
                        missing,
                        existing,
                    )
                continue
            latest_complete = latest_complete_by_symbol.get(key.symbol)
            if latest_complete is None:
                latest_complete = self.coverage.latest_complete_day((key.symbol,))
                latest_complete_by_symbol[key.symbol] = latest_complete
            missing = tuple(
                item
                for item in expected
                if item not in present and (since is None or item.date() >= since)
            )
            if force:
                if expected and (since is None or expected[-1].date() >= since):
                    yield _Target(key, year, month, expected, expected, ())
            elif len(present) != len(existing) or any(
                item <= expected[-1]
                or existing_by_end[item].trading_day > latest_complete
                for item in present - set(expected)
            ):
                # 窗口内非期望 bar 或重复 bar_end：整月重写而非只补 missing。
                yield _Target(key, year, month, expected, expected, ())
            elif missing:
                # fixed-through 只能补窗口内的缺口，不能把该月已发布的后续
                # Canonical bar 当作异常并在重写时丢弃。
                publish_expected = tuple(sorted(set(expected).union(present)))
                yield _Target(key, year, month, publish_expected, missing, existing)


    def _desired_months(
        self,
        products: tuple[str, ...],
        through: date,
        *,
        frequencies: frozenset[BarFrequency] | None = None,
    ):
        """展开 continuous MAIN 与各 contract 月分区及其 expected_bar_ends（coverage 驱动）。"""
        selected_frequencies = tuple(
            value
            for value in _FREQUENCY_ORDER
            if frequencies is None or value in frequencies
        )
        for symbol in tuple(dict.fromkeys(item.strip().lower() for item in products)):
            product_start = self.coverage.product_start(symbol)
            for frequency in selected_frequencies:
                key = DatasetKey(DatasetKind.CONTINUOUS, symbol, "MAIN", frequency)
                start = (
                    self.coverage.dataset_start(key)
                    if hasattr(self.coverage, "dataset_start")
                    else product_start
                )
                for year, month in _months(start, through):
                    yield (
                        key,
                        year,
                        month,
                        tuple(
                            item.astimezone(UTC)
                            for item in self.coverage.expected_bar_ends(
                                key, year, month, start, through
                            )
                        ),
                        (),
                    )
            # contract 序列的 required 仍仅来自主力映射日；已存在的 Catalog
            # 分区也必须参与 lifecycle 分类，以覆盖没有 rank1 日的纯 warm-up 月。
            mapping = self.catalog.main_map(symbol, product_start, through)
            days_by_contract_month: dict[tuple[str, int, int], list[date]] = {}
            for fact in mapping:
                days_by_contract_month.setdefault(
                    (fact.contract, fact.trade_date.year, fact.trade_date.month), []
                ).append(fact.trade_date)
            desired_contract_partitions: dict[
                tuple[str, int, int, BarFrequency], tuple[date, ...]
            ] = {
                (contract, year, month, frequency): tuple(mapped_days)
                for (contract, year, month), mapped_days in days_by_contract_month.items()
                for frequency in selected_frequencies
            }
            through_month = (through.year, through.month)
            for frequency in selected_frequencies:
                for partition in self.catalog.contract_partitions_before(
                    symbol,
                    frequency,
                    None,
                ):
                    if (partition.year, partition.month) <= through_month:
                        identity = (
                            partition.dataset.series_or_contract,
                            partition.year,
                            partition.month,
                            frequency,
                        )
                        desired_contract_partitions.setdefault(identity, ())
            frequency_index = {
                frequency: index
                for index, frequency in enumerate(selected_frequencies)
            }
            for (
                contract,
                year,
                month,
                frequency,
            ), mapped_days in sorted(
                desired_contract_partitions.items(),
                key=lambda item: (
                    item[0][1],
                    item[0][2],
                    item[0][0],
                    frequency_index[item[0][3]],
                ),
            ):
                key = DatasetKey(DatasetKind.CONTRACT, symbol, contract, frequency)
                dataset_start = (
                    self.coverage.dataset_start(key)
                    if hasattr(self.coverage, "dataset_start")
                    else product_start
                )
                active_mapped_days = tuple(
                    day for day in mapped_days if day >= dataset_start
                )
                expected = self.coverage.expected_bar_ends_for_trading_days(
                    key,
                    active_mapped_days,
                )
                yield (
                    key,
                    year,
                    month,
                    tuple(item.astimezone(UTC) for item in expected),
                    active_mapped_days,
                )

    def _execute(
        self,
        action: str,
        targets: tuple[_Target, ...],
        through: date | None,
        *,
        apply: bool,
    ) -> MaintenanceResult:
        """执行或仅规划：apply 时先 fetch 批次再聚合日内频度（非 streaming 路径）。"""
        if not targets:
            return MaintenanceResult(action, "noop", through, 0, 0, 0, 0, 0)
        if not apply:
            return MaintenanceResult(
                action,
                "planned",
                through,
                len(targets),
                0,
                0,
                0,
                0,
                target_windows=tuple(_target_payload(item) for item in targets),
            )
        fetched = tuple(
            item for item in targets if item.key.frequency in PROVIDER_FETCH_FREQUENCIES
        )
        intraday_derived = tuple(
            item
            for item in targets
            if item.key.frequency in INTRADAY_DERIVED_FREQUENCIES
        )
        return self._execute_apply(
            action,
            fetched,
            intraday_derived,
            through,
            weekly_daily_companions=True,
        )

    def _execute_streaming(
        self,
        action: str,
        products: tuple[str, ...],
        since: date | None,
        through: date,
    ) -> MaintenanceResult:
        """update apply 专用：fetch 与日内派生分两路，支持 1m 后即时聚合。"""
        return self._execute_apply(
            action,
            self._iter_targets(
                products,
                since,
                through,
                frequencies=PROVIDER_FETCH_FREQUENCIES,
            ),
            self._iter_targets(
                products,
                since,
                through,
                frequencies=INTRADAY_DERIVED_FREQUENCIES,
            ),
            through,
            weekly_daily_companions=True,
        )

    def _stored_daily_price_facts(
        self, key: DatasetKey,
    ) -> tuple[dict[date, CanonicalBar], set[date]]:
        """Read D1 price bars without treating a price-unavailable day as a bar."""
        bars: dict[date, CanonicalBar] = {}
        unavailable: set[date] = set()
        for partition in self.catalog.all_partitions(key):
            values, exceptions = self.store.read_catalog_partition_quality(partition)
            for item in exceptions:
                if not isinstance(item, (PriceUnavailableFact, NonpositiveCloseFact)):
                    raise StorageError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
                if item.trading_day in unavailable:
                    raise StorageError("WEEKLY_SOURCE_BAR_CONFLICT")
                unavailable.add(item.trading_day)
            for bar in values:
                if bar.trading_day in bars:
                    raise StorageError("WEEKLY_SOURCE_BAR_CONFLICT")
                bars[bar.trading_day] = bar
        return bars, unavailable

    def _overlay_daily_price_facts(
        self,
        bars: dict[date, CanonicalBar],
        unavailable: set[date],
        batch: BarBatch,
    ) -> None:
        for bar in batch.bars:
            bars[bar.trading_day] = bar
            unavailable.discard(bar.trading_day)
        for item in batch.price_unavailable:
            if not isinstance(item, (PriceUnavailableFact, NonpositiveCloseFact)):
                raise StorageError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
            unavailable.add(item.trading_day)
            bars.pop(item.trading_day, None)

    def _require_priced_week(
        self, days: tuple[date, ...], unavailable: set[date],
    ) -> None:
        if any(day in unavailable for day in days):
            raise StorageError("WEEKLY_SOURCE_PRICE_UNAVAILABLE")

    def _require_contract_weekly_daily_parity(
        self,
        paired: tuple[tuple[_Target, BarBatch], ...],
    ) -> None:
        """Reject a fetched W1 Bar unless it equals the D1 facts to be committed."""
        weekly = tuple(
            (target, batch) for target, batch in paired
            if target.key.kind is DatasetKind.CONTRACT
            and target.key.frequency is BarFrequency.W1
        )
        if not weekly:
            return
        from app.market_data.rqdata_adapter import _aggregate_daily_rows

        key = weekly[0][0].key
        daily_key = DatasetKey(
            DatasetKind.CONTRACT, key.symbol, key.series_or_contract, BarFrequency.D1,
        )
        by_day, unavailable = self._stored_daily_price_facts(daily_key)
        for target, batch in paired:
            if target.key == daily_key:
                self._overlay_daily_price_facts(by_day, unavailable, batch)
        fact = self.catalog.contract_fact(key.symbol, key.series_or_contract)
        for target, batch in weekly:
            for bar in self._merged_fetched_bars(target, (batch,)):
                last_day = bar.trading_day
                monday = last_day - timedelta(days=last_day.isoweekday() - 1)
                days = self.coverage.contract_trading_days(
                    fact, monday, monday + timedelta(days=6),
                )
                self._require_priced_week(days, unavailable)
                if not days or days[-1] != last_day or any(day not in by_day for day in days):
                    raise StorageError("WEEKLY_SOURCE_BAR_CONFLICT")
                rows = tuple(
                    (
                        day,
                        {
                            "open": by_day[day].open,
                            "high": by_day[day].high,
                            "low": by_day[day].low,
                            "close": by_day[day].close,
                            "volume": by_day[day].volume,
                            "turnover": by_day[day].turnover,
                            "open_interest": by_day[day].open_interest,
                        },
                    )
                    for day in days
                )
                if _aggregate_daily_rows(rows, bar_end=bar.bar_end) != bar:
                    raise StorageError("WEEKLY_SOURCE_BAR_CONFLICT")

    def _require_contract_weekly_candidate_closure(
        self, paired: tuple[tuple[_Target, BarBatch], ...],
    ) -> None:
        """Validate every old or new W1 touched by candidate D1 before activation."""
        if not paired:
            return
        from app.market_data.rqdata_adapter import _aggregate_daily_rows

        sample = paired[0][0].key
        daily_key = DatasetKey(DatasetKind.CONTRACT, sample.symbol,
                               sample.series_or_contract, BarFrequency.D1)
        weekly_key = DatasetKey(DatasetKind.CONTRACT, sample.symbol,
                                sample.series_or_contract, BarFrequency.W1)
        daily, unavailable = self._stored_daily_price_facts(daily_key)
        weekly: dict[datetime, CanonicalBar] = {}
        for partition in self.catalog.all_partitions(weekly_key):
            values, exceptions = self.store.read_catalog_partition_quality(partition)
            if exceptions:
                raise StorageError("SOURCE_QUALITY_FREQUENCY_INVALID")
            for bar in values:
                if bar.bar_end in weekly:
                    raise StorageError("WEEKLY_SOURCE_BAR_CONFLICT")
                weekly[bar.bar_end] = bar
        touched_days: set[date] = set()
        touched_ends: set[datetime] = set()
        for target, batch in paired:
            if target.key.frequency is BarFrequency.D1:
                touched_days.update(bar.trading_day for bar in batch.bars)
                touched_days.update(item.trading_day for item in batch.price_unavailable)
                self._overlay_daily_price_facts(daily, unavailable, batch)
            elif target.key.frequency is BarFrequency.W1:
                touched_ends.update(bar.bar_end for bar in batch.bars)
            for bar in self._merged_fetched_bars(target, (batch,)):
                if target.key.frequency is BarFrequency.W1:
                    weekly[bar.bar_end] = bar
        fact = self.catalog.contract_fact(sample.symbol, sample.series_or_contract)
        for bar in weekly.values():
            last_day = bar.trading_day
            monday = last_day - timedelta(days=last_day.isoweekday() - 1)
            if bar.bar_end not in touched_ends and not any(
                monday <= day <= monday + timedelta(days=6) for day in touched_days
            ):
                continue
            days = self.coverage.contract_trading_days(fact, monday, monday + timedelta(days=6))
            self._require_priced_week(days, unavailable)
            if not days or days[-1] != last_day or any(day not in daily for day in days):
                raise StorageError("WEEKLY_SOURCE_BAR_CONFLICT")
            rows = tuple((day, {field: getattr(daily[day], field)
                                for field in ("open", "high", "low", "close", "volume",
                                              "turnover", "open_interest")}) for day in days)
            if _aggregate_daily_rows(rows, bar_end=bar.bar_end) != bar:
                raise StorageError("WEEKLY_SOURCE_BAR_CONFLICT")

    def _execute_apply(
        self,
        action: str,
        fetched,
        intraday_derived,
        through: date | None,
        *,
        weekly_daily_companions: bool,
        fail_stop: bool = False,
        preplanned_fetch_groups: tuple[tuple[_Target, ...], ...] | None = None,
        console_progress: bool = True,
    ) -> MaintenanceResult:
        """apply 核心循环：先聚合已有 1m，再 fetch，最后扫剩余日内派生目标。"""
        remaining_derived = list(intraday_derived)
        fetched_targets = tuple(fetched)
        if (
            action == "contract_warmup"
            and not remaining_derived
            and any(target.key.frequency is BarFrequency.W1 for target in fetched_targets)
            and all(target.key.frequency in {BarFrequency.D1, BarFrequency.W1}
                    for target in fetched_targets)
        ):
            return self._execute_contract_weekly_atomic(
                fetched_targets, through,
            )
        pending_minute_months = {
            (*_family(target.key), target.year, target.month)
            for target in fetched_targets
            if target.key.frequency is BarFrequency.M1
        }
        planned = 0
        applied = 0
        blocked = 0
        provider_requests = 0
        failures: list[Mapping[str, object]] = []
        # 某 (kind, symbol, contract) 族 fetch 失败后，同族日内派生标记 blocked 而非误聚合。
        failed_families: set[tuple[str, str, str]] = set()
        # 已有完整 1m 的日内派生可先发布（例如 refresh 只涉及日内派生频度）。
        for target in tuple(remaining_derived):
            # 同族同月待更新的 1m 必须先发布；旧来源完整也不能提前派生。
            if (
                *_family(target.key), target.year, target.month
            ) in pending_minute_months:
                continue
            try:
                self._publish_derived(target)
            except (AggregationError, StorageError) as exc:
                if _is_global_failure(exc):
                    raise
                # 源 1m 尚未就绪时跳过，留待 direct 补齐同月 1m 后再聚合。
                if not fail_stop and getattr(exc, "code", "") in {
                    "SOURCE_1M_INCOMPLETE",
                    "SOURCE_1M_NOT_ORDERED",
                    "TARGET_WINDOW_INCOMPLETE",
                }:
                    continue
                if fail_stop:
                    planned += 1
                    failures.append(_failure(target, exc))
                    self.catalog.session.rollback()
                    return MaintenanceResult(
                        action=action,
                        status="partial" if applied else "failed",
                        through=through,
                        planned=planned,
                        applied=applied,
                        blocked=blocked,
                        failed=len(failures),
                        provider_requests=provider_requests,
                        stop_reason="contract_warmup_target_failed",
                        failures=tuple(failures),
                    )
                raise
            else:
                remaining_derived.remove(target)
                planned += 1
                applied += 1
        fetch_groups: Iterable[tuple[_Target, ...]]
        if preplanned_fetch_groups is not None:
            fetch_groups = preplanned_fetch_groups
        elif weekly_daily_companions:
            fetch_groups = (
                (
                    (*self._weekly_daily_companions(target, through), target)
                    if target.key.frequency is BarFrequency.W1
                    and through is not None
                    else (target,)
                )
                for target in fetched_targets
            )
        else:
            fetch_groups = _contract_warmup_fetch_groups(fetched_targets)
        for fetch_targets in fetch_groups:
            target = fetch_targets[-1]
            if (
                target.key.frequency is BarFrequency.W1
                and _family(target.key) in failed_families
            ):
                planned += 1
                blocked += 1
                continue
            failure_target = target
            try:
                planned += len(fetch_targets)
                provider_requests += len(fetch_targets)
                with self._progress("provider", target.key, target.year, target.month):
                    batches = self._fetch_many(tuple(
                        BarFetchRequest(
                            fetch_target.key,
                            fetch_target.missing,
                            self.coverage.trading_days_for_bar_ends(
                                fetch_target.key, fetch_target.missing
                            ) if fetch_target.key.frequency is BarFrequency.M1 else None,
                        )
                        for fetch_target in fetch_targets
                    ))
                if len(batches) != len(fetch_targets):
                    raise StorageError("PROVIDER_BATCH_COUNT_MISMATCH")
                paired = tuple(zip(fetch_targets, batches, strict=True))
                for fetch_target, batch in paired:
                    failure_target = fetch_target
                    self._merged_fetched_bars(
                        fetch_target,
                        (batch,),
                    )
                if action == "contract_warmup":
                    self._require_contract_weekly_daily_parity(paired)
                for fetch_target, batch in paired:
                    failure_target = fetch_target
                    self._publish_fetched(fetch_target, (batch,))
                    applied += 1
                # 日内派生触发点：同族同月 1m 发布成功后立即聚合 5m/15m/30m/60m。
                if target.key.frequency is BarFrequency.M1:
                    ready = [
                        item
                        for item in remaining_derived
                        if _family(item.key) == _family(target.key)
                        and item.year == target.year
                        and item.month == target.month
                    ]
                    for item in ready:
                        failure_target = item
                        remaining_derived.remove(item)
                        planned += 1
                        self._publish_derived(item)
                        applied += 1
            except Exception as exc:  # noqa: BLE001 - isolate one product/dataset
                # 配额耗尽：partial 停止并保留已 applied，避免继续烧钱且无意义重试。
                if getattr(exc, "code", None) == "PROVIDER_QUOTA_EXHAUSTED":
                    return MaintenanceResult(
                        action,
                        "partial",
                        through,
                        planned,
                        applied,
                        blocked,
                        len(failures),
                        provider_requests,
                        "provider_quota_exhausted",
                        failures=tuple(failures),
                    )
                if _is_global_failure(exc):
                    raise
                failed_families.add(_family(failure_target.key))
                failures.append(_failure(failure_target, exc))
                self.catalog.session.rollback()
                if fail_stop:
                    return MaintenanceResult(
                        action=action,
                        status="partial" if applied else "failed",
                        through=through,
                        planned=planned,
                        applied=applied,
                        blocked=blocked,
                        failed=len(failures),
                        provider_requests=provider_requests,
                        stop_reason="contract_warmup_target_failed",
                        failures=tuple(failures),
                    )
            if console_progress and (planned == 1 or planned % 100 == 0):
                print(
                    f"maintenance {action} fetched planned={planned} applied={applied} "
                    f"failed={len(failures)} provider_requests={provider_requests}",
                    flush=True,
                )
        for target in remaining_derived:
            planned += 1
            if _family(target.key) in failed_families:
                blocked += 1
                continue
            try:
                self._publish_derived(target)
                applied += 1
            except Exception as exc:  # noqa: BLE001 - isolate one product/dataset
                if _is_global_failure(exc):
                    raise
                failures.append(_failure(target, exc))
                self.catalog.session.rollback()
                if fail_stop:
                    return MaintenanceResult(
                        action=action,
                        status="partial" if applied else "failed",
                        through=through,
                        planned=planned,
                        applied=applied,
                        blocked=blocked,
                        failed=len(failures),
                        provider_requests=provider_requests,
                        stop_reason="contract_warmup_target_failed",
                        failures=tuple(failures),
                    )
            if console_progress and planned % 100 == 0:
                print(
                    f"maintenance {action} derived planned={planned} applied={applied} "
                    f"failed={len(failures)} blocked={blocked}",
                    flush=True,
                )
        if planned == 0:
            status = "noop"
        elif failures or blocked:
            status = (
                "partial"
                if action == "contract_warmup" and applied
                else "failed"
            )
        else:
            status = "passed"
        return MaintenanceResult(
            action,
            status,
            through,
            planned,
            applied,
            blocked,
            len(failures),
            provider_requests,
            failures=tuple(failures),
        )

    def _execute_contract_weekly_atomic(
        self,
        targets: tuple[_Target, ...],
        through: date | None,
    ) -> MaintenanceResult:
        """Validate all D1/W1 fetch groups before one Catalog activation."""
        groups = _contract_warmup_fetch_groups(targets)
        fetched: list[tuple[_Target, BarBatch]] = []
        provider_requests = 0
        failure_target = targets[0]
        try:
            for group in groups:
                failure_target = group[-1]
                provider_requests += len(group)
                with self._progress(
                    "provider", failure_target.key, failure_target.year, failure_target.month
                ):
                    batches = self._fetch_many(tuple(
                        BarFetchRequest(
                            item.key, item.missing,
                            self.coverage.trading_days_for_bar_ends(item.key, item.missing)
                            if item.key.frequency is BarFrequency.M1 else None,
                        ) for item in group
                    ))
                if len(batches) != len(group):
                    raise StorageError("PROVIDER_BATCH_COUNT_MISMATCH")
                paired = tuple(zip(group, batches, strict=True))
                for item, batch in paired:
                    failure_target = item
                    self._merged_fetched_bars(item, (batch,))
                self._require_contract_weekly_daily_parity(paired)
                fetched.extend(paired)

            self._require_contract_weekly_candidate_closure(tuple(fetched))

            # Publishing creates immutable candidates only. Readers cannot see
            # them until all Catalog registrations commit in one transaction.
            candidates = []
            for item, batch in fetched:
                failure_target = item
                bars, exceptions, publish_expected = self._merged_publish_payload(
                    item, (batch,),
                )
                with self._progress("publishing", item.key, item.year, item.month):
                    candidates.append((item, self.store.publish(PublishRequest(
                        item.key, item.year, item.month, bars, publish_expected,
                        tuple(fact for fact in exceptions if isinstance(fact, PriceUnavailableFact)),
                        tuple(fact for fact in exceptions if isinstance(fact, NonpositiveCloseFact)),
                        publication_provenance=self._fetched_provenance(item, (batch,), exceptions),
                    ))))
            for item, partition in candidates:
                failure_target = item
                self.catalog.register_partition(partition)
            for item, _partition in candidates:
                failure_target = item
                self._strict_verify(item)
        except Exception as exc:  # noqa: BLE001 - native per-contract failure boundary
            self.catalog.session.rollback()
            if _is_global_failure(exc):
                raise
            return MaintenanceResult(
                action="contract_warmup",
                status="partial" if getattr(exc, "code", None) == "PROVIDER_QUOTA_EXHAUSTED" else "failed",
                through=through,
                planned=len(targets),
                applied=0,
                blocked=0,
                failed=1,
                provider_requests=provider_requests,
                stop_reason="contract_warmup_target_failed",
                failures=(_failure(failure_target, exc),),
            )
        try:
            self.catalog.session.commit()
        except Exception as exc:
            try:
                self.catalog.session.rollback()
            except Exception:
                pass
            raise StorageError("COMMIT_OUTCOME_UNKNOWN") from exc
        for item, partition in candidates:
            self._record_publication(partition, item)
        return MaintenanceResult(
            action="contract_warmup", status="passed", through=through,
            planned=len(targets), applied=len(targets), blocked=0,
            failed=0, provider_requests=provider_requests,
        )


    def _weekly_daily_companions(
        self,
        weekly: _Target,
        through: date,
    ) -> tuple[_Target, ...]:
        """周线发布前强制刷新同一 ISO 周内已落盘的日线事实。"""
        daily_key = DatasetKey(
            weekly.key.kind,
            weekly.key.symbol,
            weekly.key.series_or_contract,
            BarFrequency.D1,
        )
        refresh_by_month: dict[tuple[int, int], set[datetime]] = {}
        for weekly_end in weekly.missing:
            trading_day = weekly_end.astimezone(SHANGHAI).date()
            monday = trading_day - timedelta(days=trading_day.isoweekday() - 1)
            sunday = min(monday + timedelta(days=6), through)
            if daily_key.kind is DatasetKind.CONTRACT:
                fact = self.catalog.contract_fact(
                    daily_key.symbol, daily_key.series_or_contract,
                )
                # W1 is computed from the physical owner's entire valid ISO week,
                # including days before it became rank1. Publish D1 from that same
                # provider batch so Canonical can reproduce the weekly snapshot.
                week_days = self.coverage.contract_trading_days(
                    fact, monday, sunday,
                )
                expected = self.coverage.expected_bar_ends_for_trading_days(
                    daily_key,
                    week_days,
                )
                for item in expected:
                    local_day = item.astimezone(SHANGHAI).date()
                    refresh_by_month.setdefault(
                        (local_day.year, local_day.month), set()
                    ).add(item.astimezone(UTC))
                continue
            for year, month in _months(monday, sunday):
                expected = self.coverage.expected_bar_ends(
                    daily_key,
                    year,
                    month,
                    monday,
                    sunday,
                )
                refresh_by_month.setdefault((year, month), set()).update(
                    item.astimezone(UTC) for item in expected
                )
        companions: list[_Target] = []
        for (year, month), refresh in sorted(refresh_by_month.items()):
            if not refresh:
                continue
            existing, physical_reason = self._existing_partition(daily_key, year, month)
            if physical_reason is not None:
                raise StorageError(physical_reason)
            present = {bar.bar_end for bar in existing}
            expected = tuple(sorted(present.union(refresh)))
            companions.append(
                _Target(
                    daily_key,
                    year,
                    month,
                    expected,
                    tuple(sorted(refresh)),
                    existing,
                )
            )
        return tuple(companions)

    def _publish_fetched(self, target: _Target, batches: tuple[BarBatch, ...]) -> None:
        """合并 existing 与 provider 批次，经 store.publish 六项校验后注册分区。"""
        with self._progress("publishing", target.key, target.year, target.month):
            self._publish_fetched_partition(target, batches)

    def _publish_fetched_partition(self, target, batches):
        bars, exceptions, publish_expected = self._merged_publish_payload(target, batches)
        # publish 内部：schema/顺序/月界/会话边界校验 → 临时文件回读 → 不可变候选安装。
        partition = self.store.publish(
            PublishRequest(
                target.key,
                target.year,
                target.month,
                bars,
                publish_expected,
                tuple(fact for fact in exceptions if isinstance(fact, PriceUnavailableFact)),
                tuple(fact for fact in exceptions if isinstance(fact, NonpositiveCloseFact)),
                publication_provenance=self._fetched_provenance(target, batches, exceptions),
            )
        )
        self._commit_partition(partition, target)

    def _fetched_provenance(self, target, batches, exceptions) -> dict[str, object]:
        return {
            "version": 1,
            "input_source": ("rqdata" if type(self.provider).__module__ == "app.market_data.rqdata_adapter"
                             and type(self.provider).__name__ == "RQDataMarketAdapter" else "historical_provider"),
            "input_sha256": _historical_inputs_sha256({
                "existing": [bar.as_record() for bar in target.existing],
                "existing_source_quality": [fact.to_record()
                    for row in self.catalog.all_partitions(target.key)
                    if (row.year, row.month) == (target.year, target.month)
                    for fact in row.source_quality],
                "merged_source_quality": [fact.to_record() for fact in exceptions],
                "batches": [{"bars": [bar.as_record() for bar in batch.bars],
                             "source_quality": [fact.to_record() for fact in batch.price_unavailable]}
                            for batch in batches],
            }),
        }

    def _merged_fetched_bars(
        self,
        target: _Target,
        batches: tuple[BarBatch, ...],
    ) -> tuple[CanonicalBar, ...]:
        """在任何分区写入前验证 provider 批次可构成完整目标窗口。"""
        bars, _exceptions, _publish_expected = self._merged_publish_payload(target, batches)
        return bars

    def _merged_price_unavailable(
        self, target: _Target, batches: tuple[BarBatch, ...]
    ) -> tuple[PriceUnavailableFact, ...]:
        if any(batch.price_unavailable for batch in batches) and target.key.frequency is not BarFrequency.D1:
            raise StorageError("SOURCE_QUALITY_FREQUENCY_INVALID")
        existing = tuple(
            row for row in self.catalog.all_partitions(target.key)
            if (row.year, row.month) == (target.year, target.month)
        )
        existing_facts = tuple(
            item for row in existing for item in row.source_quality
        )
        if any(not isinstance(item, PriceUnavailableFact) for item in existing_facts):
            raise StorageError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
        previous = {
            item.bar_end: item
            for item in existing_facts
            if isinstance(item, PriceUnavailableFact)
        }
        bars = {bar.bar_end for bar in target.existing}
        for batch in batches:
            fresh_bars = {bar.bar_end for bar in batch.bars}
            fresh_exceptions = {item.bar_end for item in batch.price_unavailable}
            if len(fresh_exceptions) != len(batch.price_unavailable) or fresh_bars & fresh_exceptions:
                raise StorageError("SOURCE_QUALITY_COVERAGE_INVALID")
            for end in fresh_bars:
                previous.pop(end, None)
            for item in batch.price_unavailable:
                if item.bar_end in bars:
                    raise StorageError("SOURCE_QUALITY_COVERAGE_INVALID")
                previous[item.bar_end] = item
        # Keep month-local facts even when weekly companion expected omits them.
        return tuple(previous[end] for end in sorted(previous))

    def _merged_source_quality(
        self, target: _Target, batches: tuple[BarBatch, ...]
    ) -> tuple[SourceQualityFact, ...]:
        """Preserve unrelated validated month facts during a bounded D1 refresh."""
        existing = tuple(
            fact for row in self.catalog.all_partitions(target.key)
            if (row.year, row.month) == (target.year, target.month)
            for fact in row.source_quality
        )
        if not any(isinstance(fact, NonpositiveCloseFact) for fact in existing):
            return self._merged_price_unavailable(target, batches)
        if target.key.kind is not DatasetKind.CONTRACT or target.key.frequency is not BarFrequency.D1:
            raise StorageError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
        if any(not isinstance(fact, (PriceUnavailableFact, NonpositiveCloseFact)) for fact in existing):
            raise StorageError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
        previous = {fact.bar_end: fact for fact in existing}
        if len(previous) != len(existing):
            raise StorageError("SOURCE_QUALITY_COVERAGE_INVALID")
        if any(end in previous for end in target.missing):
            # A legacy provider batch cannot replace a nonpositive-close fact.
            raise StorageError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
        for batch in batches:
            fresh_bars = {bar.bar_end for bar in batch.bars}
            fresh_facts = {fact.bar_end for fact in batch.price_unavailable}
            if len(fresh_facts) != len(batch.price_unavailable) or fresh_bars & fresh_facts:
                raise StorageError("SOURCE_QUALITY_COVERAGE_INVALID")
            if fresh_bars & previous.keys() or fresh_facts & previous.keys():
                raise StorageError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
            for fact in batch.price_unavailable:
                if not isinstance(fact, PriceUnavailableFact):
                    raise StorageError("SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED")
                previous[fact.bar_end] = fact
        return tuple(previous[end] for end in sorted(previous))

    def _merged_publish_payload(
        self,
        target: _Target,
        batches: tuple[BarBatch, ...],
    ) -> tuple[tuple[CanonicalBar, ...], tuple[SourceQualityFact, ...], tuple[datetime, ...]]:
        """Merge bars for target.expected and preserve unrelated month quality facts."""
        merged = {bar.bar_end: bar for bar in target.existing}
        seen_fetched: set[datetime] = set()
        allowed = set(target.missing)
        for batch in batches:
            if (batch.source_key is not None or batch.requested_ends is not None) and (
                batch.source_key != target.key or batch.requested_ends != target.missing
            ):
                raise StorageError("PROVIDER_BATCH_IDENTITY_MISMATCH")
            for bar in batch.bars:
                if bar.bar_end in seen_fetched:
                    raise StorageError("PROVIDER_BAR_DUPLICATE")
                if bar.bar_end not in allowed:
                    raise StorageError("PROVIDER_BAR_OUTSIDE_REQUEST")
                seen_fetched.add(bar.bar_end)
                merged[bar.bar_end] = bar
        bars = tuple(merged[item] for item in target.expected if item in merged)
        bar_ends = {bar.bar_end for bar in bars}
        exceptions = tuple(
            item for item in self._merged_source_quality(target, batches)
            if item.bar_end not in bar_ends
        )
        publish_expected = tuple(sorted((*bar_ends, *(item.bar_end for item in exceptions))))
        if any(end not in set(publish_expected) for end in target.expected):
            raise StorageError("TARGET_WINDOW_INCOMPLETE")
        return bars, exceptions, publish_expected

    def _publish_derived(self, target: _Target) -> None:
        """从当月 1m 源分区聚合 derived 频度；会话窗口须覆盖 target.expected。"""
        with self._progress("aggregation", target.key, target.year, target.month):
            self._publish_derived_partition(target)

    def _publish_derived_partition(self, target):
        source_key = DatasetKey(
            target.key.kind,
            target.key.symbol,
            target.key.series_or_contract,
            BarFrequency.M1,
        )
        source_rows = tuple(row for row in self.catalog.all_partitions(source_key)
                            if (row.year, row.month) == (target.year, target.month))
        cache_key = (source_key, target.year, target.month, str(source_rows[0])) if (
            len(source_rows) == 1
        ) else None
        source = self._source_cache.get(cache_key) if (
            self._source_cache is not None and cache_key is not None
        ) else None
        if source is None:
            with self._progress("reading", source_key, target.year, target.month):
                source = self._read_existing(source_key, target.year, target.month)
            if self._source_cache is not None and cache_key is not None and source:
                self._source_cache[cache_key] = source
        if not source:
            raise StorageError("SOURCE_1M_INCOMPLETE")
        sessions = tuple(
            session
            for session in self.coverage.sessions(
                target.key,
                target.year,
                target.month,
                through=target.expected[-1].date(),
            )
            if any(session.start < bar_end <= session.end for bar_end in target.expected)
        )
        if not sessions:
            raise StorageError("TARGET_SESSION_WINDOW_MISSING")
        source = tuple(
            bar
            for bar in source
            if any(session.start < bar.bar_end <= session.end for session in sessions)
        )
        bars = aggregate_from_1m(
            source,
            target_frequency=target.key.frequency,
            sessions=sessions,
            contract=target.key.series_or_contract,
        )
        if tuple(bar.bar_end for bar in bars) != target.expected:
            raise StorageError("TARGET_WINDOW_INCOMPLETE")
        with self._progress("publishing", target.key, target.year, target.month):
            partition = self.store.publish(
                PublishRequest(
                    target.key,
                    target.year,
                    target.month,
                    bars,
                    target.expected,
                    publication_provenance={"version": 1, "input_source": "canonical_1m",
                                            "input_sha256": _historical_inputs_sha256(
                                                [bar.as_record() for bar in source])},
                )
            )
            self._commit_partition(partition, target)

    def _commit_partition(self, partition, target: _Target) -> None:
        """候选文件不可变；Catalog commit 是单分区唯一可见点。"""
        try:
            self.catalog.register_partition(partition)
            self._strict_verify(target)
        except Exception:
            self.catalog.session.rollback()
            raise
        try:
            self.catalog.session.commit()
        except Exception as exc:
            # commit 可能已在服务端成功；rollback 仅释放本地事务，不能证明未提交。
            # 保留全部候选与旧文件，停止整批，结果须由独立只读事务确认。
            try:
                self.catalog.session.rollback()
            except Exception:
                pass
            raise StorageError("COMMIT_OUTCOME_UNKNOWN") from exc

        self._record_publication(partition, target)

    def _record_publication(self, partition, target) -> None:
        provenance = getattr(partition, "publication_provenance", None)
        if provenance is not None:
            self.publication_evidence.append({
                "dataset": [target.key.kind.value, target.key.symbol, target.key.series_or_contract, target.key.frequency.value], "year": target.year, "month": target.month,
                "file_name": partition.parquet_path.name, "provenance": dict(provenance),
            })
            if self._publication_observer is not None:
                try:
                    self._publication_observer(self.publication_evidence)
                except Exception as exc:
                    raise _ObserverFailure("MAINTENANCE_OBSERVER_FAILED") from exc

    def _strict_verify(self, target: _Target) -> None:
        """发布后经 MarketDataService 读回，确保消费者路径与 expected 完全一致（fail-closed）。"""
        if target.key.kind is DatasetKind.CONTINUOUS:
            series_kind = SeriesKind.CONTINUOUS
            contract = None
        else:
            series_kind = SeriesKind.CONTRACT
            contract = target.key.series_or_contract
        try:
            if target.key.frequency is BarFrequency.D1:
                partition = next((row for row in self.catalog.all_partitions(target.key)
                                  if (row.year, row.month) == (target.year, target.month)), None)
                # Always use the D1 quality seam. Adjacent months share coverage
                # boundaries, so query_maintenance_expected/_read_physical can see
                # the next month's PRICE_UNAVAILABLE and fail a clean month.
                if partition is not None:
                    quality_ends = tuple(item.bar_end for item in partition.source_quality)
                    window_start = min((target.expected[0], *quality_ends)) - timedelta(
                        microseconds=1
                    )
                    window_end = max((target.expected[-1], *quality_ends))
                    values, exceptions = MarketDataService(self.catalog, self.store).read_physical_daily_quality_union(
                        SeriesQuery(
                            series_kind=series_kind, symbol=target.key.symbol,
                            contract=contract, frequency=target.key.frequency,
                            start=window_start,
                            end=window_end,
                        )
                    )
                    explained = tuple(sorted((*(bar.bar_end for bar in values),
                                             *(item.bar_end for item in exceptions))))
                    if any(end not in set(explained) for end in target.expected):
                        raise StorageError("STRICT_READ_VERIFICATION_FAILED")
                    extra = set(explained) - set(target.expected)
                    if extra - {item.bar_end for item in exceptions}:
                        raise StorageError("STRICT_READ_VERIFICATION_FAILED")
                    return
            result = MarketDataService(self.catalog, self.store).query_maintenance_expected(
                SeriesQuery(
                    series_kind=series_kind,
                    symbol=target.key.symbol,
                    contract=contract,
                    frequency=target.key.frequency,
                    start=target.expected[0] - timedelta(microseconds=1),
                    end=target.expected[-1],
                ),
                target.expected,
            )
        except MarketDataError as exc:
            raise StorageError("STRICT_READ_VERIFICATION_FAILED") from exc
        if tuple(bar.bar_end for bar in result.bars) != target.expected:
            raise StorageError("STRICT_READ_VERIFICATION_FAILED")

    def _read_existing(self, key: DatasetKey, year: int, month: int) -> tuple[CanonicalBar, ...]:
        """只读取通过共享 Catalog 完整性校验的唯一月分区。"""
        rows = tuple(
            item
            for item in self.catalog.all_partitions(key)
            if item.year == year and item.month == month
        )
        if len(rows) != 1:
            return ()
        try:
            return self.store.read_catalog_partition(rows[0])
        except StorageError:
            return ()



def _months(start: date, end: date):
    """闭区间 [start, end] 内按自然月递增的 (year, month) 序列。"""
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1


def _month_last(year: int, month: int) -> date:
    following = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return following - timedelta(days=1)


def _family(key: DatasetKey) -> tuple[str, str, str]:
    """数据集族标识：continuous/contract + symbol + series_or_contract，用于失败隔离。"""
    return key.kind.value, key.symbol, key.series_or_contract


def _failure(target: _Target, exc: Exception) -> Mapping[str, object]:
    """将单分区失败归一化为可序列化记录，供 MaintenanceResult.failures。"""
    return {
        "dataset": target.key.as_tuple(),
        "year": target.year,
        "month": target.month,
        "reason_code": getattr(exc, "code", type(exc).__name__),
    }


def _target_payload(target: _Target) -> Mapping[str, object]:
    """dry-run 时描述单个目标窗口（缺失 bar 起止与数量）。"""
    return {
        "dataset": target.key.as_tuple(),
        "year": target.year,
        "month": target.month,
        "window_start": target.missing[0].isoformat(),
        "window_end": target.missing[-1].isoformat(),
        "missing_bar_count": len(target.missing),
    }


def _daily_recovery_target_payload(target: _Target) -> Mapping[str, object]:
    """Enrich only daily recovery targets with complete bounded CAS identities."""

    return {
        **_target_payload(target),
        "expected_start": target.expected[0].isoformat(),
        "expected_end": target.expected[-1].isoformat(),
        "expected_bar_count": len(target.expected),
        "expected_bar_ends_sha256": _bar_ends_sha256(target.expected),
        "missing_bar_ends_sha256": _bar_ends_sha256(target.missing),
    }


def _daily_publication_capacity(plan: _DailyRecoveryPlan) -> tuple[int, int]:
    """Bound evidence from the exact frozen writer targets, including W1 companions.

    Unknown content hashes use their fixed maximum legal representation. Dataset
    identity and partition values come from the same objects passed to the writer.
    """
    count = len(plan.planned_targets)
    size = 2  # JSON array brackets
    for target in plan.planned_targets:
        evidence = {
            "dataset": list(target.key.as_tuple()), "year": target.year, "month": target.month,
            "file_name": "part." + "f" * 64 + ".parquet",
            "provenance": {"version": 1, "input_source": "historical_provider",
                           "input_sha256": "f" * 64},
        }
        size += len(json.dumps(evidence, separators=(",", ":"), ensure_ascii=True).encode("ascii"))
    return count, size + max(0, count - 1)


def _daily_recovery_target_windows(
    plan: _DailyRecoveryPlan,
) -> tuple[Mapping[str, object], ...]:
    """Build the dedicated CAS packet from the exact frozen execution targets."""

    return tuple(
        _daily_recovery_target_payload(target)
        for target in plan.planned_targets
    )


def _bar_ends_sha256(values: tuple[datetime, ...]) -> str:
    """Hash the exact canonical sorted UTC timestamp sequence at constant size."""

    canonical = tuple(
        item.astimezone(UTC).isoformat() for item in sorted(values)
    )
    return hashlib.sha256(
        json.dumps(
            canonical,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()


def _contract_warmup_target_payload(target: _Target) -> Mapping[str, object]:
    """稳定描述 warm-up 月目标的完整 expected 与实际 missing 边界。"""
    return {
        "dataset": target.key.as_tuple(),
        "year": target.year,
        "month": target.month,
        "expected_start": target.expected[0].isoformat(),
        "expected_end": target.expected[-1].isoformat(),
        "expected_bar_count": len(target.expected),
        "missing_start": target.missing[0].isoformat(),
        "missing_end": target.missing[-1].isoformat(),
        "missing_bar_count": len(target.missing),
    }


def _contract_warmup_hash_target_payload(target: _Target) -> Mapping[str, object]:
    """Plan identity additionally locks every sorted expected/missing timestamp."""
    return {
        **_contract_warmup_target_payload(target),
        "expected_bar_ends": tuple(
            item.isoformat() for item in sorted(target.expected)
        ),
        "missing_bar_ends": tuple(
            item.isoformat() for item in sorted(target.missing)
        ),
    }


def _contract_warmup_fetch_groups(
    targets: tuple[_Target, ...],
) -> tuple[tuple[_Target, ...], ...]:
    """Batch only D1/W1 targets connected by an affected ISO week."""
    parent = list(range(len(targets)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    daily = tuple(
        index
        for index, target in enumerate(targets)
        if target.key.frequency is BarFrequency.D1
    )
    weekly = tuple(
        index
        for index, target in enumerate(targets)
        if target.key.frequency is BarFrequency.W1
    )
    weeks = {
        index: {
            value.astimezone(SHANGHAI).date().isocalendar()[:2]
            for value in targets[index].missing
        }
        for index in (*daily, *weekly)
    }
    for daily_index in daily:
        for weekly_index in weekly:
            if (
                _family(targets[daily_index].key)
                == _family(targets[weekly_index].key)
                and weeks[daily_index].intersection(weeks[weekly_index])
            ):
                union(daily_index, weekly_index)

    grouped: dict[int, list[tuple[int, _Target]]] = {}
    for index, target in enumerate(targets):
        grouped.setdefault(find(index), []).append((index, target))
    return tuple(
        tuple(target for _index, target in sorted(group))
        for group in sorted(grouped.values(), key=lambda group: min(group)[0])
    )


def _is_global_failure(exc: Exception) -> bool:
    """须立即中止整次维护的全局错误（DB 或原子发布/路径逃逸），不可按族隔离。"""
    if isinstance(exc, (SQLAlchemyError, _ObserverFailure)):
        return True
    return getattr(exc, "code", None) in {
        "ATOMIC_PUBLISH_FAILED",
        "COMMIT_OUTCOME_UNKNOWN",
        "CANONICAL_ROOT_ESCAPE",
        "PARTITION_URI_ESCAPE",
        "PARTITION_OUTSIDE_CANONICAL_ROOT",
    }


def _release_maintenance_lease(lease: MaintenanceLease) -> None:
    """锁释放失败不得掩盖已发生的提交结果不确定。"""
    pending = sys.exception()
    try:
        lease.release()
    except Exception:
        if getattr(pending, "code", None) != "COMMIT_OUTCOME_UNKNOWN":
            raise


def _historical_inputs_sha256(value: object) -> str:
    """Digest actual input values, keeping decimal text and exact endpoint identities."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     default=str).encode("utf-8")).hexdigest()

"""Market/Data/Runtime dependency composition."""

from __future__ import annotations

import os
from dataclasses import dataclass
from contextlib import contextmanager
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, ContextManager, Mapping, cast

from sqlalchemy.orm import Session

from app.core.env import PROJECT_ROOT
from app.db.session import SessionLocal
from app.market_data.catalog import MarketCatalog
from app.market_data.errors import InfrastructureError
from app.market_data.historical_data_manager import HistoricalDataManager
from app.market_data.live_market import (
    LiveMarketService,
    RedisClient,
    RedisLiveStore,
    RQDataLiveProvider,
)
from app.market_data.market_data_service import MarketDataService
from app.market_data.market_home_overview import (
    MarketHomeOverviewError,
    MarketHomeOverviewService,
)
from app.market_data.market_home_projection import (
    MarketHomeProjection,
    MarketHomeProjectionStore,
    market_home_projection_path,
)
from app.market_data.market_home_live import MarketHomeLiveService
from app.market_data.market_phase import MarketPhaseResolver
from app.market_data.market_read_service import MarketReadService
from app.market_data.market_research_service import MarketResearchService
from app.market_data.operational_universe import (
    ActiveUniverseError,
    load_active_products,
    load_operational_products,
)
from app.market_data.product_taxonomy import ProductTaxonomyError, load_product_taxonomy
from app.market_data.storage import CanonicalMonthlyStore
from app.market_data.session_anchor_repair import (
    SessionAnchorRepairError,
    SessionAnchorRepairService,
    local_runtime_stopped,
    run_session_anchor_migration,
)
from app.redis_connections import get_redis_connection

if TYPE_CHECKING:
    from app.market_data.rqdata_adapter import ExchangeDailySourceObserver


_PRODUCT_STARTS = PROJECT_ROOT / "data/universe/product_window_starts.csv"
_HISTORY_FLOOR = PROJECT_ROOT / "data/universe/active_history_floor.txt"


@dataclass(frozen=True, slots=True)
class RuntimeBoundHistoricalMaintenance:
    """Pinned Runtime dependencies for one explicit historical maintenance command."""

    products: tuple[str, ...]
    manager: HistoricalDataManager
    verify_identity: Callable[[], None]
    invalidate_projection: Callable[[], None]


@contextmanager
def open_runtime_bound_historical_maintenance(
    root: Path,
    commit: str,
    status_sha256: str,
) -> Iterator[RuntimeBoundHistoricalMaintenance]:
    """Compose DB, Redis, Canonical and universe only from one validated Runtime."""

    from redis import Redis
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.url import normalize_database_url
    from app.market_data.closeout_binding import RuntimeDataBinding, _redis_url
    from app.market_data.live_market import RedisLiveStore
    from app.market_data.session_clock import SHANGHAI

    binding = RuntimeDataBinding(
        root, commit, status_sha256,
        allow_failed_terminal=True,
        allow_skipped_terminal=True,
    )
    engine = create_engine(normalize_database_url(binding.settings["DATABASE_URL"]))
    redis = None
    try:
        redis = Redis.from_url(_redis_url(binding.settings))
        # redis-py accepts a broader value/key surface than the narrow Runtime port.
        store = RedisLiveStore(cast(RedisClient, redis))
        with Session(engine, autoflush=False) as session:
            manager = build_historical_data_manager(
                session,
                data_root=Path(binding.settings["GUIYI_CANONICAL_DATA_ROOT"]),
                config_root=binding.root,
                provider_settings=binding.settings,
            )

            def verify_identity() -> None:
                binding.check(
                    manager,
                    session,
                    redis,
                    store,
                    lambda: datetime.now(SHANGHAI),
                )

            projection = MarketHomeProjectionStore(
                market_home_projection_path(manager.catalog.canonical_root)
            )
            yield RuntimeBoundHistoricalMaintenance(
                products=binding.products,
                manager=manager,
                verify_identity=verify_identity,
                invalidate_projection=projection.invalidate,
            )
    finally:
        try:
            if redis is not None:
                redis.close()
        finally:
            engine.dispose()


def canonical_root() -> Path:
    """Resolve the single Canonical Parquet root."""

    configured = os.getenv("GUIYI_CANONICAL_DATA_ROOT")
    root = Path(configured) if configured else PROJECT_ROOT / "data/parquet/canonical"
    return root.resolve()


def build_historical_data_manager(
    session: Session,
    *,
    data_root: Path | None = None,
    config_root: Path | None = None,
    provider_settings: Mapping[str, str] | None = None,
    source_observer: ExchangeDailySourceObserver | None = None,
) -> HistoricalDataManager:
    """Compose the Historical maintenance boundary without starting a run."""

    from app.market_data.coverage_source import DatabaseCoverageSource
    from app.market_data.rqdata_adapter import RQDataMarketAdapter

    root = data_root if data_root is not None else canonical_root()
    catalog = MarketCatalog(session, root)
    adapter = RQDataMarketAdapter(
        session=session,
        provider_settings=provider_settings,
        source_observer=source_observer,
    )
    coverage = DatabaseCoverageSource(
        session,
        config_root / "data/universe/product_window_starts.csv" if config_root is not None else _PRODUCT_STARTS,
        history_floor_path=config_root / "data/universe/active_history_floor.txt" if config_root is not None else _HISTORY_FLOOR,
    )
    return HistoricalDataManager(
        catalog=catalog,
        store=CanonicalMonthlyStore(root, boundary_validator=coverage.valid_boundaries),
        coverage=coverage,
        metadata=build_metadata_synchronizer(session, adapter=adapter, catalog=catalog),
        provider=adapter,
    )


def build_metadata_synchronizer(
    session: Session,
    *,
    adapter=None,
    catalog: MarketCatalog | None = None,
):
    """Compose the shared metadata synchronization boundary."""

    from app.market_data.metadata import MetadataSynchronizer
    from app.market_data.rqdata_adapter import RQDataMarketAdapter

    active_catalog = catalog or MarketCatalog(session, canonical_root())
    active_adapter = adapter or RQDataMarketAdapter(session=session)
    return MetadataSynchronizer(active_adapter, active_catalog)


def build_market_data_service(session: Session, *, check_cancelled=None) -> MarketDataService:
    """Compose the read-only Historical market service."""

    root = canonical_root()
    return MarketDataService(MarketCatalog(session, root), CanonicalMonthlyStore(root),
                             check_cancelled=check_cancelled)


def build_database_coverage_source(session: Session, *, reuse_session_windows: bool = False):
    """Compose the shared read-only coverage authority for product queries."""

    from app.market_data.coverage_source import DatabaseCoverageSource

    return DatabaseCoverageSource(
        session,
        _PRODUCT_STARTS,
        history_floor_path=_HISTORY_FLOOR,
        reuse_session_windows=reuse_session_windows,
    )


def build_market_research_service(session: Session) -> MarketResearchService:
    return MarketResearchService(build_market_data_service(session))


def build_market_home_overview_service(session: Session) -> MarketHomeOverviewService:
    """Compose the completed-D1/W1 home overview without Live dependencies."""

    from app.market_data.coverage_source import DatabaseCoverageSource

    try:
        coverage = DatabaseCoverageSource(
            session,
            _PRODUCT_STARTS,
            history_floor_path=_HISTORY_FLOOR,
        )
        products = load_active_products()
        taxonomy = load_product_taxonomy()
    except (ActiveUniverseError, InfrastructureError, ProductTaxonomyError) as exc:
        raise MarketHomeOverviewError("MARKET_HOME_AUTHORITY_UNAVAILABLE") from exc
    return MarketHomeOverviewService(
        market_data=build_market_data_service(session),
        products=products,
        taxonomy=taxonomy,
        latest_complete_day=coverage.latest_complete_day,
    )


def build_market_home_projection(session: Session) -> MarketHomeProjection:
    """Compose the shared-root derived overview projection."""

    root = canonical_root()
    return MarketHomeProjection(
        service=build_market_home_overview_service(session),
        store=MarketHomeProjectionStore(market_home_projection_path(root)),
    )


def build_market_read_service(
    session: Session, *, redis: RedisClient | None = None,
    check_cancelled=None,
    after_market_status_path: Path | None = None,
) -> MarketReadService:
    """Compose Market reads with an optional transient Redis Live overlay."""

    from app.market_data.market_foundation_scope import FormalMarketReadRedis, formal_minute_requested

    connection = redis if redis is not None else cast(RedisClient, get_redis_connection())
    market_data = build_market_data_service(session, check_cancelled=check_cancelled)
    formal = formal_minute_requested()
    connection = FormalMarketReadRedis(connection, session.get_bind().url, canonical_root(), formal=formal)
    if formal:
        if after_market_status_path is None:
            from app.market_data.market_archive import formal_after_market_status_path

            after_market_status_path = formal_after_market_status_path()
    return MarketReadService(
        market_data=market_data,
        phase_resolver=MarketPhaseResolver(session),
        operational_products=load_operational_products(),
        live_store=RedisLiveStore(connection),
        after_market_status_path=after_market_status_path,
    )


@contextmanager
def open_market_read_service() -> Iterator[MarketReadService]:
    """One synchronous read owns all clients; open/use/close on its worker thread."""
    with SessionLocal() as session:
        redis = get_redis_connection()
        try:
            yield build_market_read_service(session, redis=cast(RedisClient, redis))
        finally:
            redis.close()


@contextmanager
def open_market_home_live_service() -> Iterator[MarketHomeLiveService]:
    """Compose one bounded homepage snapshot reader; never constructs a provider."""

    with SessionLocal() as session:
        redis = get_redis_connection()
        try:
            from app.market_data.market_foundation_scope import FormalMarketReadRedis, formal_minute_requested

            connection = FormalMarketReadRedis(redis, session.get_bind().url, canonical_root(),
                                               formal=formal_minute_requested())
            yield MarketHomeLiveService(
                market_data=build_market_data_service(session),
                phase_resolver=MarketPhaseResolver(session),
                live_store=RedisLiveStore(connection),
                operational_products=load_operational_products(),
            )
        finally:
            redis.close()


def build_live_market_service(session: Session, *, _feed: bool = False) -> LiveMarketService:
    """Compose the foreground Live observation service without starting it."""

    from app.market_data.rqdata_adapter import RQDataClient
    from app.market_data.market_foundation_scope import (
        formal_minute_requested, require_bar_writer_namespace, require_formal_minute_binding,
    )

    formal = formal_minute_requested()
    durable = os.getenv('GUIYI_OBSERVATION_STREAM_ENABLED', '0') == '1'
    connection = get_redis_connection()
    minute_binding = None
    if formal:
        if not durable or os.getenv('GUIYI_RUNTIME_HANDOVER_ENABLED') != '1':
            raise ValueError('MARKET_MINUTE_SUPERVISOR_REQUIRED')
        minute_binding = require_formal_minute_binding(connection, session.get_bind().url, canonical_root())
    else:
        require_bar_writer_namespace(connection)

    from app.market_data.aggregation import SessionWindow
    from app.market_data.session_clock import resolved_session_windows_for_trading_day
    from app.models import Instrument, TradingCalendar
    from sqlalchemy import select

    def coverage_sessions(symbol: str, trading_day: date) -> tuple[SessionWindow, ...]:
        exchange = session.scalar(select(Instrument.exchange_code).where(
            Instrument.symbol == symbol, Instrument.is_active.is_(True),
        ))
        if exchange is None:
            raise ValueError("LIVE_COVERAGE_AUTHORITY_UNAVAILABLE")
        calendar = session.scalar(select(TradingCalendar).where(
            TradingCalendar.exchange_code == exchange,
            TradingCalendar.trade_date == trading_day,
        ))
        if calendar is None or not calendar.is_trading_day:
            raise ValueError("LIVE_COVERAGE_AUTHORITY_UNAVAILABLE")
        return tuple(
            item.window for item in resolved_session_windows_for_trading_day(
                session, exchange=exchange, symbol=symbol, trading_day=trading_day,
            ) if not item.is_night or calendar.has_night_session
        )

    recovery_fetch_factory: Callable | None = None
    recovery_sessions_source: Callable[[str, date], tuple[SessionWindow, ...]] | None = None
    recovery_guard_factory: Callable[[str], ContextManager] | None = None
    if not _feed and os.getenv("GUIYI_LIVE_RECOVERY_ENABLED", "0") == "1":
        from app.market_data.rqdata_adapter import RQDataLiveRecoveryAdapter
        from app.market_data.live_recovery_guard import recovery_guard

        recovery_fetch_factory = RQDataLiveRecoveryAdapter
        recovery_sessions_source = coverage_sessions
        recovery_guard_factory = recovery_guard
    from app.market_data.day_preparation import build_day_metadata_preparation, day_metadata_archive_scopes
    products = load_operational_products()
    archive_scopes = day_metadata_archive_scopes()
    state_path = archive_scopes[-1 if formal else 0][0]
    preparation = build_day_metadata_preparation(
        SessionLocal,
        state_path=state_path,
        previous_scopes=archive_scopes[:-1] if formal else (),
        products=products, canonical_root=canonical_root(),
    )
    market_data = build_market_data_service(session)

    class CatalogDominants:
        def dominant_for_day(self, symbol, trading_day):
            return market_data.dominant_segment_for_day(symbol, trading_day).contract

    def prepare_trading_day(now):
        failure = preparation(now)
        session.rollback()  # See the committed day metadata on the next phase / rank1 read.
        return failure

    from app.market_data.contract_preparation_runtime import (
        ContractPreparationWorker, build_contract_preparation,
    )
    # The Market computation process owns history preparation; the dedicated
    # quote-feed process never downloads or publishes historical partitions.
    history_preparation = None if _feed else ContractPreparationWorker(build_contract_preparation(
        SessionLocal, canonical_root=canonical_root(), products=products, formal_minute=formal,
    ))
    common_kwargs: dict[str, Any] = dict(
        dominant_source=CatalogDominants(),
        prepare_trading_day=prepare_trading_day, authoritative_dominants=True,
        recovery_fetch_factory=recovery_fetch_factory,
        recovery_sessions=recovery_sessions_source,
        coverage_sessions=coverage_sessions,
        recovery_guard_factory=recovery_guard_factory,
        phase_resolver=MarketPhaseResolver(session),
        store=RedisLiveStore(cast(RedisClient, connection)),
        operational_products=products,
    )
    if _feed:
        from app.market_data.market_feed import FeedLiveStore, MarketFeedService
        from app.market_data.observation_stream import ObservationStream
        common_kwargs.update(store=FeedLiveStore(cast(RedisClient, connection)), recovery_fetch_factory=None,
                             recovery_sessions=None, recovery_guard_factory=None)
        common_kwargs['closed_cleanup_evidence'] = build_closed_cleanup_evidence(
            common_kwargs['store'], products, formal_minute=formal,
        )
        from app.market_data.live_recovery_guard import after_market_recovery_guard
        common_kwargs['shutdown_guard_factory'] = lambda: after_market_recovery_guard(wait=False)
        client = None

        def bar_provider():
            nonlocal client
            from app.market_data.minute_rqdata_client import create_minute_client

            if client is None:
                client = RQDataClient()
            return RQDataLiveProvider(create_minute_client(client))

        return MarketFeedService(
            provider_factory=bar_provider, source_stream=ObservationStream(connection, kind='source'),
            minute_source=formal, formal_minute_binding=minute_binding, **common_kwargs,
        )
    if durable:
        from app.market_data.market_feed import DurableLiveMarketService, StreamLiveProvider
        from app.market_data.observation_stream import ObservationStream
        common_kwargs['prepare_trading_day'] = None
        common_kwargs['closed_cleanup_evidence'] = build_closed_cleanup_evidence(
            common_kwargs['store'], products, formal_minute=formal,
        )
        return DurableLiveMarketService(source_provider=StreamLiveProvider(
            ObservationStream(connection, kind='source'), require_minute=formal),
            formal_minute_binding=minute_binding, history_preparation=history_preparation, **common_kwargs)
    def standalone_bar_provider():
        from app.market_data.minute_rqdata_client import create_minute_client

        return RQDataLiveProvider(create_minute_client(RQDataClient()))

    return LiveMarketService(provider_factory=standalone_bar_provider, **common_kwargs)


def build_market_feed_service(session: Session) -> LiveMarketService:
    if os.getenv('GUIYI_OBSERVATION_STREAM_ENABLED', '0') != '1':
        raise ValueError('OBSERVATION_STREAM_NOT_ENABLED')
    return build_live_market_service(session, _feed=True)


def build_closed_cleanup_evidence(store, products, *, formal_minute=False):
    """Bind existing terminal cleanup evidence; this never runs maintenance."""
    from app.market_data.after_market import public_after_market_status
    from app.market_data.after_market_history import NAME, _bytes, read_history
    from app.runtime_bindings import resolve_service_binding
    import json
    import os

    def read(day, now):
        try:
            binding = resolve_service_binding('after-market')
            if binding is None or not binding.enabled:
                return None
            if formal_minute:
                from app.market_data.market_archive import (
                    current_retained_receipt, formal_archive_root, verified_retained_cleanup,
                )
                from app.market_data.product_retirement import INDEX_FUTURES_SCOPE_ADDITIONS, RS_RETIREMENT_SCOPE_DELTA

                archive_root = formal_archive_root()
                evidence = verified_retained_cleanup(store, archive_root, day=day, products=products, now=now)
                reference = resolve_service_binding("reference-worker")
                receipt_only = reference is not None and reference.enabled
                if receipt_only and resolve_service_binding("reference-worker") != reference:
                    return None
                scope = set(products)
                if evidence is None and receipt_only and len(scope) == 59 and INDEX_FUTURES_SCOPE_ADDITIONS <= scope:
                    previous = tuple(sorted(scope - INDEX_FUTURES_SCOPE_ADDITIONS))
                    receipt = current_retained_receipt(archive_root, now=now)
                    if receipt is not None and receipt.trading_day == day and set(receipt.revisions) == set(previous):
                        candidate = verified_retained_cleanup(store, archive_root, day=day, products=previous, now=now)
                        if (candidate is not None and candidate["canonical_readback"] == receipt.revisions
                                and current_retained_receipt(archive_root, now=now) == receipt):
                            evidence = candidate
                if evidence is None and receipt_only:
                    from app.market_data.product_retirement import predecessor_44_market_scope, predecessor_51_market_scope, predecessor_59_market_scope

                    # An already-clean predecessor may establish the closed-day
                    # handoff only. It does not publish any survivor's new day.
                    for previous in (predecessor_44_market_scope(products), predecessor_51_market_scope(products), predecessor_59_market_scope(products)):
                        evidence = verified_retained_cleanup(store, archive_root, day=day, products=previous, now=now)
                        if evidence is not None:
                            break
                if evidence is None or evidence["code_commit"] is None or resolve_service_binding('after-market') != binding:
                    return None
                return dict(trading_day=day.isoformat(), cleanup_verified=True,
                            cleanup_checked_at=evidence['cleanup_checked_at'], source_commit=evidence['code_commit'],
                            evidence_kind='retained', after_market_generation=binding.generation,
                            completed_receipt_only=receipt_only, remaining_bar_keys=0, subscription_present=False)
            path = Path(binding.root) / '.run/after-market-status.json'
            current = os.path.lexists(path)
            if current:
                content = _bytes(path)
                public = public_after_market_status(json.loads(content))
                source_commit = binding.commit
                kind = 'current'
            current_run = public.get('last_run') if current else None
            harmless_skip = (
                current_run and current_run.get('status') == 'skipped'
                and current_run.get('error_code') == 'NON_TRADING_DAY'
                and current_run.get('attempts') == 0
                and current_run.get('trading_day') == day.isoformat()
                and tuple(current_run.get('products', ())) == products
                and public.get('current_run') is None and public.get('last_failure') is None
                and public.get('last_successful_trading_day') in {None, day.isoformat()}
            )
            if not current or harmless_skip:
                history = read_history(path.with_name(NAME), products=products, now=now)
                if history is None:
                    return None
                public = history['status']
                source_commit = history['source_commit']
                kind = 'retained'
            last = public.get('last_run')
            if (not public or public.get('current_run') is not None or public.get('last_failure') is not None
                    or not isinstance(last, dict) or last.get('status') != 'passed'
                    or last.get('trading_day') != day.isoformat()
                    or tuple(last.get('products', ())) != products
                    or public.get('last_successful_trading_day') != day.isoformat()):
                return None
            evidence = last.get('live_evidence')
            if (not isinstance(evidence, dict) or evidence.get('cleanup_verified') is not True
                    or evidence.get('code_commit') != source_commit
                    or evidence.get('canonical_live_exclusion') == 'not_verified'):
                return None
            checked = datetime.fromisoformat(evidence['cleanup_checked_at'])
            if checked.tzinfo is None or checked > now:
                return None
            actual = store.cleanup_readback(day)
            if (type(actual.get('remaining_bar_keys')) is not int or actual['remaining_bar_keys'] != 0
                    or actual.get('subscription_present') is not False
                    or resolve_service_binding('after-market') != binding
                    or current and _bytes(path) != content
                    or not current and os.path.lexists(path)):
                return None
            return dict(trading_day=day.isoformat(), cleanup_verified=True,
                        cleanup_checked_at=evidence['cleanup_checked_at'], source_commit=source_commit,
                        evidence_kind=kind, after_market_generation=binding.generation,
                        remaining_bar_keys=0, subscription_present=False)
        except Exception:
            return None
    return read


def build_session_anchor_repair_service(session: Session) -> SessionAnchorRepairService:
    """Compose the gated one-off session-anchor repair boundary."""
    from app.market_data.current_trading_day import (
        CurrentTradingDayStatus,
        resolve_current_trading_day,
    )
    from app.market_data.rqdata_adapter import RQDataMarketAdapter

    root = canonical_root()
    live_store = RedisLiveStore(cast(RedisClient, get_redis_connection()))

    def current_trading_day() -> date:
        result = resolve_current_trading_day(
            MarketPhaseResolver(session),
            products=load_operational_products(),
            now=datetime.now(UTC),
        )
        if (
            result.status is not CurrentTradingDayStatus.READY
            or result.trading_day is None
        ):
            raise SessionAnchorRepairError("SESSION_ANCHOR_CURRENT_DAY_UNAVAILABLE")
        return result.trading_day

    return SessionAnchorRepairService(
        session,
        canonical_root=root,
        provider=RQDataMarketAdapter(session=session),
        runtime_stopped=local_runtime_stopped,
        migration_runner=run_session_anchor_migration,
        current_trading_day=current_trading_day,
        live_cleanup=live_store.cleanup_bars_for_trading_day,
    )

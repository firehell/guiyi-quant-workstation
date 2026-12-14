"""Read-only Newow actual-dominant D1 detail endpoint."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, date, datetime
from time import monotonic
import re
from typing import Literal
from collections.abc import Callable

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from guiyi_quant.newow.product_contracts import ProductFrequency, ProductStrategy
from guiyi_quant.newow.product_identity import InputQualityPolicy
from guiyi_quant.newow.reference_pricing import GAP_FILL_PRICE_POLICY
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from app.reference_trading.presentation import PresentationUnavailable
from app.reference_trading.query import QueryConflict

from app.db.session import SessionLocal, get_db, engine
from app.api.conditional import conditional_json
from app.core.env import PROJECT_ROOT
from app.market_data.after_market import _load_status, public_after_market_status
from app.market_data.composition import (
    build_database_coverage_source,
    build_market_data_service,
)
from app.market_data.newow.composition import NewowComposition
from app.market_data.newow.historical_snapshot import (
    NewowHistoricalSnapshotResolver,
)
from app.market_data.newow.daily_snapshot import NewowDailySnapshotResolver
from app.market_data.newow.weekly_snapshot import (
    NewowWeeklySnapshotResolver,
    publication_state_from_status,
)
from app.market_data.newow.public_errors import public_product_error
from app.market_data.newow.product_release import (
    FORMAL_HISTORICAL_REFERENCE_PRICE_POLICY,
    AU_PERIOD_PREVIEW_FREQUENCIES,
    INTRADAY_BATCH_PREVIEW_SYMBOLS,
    INTRADAY_SINGLE_PREVIEW_SYMBOLS,
    AU_PERIOD_PREVIEW_SCHEMA_VERSION,
    AU_PERIOD_PREVIEW_STAGE,
    CANDIDATE_WEEKLY_PRODUCTS,
    CAPABILITY_SCHEMA_VERSION,
    CANDIDATE_CAPABILITY_SCHEMA_VERSION,
    CANDIDATE_DEFERRED_FREQUENCIES,
    CANDIDATE_OPEN_FREQUENCIES,
    CANDIDATE_RELEASE_STAGE,
    DEFERRED_SECTIONS,
    HOURLY_PRODUCT_PREVIEW_DEFERRED,
    HOURLY_PRODUCT_PREVIEW_FREQUENCIES,
    HOURLY_PRODUCT_PREVIEW_SCHEMA_VERSION,
    HOURLY_PRODUCT_PREVIEW_STAGE,
    HOURLY_PRODUCT_PREVIEW_SYMBOLS,
    PD_PT_HOURLY_PREVIEW_SCHEMA_VERSION,
    PD_PT_HOURLY_PREVIEW_STAGE,
    PD_PT_HOURLY_PREVIEW_SYMBOLS,
    OPEN_INTRADAY_PRODUCTS,
    INTRADAY_HISTORY_AS_OF,
    INTRADAY_HISTORY_SCHEMA,
    INTRADAY_HISTORY_FREQUENCIES,
    FROZEN_INTRADAY_FREQUENCIES,
    LATEST_COMPLETED_FREQUENCIES,
    MAIN_RISE_FREQUENCIES,
    released_intraday_as_of,
    OPEN_WEEKLY_PRODUCTS,
    OPEN_SECTIONS,
    RELEASE_STAGE,
    candidate_input_quality_policy,
    require_open_frequency,
    require_candidate_weekly_product,
    require_open_weekly_product,
    require_open_section,
)
from app.market_data.newow.inflight import (
    InFlightCoordinator,
)
from app.market_data.newow.product_service import (
    NewowProductService,
    ProductServiceQuery,
    ProductSection,
    ReferencePart,
    ReferenceMode,
    AuxiliaryComponent,
)
from app.market_data.newow.resource_gate import HeavyResourceGate
from app.market_data.newow.snapshot_cache import SnapshotCache
from app.market_data.operational_universe import (
    ActiveUniverseError,
    load_active_products,
)
from app.market_data.product_retirement import ProductRetiredError, assert_not_retired
from app.market_data.product_taxonomy import ProductTaxonomyError
from app.schemas.market_newow_product import (
    CurrentSnapshotContextOut,
    DeferredFrequencyOut,
    DeferredSectionOut,
    NewowHistoricalSnapshotResponse,
    NewowDailySnapshotResponse,
    NewowWeeklySnapshotResponse,
    NewowProductCapabilitiesResponse,
    NewowProductResponse,
)

from app.api.newow_presentation import (
    _auxiliary_data_value as _auxiliary_data_value,
    _json_value,
    _product_response,
    _trade as _trade,
)

router = APIRouter(prefix="/api/v1/market/newow", tags=["market"])
indicator_router = APIRouter(prefix=router.prefix, tags=["market"])

_PRODUCT_CACHE = SnapshotCache()
_INTRADAY_HISTORY_CACHE = SnapshotCache(max_bytes=512 * 1024 * 1024, max_entry_bytes=256 * 1024 * 1024)
_PRODUCT_GATE = HeavyResourceGate()
# Saved minute history has independent bounded admission; it must not starve
# current chart comparisons and D1/W1 background calculations.
_PERSISTED_REFERENCE_GATE = HeavyResourceGate(max_running=1, max_waiting=2, wait_timeout=50)
_PRODUCT_INFLIGHT = InFlightCoordinator()
_PRODUCT_QUERY_FIELDS = frozenset(
    {
        "product",
        "strategy",
        "frequency",
        "series_kind",
        "section",
        "from",
        "through",
        "performance_since",
        "performance_through",
        "as_of",
        "chart_limit",
        "chart_before",
        "chart_older_window",
        "component",
        "history_limit",
        "history_before",
        "reference_part",
        "reference_mode",
        "snapshot_token",
        "include_fusion",
        "fusion_before",
        "decision_v2",
        "path_strategy",
        "resolve_current",
    }
)
_HISTORICAL_QUERY_FIELDS = frozenset({"product", "strategy", "frequency"})


@router.get("/ai-analysis")
def newow_ai_analysis(request: Request, product: str = Query(...),
                      as_of: datetime = Query(...), session: Session = Depends(get_db)):
    """Six page-estimate summaries; no LLM, persistence or Runtime mutation."""
    from time import monotonic
    from guiyi_quant.newow.ai_analysis import (
        FUTURES_ADAPTER, GAP_FILL_PAGE_FORMULA, GAP_FILL_RANKING_SOURCE_SHA256, PAGE_FORMULA, PAGE_SOURCE_SHA256,
    )
    from app.market_data.newow.ai_analysis import analyze_product
    if set(request.query_params) != {"product", "as_of"} or any(
        len(request.query_params.getlist(key)) != 1 for key in request.query_params
    ):
        raise HTTPException(status_code=422, detail={"code": "NEWOW_INVALID_QUERY"})
    product = _normalize_public_product(product)
    if as_of.utcoffset() is None:
        raise HTTPException(status_code=422, detail={"code": "NEWOW_INVALID_AS_OF"})
    as_of = as_of.astimezone(UTC)
    now = getattr(request.state, "candidate_preview_as_of", None) or datetime.now(UTC)
    if as_of > now:
        raise HTTPException(status_code=422, detail={"code": "NEWOW_INVALID_AS_OF"})
    # All six combinations bind to the requested completed Canonical cutoff.
    deadline = monotonic() + 30
    def cancelled():
        if monotonic() >= deadline:
            return True
        try:
            return from_thread.run(request.is_disconnected)
        except RuntimeError:
            return False
    def reader_factory(frequency):
        return _build_snapshot_inputs(session, cancelled, lambda: now,
            _input_quality_policy(request, product, frequency))[0]
    try:
        preview = getattr(request.state, "candidate_preview_as_of", None) is not None
        pricing = GAP_FILL_PRICE_POLICY if preview else FORMAL_HISTORICAL_REFERENCE_PRICE_POLICY
        with _PRODUCT_GATE.acquire(cancelled, priority=2):
            result = analyze_product(product, as_of, reader_factory, cancelled,
                                     lambda frequency: _enforce_product_frequency(request, product, frequency),
                                     include_four_step=True, reference_price_policy=pricing)
        gap_fill = pricing == GAP_FILL_PRICE_POLICY
        return {"schema_version": "newow_ai_analysis_v5" if gap_fill else "newow_ai_analysis_v3", "product": product,
                "as_of": _json_value(as_of), "formula_version": GAP_FILL_PAGE_FORMULA if gap_fill else PAGE_FORMULA,
                "futures_adapter_version": FUTURES_ADAPTER,
                "page_source_sha256": GAP_FILL_RANKING_SOURCE_SHA256 if gap_fill else PAGE_SOURCE_SHA256,
                "page_kernel_parity": True, "page_parity": False, "executable": False,
                "combos": _json_value(result.combos),
                "four_step": _json_value(result.four_step)}
    except HTTPException:
        raise
    except Exception as error:
        status, detail = public_product_error(error, context={"symbol": product})
        raise HTTPException(status_code=status, detail=detail) from error


def _normalize_public_product(product: str) -> str:
    if re.fullmatch(r"[A-Za-z]{1,8}", product) is None:
        raise HTTPException(
            status_code=422, detail={"code": "NEWOW_INVALID_PRODUCT"}
        )
    product = product.lower()
    try:
        assert_not_retired(product)
    except ProductRetiredError as exc:
        raise HTTPException(409, detail={"code": exc.code}) from None
    return product


def _hourly_preview_products(request: Request) -> frozenset[str] | None:
    return getattr(request.state, "hourly_preview_products", None)


def _input_quality_policy(
    request: Request, product: str, frequency: ProductFrequency | str,
) -> InputQualityPolicy:
    return candidate_input_quality_policy(
        product,
        frequency,
        candidate_weekly=(
            getattr(request.state, "candidate_preview_as_of", None) is not None
        ),
    )


def _require_strategy_frequency(request: Request, strategy: str, frequency: str) -> None:
    """Keep frozen minute previews closed independently of the current capability."""
    if strategy != "main_rise":
        return
    preview = getattr(request.state, "intraday_preview_products", None) is not None
    if preview and frequency in ("5m", "15m", "30m", "60m"):
        raise ValueError("NEWOW_INVALID_QUERY")


def _enforce_product_frequency(request: Request, product: str, frequency: str) -> None:
    selected = ProductFrequency(frequency)
    intraday = getattr(request.state, "intraday_preview_products", None)
    if intraday is not None:
        if product not in (intraday & (INTRADAY_BATCH_PREVIEW_SYMBOLS | INTRADAY_SINGLE_PREVIEW_SYMBOLS)):
            raise HTTPException(status_code=403, detail={"code": "PREVIEW_PRODUCT_OUT_OF_SCOPE"})
        if selected is ProductFrequency.MINUTE:
            raise ValueError("NEWOW_FREQUENCY_NOT_OPEN")
        return
    if (getattr(request.state, "candidate_preview_as_of", None) is None
        and not getattr(request.state, "au_period_preview", False)
        and _hourly_preview_products(request) is None
        and selected in INTRADAY_HISTORY_FREQUENCIES):
        if product not in OPEN_INTRADAY_PRODUCTS:
            raise ValueError("NEWOW_FREQUENCY_NOT_OPEN")
        return
    hourly = _hourly_preview_products(request)
    if (
        hourly is not None
        and selected is ProductFrequency.HOURLY
        and product not in (hourly & HOURLY_PRODUCT_PREVIEW_SYMBOLS)
    ):
        raise HTTPException(
            status_code=403, detail={"code": "PREVIEW_PRODUCT_OUT_OF_SCOPE"}
        )
    if getattr(request.state, "au_period_preview", False):
        if selected not in AU_PERIOD_PREVIEW_FREQUENCIES:
            raise HTTPException(
                status_code=409, detail={"code": "NEWOW_FREQUENCY_NOT_OPEN"}
            )
        return
    require_open_frequency(
        selected,
        candidate=getattr(request.state, "candidate_preview_as_of", None) is not None,
        hourly_preview=hourly is not None,
    )
    if selected is ProductFrequency.WEEKLY:
        if getattr(request.state, "candidate_preview_as_of", None) is not None:
            require_candidate_weekly_product(product)
        else:
            require_open_weekly_product(product)


@router.get(
    "/product-capabilities", response_model=NewowProductCapabilitiesResponse,
    response_model_exclude_none=True,
)
def newow_product_capabilities(request: Request) -> NewowProductCapabilitiesResponse | JSONResponse:
    """Return the single public scope used by clients for this staged release."""
    if (getattr(request.app.state, "market_foundation_reference_sessions", None) is not None
            and not getattr(request.app.state, "develop_readonly", False)):
        return JSONResponse({"detail": {"code": "NEWOW_AFTER_MARKET_ONLY"}}, status_code=409)
    if getattr(request.state, "intraday_preview_products", None) is not None:
        batch = getattr(request.state, "intraday_preview_batch", False)
        single = batch and not request.state.intraday_preview_products <= INTRADAY_BATCH_PREVIEW_SYMBOLS
        return NewowProductCapabilitiesResponse(
            schema_version=("newow_product_capabilities_v27" if single else "newow_product_capabilities_v26" if batch
                            else "newow_product_capabilities_v25"),
            release_stage=("single_product_intraday_candidate" if single else "black_steel_intraday_candidate" if batch
                           else "rb_intraday_candidate"),
            intraday_products=(sorted(request.state.intraday_preview_products)
                               if batch else None),
            open_frequencies=["5m", "15m", "30m", "60m", "1d", "1w"],
            open_sections=list(OPEN_SECTIONS), deferred_frequencies=[],
            deferred_sections=[DeferredSectionOut(section=section, reason_code=reason)
                               for section, reason in DEFERRED_SECTIONS],
        )
    candidate = getattr(request.state, "candidate_preview_as_of", None) is not None
    au_preview = candidate and getattr(request.state, "au_period_preview", False)
    hourly_products = _hourly_preview_products(request) if candidate and not au_preview else None
    hourly_preview = hourly_products is not None
    pd_pt_preview = hourly_preview and hourly_products <= PD_PT_HOURLY_PREVIEW_SYMBOLS
    frequencies = (
        AU_PERIOD_PREVIEW_FREQUENCIES if au_preview else
        HOURLY_PRODUCT_PREVIEW_FREQUENCIES if hourly_preview else
        CANDIDATE_OPEN_FREQUENCIES if candidate else (*INTRADAY_HISTORY_FREQUENCIES, ProductFrequency.DAILY, ProductFrequency.WEEKLY)
    )
    deferred = (
        () if au_preview else
        HOURLY_PRODUCT_PREVIEW_DEFERRED if hourly_preview else
        CANDIDATE_DEFERRED_FREQUENCIES if candidate else ()
    )
    capability = NewowProductCapabilitiesResponse(
        schema_version=(
            AU_PERIOD_PREVIEW_SCHEMA_VERSION if au_preview else
            PD_PT_HOURLY_PREVIEW_SCHEMA_VERSION if pd_pt_preview else
            HOURLY_PRODUCT_PREVIEW_SCHEMA_VERSION if hourly_preview else
            CANDIDATE_CAPABILITY_SCHEMA_VERSION if candidate else CAPABILITY_SCHEMA_VERSION
        ),
        release_stage=(
            AU_PERIOD_PREVIEW_STAGE if au_preview else
            PD_PT_HOURLY_PREVIEW_STAGE if pd_pt_preview else
            HOURLY_PRODUCT_PREVIEW_STAGE if hourly_preview else
            CANDIDATE_RELEASE_STAGE if candidate else RELEASE_STAGE
        ),
        open_frequencies=[item.value for item in frequencies],
        intraday_products=list(OPEN_INTRADAY_PRODUCTS) if not candidate else None,
        intraday_as_of=None,
        latest_completed_frequencies=([item.value for item in LATEST_COMPLETED_FREQUENCIES] if not candidate else None),
        strategy_frequencies=({
            "trend": [item.value for item in frequencies],
            "oscillation": [item.value for item in frequencies],
            "main_rise": [item.value for item in MAIN_RISE_FREQUENCIES],
            "dual": [item.value for item in frequencies],
        } if not candidate else None),
        weekly_products=(
            list(CANDIDATE_WEEKLY_PRODUCTS)
            if candidate and not au_preview and not hourly_preview
            else list(OPEN_WEEKLY_PRODUCTS) if not candidate else None
        ),
        deferred_frequencies=[
            DeferredFrequencyOut(frequency=frequency.value, reason_code=reason)
            for frequency, reason in deferred
        ],
        open_sections=list(OPEN_SECTIONS),
        deferred_sections=[
            DeferredSectionOut(section=section, reason_code=reason)
            for section, reason in DEFERRED_SECTIONS
        ],
    )

    # Formal v33 explicitly publishes a null historical cap; older preview
    # contracts continue omitting their absent optional fields.
    if not candidate:
        return conditional_json(request, capability.model_dump(mode="json"))
    return capability


def _build_product_service(
    session: Session,
    cancelled: Callable[[], bool] | None = None,
    quality_policy: InputQualityPolicy = InputQualityPolicy.V1,
    *, historical_intraday: bool = False,
    reuse_read_inputs: bool = False,
    reference_price_policy: str | None = None,
    use_persisted_reference: bool = True,
) -> NewowProductService:
    market_data = build_market_data_service(session)
    coverage = build_database_coverage_source(session)
    active = load_active_products()
    if reference_price_policy is None:
        reference_price_policy = FORMAL_HISTORICAL_REFERENCE_PRICE_POLICY

    composition = NewowComposition(
        market_data, coverage, active, quality_policy,
        reference_price_policy=reference_price_policy,
        context_quality_policy=lambda product, frequency: candidate_input_quality_policy(
            product, frequency, candidate_weekly=False,
        ),
    )

    return _compose_product_service(
        composition, cancelled,
        historical_intraday=historical_intraday,
        reuse_read_inputs=reuse_read_inputs,
        use_persisted_reference=use_persisted_reference,
    )


def _compose_product_service(
    composition: NewowComposition,
    cancelled: Callable[[], bool] | None,
    *,
    historical_intraday: bool = False,
    reuse_read_inputs: bool = False,
    use_persisted_reference: bool = True,
) -> NewowProductService:
    # Public history has one saved Canonical authority. Reader configuration must
    # never switch a missing/stale asset to a different recomputation or Live.
    from app.reference_trading.persisted_newow import PersistedNewowReference
    factory = (sessionmaker(bind=engine.execution_options(
        schema_translate_map={None: INTRADAY_HISTORY_SCHEMA}), autoflush=False)
        if historical_intraday else SessionLocal)
    persisted_reference = PersistedNewowReference(
        factory, cache=_INTRADAY_HISTORY_CACHE if historical_intraday else _PRODUCT_CACHE,
        reference_price_policy=composition.reference_price_policy,
    ).section if use_persisted_reference else None
    return composition.service(
        cache=_INTRADAY_HISTORY_CACHE if historical_intraday else _PRODUCT_CACHE,
        heavy_gate=_PRODUCT_GATE,
        persisted_reference_gate=_PERSISTED_REFERENCE_GATE,
        inflight=_PRODUCT_INFLIGHT,
        cancelled=cancelled,
        persisted_reference=persisted_reference,
        reuse_read_inputs=reuse_read_inputs,
    )


def _build_snapshot_inputs(
    session: Session,
    cancelled: Callable[[], bool],
    now: Callable[[], datetime],
    quality_policy: InputQualityPolicy = InputQualityPolicy.V1,
    *, home_services: list[NewowProductService] | None = None,
    reference_price_policy: str | None = None,
    verify_reference_source: bool = True,
):
    market_data = build_market_data_service(session)
    coverage = build_database_coverage_source(
        session, reuse_session_windows=home_services is not None,
    )
    if home_services is not None:
        # This MDS/coverage pair is confined to one bounded HTTP read; cached
        # windows never cross transactions or reach a maintenance writer.
        market_data.replay_coverage = coverage
    active = load_active_products()
    use_persisted_reference = verify_reference_source and reference_price_policy is None
    if reference_price_policy is None:
        reference_price_policy = FORMAL_HISTORICAL_REFERENCE_PRICE_POLICY
    composition = NewowComposition(
        market_data, coverage, active, quality_policy, now=now,
        reference_price_policy=reference_price_policy,
    )
    reader = composition.reader(cancelled=cancelled)

    def service_factory(deadline_cancelled: Callable[[], bool]) -> NewowProductService:
        service = _compose_product_service(
            composition, deadline_cancelled,
            use_persisted_reference=use_persisted_reference,
            reuse_read_inputs=home_services is not None,
        )
        if home_services is not None:
            home_services.append(service)
        return service

    return reader, service_factory


def _build_historical_resolver(
    session: Session,
    cancelled: Callable[[], bool],
    now: Callable[[], datetime],
    quality_policy: InputQualityPolicy = InputQualityPolicy.V1,
) -> NewowHistoricalSnapshotResolver:
    reader, service_factory = _build_snapshot_inputs(
        session, cancelled, now, quality_policy, verify_reference_source=False,
    )
    return NewowHistoricalSnapshotResolver(reader, service_factory, now=now, cancelled=cancelled)


def _build_daily_resolver(
    session: Session,
    cancelled: Callable[[], bool],
    now: Callable[[], datetime],
    quality_policy: InputQualityPolicy = InputQualityPolicy.V1,
    *, home_services: list[NewowProductService] | None = None,
    reference_price_policy: str | None = None,
) -> NewowDailySnapshotResolver:
    reader, service_factory = _build_snapshot_inputs(
        session, cancelled, now, quality_policy, home_services=home_services,
        reference_price_policy=reference_price_policy,
    )
    return NewowDailySnapshotResolver(reader, service_factory, now=now, cancelled=cancelled)


def _build_weekly_resolver(
    session: Session,
    cancelled: Callable[[], bool],
    now: Callable[[], datetime],
    quality_policy: InputQualityPolicy = InputQualityPolicy.V1,
    *, home_services: list[NewowProductService] | None = None,
    reference_price_policy: str | None = None,
) -> NewowWeeklySnapshotResolver:
    reader, service_factory = _build_snapshot_inputs(
        session, cancelled, now, quality_policy, home_services=home_services,
        reference_price_policy=reference_price_policy
    )
    status = public_after_market_status(_load_status(
        PROJECT_ROOT / ".run" / "after-market-status.json"
    ))
    return NewowWeeklySnapshotResolver(
        reader, service_factory, now=now, cancelled=cancelled,
        publication_state=lambda product, day, at: publication_state_from_status(
            status, product, day, at,
        ),
    )


@indicator_router.get("/archived-indicators")
def archived_indicators(request: Request, product: str, frequency: ProductFrequency):
    """Read only the four indicator panes archived from a verified Market receipt."""
    from app.market_data.market_archive import formal_archive_root
    from app.market_data.market_foundation_scope import formal_minute_requested
    from app.market_data.newow.indicator_archive import read_indicator_archive
    from app.market_data.product_retirement import ProductRetiredError
    from app.services.newow_reference_mode import after_market_only

    if (not formal_minute_requested() or after_market_only()
            or getattr(request.state, "candidate_preview_as_of", None) is not None):
        raise HTTPException(409, detail={"code": "MARKET_INDICATOR_ARCHIVE_NOT_ENABLED"})
    keys = [key for key, _ in request.query_params.multi_items()]
    if len(keys) != 2 or set(keys) != {"product", "frequency"}:
        raise HTTPException(422, detail={"code": "NEWOW_INVALID_QUERY"})
    product = _normalize_public_product(product)
    try:
        _enforce_product_frequency(request, product, frequency.value)
        return read_indicator_archive(formal_archive_root(), product, frequency, now=datetime.now(UTC))
    except ProductRetiredError:
        raise HTTPException(409, detail={"code": "PRODUCT_RETIRED"}) from None
    except (OSError, ValueError) as error:
        code = str(error)
        if isinstance(error, ValueError) and code == "NEWOW_FREQUENCY_NOT_OPEN":
            raise HTTPException(409, detail={"code": code}) from None
        raise HTTPException(503, detail={"code": "NEWOW_INDICATOR_ARCHIVE_UNAVAILABLE"}) from None


@indicator_router.get("/indicators")
def workstation_indicators(
    request: Request, product: str, frequency: ProductFrequency,
    trading_day: date | None = None, session: Session = Depends(get_db),
):
    """Read one completed Canonical window and its four display indicators."""
    from app.db.readonly import readonly_transaction
    from app.market_data.newow.workstation_history import indicator_window

    from app.services.newow_reference_mode import after_market_only

    if after_market_only() or getattr(request.state, "candidate_preview_as_of", None) is not None:
        raise HTTPException(403, detail={"code": "PREVIEW_ROUTE_FORBIDDEN"})
    keys = [key for key, _ in request.query_params.multi_items()]
    if len(keys) != len(set(keys)) or set(keys) - {"product", "frequency", "trading_day"}:
        raise HTTPException(422, detail={"code": "NEWOW_INVALID_QUERY"})
    product = _normalize_public_product(product)
    deadline = monotonic() + 90

    def cancelled():
        return monotonic() >= deadline or from_thread.run(request.is_disconnected)

    try:
        _enforce_product_frequency(request, product, frequency.value)
        with _PRODUCT_GATE.acquire(cancelled), readonly_transaction(session, timeout_seconds=90):
            return indicator_window(session, product, frequency, trading_day,
                                    now=datetime.now(UTC), cancelled=cancelled, include_bars=True)
    except HTTPException:
        raise
    except SQLAlchemyError:
        raise HTTPException(503, detail={"code": "NEWOW_DATA_UNAVAILABLE"}) from None
    except Exception as exc:
        status, detail = public_product_error(exc, context={"symbol": product, "frequency": frequency.value})
        raise HTTPException(status, detail=detail) from None


@indicator_router.get("/historical-chart")
def workstation_historical_chart(
    request: Request, product: str, strategy: ProductStrategy, frequency: ProductFrequency,
    trading_day: date | None = None, section: Literal["chart", "status"] = "chart", session: Session = Depends(get_db),
):
    """User-selected historical study with a single completed Canonical input for every pane."""
    from app.db.readonly import readonly_transaction
    from app.market_data.market_foundation_scope import formal_minute_requested
    from app.services.newow_historical_chart import historical_chart
    from app.services.newow_reference_mode import after_market_only

    if after_market_only() or getattr(request.state, "candidate_preview_as_of", None) is not None:
        raise HTTPException(403, detail={"code": "PREVIEW_ROUTE_FORBIDDEN"})
    product = _normalize_public_product(product)
    if not formal_minute_requested() and not getattr(request.app.state, "develop_canonical_chart_readonly", False):
        raise HTTPException(409, detail={"code": "MARKET_REFERENCE_NOT_ENABLED"})
    keys = [key for key, _ in request.query_params.multi_items()]
    if len(keys) != len(set(keys)) or set(keys) - {"product", "strategy", "frequency", "trading_day", "section"}:
        raise HTTPException(422, detail={"code": "NEWOW_INVALID_QUERY"})
    deadline = monotonic() + 90

    def cancelled():
        return monotonic() >= deadline or from_thread.run(request.is_disconnected)

    try:
        _enforce_product_frequency(request, product, frequency.value)
        _require_strategy_frequency(request, strategy.value, frequency.value)
        with _PRODUCT_GATE.acquire(cancelled), readonly_transaction(session, timeout_seconds=90):
            return historical_chart(session, product, strategy, frequency, trading_day,
                                    now=datetime.now(UTC), cancelled=cancelled, status_only=section == "status")
    except HTTPException:
        raise
    except SQLAlchemyError:
        raise HTTPException(503, detail={"code": "NEWOW_DATA_UNAVAILABLE"}) from None
    except Exception as exc:
        status, detail = public_product_error(exc, context={"symbol": product, "frequency": frequency.value})
        raise HTTPException(status, detail=detail) from None


@router.get("/historical-snapshot", response_model=NewowHistoricalSnapshotResponse)
def newow_historical_snapshot(
    request: Request,
    product: str = Query(...),
    strategy: Literal["trend", "oscillation", "main_rise"] = Query(...),
    frequency: Literal["1w", "1d", "60m", "1m", "5m", "15m", "30m"] = Query(...),
    session: Session = Depends(get_db),
) -> NewowHistoricalSnapshotResponse:
    unknown = set(request.query_params) - _HISTORICAL_QUERY_FIELDS
    duplicates = {
        key
        for key in request.query_params
        if len(request.query_params.getlist(key)) != 1
    }
    if unknown or duplicates:
        raise HTTPException(status_code=422, detail={"code": "NEWOW_INVALID_QUERY"})
    product = _normalize_public_product(product)

    def cancelled() -> bool:
        try:
            return from_thread.run(request.is_disconnected)
        except RuntimeError:
            return False

    now = getattr(request.state, "candidate_preview_as_of", None) or datetime.now(UTC)
    try:
        _enforce_product_frequency(request, product, frequency)
        _require_strategy_frequency(request, strategy, frequency)
        policy = _input_quality_policy(request, product, frequency)
        if (getattr(request.state, "candidate_preview_as_of", None) is None
            and ProductFrequency(frequency) in FROZEN_INTRADAY_FREQUENCIES):
            now = INTRADAY_HISTORY_AS_OF
        resolver = (
            _build_historical_resolver(session, cancelled, lambda: now)
            if policy is InputQualityPolicy.V1
            else _build_historical_resolver(session, cancelled, lambda: now, policy)
        )
        result = resolver.resolve(
            product, ProductStrategy(strategy), ProductFrequency(frequency)
        )
        return NewowHistoricalSnapshotResponse(
            product=result.product,
            strategy=result.strategy.value,
            frequency=result.frequency.value,
            trading_day=result.trading_day,
            as_of=result.as_of,
            validated_sections=list(result.validated_sections),
        )
    except (ActiveUniverseError, ProductTaxonomyError) as exc:
        raise HTTPException(
            status_code=409, detail={"code": "NEWOW_DATA_UNAVAILABLE"}
        ) from exc
    except Exception as exc:
        status, detail = public_product_error(
            exc, context={"symbol": product, "frequency": frequency}
        )
        raise HTTPException(status_code=status, detail=detail) from exc


@router.get('/home-projection')
def newow_home_projection(request: Request):
    """Read a persisted display projection. Never build on an HTTP request."""
    if request.query_params:
        raise HTTPException(422, detail={'code': 'NEWOW_INVALID_QUERY'})
    if getattr(request.state, 'candidate_preview_as_of', None) is not None:
        raise HTTPException(503, detail={'code': 'HOME_PROJECTION_PREVIEW_UNAVAILABLE'})
    from app.market_data.newow.home_projection_composition import build_home_projection
    try:
        payload = build_home_projection().read()
        return conditional_json(request, payload, volatile=frozenset({'requested_at'}))
    except Exception as exc:
        raise HTTPException(503, detail={'code': 'HOME_PROJECTION_UNAVAILABLE'}) from exc


@router.get("/daily-snapshot", response_model=NewowDailySnapshotResponse)
def newow_daily_snapshot(
    request: Request,
    product: str = Query(...),
    strategy: Literal["trend", "oscillation", "main_rise"] = Query(...),
    frequency: Literal["1d"] = Query("1d"),
    session: Session = Depends(get_db),
) -> NewowDailySnapshotResponse:
    if (set(request.query_params) - _HISTORICAL_QUERY_FIELDS) or any(
        len(request.query_params.getlist(key)) != 1 for key in request.query_params
    ):
        raise HTTPException(status_code=422, detail={"code": "NEWOW_INVALID_QUERY"})
    product = _normalize_public_product(product)

    def cancelled() -> bool:
        try:
            return from_thread.run(request.is_disconnected)
        except RuntimeError:
            return False

    now = getattr(request.state, "candidate_preview_as_of", None) or datetime.now(UTC)
    try:
        require_open_frequency(ProductFrequency(frequency))
        policy = _input_quality_policy(request, product, frequency)
        result = _build_daily_resolver(session, cancelled, lambda: now, policy).resolve(
            product, ProductStrategy(strategy), ProductFrequency(frequency)
        )
        return NewowDailySnapshotResponse(
            product=result.product,
            strategy=result.strategy.value,
            frequency=result.frequency.value,
            requested_at=result.requested_at,
            expected_trading_day=result.expected_trading_day,
            available_trading_day=result.available_trading_day,
            as_of=result.as_of,
            freshness=result.freshness,
        )
    except (ActiveUniverseError, ProductTaxonomyError) as exc:
        raise HTTPException(status_code=409, detail={"code": "NEWOW_DATA_UNAVAILABLE"}) from exc
    except Exception as exc:
        status, detail = public_product_error(
            exc, context={"symbol": product, "frequency": frequency}
        )
        raise HTTPException(status_code=status, detail=detail) from exc


@router.get("/weekly-snapshot", response_model=NewowWeeklySnapshotResponse)
def newow_weekly_snapshot(
    request: Request,
    product: str = Query(...),
    strategy: Literal["trend", "oscillation", "main_rise"] = Query(...),
    frequency: Literal["1w"] = Query("1w"),
    session: Session = Depends(get_db),
) -> NewowWeeklySnapshotResponse:
    if (set(request.query_params) - _HISTORICAL_QUERY_FIELDS) or any(
        len(request.query_params.getlist(key)) != 1 for key in request.query_params
    ):
        raise HTTPException(status_code=422, detail={"code": "NEWOW_INVALID_QUERY"})
    product = _normalize_public_product(product)

    def cancelled() -> bool:
        try:
            return from_thread.run(request.is_disconnected)
        except RuntimeError:
            return False

    now = getattr(request.state, "candidate_preview_as_of", None) or datetime.now(UTC)
    try:
        _enforce_product_frequency(request, product, frequency)
        _require_strategy_frequency(request, strategy, frequency)
        policy = _input_quality_policy(request, product, frequency)
        resolver = (
            _build_weekly_resolver(session, cancelled, lambda: now)
            if policy is InputQualityPolicy.V1
            else _build_weekly_resolver(session, cancelled, lambda: now, policy)
        )
        result = resolver.resolve(
            product, ProductStrategy(strategy), ProductFrequency(frequency),
        )
        return NewowWeeklySnapshotResponse(
            product=result.product, strategy=result.strategy.value,
            frequency=result.frequency.value, requested_at=result.requested_at,
            expected_period_end=result.expected_period_end,
            available_period_end=result.available_period_end,
            as_of=result.as_of, freshness=result.freshness,
            current_context=result.current_context,
        )
    except (ActiveUniverseError, ProductTaxonomyError) as exc:
        raise HTTPException(status_code=409, detail={"code": "NEWOW_DATA_UNAVAILABLE"}) from exc
    except Exception as exc:
        status, detail = public_product_error(
            exc, context={"symbol": product, "frequency": frequency},
        )
        raise HTTPException(status_code=status, detail=detail) from exc


@router.get("/strategy-detail", response_model=NewowProductResponse)
def newow_strategy_detail(
    request: Request,
    product: str = Query(...),
    strategy: Literal["trend", "oscillation", "main_rise"] = Query(...),
    frequency: Literal["1w", "1d", "60m", "1m", "5m", "15m", "30m"] = Query(...),
    series_kind: Literal["actual_dominant"] = Query("actual_dominant"),
    section: Literal[
        "chart", "auxiliary", "reference", "explanation", "comparator"
    ] = Query("chart"),
    from_: date | None = Query(None, alias="from"),
    through: date | None = Query(None),
    performance_since: date | None = Query(None),
    performance_through: date | None = Query(None),
    as_of: datetime | None = Query(None),
    chart_limit: int = Query(500, ge=1, le=2000),
    chart_before: str | None = Query(None, min_length=1, max_length=2048),
    chart_older_window: str | None = Query(None, min_length=1, max_length=256),
    component: Literal[
        "macd", "main_force_control", "up_down_energy", "trend_reversal", "zhaoyao_mirror", "cup_handle"
    ]
    | None = Query(None),
    history_limit: int = Query(50, ge=1, le=200),
    history_before: str | None = Query(None, min_length=1, max_length=2048),
    reference_part: Literal["overview", "curve", "history", "panel"] | None = Query(None),
    reference_mode: Literal[
        "page_ordinary", "page_ideal", "closed", "holding", "theoretical",
        "fusion_page_ordinary", "fusion_page_ideal", "fusion_closed",
        "fusion_holding", "fusion_theoretical",
    ] | None = Query(None),
    snapshot_token: str | None = Query(None, min_length=1, max_length=256),
    include_fusion: bool = Query(False),
    fusion_before: str | None = Query(None, min_length=1, max_length=2048),
    decision_v2: bool = Query(False),
    path_strategy: Literal["trend","oscillation","main_rise","fusion","osc-test","osc-test2","osc-test3","osc-test4","osc-test5"] | None = Query(None),
    resolve_current: bool = Query(False),
    session: Session = Depends(get_db),
) -> NewowProductResponse:
    unknown = set(request.query_params) - _PRODUCT_QUERY_FIELDS
    duplicates = {
        key
        for key in request.query_params
        if len(request.query_params.getlist(key)) != 1
    }
    if (
        unknown
        or (reference_part is not None and reference_part != "history" and history_before is not None)
        or (resolve_current and (frequency not in {"5m", "15m", "30m", "60m", "1d", "1w"} or section != "chart" or as_of is not None
            or any(value is not None for value in (from_, through, performance_since, performance_through,
                chart_before, chart_older_window, component, history_before, snapshot_token, fusion_before,
                reference_part, reference_mode))
            or include_fusion or decision_v2))
        or duplicates
        or (as_of is not None and as_of.utcoffset() is None)
        or (as_of is not None and as_of.astimezone(UTC) > datetime.now(UTC))
    ):
        raise HTTPException(status_code=422, detail={"code": "NEWOW_INVALID_QUERY"})
    product = _normalize_public_product(product)
    try:
        _enforce_product_frequency(request, product, frequency)
        _require_strategy_frequency(request, strategy, frequency)
        if not (decision_v2 and section == "explanation"):
            require_open_section(section)

        def cancelled() -> bool:
            try:
                return from_thread.run(request.is_disconnected)
            except RuntimeError:
                return False

        preview_at = getattr(request.state, "candidate_preview_as_of", None)
        policy_version = GAP_FILL_PRICE_POLICY if preview_at is not None else FORMAL_HISTORICAL_REFERENCE_PRICE_POLICY
        pricing = {"reference_price_policy": policy_version} if policy_version is not None else {}
        if resolve_current:
            now = preview_at or datetime.now(UTC)
            policy = _input_quality_policy(request, product, frequency)
            resolver_factory = _build_weekly_resolver if frequency == "1w" else _build_daily_resolver
            resolver = resolver_factory(session, cancelled, lambda: now, policy, home_services=[], **pricing)
            snapshot, chart = resolver.resolve_with_chart(
                product, ProductStrategy(strategy), ProductFrequency(frequency), chart_limit=chart_limit,
            )
            context = asdict(snapshot)
            context.pop("product")
            context.pop("strategy")
            context["frequency"] = snapshot.frequency.value
            response = _product_response(chart)
            return response.model_copy(update={"snapshot_context": CurrentSnapshotContextOut.model_validate(context)})

        if (getattr(request.state, "candidate_preview_as_of", None) is None
            and ProductFrequency(frequency) in FROZEN_INTRADAY_FREQUENCIES):
            as_of = released_intraday_as_of(as_of)
        product_query = ProductServiceQuery(
            product=product,
            strategy=ProductStrategy(strategy),
            frequency=ProductFrequency(frequency),
            section=ProductSection(section),
            since=from_,
            through=through,
            performance_since=performance_since,
            performance_through=performance_through,
            as_of=as_of,
            series_kind=series_kind,
            chart_limit=chart_limit,
            chart_before=chart_before,
            chart_older_window=chart_older_window,
            component=AuxiliaryComponent(component) if component is not None else None,
            history_limit=history_limit,
            history_before=(history_before if reference_part is None or
                (reference_part == "history" and reference_mode in {"closed", "holding", "theoretical"}) else None),
            reference_part=ReferencePart(reference_part) if reference_part is not None else None,
            reference_mode=ReferenceMode(reference_mode) if reference_mode is not None else None,
            snapshot_token=snapshot_token,
            include_fusion=include_fusion,
            fusion_before=(history_before if reference_part == "history" and reference_mode in {
                "fusion_closed", "fusion_holding", "fusion_theoretical"
            } else fusion_before),
            decision_v2=decision_v2,
            path_strategy=path_strategy,
        )
        policy = _input_quality_policy(request, product, frequency)
        historical_intraday = (getattr(request.state, "candidate_preview_as_of", None) is None
                               and ProductFrequency(frequency) in FROZEN_INTRADAY_FREQUENCIES)
        service = (_build_product_service(session, cancelled, policy, historical_intraday=True)
                   if historical_intraday else
                   _build_product_service(session, cancelled, policy, use_persisted_reference=False, **pricing) if pricing else
                   _build_product_service(session, cancelled) if policy is InputQualityPolicy.V1
                   else _build_product_service(session, cancelled, policy))
        result = service.query(product_query)
        return _product_response(result, reference_part=reference_part,
                                 reference_mode=reference_mode, history_before=history_before)
    except (ActiveUniverseError, ProductTaxonomyError) as exc:
        raise HTTPException(
            status_code=409, detail={"code": "NEWOW_DATA_UNAVAILABLE"}
        ) from exc
    except QueryConflict as exc:
        status = 503 if exc.code in {
            "NOT_BUILT", "STALE_INVALID", "SOURCE_IDENTITY_UNVERIFIED", "REFERENCE_UPDATE_PENDING",
            "PRESENTATION_NOT_MATERIALIZED", "PRESENTATION_BUDGET_EXCEEDED",
        } else 409
        raise HTTPException(status_code=status, detail={"code": exc.code,
            **({"reference_status": exc.reference_status} if hasattr(exc, "reference_status") else {})}) from None
    except PresentationUnavailable as exc:
        raise HTTPException(status_code=503, detail={"code": str(exc)}) from None
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail={"code": "REFERENCE_SCHEMA_UNAVAILABLE"}) from None
    except Exception as exc:
        status, detail = public_product_error(
            exc, context={"symbol": product, "frequency": frequency}
        )
        raise HTTPException(status_code=status, detail=detail) from exc


@router.get("/experiments")
def newow_experiments(
    request: Request,
    product: str = Query(...),
    frequency: Literal["1w", "1d", "60m", "1m", "5m", "15m", "30m"] = Query(...),
    kind: Literal["osc-test", "osc-test2", "osc-test3", "osc-test4", "osc-test5"] = Query(...),
    as_of: datetime | None = Query(None),
    from_: date | None = Query(None, alias="from"),
    through: date | None = Query(None),
    chart_limit: int = Query(500, ge=11, le=2000),
    all_history: bool = Query(False),
    snapshot_token: str | None = Query(None, min_length=1, max_length=256),
    reference_part: Literal['panel', 'history'] = Query('panel'),
    reference_mode: Literal['ordinary', 'theoretical'] = Query('ordinary'),
    segment_id: str | None = Query(None, min_length=1, max_length=256),
    history_before: str | None = Query(None, min_length=1, max_length=2048),
    history_limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_db),
):
    """Public experiments, calculated read-only from existing completed inputs."""
    from app.market_data.newow.experiments import ExperimentQuery, NewowExperimentService
    from guiyi_quant.newow.oscillation_experiments import ExperimentKind
    allowed = {"product", "frequency", "kind", "as_of", "from", "through", "chart_limit", "all_history", "snapshot_token", "reference_part", "reference_mode", "segment_id", "history_before", "history_limit"}
    if (set(request.query_params) - allowed
        or any(len(request.query_params.getlist(key)) != 1 for key in request.query_params)
        or (as_of is not None and (as_of.utcoffset() is None or as_of.astimezone(UTC) > datetime.now(UTC)))):
        raise HTTPException(status_code=422, detail={"code": "NEWOW_INVALID_QUERY"})
    if ((reference_part == 'history' and (not snapshot_token or not segment_id))
        or (reference_part == 'panel' and (segment_id is not None or history_before is not None))):
        raise HTTPException(status_code=422, detail={'code':'NEWOW_INVALID_QUERY'})
    product = _normalize_public_product(product)
    try:
        _enforce_product_frequency(request, product, frequency)
        policy = _input_quality_policy(request, product, frequency)
        preview_as_of = getattr(request.state, "candidate_preview_as_of", None)
        if preview_as_of is not None:
            if as_of is not None and as_of > preview_as_of:
                raise ValueError("NEWOW_INVALID_AS_OF")
            as_of = as_of or preview_as_of
        if (getattr(request.state, "candidate_preview_as_of", None) is None
            and ProductFrequency(frequency) in FROZEN_INTRADAY_FREQUENCIES):
            as_of = released_intraday_as_of(as_of)
        def cancelled():
            try:
                return from_thread.run(request.is_disconnected)
            except RuntimeError:
                return False
        reader = NewowComposition(
            build_market_data_service(session), build_database_coverage_source(session),
            load_active_products(), policy,
        ).reader(cancelled=cancelled)
        with _PRODUCT_GATE.acquire(cancelled, priority=3 if all_history or reference_part == "history" else 0):
            result = NewowExperimentService(reader, cancelled=cancelled).query(ExperimentQuery(
                product, ProductFrequency(frequency), ExperimentKind(kind), as_of, from_, through, chart_limit, all_history,
            ))
        from app.market_data.newow.experiment_transport import experiment_response
        payload = experiment_response(result, _PRODUCT_CACHE, snapshot_token=snapshot_token,
            part=reference_part, mode=reference_mode, segment_id=segment_id,
            before=history_before, limit=history_limit)
        payload['meta']['read_at'] = datetime.now(UTC).isoformat()
        return conditional_json(request, payload, volatile=frozenset({'read_at'}))
    except HTTPException:
        raise
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail={"code": "NEWOW_DATA_UNAVAILABLE"}) from None
    except Exception as exc:
        status, detail = public_product_error(exc, context={"symbol": product, "frequency": frequency})
        raise HTTPException(status_code=status, detail=detail) from exc


@indicator_router.get("/status-observation")
def workstation_status_observation(
    request: Request, trading_day: date, status_at: str, status_kind: Literal["trend", "osc"],
    status_period: Literal["1w", "1d", "60m", "30m", "15m", "5m"],
    symbol: str = Query(..., pattern=r"^[a-z]{1,8}$"),
    status_contract: str = Query(..., pattern=r"^[A-Z]{1,8}[0-9]{3,4}$"),
    status_source: Literal["canonical", "latest_completed"] = "canonical", session: Session = Depends(get_db),
):
    """Read a chart-bound status without consuming retired reference trades."""
    from app.api.market_live import require_market_product
    from app.db.readonly import readonly_transaction
    from app.market_data.aggregation import AggregationError
    from app.market_data.catalog import CatalogError
    from app.market_data.domain import ContractError, parse_rfc3339_instant
    from app.market_data.market_data_service import MarketDataError
    from app.market_data.newow.status_observation import status_observation
    from app.market_data.session_clock import SessionClockError
    from app.services.newow_reference_mode import after_market_only

    require_market_product(symbol)
    if after_market_only():
        raise HTTPException(403, detail={"code": "PREVIEW_ROUTE_FORBIDDEN"})
    keys = [k for k, _ in request.query_params.multi_items()]
    if len(keys) != len(set(keys)) or set(keys) - {
        "symbol", "trading_day", "status_at", "status_contract", "status_kind", "status_period", "status_source",
    }:
        raise HTTPException(422, detail={"code": "STATUS_QUERY_INVALID"})
    try:
        at = parse_rfc3339_instant(status_at, field="status_at")
        cutoff = getattr(request.state, "candidate_preview_as_of", None)
        if at > (cutoff or datetime.now(UTC)):
            raise HTTPException(422, detail={"code": "STATUS_CUTOFF_INVALID"})
        with Session(bind=session.get_bind()) as snapshot, readonly_transaction(snapshot, timeout_seconds=15):
            return status_observation(
                snapshot, build_market_data_service(snapshot), symbol=symbol, contract=status_contract,
                chart_day=trading_day, at=at, trend=status_kind == "trend", weekly=status_period == "1w",
                allow_live=status_source == "latest_completed" and cutoff is None,
            )
    except ContractError:
        raise HTTPException(422, detail={"code": "STATUS_QUERY_INVALID"}) from None
    except (MarketDataError, CatalogError, AggregationError, SessionClockError) as exc:
        raise HTTPException(409, detail={"code": exc.code}) from None

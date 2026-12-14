"""Read-only Market API backed by the canonical MarketDataService."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from math import ceil
from time import monotonic
from typing import Annotated, Literal, cast, get_args
from threading import BoundedSemaphore, Event
from decimal import Decimal

from anyio import CapacityLimiter, Semaphore, create_task_group, move_on_after, sleep, to_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from app.api.conditional import conditional_json
from app.api.market_live import _display_runtime, require_market_product
from app.market_data.newow.home_projection_composition import build_home_overview_projection as build_market_home_projection
from sqlalchemy.orm import Session

from app.compute_runtime import ComputeBusy
from app.db.session import get_db
from app.db.readonly import readonly_transaction
from app.market_data.chart_ema import EMA_POLICY, combine_studies, ema_prefixes, physical_prefix, study_groups
from app.market_data.chart_indicators import (
    OwnedChartBar, load_chart_study_rows, project_chart_study_display, read_prefix_page, source_revision,
)
from app.market_data.chart_study_live import (
    check_roll_prefix, project_chart_study_tail, read_chart_study_seed, retain_chart_study_seed, verify_tail_reconciliation,
)
from app.market_data.composition import (
    build_database_coverage_source,
    build_market_data_service,
    build_market_research_service,
    open_market_read_service,
)
from app.market_data.domain import (
    BarFrequency,
    canonical_bar_source_sha256,
    ContractError,
    MarketSeriesPageResult,
    SeriesKind,
    SeriesPageQuery,
    parse_rfc3339_instant,
)
from app.market_data.market_data_service import MarketDataError
from app.market_data.errors import InfrastructureError
from app.market_data.aggregation import AggregationError, expected_intraday_ends
from app.market_data.catalog import CatalogError
from app.market_data.market_home_overview import MarketHomeOverviewError
from app.market_data.newow.status_observation import status_observation
from app.market_data.session_clock import SessionClockError
from app.market_data.workstation_maintenance import read_contract_maintenance
from app.market_data.window_progress import contract_window_progress
from app.market_data.market_research_service import ResearchSeriesIdentity
from app.market_data.product_taxonomy import ProductTaxonomyError
from app.schemas.market import (
    ContractSegmentOut,
    CoverageOut,
    DominantContractListResponse,
    DominantContractOut,
    MarketBarOut,
    MarketBarsPageResponse,
    MarketChartStudyDisplayOut,
    MarketChartStudyId,
    MarketChartStudyProfile,
    MarketHomeOverviewResponse,
    MarketPageMetaOut,
    MarketProductDirectoryItem,
    MarketProductDirectoryResponse,
    PhysicalContractDirectoryItem,
    PhysicalContractDirectoryResponse,
    ProductResearchResponse,
)

router = APIRouter(prefix="/api/v1/market", tags=["market"])
_DYNAMIC_RANGE_GATE = BoundedSemaphore(1)
# A four-panel chart can request four windows while a superseded study
# finishes. Bound admission separately from the single computation worker.
_CHART_STUDY_ADMISSION_LIMIT = 5
_CHART_STUDY_GATE = BoundedSemaphore(_CHART_STUDY_ADMISSION_LIMIT)
_CHART_STUDY_WORKER = Semaphore(1)
_CHART_STUDY_THREADS = CapacityLimiter(1)
_CHART_STUDY_BUDGET_SECONDS = 8
_CHART_STUDY_QUEUE_SECONDS = 12
_CHART_STUDY_IDS = get_args(MarketChartStudyId)
_CHART_STUDY_TOKEN = f"(?:{'|'.join(_CHART_STUDY_IDS)})"
_CHART_STUDIES_PATTERN = rf"^{_CHART_STUDY_TOKEN}(?:,{_CHART_STUDY_TOKEN}){{0,{len(_CHART_STUDY_IDS) - 1}}}$"
_FREE_CHART_STUDIES = frozenset(("bdma", "bd", "classic_patterns"))


@router.get("/spot-quotes")
def market_spot_quotes() -> dict:
    from app.market_data.spot_quotes import daily_spot_quotes

    return {"quotes": daily_spot_quotes()}


@router.get("/research/home-overview", response_model=MarketHomeOverviewResponse)
def market_home_overview(
    request: Request,
    session: Session = Depends(get_db),
) -> Response:
    try:
        projection = build_market_home_projection(session)
        if getattr(request.state, 'candidate_preview_as_of', None) is not None:
            raise HTTPException(503, detail={'code': 'HOME_PROJECTION_PREVIEW_UNAVAILABLE'})
        value = projection.read()
        return conditional_json(request, value.model_dump(mode="json"))
    except MarketHomeOverviewError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from exc


@router.get("/contract-hour-coverage", dependencies=[Depends(require_market_product)])
def contract_hour_coverage(
    request: Request,
    trading_day: date,
    endpoint: str,
    symbol: Annotated[str, Query(pattern=r"^[a-z]{1,8}$")],
    contract: Annotated[str, Query(pattern=r"^[A-Z]{1,8}[0-9]{3,4}$")],
    endpoint_kind: Literal["hour", "minute"] = "hour",
    observed_at: str | None = None,
    include_progress: bool = False,
    session: Session = Depends(get_db),
) -> dict:
    try:
        at = parse_rfc3339_instant(endpoint, field="endpoint")
        cutoff = getattr(request.state, "candidate_preview_as_of", None) or datetime.now(UTC)
        observed = parse_rfc3339_instant(observed_at, field="observed_at") if observed_at else None
        if at > cutoff or (observed is not None and observed > cutoff):
            raise HTTPException(422, detail={"code": "ENDPOINT_AFTER_CUTOFF"})
        with Session(bind=session.get_bind()) as snapshot, readonly_transaction(snapshot, timeout_seconds=15):
            market = build_market_data_service(snapshot)
            result = market.contract_hour_coverage(
                symbol=symbol, contract=contract, trading_day=trading_day, endpoint=at,
                minute_input=endpoint_kind == "minute", as_of=cutoff,
            )
            if (getattr(request.state, "candidate_preview_as_of", None) is None
                    and getattr(request.app.state, "market_foundation_reference_sessions", None) is None):
                from app.reference_trading.repository import RepositoryConflict
                from app.reference_trading.source_revisions import hour_revision_history
                try:
                    result["hour_observations"] = hour_revision_history(
                        snapshot, symbol=symbol, contract=contract, trading_day=trading_day,
                        endpoint=result["end"], observed_at=observed,
                    )
                except RepositoryConflict:
                    result["observation_issue"] = "SOURCE_REVISION_PROOF_UNVERIFIED"
            if include_progress and getattr(request.state, "candidate_preview_as_of", None) is None:
                database, canonical = snapshot.get_bind().url, market.catalog.canonical_root
            else:
                return result
        result["progress"] = contract_window_progress(
            result, endpoint=at, now=cutoff, database=database, canonical_root=canonical,
        )
        return result
    except ContractError as exc:
        raise HTTPException(422, detail={"code": exc.code}) from None
    except (MarketDataError, CatalogError, AggregationError, SessionClockError) as exc:
        raise HTTPException(409, detail={"code": exc.code}) from None


@router.get("/minute-session", dependencies=[Depends(require_market_product)])
def market_minute_session(
    request: Request,
    trading_day: date,
    symbol: str = Query(..., pattern=r"^[a-z]{1,8}$"),
    session: Session = Depends(get_db),
    status_at: str | None = None,
    status_contract: Annotated[str | None, Query(pattern=r"^[A-Z]{1,8}[0-9]{3,4}$")] = None,
    status_kind: Literal["trend", "osc"] | None = None,
    status_period: Literal["1w", "1d", "60m", "30m", "15m", "5m"] | None = None,
    status_source: Literal["canonical", "latest_completed"] = "canonical",
) -> dict:
    """Expose the same Calendar and (start, end] windows that own the 1m Bars."""
    if any(value is not None for value in (status_at, status_contract, status_kind)):
        if not all(isinstance(value, str) and value for value in (status_at, status_contract, status_kind)):
            raise HTTPException(422, detail={"code": "STATUS_QUERY_INVALID"})
        try:
            at = parse_rfc3339_instant(status_at, field="status_at")
            cutoff = getattr(request.state, "candidate_preview_as_of", None)
            if at > (cutoff or datetime.now(UTC)):
                raise HTTPException(422, detail={"code": "STATUS_CUTOFF_INVALID"})
            with Session(bind=session.get_bind()) as snapshot, readonly_transaction(snapshot, timeout_seconds=15):
                return status_observation(snapshot, build_market_data_service(snapshot),
                    symbol=symbol, contract=status_contract, chart_day=trading_day, at=at, trend=status_kind == "trend",
                    weekly=status_period == "1w", allow_live=status_source == "latest_completed" and cutoff is None)
        except ContractError:
            raise HTTPException(422, detail={"code": "STATUS_QUERY_INVALID"}) from None
        except (MarketDataError, CatalogError, AggregationError, SessionClockError) as exc:
            raise HTTPException(409, detail={"code": exc.code}) from None
    market = build_market_data_service(session)
    try:
        calendar = market.calendar_day_facts(symbol=symbol, since=trading_day, through=trading_day)
        if calendar != ((trading_day, True),):
            raise MarketDataError("TRADING_DAY_UNAVAILABLE")
        windows = market.session_windows(symbol=symbol, trading_day=trading_day)
        expected_intraday_ends(windows, BarFrequency.M1)
        cutoff = getattr(request.state, "candidate_preview_as_of", None)
        if cutoff and windows[0].start >= cutoff:
            raise MarketDataError("TRADING_DAY_UNAVAILABLE")
        previous = market.previous_trading_day(symbol, trading_day)
    except (MarketDataError, CatalogError, AggregationError) as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from exc
    return {
        "symbol": symbol, "trading_day": trading_day, "previous_trading_day": previous,
        "windows": [{"start": window.start, "end": window.end} for window in windows],
    }


@router.get("/bars/page", response_model=MarketBarsPageResponse, dependencies=[Depends(require_market_product)])
def canonical_market_bars_page(
    http_request: Request,
    series_kind: str = Query(...),
    symbol: str = Query(...),
    frequency: str = Query(...),
    before: str | None = Query(default=None),
    limit: int = Query(default=1200, ge=1, le=2000),
    contract: str | None = Query(default=None),
    session: Session = Depends(get_db),
    inclusive_before: bool = Query(False),
) -> MarketBarsPageResponse:
    try:
        request = SeriesPageQuery(
            series_kind=cast(SeriesKind, series_kind),
            symbol=symbol,
            contract=contract,
            frequency=cast(BarFrequency, frequency),
            before=(
                parse_rfc3339_instant(before, field="datetime")
                if before is not None
                else None
            ),
            limit=limit,
        )
        service = build_market_data_service(session)
        if inclusive_before:
            if request.series_kind is not SeriesKind.CONTRACT or request.before is None:
                raise MarketDataError("INCLUSIVE_PAGE_PHYSICAL_REQUIRED")
            result = service.query_page_inclusive(request)
        else:
            result = service.query_page(request)
    except ContractError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "facts": dict(exc.facts)},
        ) from exc
    except MarketDataError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from exc
    include_source_hash = (
        getattr(http_request.app.state, "market_foundation_reference_sessions", None) is not None
        or getattr(http_request.app.state, "develop_canonical_chart_readonly", False)
    )
    include_limits = request.series_kind is SeriesKind.CONTRACT and request.frequency is BarFrequency.D1
    return MarketBarsPageResponse(
        request=dict(result.request_identity),
        bars=[
            MarketBarOut(
                bar_end=bar.bar_end,
                trading_day=bar.trading_day,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                turnover=bar.turnover,
                open_interest=bar.open_interest,
                limit_up=bar.limit_up if include_limits else None,
                limit_down=bar.limit_down if include_limits else None,
                source_bar_sha256=canonical_bar_source_sha256(bar) if include_source_hash else None,
            )
            for bar in result.bars
        ],
        canonical_coverage=(
            CoverageOut(start=result.canonical_coverage[0], end=result.canonical_coverage[1])
            if result.canonical_coverage
            else None
        ),
        page=MarketPageMetaOut(
            has_more_before=result.has_more_before,
            next_before=result.next_before,
        ),
        resolved_contract_segments=[
            ContractSegmentOut(
                contract=item.contract,
                start_trading_day=item.start_trading_day,
                end_trading_day=item.end_trading_day,
            )
            for item in result.resolved_contract_segments
        ],
    )


def _chart_studies(
    studies: str, profile: MarketChartStudyProfile | Literal["newow"] | None,
) -> tuple[MarketChartStudyId, ...]:
    requested = tuple(cast(MarketChartStudyId, study) for study in studies.split(","))
    if len(set(requested)) != len(requested):
        raise ContractError(field="studies", reason="duplicate")
    if "classic_patterns" in requested and len(requested) != 1:
        raise ContractError(field="studies", reason="pattern_request_must_be_separate")
    if profile != "free" and _FREE_CHART_STUDIES.intersection(requested):
        raise ContractError(field="studies", reason="free_profile_required")
    return requested


async def _run_chart_study(http_request: Request, calculate) -> MarketChartStudyDisplayOut:
    if not _CHART_STUDY_GATE.acquire(blocking=False):
        raise HTTPException(status_code=503, detail={"code": "MARKET_CHART_STUDY_BUSY"})
    cancelled = Event()
    waiting = move_on_after(_CHART_STUDY_QUEUE_SECONDS)
    acquired = False
    deadline = 0.0

    def check() -> float:
        remaining = deadline - monotonic()
        if cancelled.is_set() or remaining <= 0:
            raise TimeoutError
        return remaining

    async def watch_disconnect() -> None:
        while not await http_request.is_disconnected():
            await sleep(0.1)
        cancelled.set()
        if not acquired:
            waiting.cancel()

    # Capture worker exceptions outside the task group so FastAPI retains the
    # public error code without an ExceptionGroup wrapper.
    def work():
        try:
            return calculate(check), None
        except Exception as exc:
            return None, exc

    try:
        async with create_task_group() as group:
            group.start_soon(watch_disconnect)
            with waiting:
                await _CHART_STUDY_WORKER.acquire()
                acquired = True
            if acquired:
                deadline = monotonic() + _CHART_STUDY_BUDGET_SECONDS
                value, error = await to_thread.run_sync(work, limiter=_CHART_STUDY_THREADS)
            else:
                value, error = None, ComputeBusy()
            group.cancel_scope.cancel()
        if error is not None:
            raise error
        assert value is not None
        return value
    except MarketDataError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from None
    except ComputeBusy:
        raise HTTPException(status_code=503, detail={"code": "MARKET_CHART_STUDY_BUSY"}) from None
    except TimeoutError:
        raise HTTPException(status_code=503, detail={"code": "MARKET_CHART_STUDY_BUDGET_EXCEEDED"}) from None
    except Exception:
        raise HTTPException(status_code=503, detail={"code": "MARKET_CHART_STUDY_UNAVAILABLE"}) from None
    finally:
        if acquired:
            _CHART_STUDY_WORKER.release()
        _CHART_STUDY_GATE.release()


@router.get("/indicators/chart-window", response_model=MarketChartStudyDisplayOut, dependencies=[Depends(require_market_product)])
async def market_chart_window_studies(
    http_request: Request, series_kind: SeriesKind, symbol: str, frequency: BarFrequency,
    first: str, last: str, count: int = Query(ge=1, le=2000),
    studies: str = Query(pattern=_CHART_STUDIES_PATTERN),
    contract: str | None = None, profile: MarketChartStudyProfile | Literal["newow"] | None = None,
    session: Session = Depends(get_db),
) -> MarketChartStudyDisplayOut:
    """Slice aligned generic study results to the requested Canonical Bars."""
    try:
        requested = _chart_studies(studies, profile)
        start = parse_rfc3339_instant(first, field="first")
        end = parse_rfc3339_instant(last, field="last")
        now = getattr(http_request.state, "candidate_preview_as_of", None) or datetime.now(UTC)
        if start > end or (start == end) != (count == 1) or end > now:
            raise ContractError(field="window", reason="invalid")
        before = end if series_kind is SeriesKind.CONTRACT else end + timedelta(microseconds=1)
        query = SeriesPageQuery(series_kind, symbol, frequency, before, count, contract)
    except ContractError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "facts": dict(exc.facts)}) from None
    if query.series_kind is SeriesKind.CONTINUOUS:
        return project_chart_study_display(query, None, first=start, last=end, studies=requested)

    groups = study_groups(profile, query, requested)

    def calculate(check) -> MarketChartStudyDisplayOut:
        def read_rows(*, retain: bool = False):
            with Session(bind=session.get_bind()) as snapshot, readonly_transaction(snapshot, timeout_seconds=ceil(check())):
                service = build_market_data_service(snapshot, check_cancelled=check)
                mapping_cache = {}

                def read_previous(cursor: datetime, required: int, need_month_head: bool) -> MarketSeriesPageResult:
                    def read(limit):
                        older = SeriesPageQuery(series_kind, symbol, frequency, cursor, limit, contract)
                        return service.query_page(older, mapping_cache=mapping_cache)
                    return read_prefix_page(frequency, required, need_month_head, read, check)

                def prove_coverage_start(first: OwnedChartBar, since: date) -> None:
                    # A successful historical page can lack an entire older month.
                    # The first stored row alone cannot prove the rank-1 start.
                    if (first.bar.trading_day - since).days > 31:
                        raise MarketDataError("MARKET_CHART_STUDY_ANCHOR_UNAVAILABLE")
                    expected = service.expected_contract_replay_endpoints(
                        symbol=query.symbol, contract=first.contract, frequency=query.frequency,
                        trading_day=first.bar.trading_day, cutoff=first.bar.bar_end, since=since,
                    )
                    if expected != ((first.bar.bar_end, first.bar.trading_day),):
                        raise MarketDataError("MARKET_CHART_STUDY_ANCHOR_UNAVAILABLE")

                page = (
                    service.query_page_inclusive(query) if query.series_kind is SeriesKind.CONTRACT
                    else service.query_page(query, mapping_cache=mapping_cache)
                )
                rows = load_chart_study_rows(
                    query, page, first=start, last=end, read_previous=read_previous,
                    prove_owner_segments=lambda since, through: service.actual_dominant_segments(
                        query.symbol, since, through,
                    ),
                    prove_coverage_start=prove_coverage_start,
                )
                prefixes = ema_prefixes(service, query, rows, start, check) if groups[0][1] else None
                revision = source_revision(rows)
                if prefixes is not None:
                    digest = sha256((EMA_POLICY + revision).encode())
                    for prefix in prefixes.values():
                        digest.update(source_revision(prefix).encode())
                    revision = digest.hexdigest()
                if retain:
                    for ids, physical in groups:
                        try:
                            retain_chart_study_seed(service, query, rows, revision, ids,
                                                    prefixes=prefixes if physical else None)
                        except MarketDataError:
                            # A failed optional Live seed must not erase verified history.
                            pass
            check()
            return rows, prefixes, revision

        rows, prefixes, revision = read_rows(retain=profile is not None and profile != "newow")
        results = []
        for ids, physical in groups:
            result = project_chart_study_display(
                query, None, first=start, last=end, studies=ids, check_cancelled=check, rows=rows,
                prefixes=prefixes if physical else None, read_current_rows=None if prefixes is not None else lambda: read_rows()[0],
            )
            result.source_revision = revision
            results.append(result)
        if prefixes is not None and read_rows()[2] != revision:
            raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
        return combine_studies(results, requested)

    return await _run_chart_study(http_request, calculate)


@router.get("/indicators/chart-tail", response_model=MarketChartStudyDisplayOut, dependencies=[Depends(require_market_product)])
async def market_chart_tail_studies(
    http_request: Request, series_kind: SeriesKind, symbol: str, frequency: BarFrequency,
    profile: MarketChartStudyProfile, canonical_end: str,
    source_revision: str = Query(pattern=r"^[0-9a-f]{64}$"),
    studies: str = Query(pattern=_CHART_STUDIES_PATTERN),
    completed_through: str | None = None,
    contract: str | None = None, session: Session = Depends(get_db),
) -> MarketChartStudyDisplayOut:
    """Read a verified completed Live prefix."""
    now = getattr(http_request.state, "candidate_preview_as_of", None) or datetime.now(UTC)
    try:
        requested = _chart_studies(studies, profile)
        end = parse_rfc3339_instant(canonical_end, field="canonical_end")
        through = (parse_rfc3339_instant(completed_through, field="completed_through")
                   if completed_through is not None else None)
        if (series_kind is SeriesKind.CONTINUOUS or end > now
                or through is not None and not end < through <= now):
            raise ContractError(field="window", reason="invalid")
        query = SeriesPageQuery(series_kind, symbol, frequency, contract=contract, limit=1)
    except ContractError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "facts": dict(exc.facts)}) from None

    def calculate(check) -> MarketChartStudyDisplayOut:
        runtime = _display_runtime(http_request)
        opener = runtime.open_reader if runtime is not None else open_market_read_service
        with Session(bind=session.get_bind()) as snapshot, readonly_transaction(snapshot, timeout_seconds=ceil(check())):
            service = build_market_data_service(snapshot, check_cancelled=check)
            groups = study_groups(profile, query, requested)
            seeds = [read_chart_study_seed(service, query, end, source_revision, ids) for ids, _ in groups]
            as_of = getattr(http_request.state, "candidate_preview_as_of", None) or datetime.now(UTC)
            with opener() as reader:
                display = reader.display_snapshot(query, end, as_of)
            check()
            results = []
            for seed, (ids, physical) in zip(seeds, groups, strict=True):
                if seed.physical_ema != physical:
                    raise MarketDataError("MARKET_CHART_STUDY_WINDOW_MISMATCH")
                results.append(project_chart_study_tail(
                    service, query, display, seed, canonical_end=end, revision=source_revision,
                    studies=ids, through=through, now=as_of, check_cancelled=check,
                ))
            response = combine_studies(results, requested)
        # If a Canonical publication raced the transient read, suppress the old
        # prefix rather than delivering a momentarily obsolete mixed result.
        with Session(bind=session.get_bind()) as snapshot, readonly_transaction(snapshot, timeout_seconds=ceil(check())):
            service = build_market_data_service(snapshot, check_cancelled=check)
            for ids, _ in groups:
                seed = read_chart_study_seed(service, query, end, source_revision, ids)
                if seed.roll_prefix is not None and response.segments:
                    first_row = seed.live_rows[0].row
                    current = physical_prefix(service, query, (first_row,), first_row.bar.bar_end, check,
                                              live_boundary=end)
                    check_roll_prefix(seed, current)
            verify_tail_reconciliation(service, query, display, response)
        return response

    return await _run_chart_study(http_request, calculate)


@router.get("/dominants", response_model=DominantContractListResponse)
def market_dominants(request: Request, session: Session = Depends(get_db)) -> Response:
    items = build_market_data_service(session).list_latest_dominants()
    value = DominantContractListResponse(
        items=[
            DominantContractOut(
                product=item.symbol,
                product_name=item.product_name,
                sector=item.sector,
                exchange=item.exchange,
                actual_contract=item.actual_contract,
                dominant_mapping_date=item.dominant_mapping_date,
            )
            for item in items
        ]
    )

    return conditional_json(request, value.model_dump(mode="json"))


@router.get("/contract-directory", response_model=PhysicalContractDirectoryResponse, dependencies=[Depends(require_market_product)])
def physical_contract_directory(
    request: Request,
    symbol: Annotated[str, Query(pattern=r"^[a-z]{1,8}$")],
    session: Session = Depends(get_db),
) -> Response:
    try:
        contracts = build_market_data_service(session).list_physical_contracts(symbol)
    except (MarketDataError, ProductTaxonomyError) as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from None
    result = PhysicalContractDirectoryResponse(
        symbol=symbol,
        items=[PhysicalContractDirectoryItem(contract=contract, frequencies=frequencies)
               for contract, frequencies in contracts.items()],
    )
    return conditional_json(request, result.model_dump(mode="json"))


@router.get("/data-system/contracts", dependencies=[Depends(require_market_product)])
def data_system_contracts(
    symbol: Annotated[str, Query(pattern=r"^[a-z]{1,8}$")],
    before: Annotated[str | None, Query(pattern=r"^[A-Z0-9_]{1,64}$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    session: Session = Depends(get_db),
) -> dict:
    try:
        with readonly_transaction(session, timeout_seconds=10):
            service = build_market_data_service(session)
            result = service.catalog.contract_metadata_page(symbol, before=before, limit=limit)
            frequencies = service.list_physical_contracts(symbol)
            for row in result["items"]:
                row["frequencies"] = frequencies.get(row["contract"], [])
            return result
    except (CatalogError, MarketDataError, ProductTaxonomyError) as exc:
        raise HTTPException(409, detail={"code": exc.code}) from None


@router.get("/data-system/calendar", dependencies=[Depends(require_market_product)])
def data_system_calendar(
    symbol: Annotated[str, Query(pattern=r"^[a-z]{1,8}$")],
    trading_day: date,
    session: Session = Depends(get_db),
) -> dict:
    try:
        with readonly_transaction(session, timeout_seconds=10):
            service = build_market_data_service(session)
            days = service.catalog.calendar_days(symbol, trading_day, trading_day, provider="rqdata")
            is_trading = days[0][1] if days else None
            mapping = service.catalog.main_map(symbol, trading_day, trading_day) if is_trading else ()
            rank1 = None
            if len(mapping) == 1:
                try:
                    owner = service.catalog.contract_fact(symbol, mapping[0].contract)
                    if owner.listed_date <= trading_day < owner.expired_date:
                        rank1 = owner.contract
                except CatalogError:
                    pass
            windows, issue = (), None
            if is_trading:
                try:
                    windows = service.session_windows(symbol=symbol, trading_day=trading_day)
                except (MarketDataError, CatalogError, SessionClockError, AggregationError) as exc:
                    issue = exc.code
            return {"symbol": symbol, "trading_day": trading_day, "is_trading": is_trading,
                    "rank1": rank1,
                    "windows": [{"start": window.start, "end": window.end} for window in windows],
                    "session_issue": issue}
    except (CatalogError, MarketDataError) as exc:
        raise HTTPException(409, detail={"code": exc.code}) from None


_ContractSymbol = Annotated[str, Query(pattern=r"^[a-z]{1,8}$")]
_PhysicalCode = Annotated[str, Query(pattern=r"^[A-Z]{1,8}[0-9]{3,4}$")]
_TradingMonth = Annotated[str, Query(pattern=r"^(19[0-9]{2}|2[01][0-9]{2})-(0[1-9]|1[0-2])$")]


@router.get("/data-system/coverage", dependencies=[Depends(require_market_product)])
def data_system_coverage(
    request: Request, symbol: _ContractSymbol, contract: _PhysicalCode, month: _TradingMonth,
    catalog_only: bool = False,
    session: Session = Depends(get_db),
) -> dict:
    cutoff = getattr(request.state, "candidate_preview_as_of", None) or datetime.now(UTC)
    try:
        with readonly_transaction(session, timeout_seconds=15):
            service = build_market_data_service(session)
            return service.contract_month_coverage(
                symbol=symbol, contract=contract, month=date.fromisoformat(month + "-01"), as_of=cutoff,
                coverage=None if catalog_only else build_database_coverage_source(session, reuse_session_windows=True),
            )
    except (CatalogError, MarketDataError, ContractError, InfrastructureError) as exc:
        raise HTTPException(409, detail={"code": exc.code}) from None


@router.get("/data-system/maintenance", dependencies=[Depends(require_market_product)])
def data_system_maintenance(
    request: Request, symbol: _ContractSymbol, contract: _PhysicalCode, month: _TradingMonth,
    session: Session = Depends(get_db),
) -> dict:
    if getattr(request.state, "candidate_preview_as_of", None) is not None:
        raise HTTPException(503, detail={"code": "MAINTENANCE_EVIDENCE_PREVIEW_UNAVAILABLE"})
    try:
        with readonly_transaction(session, timeout_seconds=10):
            build_market_data_service(session).catalog.contract_fact(symbol, contract)
        return read_contract_maintenance(symbol, contract, date.fromisoformat(month + "-01"))
    except CatalogError as exc:
        raise HTTPException(409, detail={"code": exc.code}) from None
    except (OSError, ValueError):
        raise HTTPException(503, detail={"code": "MAINTENANCE_EVIDENCE_UNAVAILABLE"}) from None


@router.get("/product-directory", response_model=MarketProductDirectoryResponse)
def market_product_directory(request: Request, session: Session = Depends(get_db)) -> Response:
    try:
        items = build_market_data_service(session).list_product_directory()
    except (MarketDataError, ProductTaxonomyError) as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from exc
    value = MarketProductDirectoryResponse(items=[
        MarketProductDirectoryItem(
            product=item.product, product_name=item.product_name,
            exchange=item.exchange, sector=item.sector,
        ) for item in items
    ])
    response = conditional_json(request, value.model_dump(mode="json"))
    if not getattr(request.app.state, "develop_readonly", False):
        response.headers["Cache-Control"] = "private, max-age=86400"
    return response

@router.get("/research/product", response_model=ProductResearchResponse, dependencies=[Depends(require_market_product)])
def product_research(
    symbol: str = Query(...),
    series_kind: str = Query(...),
    contract: str | None = Query(default=None),
    include_hourly: bool = Query(default=False),
    home_display: bool = Query(default=False),
    session: Session = Depends(get_db),
) -> ProductResearchResponse:
    try:
        identity = ResearchSeriesIdentity(
            symbol=symbol, series_kind=cast(SeriesKind, series_kind), contract=contract,
        )
        service = build_market_research_service(session)
        if include_hourly and identity.series_kind is not SeriesKind.CONTRACT:
            raise HTTPException(status_code=422, detail={"code": "PHYSICAL_CONTRACT_REQUIRED"})
        snapshot = service.product_snapshot(identity, home_display=home_display)
        hourly = service.hourly_snapshot(identity, snapshot.recent_daily[-1]) if include_hourly else (None, None, None)
    except ContractError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "facts": dict(exc.facts)},
        ) from exc
    except MarketDataError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from exc
    metrics = snapshot.metrics
    return ProductResearchResponse(
        symbol=snapshot.symbol,
        product_name=snapshot.product_name,
        sector=snapshot.sector,
        exchange=snapshot.exchange,
        series_kind=snapshot.series_kind.value,
        contract=snapshot.contract,
        as_of=snapshot.as_of,
        current_dominant=snapshot.current_dominant,
        metric_contract=snapshot.metric_contract,
        dominant_mapping_date=snapshot.dominant_mapping_date,
        daily_trend=metrics.daily_trend,
        weekly_trend=metrics.weekly_trend,
        quality_reasons=snapshot.quality_reasons,
        position20=metrics.position20,
        ema21_slope_bps=metrics.ema21_slope_bps,
        daily_range_break=metrics.daily_range_break,
        hourly_trend=hourly[0], hourly_trading_day=hourly[1], hourly_bar_end=hourly[2],
        distance_to_20d_high=metrics.distance_to_20d_high,
        distance_to_20d_low=metrics.distance_to_20d_low,
        volume_ratio20=metrics.volume_ratio20,
        oi_change_1d=metrics.oi_change_1d,
        turnover_change_5d=metrics.turnover_change_5d,
        atr14_percentile252=metrics.atr14_percentile252,
        recent_daily=[
            MarketBarOut(
                bar_end=bar.bar_end,
                trading_day=bar.trading_day,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                turnover=bar.turnover,
                open_interest=bar.open_interest,
            )
            for bar in snapshot.recent_daily
        ],
    )


@router.get('/indicators/dynamic-range', dependencies=[Depends(require_market_product)])
def dynamic_range_indicator(
    symbol: str, contract: str, frequency: str, start: str, end: str,
    session: Session = Depends(get_db),
):
    """Optional research display; no writes, live promotion or trading consumers."""
    from datetime import datetime, timezone
    from time import monotonic
    from fastapi.encoders import jsonable_encoder
    from app.db.readonly import readonly_transaction
    from app.market_data.dynamic_range import chart_window, DynamicRangeError
    from app.market_data.research_inputs import ResearchInputError

    if not _DYNAMIC_RANGE_GATE.acquire(blocking=False):
        raise HTTPException(503, detail={'code': 'DYNAMIC_RANGE_BUSY'})
    deadline = monotonic()+25

    def check():
        if monotonic() > deadline:
            raise DynamicRangeError('DYNAMIC_RANGE_BUDGET_EXCEEDED')

    try:
        first = parse_rfc3339_instant(start, field='start')
        last = parse_rfc3339_instant(end, field='end')
        if last > datetime.now(timezone.utc):
            raise DynamicRangeError('DYNAMIC_RANGE_WINDOW_INVALID')
        with readonly_transaction(session, timeout_seconds=25):
            result = chart_window(build_market_data_service(session, check_cancelled=check), symbol=symbol,
                contract=contract, frequency=frequency, start=first, end=last, check=check)
        return jsonable_encoder(result, custom_encoder={Decimal: str})
    except ContractError:
        raise HTTPException(422, detail={'code': 'DYNAMIC_RANGE_QUERY_INVALID'}) from None
    except (DynamicRangeError, MarketDataError, ResearchInputError) as exc:
        raise HTTPException(409, detail={'code': exc.code}) from None
    except Exception:
        raise HTTPException(503, detail={'code': 'DYNAMIC_RANGE_UNAVAILABLE'}) from None
    finally:
        _DYNAMIC_RANGE_GATE.release()

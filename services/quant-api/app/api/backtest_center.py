"""Historical research API, independent of Market and legacy Newow Run storage."""

from asyncio import to_thread
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import DecimalException
import os
from threading import Lock
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from pydantic import AwareDatetime, ValidationError

from app.api.local_write import require_workstation_origin
from app.services.strategy_center.catalog import RETIRED_STRATEGIES
from app.backtest_center import BACKTEST_CENTER_VERSION
from app.backtest_center.codec import digest
from app.backtest_center.contracts import (
    BacktestError,
    BacktestSelection,
    ExtendRequest,
    Frequency,
    HoldoutPreflightRequest,
    HoldoutRequest,
    Key,
    RetryRequest,
    RunConfig,
    SelectionSubmitRequest,
    Status,
    SubmitRequest,
    TemplateRequest,
    eligibility,
    guided_choices,
)
from app.backtest_center.experiments import SELECTION_CUTOFF_LOCAL, SHANGHAI, evaluation_settlements
from app.backtest_center.incremental import TIMELINE_VERSION
from app.backtest_center.native_products import require_backtest_product
from app.backtest_center.native_signal_bars import PUBLISHED_FREQUENCIES
from app.backtest_center.replay import crosses_main_contracts
from app.backtest_center.settlement import settlement_day
from app.backtest_center.selection import SelectionBlocked, prepare_selection, selection_key
from app.backtest_center.rollover_evidence import load_rollover_evidence
from app.backtest_center.store import RunStore
from app.backtest_center.worker import Settings, Worker, default_store_path

router = APIRouter(prefix="/api/v1/backtests", tags=["backtest-center"])
_setup_lock = Lock()
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Limit = Annotated[int, Query(ge=1, le=200)]
ChartSource = Literal["local", "published"]
ChartResultDigest = Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")]


def _setup(app, settings):
    with _setup_lock:
        if getattr(app.state, "backtest_store", None) is None:
            store = RunStore(settings.path, settings.submission, bundle=settings.bundle_path())
            worker = Worker(settings, store)
            worker.start()
            app.state.backtest_store = store
            app.state.backtest_worker = worker
        return app.state.backtest_store


@asynccontextmanager
async def workstation_lifespan(app):
    settings = Settings.local()
    if settings.path.is_file() or os.getenv("GUIYI_BACKTEST_STORE"):
        await to_thread(_setup, app, settings)
    try:
        yield
    finally:
        if worker := getattr(app.state, "backtest_worker", None):
            await to_thread(worker.close)
            del app.state.backtest_worker
            del app.state.backtest_store


def get_read_store(request: Request) -> RunStore:
    store = getattr(request.app.state, "backtest_store", None)
    if store is not None:
        return store
    # Browsing and preflight must not create a database or start an executor.
    try:
        return RunStore.open_reader(Settings.local().path)
    except FileNotFoundError:
        code = "BACKTEST_STORE_UNAVAILABLE" if os.getenv("GUIYI_BACKTEST_STORE") else "BACKTEST_DEFAULT_STORE_MISSING"
        raise HTTPException(503, detail={"code": code}) from None
    except OSError:
        raise HTTPException(503, detail={"code": "BACKTEST_STORE_UNAVAILABLE"}) from None


def get_store(request: Request) -> RunStore:
    if request.method in {"GET", "HEAD"}:
        return get_read_store(request)
    store = getattr(request.app.state, "backtest_store", None)
    return store if store is not None else _setup(request.app, Settings.local())


def require_local_write(request: Request) -> None:
    require_workstation_origin(request, "BACKTEST_ORIGIN_FORBIDDEN")


Store = Annotated[RunStore, Depends(get_store)]
Writes = [Depends(require_local_write)]


def _error(exc: BacktestError) -> HTTPException:
    if exc.code.endswith("_NOT_FOUND"):
        status = 404
    elif exc.code == "BACKTEST_STORE_UNAVAILABLE":
        status = 503
    elif exc.code == "BACKTEST_QUEUE_FULL":
        status = 429
    elif exc.code == "BACKTEST_EXTENSION_WINDOW_INVALID":
        status = 422
    else:
        status = 409
    if isinstance(exc, SelectionBlocked):
        detail = jsonable_encoder({**exc.diagnostic(), "segments": exc.segments})
    else:
        detail = {"code": exc.code}
    return HTTPException(status, detail=detail)


def _blocked_preflight(exc: BacktestError) -> dict:
    if isinstance(exc, SelectionBlocked):
        return {"status": "BLOCKED", "diagnostic": exc.diagnostic(), "segments": exc.segments}
    return {"status": "BLOCKED", "diagnostic": {"code": exc.code}, "segments": []}


def _ready_preflight(plan, identity) -> dict:
    result = {"status": "READY", "qualification": "TRIAL", "preflight_id": identity["preflight_id"],
              "segments": plan.segments, "warmup_start": plan.config.warmup_start,
              "data_revision": identity["data_revision"], "license_check": "ON_ENGINE_ADMISSION",
              "initial_capital": str(plan.config.initial_capital),
              "rank1_proof": identity.get("rank1_proof", ())}
    if (rollover := identity.get("rollover")) and len(plan.segments) > 1:
        result["rollover_policy"] = rollover["policy"]
    return result


@router.get("/rollover-evidence")
def rollover_evidence():
    try:
        return load_rollover_evidence()
    except BacktestError as exc:
        return {"status": "BLOCKED", "diagnosis": exc.code}


@router.get("/eligibility")
def combinations():
    return {"version": BACKTEST_CENTER_VERSION, "items": eligibility(), "guided": guided_choices()}


@router.post("/preflight", dependencies=Writes)
def preflight(body: BacktestSelection):
    try:
        return _ready_preflight(*prepare_selection(body))
    except BacktestError as exc:
        return _blocked_preflight(exc)


@router.get("/templates")
def templates(store: Store):
    return {"items": store.templates()}


@router.put("/templates/{template_id}", dependencies=Writes)
def save_template(template_id: Key, body: TemplateRequest, request: Request):
    try:
        require_backtest_product(body.config.product)
        if body.config.sample_type != "historical":
            raise HTTPException(422, detail={"code": "BACKTEST_SAMPLE_TYPE_RESERVED"})
        return get_store(request).save_template(template_id, body.name, body.config)
    except BacktestError as exc:
        raise _error(exc) from None


@router.get("/runs")
def runs(
    store: Store, strategy_id: Key | None = None, product: str | None = None,
    signal_frequency: Frequency | None = None, start: date | None = None, end: date | None = None,
    status: Status | None = None, sample_type: Literal["historical", "oos", "fixed_oos"] | None = None,
    sort: Literal["net_return"] | None = None, offset: Offset = 0, limit: Limit = 50,
):
    if start and end and start > end:
        raise HTTPException(422, detail={"code": "BACKTEST_WINDOW_INVALID"})
    return store.list(
        offset=offset, limit=limit, strategy_id=strategy_id, product=product.lower() if product else None,
        signal_frequency=signal_frequency, start=start.isoformat() if start else None,
        end=end.isoformat() if end else None, status=status, sample_type=sample_type, sort=sort,
    )


@router.post("/runs", status_code=202, dependencies=Writes)
def submit(body: SubmitRequest | SelectionSubmitRequest, request: Request):
    try:
        if isinstance(body, SubmitRequest):
            require_backtest_product(body.config.product)
            if body.config.sample_type != "historical":
                raise HTTPException(422, detail={"code": "BACKTEST_SAMPLE_TYPE_RESERVED"})
            if body.config.strategy_id in RETIRED_STRATEGIES:
                raise BacktestError("STRATEGY_ARCHIVED")
            if body.config.product in {"ic", "im"} or body.config.strategy_id == "bd_luyao":
                raise BacktestError("PLUS_SIGNAL_SELECTION_REQUIRED")
            if body.config.strategy_id.startswith("newow_") and body.config.signal_frequency in PUBLISHED_FREQUENCIES:
                raise BacktestError("PLUS_SIGNAL_SELECTION_REQUIRED")
            return get_store(request).submit(body.request_key, body.config.model_dump(mode="json"))
        require_backtest_product(body.selection.product)
        key = selection_key(body.selection, body.preflight_id)
        reader = getattr(request.app.state, "backtest_store", None)
        path = Settings.local().path
        if reader is None and path.is_file():
            try:
                reader = RunStore.open_reader(path)
            except (OSError, sqlite3.Error):
                raise BacktestError("BACKTEST_STORE_UNAVAILABLE") from None
        if reader is not None and (previous := reader.selection_retry(body.request_key, key)) is not None:
            return previous
        plan, identity = prepare_selection(body.selection)
        if identity["preflight_id"] != body.preflight_id:
            raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
        proof = {**identity, **key, "segments": plan.segments}
        return get_store(request).submit_selection(body.request_key, plan.config, proof)
    except BacktestError as exc:
        raise _error(exc) from None


@router.get("/runs/{run_id}")
def get_run(run_id: Key, store: Store):
    run = store.get(run_id)
    if run is None:
        raise _error(BacktestError("BACKTEST_RUN_NOT_FOUND"))
    return run


@router.post("/runs/{run_id}/cancel", status_code=202, dependencies=Writes)
def cancel(run_id: Key, store: Store):
    try:
        return store.cancel(run_id)
    except BacktestError as exc:
        raise _error(exc) from None


@router.post("/runs/{run_id}/rerun", status_code=202, dependencies=Writes)
def rerun(run_id: Key, body: RetryRequest, store: Store):
    try:
        return store.rerun(run_id, body.request_key)
    except BacktestError as exc:
        raise _error(exc) from None


def _prepare_holdout(store: RunStore, run_id: str, body: HoldoutPreflightRequest):
    if source_run := store.get(run_id):
        require_backtest_product(source_run["config"]["product"])
    try:
        source = store.research_publication(run_id)
    except BacktestError as exc:
        if exc.code == "BACKTEST_RESULT_UNAVAILABLE":
            raise BacktestError("BACKTEST_HOLDOUT_SOURCE_UNAVAILABLE") from None
        raise
    try:
        config = RunConfig.model_validate(source["config"])
    except ValidationError:
        raise BacktestError("BACKTEST_HOLDOUT_SOURCE_UNAVAILABLE") from None
    snapshot = source["snapshot"]
    if crosses_main_contracts(snapshot):
        raise BacktestError("BACKTEST_ROLLOVER_HOLDOUT_UNAVAILABLE")
    engine = snapshot.get("engine")
    if (config.sample_type != "historical" or config.strategy_id != "newow_trend"
            or config.product != "fu" or config.signal_frequency != "5m"
            or not isinstance(engine, dict) or not engine.get("version")):
        raise BacktestError("BACKTEST_HOLDOUT_SOURCE_UNAVAILABLE")
    if not config.end < body.start <= body.end:
        raise BacktestError("BACKTEST_HOLDOUT_WINDOW_OVERLAP")
    try:
        settlements = evaluation_settlements(source, source)
        last_at = datetime.fromisoformat(settlements[-1]["at"])
    except (DecimalException, KeyError, TypeError, ValueError, AttributeError):
        raise BacktestError("BACKTEST_HOLDOUT_SETTLEMENT_UNVERIFIED") from None
    selection = BacktestSelection(product=config.product, strategy_id=config.strategy_id,
                                  signal_frequency=config.signal_frequency, start=body.start, end=body.end)
    plan, identity = prepare_selection(selection, holdout_source=config)
    if identity.get("rollover"):
        switch = plan.segments[1]
        raise SelectionBlocked("BACKTEST_ROLLOVER_HOLDOUT_UNAVAILABLE", date.fromisoformat(switch["start"]),
                               contract=switch["contract"], segments=plan.segments)
    if snapshot.get("code_sha256") != identity["code_sha256"]:
        raise BacktestError("BACKTEST_HOLDOUT_SOURCE_CHANGED")
    first_open = plan.sessions[plan.segments[0]["start"]][0][0]
    selection_cutoff = max(last_at, datetime.combine(config.end, SELECTION_CUTOFF_LOCAL, SHANGHAI))
    if selection_cutoff >= datetime.fromisoformat(first_open):
        raise BacktestError("BACKTEST_HOLDOUT_WINDOW_OVERLAP")
    source_digest = source["result_digest"]
    preflight_id = digest({"preflight_id": identity["preflight_id"], "source_run_id": run_id,
                           "source_result_digest": source_digest})
    return plan, {**identity, **selection_key(selection, preflight_id), "segments": plan.segments,
                  "holdout": {"source_run_id": run_id, "source_engine": engine, "source_result_digest": source_digest,
                              "source_valuation_at": last_at.isoformat(), "selection_cutoff": selection_cutoff.isoformat(),
                              "first_test_session_open": first_open}}


@router.post("/runs/{run_id}/holdout/preflight", dependencies=Writes)
def holdout_preflight(run_id: Key, body: HoldoutPreflightRequest, request: Request):
    try:
        return _ready_preflight(*_prepare_holdout(get_read_store(request), run_id, body))
    except BacktestError as exc:
        return _blocked_preflight(exc)
    except sqlite3.Error:
        raise _error(BacktestError("BACKTEST_STORE_UNAVAILABLE")) from None


@router.post("/runs/{run_id}/holdout", status_code=202, dependencies=Writes)
def holdout(run_id: Key, body: HoldoutRequest, store: Store):
    try:
        if (previous := store.holdout_retry(run_id, body.start, body.end, body.request_key, body.previously_reviewed)) is not None:
            return previous
        plan, proof = _prepare_holdout(store, run_id, body)
        if body.preflight_id is not None and proof["preflight_id"] != body.preflight_id:
            raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
        proof["holdout"]["previously_reviewed"] = body.previously_reviewed
        return store.submit_holdout(run_id, body.request_key, plan.config, proof)
    except BacktestError as exc:
        raise _error(exc) from None
    except sqlite3.Error:
        raise _error(BacktestError("BACKTEST_STORE_UNAVAILABLE")) from None


@router.post("/runs/{run_id}/extend", status_code=202, dependencies=Writes)
def extend(run_id: Key, body: ExtendRequest, store: Store):
    try:
        source = store.get(run_id)
        if source is None:
            raise BacktestError("BACKTEST_RUN_NOT_FOUND")
        require_backtest_product(source["config"]["product"])
        if source["config"]["product"] in {"ic", "im"}:
            raise BacktestError("BACKTEST_ROLLOVER_EXTENSION_UNAVAILABLE")
        if body.end <= date.fromisoformat(source["config"]["end"]):
            raise BacktestError("BACKTEST_EXTENSION_WINDOW_INVALID")
        previous = (source["submission_identity"] or {}).get("selection_proof")
        extension = None
        if previous is not None and not previous.get("holdout"):
            if (accepted := store.selected_extension_retry(run_id, body.end, body.request_key)) is not None:
                acknowledged = accepted["submission_identity"]["selection_proof"]["preflight_id"]
                if body.preflight_id is not None and body.preflight_id != acknowledged:
                    raise BacktestError("BACKTEST_REQUEST_KEY_CONFLICT")
                return accepted
            timeline = (previous.get("rollover") or {}).get("checkpoint_policy") == TIMELINE_VERSION
            if previous.get("rollover") and not timeline:
                raise BacktestError("BACKTEST_ROLLOVER_EXTENSION_UNAVAILABLE")
            selection = BacktestSelection.model_validate({**previous["selection"], "end": body.end})
            if timeline:
                plan, identity = prepare_selection(selection, capital_policy=previous.get("initial_capital_policy"))
            else:
                plan, identity = prepare_selection(selection, capital_policy=previous.get("initial_capital_policy"),
                                                   checkpointed=False)
            if body.preflight_id is not None and identity["preflight_id"] != body.preflight_id:
                raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
            if identity.get("rollover") and not timeline:
                switch = plan.segments[1]
                raise SelectionBlocked("BACKTEST_ROLLOVER_EXTENSION_UNAVAILABLE", date.fromisoformat(switch["start"]),
                                       contract=switch["contract"], segments=plan.segments)
            extension = (plan.config, {**identity, **selection_key(selection, identity["preflight_id"]),
                                       "segments": plan.segments})
        return store.extend(run_id, body.end, body.request_key, extension_plan=extension)
    except BacktestError as exc:
        raise _error(exc) from None


@router.get("/runs/{run_id}/events")
def events(run_id: Key, store: Store):
    try:
        return store.events(run_id)
    except BacktestError as exc:
        raise _error(exc) from None


@router.get("/runs/{run_id}/report")
def report(run_id: Key, store: Store):
    try:
        return store.report(run_id)
    except BacktestError as exc:
        raise _error(exc) from None


@router.get("/runs/{run_id}/settlements/{day}")
def settlement(run_id: Key, day: date, store: Store):
    try:
        return settlement_day(store.research_publication(run_id), day.isoformat())
    except BacktestError as exc:
        raise _error(exc) from None


@router.get("/runs/{run_id}/replay/{trade_id}")
def replay(run_id: Key, trade_id: Key, store: Store):
    try:
        return store.replay(run_id, trade_id)
    except BacktestError as exc:
        raise _error(exc) from None


def _chart_store(request: Request, source: ChartSource) -> RunStore | None:
    if source == "published":
        if not getattr(request.app.state, "develop_readonly", False):
            return None
        path = default_store_path()
    else:
        store = getattr(request.app.state, "backtest_store", None)
        if store is not None:
            return store
        path = Settings.local().path
    try:
        return RunStore.open_reader(path)
    except FileNotFoundError:
        return None


@router.get("/chart-runs/latest")
def latest_chart_run(request: Request, product: Annotated[str, Query(pattern=r"^[A-Za-z]{1,8}$")],
                     strategy_id: Key, signal_frequency: Frequency):
    latest, seen_paths = None, set()
    try:
        require_backtest_product(product)
        for source in ("local", "published"):
            store = _chart_store(request, source)
            if store is None or store.path in seen_paths:
                continue
            seen_paths.add(store.path)
            result = store.latest_chart_run(product.lower(), strategy_id, signal_frequency)
            if result is not None and (latest is None or (
                datetime.fromisoformat(result["completed_at"]), result["run_id"],
            ) > (datetime.fromisoformat(latest["completed_at"]), latest["run_id"])):
                latest = {**result, "source": source}
    except BacktestError as exc:
        raise _error(exc) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, detail={"code": "BACKTEST_STORE_UNAVAILABLE"}) from None
    return {"result": latest}


def get_fill_store(request: Request, chart_anchors: bool = False,
                   chart_source: ChartSource | None = None,
                   expected_result_digest: ChartResultDigest | None = None) -> RunStore:
    if chart_source is not None or expected_result_digest is not None:
        if not (chart_anchors and chart_source and expected_result_digest):
            raise HTTPException(422, detail={"code": "BACKTEST_FILL_CHART_SCOPE_REQUIRED"})
        try:
            store = _chart_store(request, chart_source)
            if store is not None:
                return store
        except OSError:
            raise HTTPException(503, detail={"code": "BACKTEST_STORE_UNAVAILABLE"}) from None
        raise HTTPException(404, detail={"code": "BACKTEST_CHART_SOURCE_NOT_FOUND"})
    if chart_anchors and getattr(request.app.state, "develop_readonly", False):
        try:
            store = _chart_store(request, "published")
            if store is not None:
                return store
        except OSError:
            pass
        raise HTTPException(503, detail={"code": "BACKTEST_PUBLISHED_STORE_UNAVAILABLE"})
    return get_store(request)


@router.get("/runs/{run_id}/fills")
def fills(run_id: Key, store: Annotated[RunStore, Depends(get_fill_store)],
          contract: Key, after: AwareDatetime, through: AwareDatetime,
          offset: Offset = 0, limit: Limit = 200, chart_anchors: bool = False,
          expected_result_digest: ChartResultDigest | None = None):
    try:
        page = store.native_fills(run_id, contract.upper(), after, through, offset, limit,
                                  include_product=chart_anchors, expected_result_digest=expected_result_digest)
        if chart_anchors:
            from app.backtest_center.chart_fills import anchor_chart_fills

            return anchor_chart_fills(page)
        return page
    except BacktestError as exc:
        if exc.code == "BACKTEST_FILL_WINDOW_INVALID":
            raise HTTPException(422, detail={"code": exc.code}) from None
        raise _error(exc) from None
    except sqlite3.Error:
        raise HTTPException(503, detail={"code": "BACKTEST_STORE_UNAVAILABLE"}) from None


@router.get("/runs/{run_id}/luyao-space-review")
def luyao_space_review(run_id: Key, store: Store):
    from app.backtest_center.luyao_space_review import read_review
    try:
        return read_review(store, run_id)
    except BacktestError as exc:
        raise _error(exc) from None


@router.post("/runs/{run_id}/luyao-space-review", dependencies=Writes)
def create_luyao_space_review(run_id: Key, store: Store):
    from app.backtest_center.luyao_space_review import run_review
    try:
        return run_review(store, run_id)
    except BacktestError as exc:
        raise _error(exc) from None


@router.get("/runs/{run_id}/{kind}")
def rows(run_id: Key, kind: str, store: Store, offset: Offset = 0, limit: Limit = 50):
    if kind not in ("trades", "equity"):
        raise HTTPException(404, detail={"code": "BACKTEST_RESOURCE_NOT_FOUND"})
    try:
        return store.page(run_id, kind, offset, limit)
    except BacktestError as exc:
        raise _error(exc) from None

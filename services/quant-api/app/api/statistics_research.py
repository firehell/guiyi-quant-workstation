"""The bounded, explicitly requested research workflow."""

from datetime import date, timedelta
import sqlite3
from typing import Annotated, Literal, get_args
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.backtest_center import get_store as get_backtest_store
from app.api.local_write import require_workstation_origin
from app.backtest_center.codec import digest
from app.backtest_center.contracts import BacktestError, Key, RunConfig
from app.backtest_center.experiments import FoldConfig, create_experiment, experiment_id_for_request, read_experiment
from app.backtest_center.store import RunStore
from app.backtest_center.worker import Settings
from app.db.session import get_db
from app.market_data.domain import ContractError
from app.market_data.market_data_service import MarketDataError
from app.research_center import VERSION, product_matrix
from app.research_center.advanced import (
    alignment_member_origin, alignment_request, owner_path, run_binding, create_request, event_input, panel_input, search_input, verified_search_owner, verified_task,
)
from app.research_center.assistant import assistant_input, check_report, followup_origin, local_model_config
from app.research_center.inputs import ResearchError, archive_evidence, backtest_input, comparison_differences, published_runs
from app.research_center.journal import fills_input, journal_input
from app.research_center.market import market_input
from app.research_center.paired import (
    ARCHIVE_DIRECTORY, DEVELOP_ARCHIVE_ROOT, SHA256, EvidenceKind, PairId, PairSide, PairedArchive, PairedEvidenceError,
)
from app.research_center.store import Store, artifact_root, compute, input_digest, worker_python, worker_revision
from app.trade_journal.store import JournalError
from guiyi_quant.compute import REGISTRY, FeatureRequest

router = APIRouter(prefix="/api/v1/statistics-research", tags=["statistics-research"])
Database = Annotated[Session, Depends(get_db)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Limit = Annotated[int, Query(ge=1, le=200)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Backtest(Input):
    alignment_origin: UUID | None = None
    grouping: Literal["build_day_week"] | None = None
    kind: Literal["backtest"]
    run_id: Key


class Case(Input):
    kind: Literal["case"]
    case_id: UUID


class Market(Input):
    kind: Literal["factor", "event"]
    product: Annotated[str, StringConstraints(pattern=r"^[a-z]{1,8}$")]
    contract: Annotated[str, StringConstraints(pattern=r"^[A-Z]{1,8}[0-9]{3,4}$")]
    frequency: Literal["5m", "15m", "30m", "60m"] = "60m"
    since: date
    through: date
    feature: Literal["trend_direction", "atr", "volume_ratio", "obv", "ema10", "ema21", "ema60", "macd", "stddev"] = "trend_direction"

    @model_validator(mode="after")
    def validate_window(self):
        if not timedelta(0) <= self.through - self.since <= timedelta(days=180):
            raise ValueError("Window must span at most 181 calendar days")
        return self


class Fills(Input):
    kind: Literal["fills"]
    book: Literal["SIMNOW", "SUBING_PAPER", "NEWOW_REFERENCE"]
    day: date
    scope: Annotated[str, StringConstraints(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_.:\-/]+$")]
    contract: Annotated[str, StringConstraints(pattern=r"^[A-Za-z]{1,8}[0-9]{3,4}$")]


class Panel(Input):
    kind: Literal["panel"]
    members: Annotated[list[UUID], Field(min_length=3, max_length=8)]
    hac_lag: int = Field(default=2, ge=0, le=8)

    @model_validator(mode="after")
    def unique_members(self):
        if len(self.members) != len(set(self.members)):
            raise ValueError("Duplicate member")
        return self


class EventTest(Input):
    kind: Literal["event_test"]
    member: UUID
    hac_lag: int = Field(default=2, ge=0, le=8)


class Search(Input):
    kind: Literal["search"]
    base_run_id: Key
    choices: Annotated[list[Literal[0, 1, 2, 3]], Field(min_length=2, max_length=4)]
    budget: int = Field(ge=2, le=4)
    seed: int = Field(default=13, ge=0, le=2 ** 32 - 1)
    folds: Annotated[list[FoldConfig], Field(min_length=1, max_length=8)]

    @model_validator(mode="after")
    def candidate_budget(self):
        if len(set(self.choices)) != len(self.choices) or self.budget > len(self.choices):
            raise ValueError("Candidate budget exceeds distinct registered choices")
        return self


class Assistant(Input):
    kind: Literal["assistant"]
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=480)]
    evidence: Annotated[list[UUID], Field(min_length=1, max_length=3)]

    @model_validator(mode="after")
    def validate_scope(self):
        if len(self.evidence) != len(set(self.evidence)):
            raise ValueError("Duplicate evidence")
        return self


class AssistantFollowup(Input):
    assistant_id: UUID
    evidence_task_id: UUID


class Task(Input):
    id: UUID
    source: Annotated[Backtest | Case | Market | Fills | Panel | EventTest | Search | Assistant, Field(discriminator="kind")]
    rerun_of: UUID | None = None
    followup: AssistantFollowup | None = None

    @model_validator(mode="after")
    def registered_followup(self):
        if self.followup and not isinstance(self.source, (Search, EventTest, Panel)):
            raise ValueError("Unregistered assistant follow-up")
        return self


def authorize(request: Request):
    require_workstation_origin(request, "RESEARCH_ORIGIN_FORBIDDEN")


writes = [Depends(authorize)]


def fail(exc):
    if isinstance(exc, (OSError, sqlite3.Error, SQLAlchemyError)):
        return HTTPException(503, detail={"code": "RESEARCH_STORAGE_UNAVAILABLE"})
    if isinstance(exc, ContractError):
        return HTTPException(422, detail={"code": "RESEARCH_CONTRACT_INVALID"})
    code = getattr(exc, "code", None) or str(exc)
    if not code.isidentifier():
        code = "RESEARCH_EVIDENCE_INVALID"
    return HTTPException(404 if code.endswith("NOT_FOUND") else 409, detail={"code": code})


EVIDENCE_ERRORS = (ResearchError, BacktestError, JournalError, ContractError, MarketDataError)


@router.get("/product-matrix")
@router.get("/product-matrix/{run_id}")
def product_matrix_result(request: Request, run_id: str = ""):
    from decimal import DecimalException
    from zlib import error as CompressionError

    root = DEVELOP_ARCHIVE_ROOT.parent if getattr(request.app.state, "develop_readonly", False) else artifact_root()
    try:
        if run_id == "sprint9":
            from app.research_center.sprint_nine import results
            return results(root)
        if run_id in ("sprint8", "retired"):
            from app.research_center.sprint_eight import results, retired
            return results(root) if run_id == "sprint8" else retired(root)
        if run_id == "paper":
            from app.research_center.sprint_paper import active_review
            return active_review(root)
        if run_id == "portfolios-v2":
            return product_matrix.portfolios(root, "v2")
        if run_id == "portfolios":
            return product_matrix.portfolios(root)
        if run_id:
            return product_matrix.evidence(root, run_id)
        return product_matrix.matrix(root)
    except (KeyError, ValueError, TypeError, IndexError, OSError, EOFError, DecimalException,
            AttributeError, RecursionError, CompressionError):
        raise HTTPException(422, detail={"code": "PRODUCT_MATRIX_UNAVAILABLE"}) from None


@router.get("/paired-comparisons")
def paired_comparisons(request: Request):
    try:
        return paired_archive(request).list()
    except PairedEvidenceError as exc:
        raise fail(exc) from None


@router.get("/paired-comparisons/{pair_id}/{side}/{kind}")
def paired_comparison_evidence(request: Request, pair_id: PairId, side: PairSide, kind: EvidenceKind, run_id: SHA256,
                               day: date | None = None, offset: Offset = 0, limit: Limit = 50):
    try:
        return paired_archive(request).evidence(pair_id, side, kind, run_id, day, offset, limit)
    except PairedEvidenceError as exc:
        raise fail(exc) from None


def paired_archive(request: Request) -> PairedArchive:
    root = DEVELOP_ARCHIVE_ROOT if getattr(request.app.state, "develop_readonly", False) else artifact_root() / ARCHIVE_DIRECTORY
    return PairedArchive(root)


@router.get("/sources")
def sources():
    configured = Settings.local().path.is_file()
    return {"version": VERSION, "worker": worker_python().is_file(), "sources": [
        {"kind": "backtest", "status": "AVAILABLE" if configured else "NOT_CONFIGURED"},
        {"kind": "case", "status": "EXACT_CASE_REQUIRED"},
        {"kind": "factor", "status": "EXACT_MARKET_WINDOW_REQUIRED"},
        {"kind": "event", "status": "EXACT_MARKET_WINDOW_REQUIRED"},
        {"kind": "advanced", "status": "EXACT_PUBLISHED_RESEARCH_REQUIRED"},
        {"kind": "assistant", "status": "AVAILABLE" if local_model_config() else "LOCAL_MODEL_NOT_CONFIGURED"},
        {"kind": "reference", "status": "EXACT_ACCOUNT_SCOPE_REQUIRED"},
        {"kind": "paper", "status": "VERIFIED_ACCOUNT_SETTLEMENT_REQUIRED"},
        {"kind": "simnow", "status": "VERIFIED_ACCOUNT_SETTLEMENT_REQUIRED"},
    ]}


@router.get("/definitions")
def definitions():
    frequencies = get_args(Market.model_fields['frequency'].annotation)
    labels = {'trend_direction': '趋势方向', 'atr': 'ATR', 'volume_ratio': '量比', 'obv': 'OBV',
              'ema10': 'EMA10', 'ema21': 'EMA21', 'ema60': 'EMA60', 'macd': 'MACD', 'stddev': '标准差'}
    factors = []
    for feature in get_args(Market.model_fields['feature'].annotation):
        definition = REGISTRY.definition(feature)
        factors.append({'id': feature, 'label': labels.get(feature, feature), 'category': definition.category,
                        'version': definition.formula_version, 'lookback': definition.lookback(definition.resolve(FeatureRequest(feature))),
                        'frequencies': [freq for freq in frequencies if freq in definition.supported_frequencies]})
    return {
        'factors': factors,
        'events': [{'id': 'breakout', 'label': '区间突破', 'version': REGISTRY.definition('breakout').formula_version,
                    'frequencies': frequencies}],
        'label_policies': [{'id': 'same_session_price_observation_v1', 'label': '同一时段价格观察',
                            'horizon': 2, 'executable': False}],
    }


@router.get("/backtests")
def backtests(request: Request, offset: Offset = 0, limit: Limit = 30, product: str | None = None, strategy_id: Key | None = None,
              frequency: Literal["5m", "15m", "30m", "60m", "1d", "1w"] | None = None):
    try:
        return published_runs(get_backtest_store(request), offset, limit, product=product.lower() if product else None,
                              strategy_id=strategy_id, signal_frequency=frequency)
    except FileNotFoundError:
        raise HTTPException(503, detail={"code": "BACKTEST_STORE_NOT_CONFIGURED"}) from None
    except (sqlite3.Error, OSError) as exc:
        raise fail(exc) from None


@router.get("/backtests/{run_id}/archive")
def run_archive(request: Request, run_id: Key, offset: Offset = 0, limit: Limit = 30):
    try:
        store = get_backtest_store(request)
        return archive_evidence(store.research_publication(run_id), offset, limit)
    except (BacktestError, ResearchError, OSError, sqlite3.Error) as exc:
        raise fail(exc) from None
    except (ArithmeticError, KeyError, TypeError, ValueError):
        raise HTTPException(409, detail={"code": "RESEARCH_EVIDENCE_INVALID"}) from None


@router.get("/comparison")
def comparison(left: UUID, right: UUID, db: Database):
    try:
        store = Store(db)
        members = [store.get(key) for key in (left, right)]
        if any(not member or member["status"] != "SUCCEEDED"
               or member["result"]["source"]["kind"] != "backtest" for member in members):
            raise ResearchError("RESEARCH_COMPARISON_REQUIRES_TWO_PUBLISHED_BACKTESTS")
        results = [member["result"] for member in members]
        differences = comparison_differences(*results)
        return {"members": [
            {"id": member["id"], **{key: row[key] for key in ("source", "coverage", "trades", "performance")}}
            for member, row in zip(members, results, strict=True)
        ], "comparable": not differences, "different_or_missing": differences}
    except (ResearchError, SQLAlchemyError, OSError) as exc:
        raise fail(exc) from None


@router.get("/tasks")
def tasks(db: Database, offset: Offset = 0, limit: Limit = 30):
    try:
        return Store(db).list(offset, limit)
    except SQLAlchemyError as exc:
        raise fail(exc) from None


@router.get("/tasks/{task_id}")
def result(task_id: UUID, db: Database):
    try:
        row = Store(db).get(task_id)
        if row is None:
            raise ResearchError("RESEARCH_TASK_NOT_FOUND")
        return row
    except (ResearchError, SQLAlchemyError, OSError) as exc:
        raise fail(exc) from None


@router.get("/tasks/{task_id}/samples")
def samples(task_id: UUID, db: Database, offset: Offset = 0, limit: Limit = 50,
            month: Annotated[str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")] = None,
            group: Annotated[str | None, Query(max_length=30)] = None):
    try:
        return Store(db).samples(task_id, offset, limit, month, group)
    except (ResearchError, SQLAlchemyError, OSError) as exc:
        raise fail(exc) from None


def prepare(request, db, source):
    if isinstance(source, Backtest):
        reader = RunStore.open_reader(owner_path(request))
        publication = reader.research_publication(source.run_id)
        analysis = backtest_input(publication)
        if source.alignment_origin is not None:
            if source.grouping != "build_day_week":
                raise ResearchError("RESEARCH_ALIGNMENT_SOURCE_INELIGIBLE")
            parent = verified_task(Store(db), source.alignment_origin, "backtest")
            db.rollback()
            if not parent["result"].get("alignment") or not parent["result"]["source"].get("run_binding"):
                raise ResearchError("RESEARCH_ALIGNMENT_SOURCE_INELIGIBLE")
            _, original_reader = verified_search_owner(request, parent["result"])
            experiment_id = experiment_id_for_request(original_reader, experiment_request_key(parent))
            experiment = read_experiment(original_reader, experiment_id) if experiment_id else None
            analysis["alignment_origin"] = alignment_member_origin(parent, publication, experiment)
        if source.grouping:
            from app.research_center.trend_alignment import add_alignment
            add_alignment(db, publication, analysis)
            analysis["source"]["run_binding"] = run_binding(reader.path, publication)
        return analysis
    if isinstance(source, Case):
        return journal_input(db, request, source.case_id)
    if isinstance(source, Fills):
        return fills_input(request, source)
    if isinstance(source, Panel):
        return panel_input(Store(db), source)
    if isinstance(source, EventTest):
        return event_input(Store(db), source)
    if isinstance(source, Search):
        return search_input(request, source)
    if isinstance(source, Assistant):
        return assistant_input(Store(db), source)
    return market_input(db, source, source.kind)


@router.post("/tasks", dependencies=writes)
def submit(body: Task, db: Database, request: Request):
    store = Store(db)
    config = body.model_dump(mode="json", exclude={"id"})
    if isinstance(body.source, Backtest) and body.source.alignment_origin is None:
        config["source"].pop("alignment_origin")
    if isinstance(body.source, Backtest) and body.source.grouping is None:
        config["source"].pop("grouping")
    if body.followup is None:
        config.pop("followup")
    try:
        existing = store.get(body.id)
        if existing is not None:
            if existing["request"] != config:
                raise ResearchError("RESEARCH_REQUEST_ID_CONFLICT")
            return existing
        previous = store.get(body.rerun_of) if body.rerun_of else None
        if body.rerun_of and previous is None:
            raise ResearchError("RESEARCH_RERUN_SOURCE_INVALID")
        frozen = store.frozen_input(previous) if previous and previous["status"] == "SUCCEEDED" else None
        db.rollback()
        payload = frozen if frozen is not None else prepare(request, db, body.source)
        if body.followup and frozen is None:
            payload["assistant_origin"] = followup_origin(store, body.followup, body.source, payload)
        needs_worker = body.source.kind not in ("case", "fills")
        revision = worker_revision() if needs_worker else {}
        fingerprint = input_digest({"payload": payload, "worker_revision": revision, "version": VERSION})
        if previous and frozen is None and fingerprint != previous["input_digest"]:
            raise ResearchError("RESEARCH_ORIGINAL_INPUT_UNAVAILABLE")
        existing = store.claim(body.id, config, fingerprint, body.rerun_of)
        if existing:
            return existing
        try:
            output = compute(payload, lambda: store.active(body.id)) if needs_worker else {}
            if body.source.kind == "assistant":
                output = check_report(payload, output)
            if revision and worker_revision() != revision:
                raise ResearchError("RESEARCH_WORKER_IDENTITY_CHANGED")
        except ResearchError as exc:
            return store.terminate(body.id, str(exc))
        try:
            return store.publish(body.id, payload, output, revision)
        except OSError:
            db.rollback()
            return store.terminate(body.id, "RESEARCH_ARTIFACT_WRITE_FAILED")
    except (*EVIDENCE_ERRORS, ValidationError, sqlite3.Error, SQLAlchemyError, OSError) as exc:
        raise fail(exc) from None


def experiment_request_key(task):
    result = task["result"]
    return "statistics-v02:" + digest([str(task["id"]), task["result_digest"], result["source"]["run_binding"]])


class AlignmentHoldout(Input):
    test_start: date
    test_end: date


@router.post("/tasks/{task_id}/alignment-experiment", dependencies=writes, status_code=202)
def confirm_alignment_experiment(task_id: UUID, body: AlignmentHoldout, db: Database, request: Request):
    try:
        task = verified_task(Store(db), task_id, "backtest")
        if not task["result"].get("alignment") or not task["result"]["source"].get("run_binding"):
            raise ResearchError("RESEARCH_ALIGNMENT_SOURCE_INELIGIBLE")
        owner, reader = verified_search_owner(request, task["result"])
        native = reader.research_publication(task["result"]["source"]["run_id"])
        plan = alignment_request(task, native, body.test_start, body.test_end, experiment_request_key(task))
        store = get_backtest_store(request)
        if store.path != owner or store.read_only:
            raise ResearchError("RESEARCH_BACKTEST_OWNER_UNAVAILABLE")
        return create_experiment(store, plan)
    except (*EVIDENCE_ERRORS, ValidationError, sqlite3.Error, SQLAlchemyError, OSError) as exc:
        raise fail(exc) from None


@router.get("/tasks/{task_id}/experiment")
def find_experiment(task_id: UUID, db: Database, request: Request):
    try:
        store = Store(db)
        task = store.get(task_id)
        kind = (task or {}).get("request", {}).get("source", {}).get("kind")
        task = verified_task(store, task_id, "backtest" if kind == "backtest" else "search")
        if kind == "backtest" and not (task["result"].get("alignment") and task["result"]["source"].get("run_binding")):
            raise ResearchError("RESEARCH_ALIGNMENT_SOURCE_INELIGIBLE")
        _, reader = verified_search_owner(request, task["result"])
        return {"experiment_id": experiment_id_for_request(reader, experiment_request_key(task))}
    except (*EVIDENCE_ERRORS, sqlite3.Error, SQLAlchemyError, OSError) as exc:
        raise fail(exc) from None


@router.post("/tasks/{task_id}/submit-experiment", dependencies=writes, status_code=202)
def submit_experiment(task_id: UUID, db: Database, request: Request):
    try:
        task = verified_task(Store(db), task_id, "search")
        result = task["result"]
        owner, _ = verified_search_owner(request, result)
        delays = result["experiment_plan"]["delays"]
        policy = result["policy"]
        if len(delays) != policy["budget"] or len(set(delays)) != len(delays) or not set(delays) <= set(policy["choices"]):
            raise ResearchError("RESEARCH_SEARCH_PLAN_INVALID")
        key = experiment_request_key(task)
        config = create_request(RunConfig.model_validate(result["base_config"]), delays, policy["folds"], key)
        backtests = get_backtest_store(request)
        if backtests.path != owner:
            raise ResearchError("RESEARCH_BACKTEST_OWNER_CHANGED")
        if backtests.read_only:
            raise ResearchError("RESEARCH_BACKTEST_OWNER_READ_ONLY")
        return create_experiment(backtests, config)
    except (*EVIDENCE_ERRORS, ValidationError, sqlite3.Error, SQLAlchemyError, OSError) as exc:
        raise fail(exc) from None


@router.post("/tasks/{task_id}/cancel", dependencies=writes)
def cancel(task_id: UUID, db: Database):
    try:
        row = Store(db).request_cancel(task_id)
        if row is None:
            raise ResearchError("RESEARCH_TASK_NOT_FOUND")
        return row
    except (ResearchError, SQLAlchemyError, OSError) as exc:
        raise fail(exc) from None

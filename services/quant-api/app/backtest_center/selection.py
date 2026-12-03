"""Resolve the five user inputs against recorded, strictly prior market facts."""

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from itertools import groupby
import json
import os
from pathlib import Path
import re
import subprocess
from threading import BoundedSemaphore

from sqlalchemy.exc import SQLAlchemyError

from app.db.readonly import ReadOnlyTransactionError, readonly_transaction
from app.market_data.catalog import CatalogError
from app.market_data.composition import build_market_data_service
from app.market_data.current_day_metadata_recovery import decode_current_day_snapshot
from app.market_data.day_preparation import (
    MetadataArchiveError,
    MetadataPreparationArchive,
    day_metadata_archive_scopes,
    metadata_preparation_binding,
)
from app.market_data.market_data_service import MarketDataError
from app.market_data.session_clock import SHANGHAI, SessionClockError, resolve_session_templates
from app.models import TradingSession

from .codec import digest, encode
from .contracts import TREND, BacktestSelection, RunConfig
from .errors import BacktestError

_POLICY = "committed_catalog_archive_before_first_session_v2"
_PROBE = Path(__file__).with_name("selection_probe.py")
_PROBE_SLOT = BoundedSemaphore()
_HEX = re.compile(r"[a-f0-9]{64}")
_REVISION = re.compile(r"(?:rqalpha_plus_bundle_)?[a-f0-9]{64}")
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,95}")


class SelectionBlocked(BacktestError):
    def __init__(self, code: str, trading_day: date | None = None, *,
                 contract: str | None = None, segments: tuple[dict, ...] = ()):
        super().__init__(code)
        self.trading_day = trading_day
        self.contract = contract
        self.segments = segments

    def diagnostic(self) -> dict:
        return {"code": self.code, "trading_day": self.trading_day, "contract": self.contract}


@dataclass(frozen=True)
class SelectionPlan:
    config: RunConfig
    segments: tuple[dict, ...]
    mapping_sha256: str
    sessions: dict[str, list[list[str]]]
    rank1_proof: tuple[dict, ...] = ()


@dataclass(frozen=True)
class Rank1Publication:
    contract: str
    archive_sha256: str
    readback_by: datetime
    windows: tuple[tuple[str, str], ...]


def _archived_windows(snapshot, exchange, product, day, started):
    calendars = [row for row in snapshot.calendars
                 if row["exchange_code"] == exchange and row["trade_date"] == day]
    if len(calendars) != 1 or calendars[0]["is_trading_day"] is not True or calendars[0]["provider"] != "rqdata":
        raise MetadataArchiveError("METADATA_PREPARATION_ARCHIVE_INVALID")
    templates = tuple(TradingSession(**row) for row in snapshot.sessions
                      if row["exchange_code"] == exchange and row["instrument_symbol"] == product
                      and row["effective_from"] == day and row["effective_to"] == day
                      and row["is_active"] is True and row["provider"] == "rqdata")
    anchor = started.astimezone(SHANGHAI).date()
    resolved = resolve_session_templates(templates, day, anchor if anchor < day else None)
    if any(item.is_night for item in resolved) and calendars[0].get("has_night_session") is False:
        raise MetadataArchiveError("METADATA_PREPARATION_ARCHIVE_INVALID")
    return tuple(_utc_window(item.window) for item in resolved)


def _rank1_reader(session, canonical_root, product, exchange):
    sources = []
    for path, scope in day_metadata_archive_scopes():
        if product in scope:
            products = tuple(sorted(scope))
            binding = metadata_preparation_binding(session, canonical_root, products)
            archive = MetadataPreparationArchive(path, binding)
            sources.append((archive, products, archive.read_state()))

    def for_day(day, first_open):
        publications = []
        for archive, products, state in sources:
            retained = archive.read_committed_day(day, state)
            if retained is None:
                continue
            raw, identity, bound, started = retained
            if bound >= first_open:
                continue
            snapshot = decode_current_day_snapshot(raw, expected_snapshot_sha256=raw["snapshot_sha256"],
                                                   products=products, trading_day=day)
            contracts = [contract for symbol, trading_day, contract in snapshot.main_contracts
                         if symbol == product and trading_day == day]
            if len(contracts) != 1:
                raise MetadataArchiveError("METADATA_PREPARATION_ARCHIVE_INVALID")
            windows = _archived_windows(snapshot, exchange, product, day, started)
            publications.append(Rank1Publication(contracts[0], identity, bound, windows))
        return tuple(publications)

    return for_day


def _utc_window(window):
    return window.start.astimezone(UTC).isoformat(), window.end.astimezone(UTC).isoformat()


def _dated_sessions(market, product, day):
    windows = market.session_windows(symbol=product, trading_day=day)
    if not windows or any(a.end > b.start for a, b in zip(windows, windows[1:])):
        raise SelectionBlocked("BACKTEST_SESSION_UNVERIFIED", day)
    return [list(_utc_window(window)) for window in windows]


def _check_selection(selection: BacktestSelection) -> None:
    if (selection.strategy_id, selection.product, selection.signal_frequency) != ("newow_trend", "fu", "5m"):
        raise SelectionBlocked("STRATEGY_COMBINATION_UNVERIFIED")
    if not date(2000, 1, 1) < selection.start <= selection.end:
        raise SelectionBlocked("BACKTEST_WINDOW_INVALID")
    if (selection.end - selection.start).days >= 730:
        raise SelectionBlocked("BACKTEST_WINDOW_TOO_LARGE")


def resolve_selection(selection: BacktestSelection, market, recorded_rows, rank1_for_day) -> SelectionPlan:
    _check_selection(selection)
    product, since, through = selection.product, selection.start, selection.end
    calendar = market.calendar_day_facts(symbol=product, since=since, through=through)
    expected = tuple(since + timedelta(days=i) for i in range((through - since).days + 1))
    if tuple(day for day, _ in calendar) != expected:
        raise SelectionBlocked("TRADING_CALENDAR_MISSING", next((day for day in expected
                               if day not in dict(calendar)), None))
    trading_days = [day for day, trading in calendar if trading]
    if not trading_days:
        raise SelectionBlocked("BACKTEST_NO_TRADING_DAYS")

    rows = dict(recorded_rows)
    if len(rows) != len(recorded_rows) or set(rows) - set(trading_days):
        raise SelectionBlocked("MAIN_CONTRACT_MAP_CONFLICT")
    sessions, proof = {}, []
    for day in trading_days:
        contract = rows.get(day)
        if contract is None:
            raise SelectionBlocked("MAIN_CONTRACT_MAP_MISSING", day)
        windows = _dated_sessions(market, product, day)
        first_open = datetime.fromisoformat(windows[0][0])
        if datetime.fromisoformat(windows[-1][1]) > datetime.now(UTC):
            raise SelectionBlocked("BACKTEST_TRADING_DAY_NOT_COMPLETED", day, contract=contract)
        try:
            publications = rank1_for_day(day, first_open)
        except (SessionClockError, ValueError, KeyError, TypeError):
            raise SelectionBlocked("BACKTEST_RANK1_ARCHIVE_UNVERIFIED", day, contract=contract) from None
        eligible = [item for item in publications if item.readback_by.utcoffset() is not None
                    and item.readback_by < first_open and _HEX.fullmatch(item.archive_sha256)]
        if (not re.fullmatch(product.upper() + r"[0-9]{2}(?:0[1-9]|1[0-2])", contract)
                or not eligible):
            raise SelectionBlocked("POINT_IN_TIME_RANK1_EVIDENCE_MISSING", day, contract=contract)
        if any(item.contract != contract for item in eligible):
            raise SelectionBlocked("MAIN_CONTRACT_MAP_CONFLICT", day, contract=contract)
        current_windows = tuple(map(tuple, windows))
        if any(item.windows != current_windows for item in eligible):
            raise SelectionBlocked("BACKTEST_RANK1_ARCHIVE_SESSION_MISMATCH", day, contract=contract)
        published = min(eligible, key=lambda item: (item.readback_by, item.archive_sha256))
        sessions[day.isoformat()] = windows
        proof.append({"trading_day": day.isoformat(), "contract": contract,
                      "archive_sha256": published.archive_sha256, "readback_by": published.readback_by.isoformat(),
                      "first_session_open": first_open.isoformat()})

    segments = []
    for contract, group in groupby(trading_days, key=rows.__getitem__):
        days = tuple(group)
        segments.append({"contract": contract, "start": days[0].isoformat(), "end": days[-1].isoformat()})
    if len(segments) > 1:
        raise SelectionBlocked("BACKTEST_ROLLOVER_NOT_VERIFIED", date.fromisoformat(segments[1]["start"]),
                               contract=segments[1]["contract"], segments=tuple(segments))

    # Count only completed physical buckets. The existing native adapter consumes
    # the same pre-window 5m bars and suppresses execution during warm-up.
    needed = max(TREND.ma120_period, TREND.trend_weight_period + TREND.trend_signal_period - 1)
    warmup = trading_days[0]
    while needed > 0:
        previous = market.previous_trading_day(product, warmup)
        if previous >= warmup:
            raise SelectionBlocked("BACKTEST_WARMUP_UNVERIFIED", warmup)
        warmup = previous
        if (through - warmup).days > 730:
            raise SelectionBlocked("BACKTEST_WINDOW_TOO_LARGE", warmup)
        windows = _dated_sessions(market, product, warmup)
        sessions[warmup.isoformat()] = windows
        completed = sum(
            (datetime.fromisoformat(end) - datetime.fromisoformat(start)) // timedelta(minutes=5)
            for start, end in windows
        )
        needed -= completed
    config = RunConfig(**selection.model_dump(), contract=segments[0]["contract"], warmup_start=warmup)
    return SelectionPlan(config, tuple(segments), digest({"policy": _POLICY, "rows": proof}), sessions, tuple(proof))


def load_selection_plan(selection: BacktestSelection) -> SelectionPlan:
    _check_selection(selection)
    from app.db.session import SessionLocal

    try:
        with SessionLocal() as session, readonly_transaction(session, timeout_seconds=12):
            market = build_market_data_service(session)
            rows = market.main_contracts(symbol=selection.product, since=selection.start, through=selection.end)
            return resolve_selection(selection, market, [(row.trade_date, row.contract) for row in rows],
                                     _rank1_reader(session, market.catalog.canonical_root, selection.product,
                                                   market.catalog.exchange_for_symbol(selection.product)))
    except SelectionBlocked:
        raise
    except (CatalogError, MarketDataError) as exc:
        raise SelectionBlocked(exc.code) from None
    except (MetadataArchiveError, ValueError):
        raise SelectionBlocked("BACKTEST_RANK1_ARCHIVE_UNVERIFIED") from None
    except (ReadOnlyTransactionError, SQLAlchemyError, OSError):
        raise SelectionBlocked("BACKTEST_MARKET_EVIDENCE_UNAVAILABLE") from None


def _probe_native(settings, plan: SelectionPlan) -> dict:
    config = plan.config
    python, bundle = settings.python, settings.bundle_path()
    if not python or not python.is_absolute() or not python.is_file() or not os.access(python, os.X_OK):
        raise SelectionBlocked("PLUS_PYTHON_UNAVAILABLE")
    if not bundle or not bundle.is_absolute() or not bundle.is_dir():
        raise SelectionBlocked("PLUS_NATIVE_BUNDLE_UNAVAILABLE")
    if not os.environ.get("RQSDK_LICENSE"):
        raise SelectionBlocked("PLUS_LICENSE_NOT_CONFIGURED")
    if not _PROBE_SLOT.acquire(blocking=False):
        raise SelectionBlocked("BACKTEST_PREFLIGHT_BUSY")
    try:
        before = settings.bundle_signature(config.contract)
        costs = settings.costs_for(config.contract)
        payload = {"config": config.model_dump(mode="json"), "bundle": str(bundle),
                   "costs": str(costs) if costs else None, "sessions": plan.sessions}
        result = subprocess.run(
            [str(python), "-I", "-B", str(_PROBE)], input=encode(payload),
            encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"PATH": os.defpath}, timeout=35, check=True,
        )
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            raise ValueError
        if before is None or settings.bundle_signature(config.contract) != before:
            raise SelectionBlocked("BACKTEST_PREFLIGHT_INPUT_CHANGED")
        if isinstance((code := data.get("error")), str) and _CODE.fullmatch(code):
            day = data.get("trading_day")
            trading_day = date.fromisoformat(day) if isinstance(day, str) and day in plan.sessions else None
            raise SelectionBlocked(code, trading_day, contract=config.contract, segments=plan.segments)
        if not _HEX.fullmatch(str(data.get("input_sha256"))) or not _REVISION.fullmatch(str(data.get("data_revision"))):
            raise SelectionBlocked("BACKTEST_PREFLIGHT_INPUT_CHANGED")
        return {"bundle_signature": before, "input_sha256": data["input_sha256"],
                "data_revision": data["data_revision"]}
    except SelectionBlocked:
        raise
    except subprocess.TimeoutExpired:
        raise SelectionBlocked("BACKTEST_PREFLIGHT_TIMEOUT") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SelectionBlocked("BACKTEST_PREFLIGHT_NATIVE_UNAVAILABLE") from None
    finally:
        _PROBE_SLOT.release()


def holdout_plan(plan: SelectionPlan, source: RunConfig) -> SelectionPlan:
    if (plan.config.strategy_id, plan.config.formula_version, plan.config.profile_id) != (
        source.strategy_id, source.formula_version, source.profile_id
    ):
        raise SelectionBlocked("BACKTEST_HOLDOUT_SOURCE_CHANGED")
    config = plan.config.model_copy(update={
        "sample_type": "oos", "initial_capital": source.initial_capital,
        "commission_multiplier": source.commission_multiplier, "slippage_ticks": source.slippage_ticks,
        "parameters": source.parameters,
    })
    return replace(plan, config=config)


def prepare_selection(selection: BacktestSelection, *, holdout_source: RunConfig | None = None) -> tuple[SelectionPlan, dict]:
    from .worker import Settings

    plan = load_selection_plan(selection)
    if holdout_source is not None:
        plan = holdout_plan(plan, holdout_source)
    settings = Settings.local()
    identity = {"code_sha256": settings.code_identity(plan.config.strategy_id)["code_sha256"],
                "mapping_sha256": plan.mapping_sha256, "sessions_sha256": digest(plan.sessions),
                "rank1_proof": plan.rank1_proof,
                **_probe_native(settings, plan)}
    return plan, {**identity, "preflight_id": digest({"identity": identity, "policy": _POLICY,
                                                      "config": plan.config.model_dump(mode="json")})}


def selection_key(selection: BacktestSelection, preflight_id: str) -> dict:
    return {"selection": selection.model_dump(mode="json"), "preflight_id": preflight_id}

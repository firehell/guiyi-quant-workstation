"""Resolve the five user inputs against recorded, strictly prior market facts."""

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import groupby
import json
import os
from pathlib import Path
import re
import subprocess
from threading import BoundedSemaphore

from sqlalchemy.exc import SQLAlchemyError

from app.db.readonly import ReadOnlyTransactionError, readonly_transaction
from app.market_data.aggregation import SessionWindow, expected_intraday_ends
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
from app.services.strategy_center.catalog import RETIRED_STRATEGIES, SUBING_V5

from .codec import digest, encode
from .contracts import REASONS, BacktestSelection, RunConfig
from .errors import BacktestError
from .native_products import (
    CFFEX_INDEX_PRODUCTS,
    GUIDED_PRODUCTS,
    GUIDED_SIGNAL_PERIODS,
    MAX_WEEKLY_WARMUP_DAYS,
    index_combination_admitted,
    physical_contract,
    require_backtest_product,
    supported_history_window,
)
from .native_published_signals import expected_signal_periods, read_signal_publications
from .native_signal_bars import PUBLISHED_FREQUENCIES, SignalPublicationBlocked
from .native_strategy import FUSION, FUSION_PRODUCTS, strategy_for
from .plus_costs import uses_minimum_size
from .provenance import signal_authority_digest
from .rank1_replay import CFFEX_REPLAY_INDEX_SHA256, read_approved_reconstructions
from .rollover_identity import product_policy
from .incremental import TIMELINE_VERSION

FUSION_CAPITAL_POLICY = "bd_luyao_1m_equity_v1"
_FUSION_CAPITAL = Decimal(1_000_000)
_POLICY = "committed_catalog_archive_before_first_session_v2"
GUIDED_CAPITAL_POLICY = "guided_one_lot_research_capital_v1"
MINIMUM_SIZE_CAPITAL_POLICY = "guided_minimum_order_1000000_cny_v1"
_LEGACY_GUIDED_CAPITAL = Decimal(100_000)
_GUIDED_PRODUCT_CAPITAL = {"au": Decimal(150_000), "sc": Decimal(200_000)}
_PROBE = Path(__file__).with_name("selection_probe.py")
_PROBE_SLOT = BoundedSemaphore()
_HEX = re.compile(r"[a-f0-9]{64}")
_REVISION = re.compile(r"(?:rqalpha_plus_bundle_)?[a-f0-9]{64}")
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,95}")


class SelectionBlocked(BacktestError):
    def __init__(self, code: str, trading_day: date | None = None, *,
                 contract: str | None = None, segments: tuple[dict, ...] = (),
                 missing_rank1: tuple[tuple[date, str], ...] = ()):
        super().__init__(code)
        self.trading_day = trading_day
        self.contract = contract
        self.segments = segments
        self.missing_rank1 = missing_rank1

    def diagnostic(self) -> dict:
        result = {"code": self.code, "trading_day": self.trading_day, "contract": self.contract}
        if self.missing_rank1:
            result["missing_rank1"] = [{"trading_day": day, "contract": contract} for day, contract in self.missing_rank1]
        return result


@dataclass(frozen=True)
class SelectionPlan:
    config: RunConfig
    segments: tuple[dict, ...]
    mapping_sha256: str
    sessions: dict[str, list[list[str]]]
    rank1_proof: tuple[dict, ...] = ()
    rollover_legs: tuple[RunConfig, ...] = ()
    signal_publications: tuple[tuple[dict, ...], ...] = ()
    checkpointed: bool = False

    @property
    def native_legs(self) -> tuple[RunConfig, ...]:
        if self.rollover_legs:
            return self.rollover_legs
        if self.checkpointed:
            return (self.config.model_copy(update={"start": date.fromisoformat(self.segments[0]["start"])}),)
        return (self.config,)

    def with_fusion_study(self, profile_id: str, ticks: int) -> "SelectionPlan":
        from .native_strategy import FUSION_STUDIES

        if self.config.strategy_id != FUSION or profile_id not in FUSION_STUDIES or ticks not in (1, 2):
            raise SelectionBlocked("BD_LUYAO_PROFILE_INVALID")
        update = dict(profile_id=profile_id, slippage_ticks=ticks, sample_type="experiment")
        return replace(self, config=self.config.model_copy(update=update),
                       rollover_legs=tuple(leg.model_copy(update=update) for leg in self.rollover_legs))

    def with_capital_policy(self, policy: str | None) -> "SelectionPlan":
        if self.config.strategy_id == FUSION:
            if policy != FUSION_CAPITAL_POLICY:
                raise SelectionBlocked("BACKTEST_PREFLIGHT_INPUT_CHANGED")
            capital = _FUSION_CAPITAL
        else:
            capital = _guided_capital(self.config.product, policy)
        settings = {"initial_capital": capital}
        if policy == MINIMUM_SIZE_CAPITAL_POLICY:
            if not uses_minimum_size(self.config.product, self.config.strategy_id, self.config.signal_frequency):
                raise SelectionBlocked("BACKTEST_PREFLIGHT_INPUT_CHANGED")
            settings["parameters"] = {**self.config.parameters, "minimum_order_size": Decimal(1)}
        return replace(self, config=self.config.model_copy(update=settings),
                       rollover_legs=tuple(leg.model_copy(update=settings) for leg in self.rollover_legs))


def _guided_capital(product: str, policy: str | None) -> Decimal:
    if policy is None:
        return _LEGACY_GUIDED_CAPITAL
    if policy == MINIMUM_SIZE_CAPITAL_POLICY:
        return Decimal(1_000_000)
    if policy != GUIDED_CAPITAL_POLICY:
        raise SelectionBlocked("BACKTEST_PREFLIGHT_INPUT_CHANGED")
    return _GUIDED_PRODUCT_CAPITAL.get(product, _LEGACY_GUIDED_CAPITAL)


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


def _validate_replay_chain(market, product, replay, day, first_open, rows, verified):
    checked = set()
    while replay is not None and replay.evidence_sha256 not in verified:
        recorded = rows.get(day)
        if recorded is None:
            outside = market.main_contracts(symbol=product, since=day, through=day)
            if len(outside) > 1 or any(item.trade_date != day for item in outside):
                return False
            recorded = outside[0].contract if outside else None
        if recorded is not None and recorded != replay.contract:
            raise SelectionBlocked("MAIN_CONTRACT_MAP_CONFLICT", day, contract=recorded)
        prior = market.previous_trading_day(product, day)
        windows = _dated_sessions(market, product, prior)
        close = datetime.fromisoformat(windows[-1][1])
        available = replay.source_available_at or replay.source_closed_at
        if (replay.trading_day != day or replay.source_day != prior or replay.source_closed_at != close
                or replay.source_sessions_sha256 != digest(windows)
                or replay.first_session_open != first_open or available.utcoffset() is None
                or not close <= available < first_open or not _HEX.fullmatch(replay.evidence_sha256)):
            return False
        checked.add(replay.evidence_sha256)
        replay, day, first_open = replay.predecessor, prior, datetime.fromisoformat(windows[0][0])
        if replay is not None and (replay.trading_day != day or replay.first_session_open != first_open):
            return False
    verified.update(checked)
    return True


def _check_selection(selection: BacktestSelection, *, checkpointed: bool = False) -> None:
    try:
        require_backtest_product(selection.product)
    except BacktestError as exc:
        raise SelectionBlocked(exc.code) from None
    fusion = selection.strategy_id == FUSION and selection.product in FUSION_PRODUCTS
    if ((not fusion and not selection.strategy_id.startswith("newow_")) or selection.product not in GUIDED_PRODUCTS
            or selection.signal_frequency not in GUIDED_SIGNAL_PERIODS
            or not strategy_for(selection.strategy_id).selects(selection.signal_frequency)
            or not index_combination_admitted(selection.product, selection.strategy_id, selection.signal_frequency)):
        raise SelectionBlocked("STRATEGY_COMBINATION_UNVERIFIED")
    if not date(2000, 1, 1) < selection.start <= selection.end:
        raise SelectionBlocked("BACKTEST_WINDOW_INVALID")
    if not checkpointed and (selection.end - selection.start).days >= 730:
        raise SelectionBlocked("BACKTEST_WINDOW_TOO_LARGE")


def _warmup_start(market, selection, first_day, through, sessions):
    # Reuse completed physical buckets while deriving warm-up independently for each signal leg.
    needed = strategy_for(selection.strategy_id).warmup_bars
    if selection.signal_frequency == "1w":
        # A partially elapsed ISO week cannot warm an entire W1 signal.
        monday = first_day - timedelta(days=first_day.weekday() + 7)
        while True:
            if (first_day - monday).days > MAX_WEEKLY_WARMUP_DAYS + 6:
                raise SelectionBlocked("BACKTEST_WINDOW_TOO_LARGE", monday)
            week = market.calendar_week_facts(symbol=selection.product, week_monday=monday)
            days = tuple(day for day, trading in week if trading)
            if days:
                needed -= 1
            if needed == 0:
                warmup = days[0]
                if not supported_history_window(warmup, first_day, through, selection.signal_frequency):
                    raise SelectionBlocked("BACKTEST_WINDOW_TOO_LARGE", warmup)
                for day, trading in market.calendar_day_facts(
                    symbol=selection.product, since=warmup, through=first_day - timedelta(days=1),
                ):
                    if trading and day.isoformat() not in sessions:
                        sessions[day.isoformat()] = _dated_sessions(market, selection.product, day)
                return warmup
            monday -= timedelta(days=7)
    warmup = first_day
    while needed > 0:
        previous = market.previous_trading_day(selection.product, warmup)
        if not date(2000, 1, 1) <= previous < warmup:
            raise SelectionBlocked("BACKTEST_WARMUP_UNVERIFIED", warmup)
        warmup = previous
        if (through - warmup).days > 730:
            raise SelectionBlocked("BACKTEST_WINDOW_TOO_LARGE", warmup)
        day_key = warmup.isoformat()
        if day_key not in sessions:
            sessions[day_key] = _dated_sessions(market, selection.product, warmup)
        if selection.signal_frequency == "1d":
            needed -= 1
            continue
        windows = tuple(SessionWindow(datetime.fromisoformat(start), datetime.fromisoformat(end))
                        for start, end in sessions[day_key])
        needed -= len(expected_intraday_ends(windows, selection.signal_frequency))
    return warmup


def resolve_selection(selection: BacktestSelection, market, recorded_rows, rank1_for_day,
                      replay_for_day=None, *, checkpointed: bool = False) -> SelectionPlan:
    _check_selection(selection, checkpointed=checkpointed)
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
    for day in trading_days:
        contract = rows.get(day)
        if contract is None:
            raise SelectionBlocked("MAIN_CONTRACT_MAP_MISSING", day)
        if not isinstance(contract, str) or not physical_contract(product, contract):
            raise SelectionBlocked("MAIN_CONTRACT_MAP_CONFLICT", day)
    segments = []
    for contract, group in groupby(trading_days, key=rows.__getitem__):
        days = tuple(group)
        segments.append({"contract": contract, "start": days[0].isoformat(), "end": days[-1].isoformat()})
    segments = tuple(segments)

    sessions, proof, missing_rank1 = {}, [], []
    verified_replays = set()
    now = datetime.now(UTC)
    for day in trading_days:
        contract = rows[day]
        windows = _dated_sessions(market, product, day)
        first_open = datetime.fromisoformat(windows[0][0])
        if datetime.fromisoformat(windows[-1][1]) > now:
            raise SelectionBlocked("BACKTEST_TRADING_DAY_NOT_COMPLETED", day, contract=contract)
        try:
            publications = rank1_for_day(day, first_open)
        except (SessionClockError, ValueError, KeyError, TypeError):
            raise SelectionBlocked("BACKTEST_RANK1_ARCHIVE_UNVERIFIED", day, contract=contract) from None
        eligible = [item for item in publications if item.readback_by.utcoffset() is not None
                    and item.readback_by < first_open and _HEX.fullmatch(item.archive_sha256)]
        if not eligible:
            try:
                replay = replay_for_day(day) if replay_for_day is not None else None
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                raise SelectionBlocked("BACKTEST_RANK1_REPLAY_UNVERIFIED", day, contract=contract) from None
            if replay is None:
                missing_rank1.append((day, contract))
                continue
            if replay.contract != contract:
                raise SelectionBlocked("MAIN_CONTRACT_MAP_CONFLICT", day, contract=contract)
            if not _validate_replay_chain(market, product, replay, day, first_open, rows, verified_replays):
                raise SelectionBlocked("BACKTEST_RANK1_REPLAY_UNVERIFIED", day, contract=contract)
            sessions[day.isoformat()] = windows
            record = {"trading_day": day.isoformat(), "contract": contract,
                      "replay_policy": replay.policy, "evidence_sha256": replay.evidence_sha256,
                      "source_day": replay.source_day.isoformat(),
                      "source_sessions_sha256": replay.source_sessions_sha256,
                      "source_closed_at": replay.source_closed_at.astimezone(UTC).isoformat(),
                      "first_session_open": first_open.isoformat()}
            if replay.source_available_at is not None:
                record["source_available_at"] = replay.source_available_at.astimezone(UTC).isoformat()
            proof.append(record)
            continue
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

    if missing_rank1:
        day, contract = missing_rank1[0]
        raise SelectionBlocked("POINT_IN_TIME_RANK1_EVIDENCE_MISSING", day, contract=contract,
                               segments=segments, missing_rank1=tuple(missing_rank1))

    if selection.signal_frequency == "1w":
        # An evaluation may start on its week-end day. The physical week
        # still uses all its trading dates, including before activation.
        containing_monday = since - timedelta(days=since.weekday())
        try:
            weeks = expected_signal_periods(market, product, "1w", containing_monday, through)
        except SignalPublicationBlocked as exc:
            raise SelectionBlocked(exc.code, exc.trading_day, segments=segments) from exc
        last = trading_days[-1]
        if not any(since <= day <= last for day in weeks):
            raise SelectionBlocked("BACKTEST_WEEKLY_NO_CLOSED_PERIOD", last, contract=rows[last], segments=segments)

    first_leg_end = date.fromisoformat(segments[1]["start"]) if checkpointed and len(segments) > 1 else through
    warmup = _warmup_start(market, selection, trading_days[0], first_leg_end, sessions)
    config = RunConfig.model_validate({**selection.model_dump(), "contract": segments[0]["contract"],
                                      "warmup_start": warmup, "slippage_ticks": int(selection.strategy_id == FUSION),
                                      "initial_capital": _FUSION_CAPITAL if selection.strategy_id == FUSION
                                      else _guided_capital(product, GUIDED_CAPITAL_POLICY)},
                                     context={"physical_timeline": checkpointed})
    legs = []
    if len(segments) > 1:
        segment_starts = [date.fromisoformat(segment["start"]) for segment in segments]
        for segment, start, end in zip(segments, segment_starts, [*segment_starts[1:], through], strict=True):
            # The old contract needs its own execution facts through the successor's first trading day.
            leg_warmup = warmup if start == trading_days[0] else _warmup_start(market, selection, start, end, sessions)
            legs.append(config.model_copy(update={
                "contract": segment["contract"], "start": start, "end": end, "warmup_start": leg_warmup,
            }))
    if selection.strategy_id == FUSION and not legs:
        legs.append(config.model_copy(update={"start": trading_days[0]}))
    signal_publications = []
    if config.signal_frequency in PUBLISHED_FREQUENCIES:
        for leg, segment in zip(legs or (config,), segments, strict=True):
            listed_date = market.contract_lifecycle_start(symbol=leg.product, contract=leg.contract)
            if leg.warmup_start < listed_date:
                raise SelectionBlocked("BACKTEST_PHYSICAL_WARMUP_BEFORE_LISTING", leg.warmup_start,
                                       contract=leg.contract, segments=segments)
            try:
                signal_publications.append(read_signal_publications(
                    market, product=leg.product, contract=leg.contract, frequency=leg.signal_frequency,
                    since=leg.warmup_start, through=date.fromisoformat(segment["end"]), now=now,
                    activation_start=date.fromisoformat(segment["start"]),
                ))
            except SignalPublicationBlocked as exc:
                raise SelectionBlocked(exc.code, exc.trading_day, contract=leg.contract, segments=segments) from exc
        if config.signal_frequency == "1w" and not any(
            segment["start"] <= signal["bar"]["trading_day"] <= segment["end"]
            for segment, signals in zip(segments, signal_publications, strict=True) for signal in signals
        ):
            last = trading_days[-1]
            raise SelectionBlocked("BACKTEST_WEEKLY_NO_CLOSED_PERIOD", last, contract=rows[last], segments=segments)
    replay_policies = sorted({row["replay_policy"] for row in proof if "replay_policy" in row})
    policy = [_POLICY, *replay_policies] if replay_policies else _POLICY
    return SelectionPlan(config, segments, digest({"policy": policy, "rows": proof}), sessions, tuple(proof),
                         tuple(legs), tuple(signal_publications), checkpointed)


def load_selection_plan(selection: BacktestSelection, *, checkpointed: bool = False) -> SelectionPlan:
    _check_selection(selection, checkpointed=checkpointed)
    from app.db.session import SessionLocal

    try:
        with SessionLocal() as session, readonly_transaction(session, timeout_seconds=12):
            market = build_market_data_service(session)
            rows = market.main_contracts(symbol=selection.product, since=selection.start, through=selection.end)
            replay_directory = os.getenv("GUIYI_BACKTEST_RANK1_REPLAY_DIR")
            replay_index = os.getenv("GUIYI_BACKTEST_RANK1_REPLAY_SHA256")
            if selection.product in CFFEX_INDEX_PRODUCTS:
                replay_directory = os.getenv("GUIYI_BACKTEST_CFFEX_RANK1_REPLAY_DIR")
                replay_index = CFFEX_REPLAY_INDEX_SHA256 if replay_directory else None
            replay_rows = None

            def replay_for_day(day):
                nonlocal replay_rows
                if replay_rows is None and (replay_directory is not None or replay_index is not None):
                    replay_rows = read_approved_reconstructions(Path(replay_directory or ""), replay_index or "",
                                                               selection.product)
                return replay_rows.get(day) if replay_rows is not None else None

            return resolve_selection(selection, market, [(row.trade_date, row.contract) for row in rows],
                                     _rank1_reader(session, market.catalog.canonical_root, selection.product,
                                                   market.catalog.exchange_for_symbol(selection.product)), replay_for_day,
                                     checkpointed=checkpointed)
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
    legs = plan.native_legs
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
        minimum_order_size = config.parameters.get("minimum_order_size") == 1

        def signature(contract):
            return settings.bundle_signature(contract, config.strategy_id, minimum_order_size=minimum_order_size)

        primary_signature = signature(config.contract)
        before = {leg.contract: signature(leg.contract) for leg in legs}
        requests = []
        for index, leg in enumerate(legs):
            costs = settings.costs_for(leg.contract, leg.strategy_id, minimum_order_size=minimum_order_size)
            beginning, ending = leg.warmup_start.isoformat(), leg.end.isoformat()
            request = {"config": leg.model_dump(mode="json"), "costs": str(costs) if costs else None,
                       "sessions": {day: windows for day, windows in plan.sessions.items()
                                    if beginning <= day <= ending}}
            if plan.signal_publications:
                request.update(signal_publications=plan.signal_publications[index],
                               signal_through=plan.segments[index]["end"])
            requests.append(request)
        result = subprocess.run(
            [str(python), "-I", "-B", str(_PROBE)], input=encode({"bundle": str(bundle), "legs": requests}),
            encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"PATH": os.defpath}, timeout=35 + min(240, len(plan.sessions) // 3), check=True,
        )
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            raise ValueError
        if primary_signature is None or primary_signature != signature(config.contract) or any(
            previous is None or signature(contract) != previous
            for contract, previous in before.items()
        ):
            raise SelectionBlocked("BACKTEST_PREFLIGHT_INPUT_CHANGED")
        if isinstance((code := data.get("error")), str) and _CODE.fullmatch(code):
            index = data.get("leg_index")
            if type(index) is not int or not 0 <= index < len(legs):
                raise ValueError
            day = data.get("trading_day")
            trading_day = date.fromisoformat(day) if isinstance(day, str) and day in requests[index]["sessions"] else None
            raise SelectionBlocked(code, trading_day, contract=legs[index].contract, segments=plan.segments)
        results = data.get("legs")
        if not isinstance(results, list) or len(results) != len(legs) or any(
            not isinstance(item, dict) or not _HEX.fullmatch(str(item.get("input_sha256")))
            or not _REVISION.fullmatch(str(item.get("data_revision"))) for item in results
        ):
            raise SelectionBlocked("BACKTEST_PREFLIGHT_INPUT_CHANGED")
        data_revision = results[0]["data_revision"]
        if any(item["data_revision"] != data_revision for item in results):
            raise SelectionBlocked("BACKTEST_PREFLIGHT_INPUT_CHANGED")
        if not plan.rollover_legs and not plan.checkpointed:
            return {"bundle_signature": primary_signature, "input_sha256": results[0]["input_sha256"],
                    "data_revision": data_revision}
        rollover = {
            "policy": product_policy(config.product), "code_sha256": settings.rollover_code_sha256(), "segments": plan.segments,
            "legs": [{"config": request["config"], "bundle_signature": before[leg.contract],
                      "input_sha256": item["input_sha256"], "data_revision": item["data_revision"]}
                     for leg, request, item in zip(legs, requests, results, strict=True)],
        }
        if plan.checkpointed:
            rollover["checkpoint_policy"] = TIMELINE_VERSION
        return {"rollover": rollover, "bundle_signature": primary_signature, "input_sha256": digest(rollover),
                "data_revision": data_revision}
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
    settings = {
        "sample_type": "oos", "initial_capital": source.initial_capital,
        "commission_multiplier": source.commission_multiplier, "slippage_ticks": source.slippage_ticks,
        "parameters": source.parameters,
    }
    return replace(plan, config=plan.config.model_copy(update=settings),
                   rollover_legs=tuple(leg.model_copy(update=settings) for leg in plan.rollover_legs))


def prepare_selection(
    selection: BacktestSelection, *, holdout_source: RunConfig | None = None,
    capital_policy: str | None = MINIMUM_SIZE_CAPITAL_POLICY, checkpointed: bool = True,
) -> tuple[SelectionPlan, dict]:
    require_backtest_product(selection.product)
    from .worker import Settings

    if selection.strategy_id in RETIRED_STRATEGIES:
        raise SelectionBlocked("STRATEGY_ARCHIVED")
    if selection.strategy_id == SUBING_V5:
        raise SelectionBlocked(REASONS[selection.strategy_id])
    if selection.strategy_id == FUSION:
        if holdout_source is not None:
            raise SelectionBlocked("BACKTEST_ROLLOVER_HOLDOUT_UNAVAILABLE")
        capital_policy = FUSION_CAPITAL_POLICY
        checkpointed = False
    if (capital_policy == MINIMUM_SIZE_CAPITAL_POLICY
            and not uses_minimum_size(selection.product, selection.strategy_id, selection.signal_frequency)):
        capital_policy = GUIDED_CAPITAL_POLICY
    plan = load_selection_plan(selection, checkpointed=checkpointed and holdout_source is None)
    if holdout_source is not None:
        plan = holdout_plan(plan, holdout_source)
    else:
        plan = plan.with_capital_policy(capital_policy)
    settings = Settings.local()
    identity = {"code_sha256": settings.code_identity(plan.config.strategy_id)["code_sha256"],
                "mapping_sha256": plan.mapping_sha256, "sessions_sha256": digest(plan.sessions),
                "rank1_proof": plan.rank1_proof,
                **_probe_native(settings, plan)}
    if holdout_source is None and capital_policy is not None:
        identity["initial_capital_policy"] = capital_policy
    if plan.signal_publications:
        identity["signal_publications_sha256"] = digest(plan.signal_publications)
        identity["signal_authority_sha256"] = signal_authority_digest()
    return plan, {**identity, "preflight_id": digest({"identity": identity, "policy": _POLICY,
                                                      "config": plan.config.model_dump(mode="json")})}


def selection_key(selection: BacktestSelection, preflight_id: str) -> dict:
    return {"selection": selection.model_dump(mode="json"), "preflight_id": preflight_id}

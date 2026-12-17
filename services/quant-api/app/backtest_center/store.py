"""Durable Run metadata and atomic, immutable result publication in one local database."""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sqlite3
from threading import RLock
from uuid import uuid4

from pydantic import ValidationError

from app.services.strategy_center.catalog import RETIRED_STRATEGIES

from .codec import digest, encode
from .contracts import BacktestError, RunConfig
from .incremental import TIMELINE_VERSION
from .native_products import backtest_product_retired, require_backtest_product
from .plus_bundle_access import bundle_access
from .plus_costs import MINIMUM_SIZE_EXECUTION_POLICY
from .replay import chart_window, fill_roles, physical_scope, scoped_chart


_SCHEMA = """
CREATE TABLE IF NOT EXISTS bt_runs (
    seq INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE,
    request_key TEXT NOT NULL UNIQUE,
    request_digest TEXT NOT NULL,
    source_run_id TEXT REFERENCES bt_runs(run_id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL,
    phase TEXT NOT NULL,
    diagnostic TEXT,
    config TEXT NOT NULL,
    submission_identity TEXT,
    snapshot TEXT,
    result_digest TEXT,
    summary TEXT,
    report TEXT
);
CREATE INDEX IF NOT EXISTS bt_runs_status ON bt_runs(status, seq);
CREATE TABLE IF NOT EXISTS bt_rows (
    run_id TEXT NOT NULL REFERENCES bt_runs(run_id),
    kind TEXT NOT NULL,
    seq INTEGER NOT NULL,
    identity TEXT,
    payload TEXT NOT NULL,
    PRIMARY KEY(run_id, kind, seq),
    UNIQUE(run_id, kind, identity)
);
CREATE TABLE IF NOT EXISTS bt_native_fills (
    run_id TEXT NOT NULL REFERENCES bt_runs(run_id),
    contract TEXT NOT NULL,
    at TEXT NOT NULL,
    fill_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    payload_digest TEXT NOT NULL,
    PRIMARY KEY(run_id, contract, at, fill_id),
    UNIQUE(run_id, contract, fill_id)
);
CREATE TABLE IF NOT EXISTS bt_native_fill_index (
    run_id TEXT PRIMARY KEY REFERENCES bt_runs(run_id),
    result_digest TEXT NOT NULL,
    manifest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bt_events (
    seq INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES bt_runs(run_id),
    at TEXT NOT NULL,
    status TEXT NOT NULL,
    phase TEXT NOT NULL,
    diagnostic TEXT
);
CREATE INDEX IF NOT EXISTS bt_events_run ON bt_events(run_id, seq);
CREATE TABLE IF NOT EXISTS bt_run_checkpoints (
    run_id TEXT PRIMARY KEY REFERENCES bt_runs(run_id),
    through TEXT NOT NULL,
    checkpoint_digest TEXT NOT NULL,
    checkpoint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bt_run_extensions (
    run_id TEXT PRIMARY KEY REFERENCES bt_runs(run_id),
    incremental TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bt_run_interruptions (
    run_id TEXT PRIMARY KEY REFERENCES bt_runs(run_id),
    evidence TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bt_templates (
    template_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    config TEXT NOT NULL
);
"""

_RUN_SELECT = """
SELECT bt_runs.*,
    EXISTS (SELECT 1 FROM bt_run_checkpoints WHERE run_id=bt_runs.run_id) AS has_checkpoint,
    (SELECT incremental FROM bt_run_extensions WHERE run_id=bt_runs.run_id) AS incremental,
    (SELECT evidence FROM bt_run_interruptions WHERE run_id=bt_runs.run_id AND bt_runs.status='FAILED') AS interruption
FROM bt_runs
"""

QUEUE_LIMIT = 64
STATUSES = ("QUEUED", "RUNNING", "CANCELING", "SUCCEEDED", "FAILED", "CANCELED")
_RESULT_FIELDS = ("trades", "equity", "bars", "markers")
_PHYSICAL_CONTRACT = re.compile(r"[A-Z]{1,8}[0-9]{3,4}")
_RESULT_DIGEST = re.compile(r"[0-9a-f]{64}")
_CLOSE_EFFECTS = ("CLOSE", "CLOSE_TODAY")


def _fill_time_key(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def _native_fill_key(fill: dict) -> tuple[str, str, str]:
    try:
        contract, identity = fill["contract"], fill["native_trade_id"]
        at = datetime.fromisoformat(fill["modeled_fill_at"])
        if (not _PHYSICAL_CONTRACT.fullmatch(contract) or not isinstance(identity, str)
                or not identity or at.utcoffset() is None):
            raise ValueError
    except (KeyError, ValueError, TypeError):
        raise BacktestError("BACKTEST_NATIVE_FILL_INDEX_INVALID") from None
    return contract, _fill_time_key(at), identity


def _fill_index(report: dict):
    """Index the modeled timestamp, keeping the native payload intact."""
    fills = report.get("native_fills", [])
    if not isinstance(fills, list):
        raise BacktestError("BACKTEST_NATIVE_FILL_INDEX_INVALID")
    seen = set()
    for fill in fills:
        contract, at, identity = _native_fill_key(fill)
        if (contract, identity) in seen:
            raise BacktestError("BACKTEST_NATIVE_FILL_INDEX_INVALID")
        seen.add((contract, identity))
        yield contract, at, identity, fill


def _contract_fill_index(report: dict, contract: str) -> list[tuple[str, str, dict]]:
    return [(at, identity, fill) for owner, at, identity, fill in _fill_index(report) if owner == contract]


def _fill_day_manifest(rows) -> dict:
    by_day = defaultdict(list)
    for at, identity, payload_digest in rows:
        by_day[at[:10]].append((at, identity, payload_digest))
    return {day: digest(sorted(records)) for day, records in by_day.items()}


def _verified_index_fill(record):
    try:
        fill = json.loads(record["payload"])
    except ValueError:
        raise BacktestError("BACKTEST_NATIVE_FILL_INDEX_INVALID") from None
    if (digest(fill) != record["payload_digest"]
            or _native_fill_key(fill) != (record["contract"], record["at"], record["fill_id"])):
        raise BacktestError("BACKTEST_NATIVE_FILL_INDEX_INVALID")
    return fill


def _trade_exit_ids(trade: dict) -> set[str]:
    return {identity for identity, role in fill_roles(trade).items() if role == "EXIT"}


def _closed_trade_pnl(items: list[dict], trades, linked_fills: dict[str, dict]) -> list[dict]:
    """Associate a stored net amount with its uniquely proved last close fill."""
    claims, amounts = Counter(), {}
    for trade in trades:
        try:
            exits = _trade_exit_ids(trade)
            claims.update(exits)
            if not exits or any(linked_fills.get(key, {}).get("position_effect") not in _CLOSE_EFFECTS for key in exits):
                continue
            timed = sorted((_native_fill_key(linked_fills[key])[1], key) for key in exits)
            terminal_at, terminal_id = timed[-1]
            exit_at = datetime.fromisoformat(trade["exit_at"])
            amount = trade["net_pnl"]
            if (len(timed) > 1 and timed[-2][0] == terminal_at or exit_at.utcoffset() is None
                    or _fill_time_key(exit_at) != terminal_at or not isinstance(amount, str)
                    or not Decimal(amount).is_finite()):
                continue
            amounts[terminal_id] = amount
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
    return [
        {**fill, "closed_trade_net_pnl": amounts[fill_id]}
        if (fill_id := fill["native_trade_id"]) in amounts and claims[fill_id] == 1 else fill
        for fill in items
    ]


def _rollover_clock(value) -> datetime:
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("rollover timestamp requires an offset")
    return at


def verify_fusion_messages(report: dict, sessions: dict) -> int:
    """Charge a submission and a possible cancellation to every child, including retries."""
    from bisect import bisect_right

    windows = sorted((datetime.fromisoformat(a), datetime.fromisoformat(b), day)
                     for day, spans in sessions.items() for a, b in spans)
    starts = [w[0] for w in windows]
    messages = Counter()
    for attempt in report["attempts"]:
        for order in attempt["orders"]:
            # A persistent close attempt can span multiple trading days.
            at = datetime.fromisoformat(order["candidate_open_at"])
            index = bisect_right(starts, at) - 1
            if index < 0 or at >= windows[index][1]:
                raise BacktestError("BD_LUYAO_ORDER_CLOCK_INVALID")
            messages[attempt["contract"], windows[index][2]] += 2
    maximum = max(messages.values(), default=0)
    # Stay within the reviewed 345-minute profile even with two simultaneous sleeves.
    if maximum > 1035:
        raise BacktestError("PLUS_ORDER_REPORT_FEE_UNVERIFIED")
    return maximum


def _validate_rollover_publication(config: dict, snapshot: dict, result: dict, selection_proof: dict) -> None:
    if "physical_contracts" not in snapshot and "contract_segments" not in snapshot:
        return
    try:
        contracts = physical_scope(config, snapshot)
        if any(row.get("contract") not in contracts for kind in ("trades", "bars", "markers") for row in result[kind]):
            raise ValueError
        report = result["report"]
        if config.get("strategy_id") == "bd_luyao":
            verify_fusion_messages(report, snapshot["selection_sessions"])
        fills = {identity: fill for _, _, identity, fill in _fill_index(report)}
        if len(fills) != len(report["native_fills"]) or any(fill["contract"] not in contracts for fill in fills.values()):
            raise ValueError
        for trade in result["trades"]:
            roles = fill_roles(trade)
            if not roles or any(role not in ("ENTRY", "EXIT") or fills[identity]["contract"] != trade["contract"]
                                for identity, role in roles.items()):
                raise ValueError
        segments = snapshot["contract_segments"]
        switches = report["rollovers"]
        proved_sessions = {row["trading_day"]: row["first_session_open"]
                           for row in selection_proof.get("rank1_proof", ())}
        if len(switches) != len(segments) - 1:
            raise ValueError
        mechanical = config.get("strategy_id") in ("luyao_mechanical", "bd_luyao")
        dated_minimum = snapshot.get("order_size_policy") == MINIMUM_SIZE_EXECUTION_POLICY
        valid_directions = {"LONG", "SHORT"} if mechanical else {"LONG"}

        def signed_lots(fill, *, closing):
            if not mechanical and not dated_minimum:
                return 1
            qty = fill["quantity"]
            direction = fill["direction"]
            long = direction == "LONG"
            if (type(qty) is not int or qty <= 0 or direction not in valid_directions
                    or fill["side"] != ("BUY" if long != closing else "SELL")):
                raise ValueError
            return qty if long else -qty

        linked_switch_fills = set()
        for i, (switch, old, new) in enumerate(zip(switches, segments[:-1], segments[1:], strict=True)):
            if (switch["old_contract"], switch["new_contract"], switch["trading_day"]) != (
                old["contract"], new["contract"], new["start"]
            ):
                raise ValueError
            boundary = _rollover_clock(switch["switch_at"])
            if proved_sessions and boundary != _rollover_clock(proved_sessions[new["start"]]):
                raise ValueError
            flat_at = _rollover_clock(switch["old_flat_at"])
            old_close, new_entry = switch["old_close"], switch["new_entry"]
            if old_close is None:
                if flat_at != boundary:
                    raise ValueError
            elif (old_close["contract"] != old["contract"] or old_close["trading_day"] != new["start"]
                  or old_close["role"] != "ROLL_CLOSE_OLD" or (not mechanical and old_close["side"] != "SELL")
                  or old_close["position_effect"] not in {"CLOSE", "CLOSE_TODAY"}
                  or old_close["positions_before"] != {old["contract"]: signed_lots(old_close, closing=True)} or old_close["positions_after"] != {}
                  or not boundary < flat_at == _rollover_clock(old_close["native_fill_at"])):
                raise ValueError
            if switch["outcome"] != ("REOPENED" if new_entry is not None else "FLAT"):
                raise ValueError
            if new_entry is not None:
                entry_at = _rollover_clock(new_entry["native_fill_at"])
                next_boundary = _rollover_clock(switches[i + 1]["switch_at"]) if i + 1 < len(switches) else None
                if (new_entry["contract"] != new["contract"] or new_entry["role"] != "ROLL_OPEN_NEW"
                        or (not mechanical and new_entry["side"] != "BUY") or new_entry["position_effect"] != "OPEN"
                        or new_entry["positions_before"] != {} or new_entry["positions_after"] != {new["contract"]: signed_lots(new_entry, closing=False)}
                        or not new["start"] <= new_entry["trading_day"] <= new["end"]
                        or not flat_at < _rollover_clock(new_entry["signal_available_at"]) < entry_at
                        or next_boundary is not None and entry_at >= next_boundary):
                    raise ValueError
            for fill in (old_close, new_entry):
                if fill is not None:
                    identity = fill["native_trade_id"]
                    if identity in linked_switch_fills or fill != fills[identity]:
                        raise ValueError
                    linked_switch_fills.add(identity)
        if linked_switch_fills != {identity for identity, fill in fills.items()
                                  if fill.get("role") in {"ROLL_CLOSE_OLD", "ROLL_OPEN_NEW"}}:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise BacktestError("BACKTEST_ROLLOVER_PUBLICATION_INVALID") from None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _run(row):
    if row is None:
        return None
    data = dict(row)
    for name in ("config", "submission_identity", "snapshot", "summary", "incremental", "interruption"):
        data[name] = json.loads(data[name]) if data[name] is not None else None
    data["can_extend"] = (bool(data.pop("has_checkpoint")) and data["status"] == "SUCCEEDED"
                          and data["config"]["strategy_id"] not in RETIRED_STRATEGIES
                          and data["config"]["sample_type"] == "historical"
                          and not backtest_product_retired(data["config"]["product"]))
    data["qualification"] = (data["snapshot"] or {}).get("qualification", "UNVERIFIED")
    for name in ("seq", "request_key", "request_digest", "report"):
        data.pop(name)
    return data


def _read_run(db, run_id):
    return _run(db.execute(_RUN_SELECT + " WHERE run_id=?", (run_id,)).fetchone())


def _checkpoint_digest(row, checkpoint):
    return digest({"run_id": row["run_id"], "config": row["config"], "snapshot": row["snapshot"],
                   "result_digest": row["result_digest"], "checkpoint": checkpoint})


def _equity_days(result):
    days = [item["trading_day"] for item in result["equity"]]
    if (not days or any(date.fromisoformat(day).isoformat() != day for day in days)
            or days != sorted(set(days))):
        raise ValueError("invalid equity day order")
    return days


def _record_event(db, row) -> None:
    db.execute(
        "INSERT INTO bt_events (run_id, at, status, phase, diagnostic) VALUES (?,?,?,?,?)",
        tuple(row[key] for key in ("run_id", "updated_at", "status", "phase", "diagnostic")),
    )


def _template(row):
    return {**dict(row), "config": json.loads(row["config"])}


def _compare_decimal(left: str, right: str) -> int:
    left_amount, right_amount = Decimal(left), Decimal(right)
    return (left_amount > right_amount) - (left_amount < right_amount)


_RUN_STORE_SQLITE_LOCK = RLock()


@contextmanager
def _sqlite_connection(location, *, uri=False, timeout=10):
    # Keep WAL open, transaction, and close together across RunStore instances.
    # This avoids competing SQLite unix file locks in the API's worker threads.
    with _RUN_STORE_SQLITE_LOCK, closing(
        sqlite3.connect(location, uri=uri, timeout=timeout, isolation_level=None)
    ) as db:
        yield db


class RunStore:
    @classmethod
    def open_reader(cls, path: Path) -> RunStore:
        """Open an existing publication store without initializing its schema."""
        return cls(path, read_only=True)

    def __init__(self, path: Path, submission_identity=None, *, read_only=False, bundle=None):
        self.read_only = read_only
        self.submission_identity = submission_identity
        self.bundle = bundle
        self.path = path.resolve(strict=read_only)
        if read_only:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with _sqlite_connection(self.path) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)

    @contextmanager
    def connection(self, *, write=False):
        if self.read_only and write:
            raise BacktestError("BACKTEST_READ_ONLY")
        location = self.path.as_uri() + "?mode=ro" if self.read_only else self.path
        with _sqlite_connection(location, uri=self.read_only) as db:
            db.row_factory = sqlite3.Row
            db.create_collation("DECIMAL", _compare_decimal)
            try:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA synchronous=FULL")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def get(self, run_id: str) -> dict | None:
        with self.connection() as db:
            row = db.execute(_RUN_SELECT + " WHERE run_id=?", (run_id,)).fetchone()
            result = _run(row)
            if result is not None and result["can_extend"]:
                result["can_extend"] = self._checkpoint(db, row) is not None
            return result

    def list(self, *, offset: int, limit: int, **filters) -> dict:
        columns = {
            "strategy_id": ("json_extract(config,'$.strategy_id')", "="),
            "sample_type": ("json_extract(config,'$.sample_type')", "="),
            "product": ("json_extract(config,'$.product')", "="),
            "signal_frequency": ("json_extract(config,'$.signal_frequency')", "="),
            "start": ("json_extract(config,'$.end')", ">="),
            "end": ("json_extract(config,'$.start')", "<="),
        }
        clauses, values = [], []
        for name, (column, operator) in columns.items():
            if (value := filters.get(name)) is not None:
                if name == "sample_type" and value == "fixed_oos":
                    clauses.append("json_type(submission_identity, '$.selection_proof.holdout') = 'object'")
                    value = "oos"
                clauses.append(f"{column}{operator}?")
                values.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else " WHERE 1"
        with self.connection() as db:
            counts = dict.fromkeys(STATUSES, 0)
            counts.update({row[0]: row[1] for row in db.execute(
                "SELECT status, COUNT(*) FROM bt_runs" + where + " GROUP BY status", values
            )})
            latest = _run(db.execute(
                _RUN_SELECT + where + " ORDER BY seq DESC LIMIT 1", values
            ).fetchone())
            success = _run(db.execute(
                _RUN_SELECT + where + " AND status='SUCCEEDED' ORDER BY seq DESC LIMIT 1", values
            ).fetchone())
            status = filters.get("status")
            if status:
                where += " AND status=?"
                values.append(status)
            total = counts[status] if status else sum(counts.values())
            order = "seq DESC"
            if filters.get("sort") == "net_return":
                returns = "CAST(json_extract(summary,'$.metrics.net_return.value') AS TEXT) COLLATE DECIMAL"
                where += (f" AND status='SUCCEEDED' AND {returns} > '0'"
                          " AND CAST(json_extract(summary,'$.metrics.trade_count.value') AS INTEGER) > 0")
                order = f"{returns} DESC, seq DESC"
                total = db.execute("SELECT COUNT(*) FROM bt_runs" + where, values).fetchone()[0]
            rows = db.execute(
                _RUN_SELECT + where + f" ORDER BY {order} LIMIT ? OFFSET ?", (*values, limit, offset)
            )
            return {"items": [_run(row) for row in rows], "total": total,
                    "counts": counts, "latest_attempt": latest, "latest_success": success}

    def templates(self) -> list[dict]:
        with self.connection() as db:
            return [
                template for row in db.execute("SELECT * FROM bt_templates ORDER BY updated_at DESC")
                if not backtest_product_retired((template := _template(row))["config"]["product"])
            ]

    def save_template(self, template_id: str, name: str, config: RunConfig) -> dict:
        if config.strategy_id in RETIRED_STRATEGIES:
            raise BacktestError("STRATEGY_ARCHIVED")
        if config.strategy_id == "bd_luyao":
            raise BacktestError("PLUS_SIGNAL_SELECTION_REQUIRED")
        require_backtest_product(config.product)
        now = _now()
        with self.connection(write=True) as db:
            existing = db.execute("SELECT config FROM bt_templates WHERE template_id=?", (template_id,)).fetchone()
            if existing and json.loads(existing["config"])["strategy_id"] in RETIRED_STRATEGIES:
                raise BacktestError("STRATEGY_ARCHIVED")
            row = db.execute("""
                INSERT INTO bt_templates VALUES (?,?,?,?,?)
                ON CONFLICT(template_id) DO UPDATE SET name=excluded.name, updated_at=excluded.updated_at,
                config=excluded.config RETURNING *
                """, (template_id, name, now, now, encode(config.model_dump(mode="json")))).fetchone()
            return _template(row)

    def submit(self, request_key: str, config: dict, *, source_run_id=None) -> dict:
        model = RunConfig.model_validate(config)
        return self._submit(request_key, model.model_dump(mode="json"), source_run_id)

    def submit_selection(self, request_key: str, config: RunConfig, proof: dict) -> dict:
        return self._submit(request_key, config.model_dump(mode="json"), None, selection_proof=proof)

    def selection_retry(self, request_key: str, selection_request: dict) -> dict | None:
        selection = selection_request["selection"]
        expected = digest({"source_run_id": None, "selection": selection})
        with self.connection() as db:
            return self._retry(db, request_key, expected, selection=selection)

    def selected_extension_retry(self, run_id: str, end: date, request_key: str) -> dict | None:
        with self.connection() as db:
            return self._retry(db, request_key, digest(self._selected_extension_request(run_id, end.isoformat())))

    @staticmethod
    def _selected_extension_request(run_id, end):
        return {"source_run_id": run_id, "end": end, "action": "extend_selection"}

    def holdout_retry(self, run_id: str, start: date, end: date, request_key: str, previously_reviewed: bool) -> dict | None:
        expected = self._holdout_request(run_id, start.isoformat(), end.isoformat(), previously_reviewed)
        with self.connection() as db:
            if source := db.execute("SELECT config FROM bt_runs WHERE run_id=?", (run_id,)).fetchone():
                require_backtest_product(json.loads(source["config"])["product"])
            return self._retry(db, request_key, digest(expected))

    @staticmethod
    def _holdout_request(run_id, start, end, previously_reviewed):
        return {"source_run_id": run_id, "start": start, "end": end,
                "previously_reviewed": previously_reviewed, "action": "holdout"}

    def submit_holdout(self, run_id: str, request_key: str, config: RunConfig, proof: dict) -> dict:
        require_backtest_product(config.product)
        effective = config.model_dump(mode="json")
        with bundle_access(self.bundle), self.connection(write=True) as db:
            prior = db.execute("""
                SELECT 1 FROM bt_runs WHERE json_extract(config,'$.strategy_id')=?
                    AND json_extract(config,'$.product')=? AND json_extract(config,'$.start')<=?
                    AND json_extract(config,'$.end')>=? LIMIT 1
                """, (config.strategy_id, config.product, effective["end"], effective["start"])).fetchone()
            holdout = {**proof["holdout"], "prior_run_overlap": prior is not None}
            return self._queue(db, request_key, effective, run_id, selection_proof={**proof, "holdout": holdout})

    @staticmethod
    def _retry(db, request_key, identity, *, selection=None):
        row = db.execute("""
            SELECT run_id, request_digest, source_run_id, submission_identity FROM bt_runs WHERE request_key=?
            """, (request_key,)).fetchone()
        if row is None:
            return None
        if row["request_digest"] == identity:
            return _read_run(db, row["run_id"])
        if selection is not None and row["source_run_id"] is None and row["submission_identity"]:
            # A previously queued selection bound its preflight ID into the request digest.
            previous = json.loads(row["submission_identity"]).get("selection_proof") or {}
            if previous.get("selection") == selection and "preflight_id" in previous:
                legacy = {"source_run_id": None, "selection": selection, "preflight_id": previous["preflight_id"]}
                if row["request_digest"] == digest(legacy):
                    return _read_run(db, row["run_id"])
        raise BacktestError("BACKTEST_REQUEST_KEY_CONFLICT")

    def _submit(self, request_key, config, source_run_id, *, selection_proof=None):
        require_backtest_product(config["product"])
        with bundle_access(self.bundle), self.connection(write=True) as db:
            return self._queue(db, request_key, config, source_run_id, selection_proof=selection_proof)

    def has_active_runs(self) -> bool:
        with self.connection() as db:
            return db.execute(
                "SELECT 1 FROM bt_runs WHERE status IN ('QUEUED','RUNNING','CANCELING') LIMIT 1"
            ).fetchone() is not None

    def _queue(self, db, request_key, config, source_run_id, *, extension_source=None, selection_proof=None):
        request = {"source_run_id": source_run_id}
        selection = None
        if selection_proof is None:
            request["config"] = config
        elif source_run_id is None:
            selection = selection_proof["selection"]
            request["selection"] = selection
        else:
            request.update({key: selection_proof[key] for key in ("selection", "preflight_id")})
        holdout = (selection_proof or {}).get("holdout")
        if holdout and holdout["source_run_id"] == source_run_id:
            request = self._holdout_request(source_run_id, config["start"], config["end"], holdout["previously_reviewed"])
        if extension_source is not None:
            if selection_proof is not None:
                request = self._selected_extension_request(source_run_id, config["end"])
            else:
                request["action"] = "extend"
        identity = digest(request)
        if (previous := self._retry(db, request_key, identity, selection=selection)) is not None:
            return previous
        if config["strategy_id"] in RETIRED_STRATEGIES:
            raise BacktestError("STRATEGY_ARCHIVED")
        if config["strategy_id"] == "bd_luyao" and not (selection_proof or {}).get("rollover"):
            raise BacktestError("PLUS_SIGNAL_SELECTION_REQUIRED")
        incremental = None
        if extension_source is not None:
            checkpoint = self._checkpoint(db, extension_source)
            if checkpoint is None:
                raise BacktestError("BACKTEST_EXTENSION_SOURCE_UNAVAILABLE")
            incremental = {"source_run_id": source_run_id, "through": checkpoint["through"]}
        active = db.execute(
            "SELECT COUNT(*) FROM bt_runs WHERE status IN ('QUEUED','RUNNING','CANCELING')"
        ).fetchone()[0]
        if active >= QUEUE_LIMIT:
            raise BacktestError("BACKTEST_QUEUE_FULL")
        now = _now()
        submitted = self.submission_identity(config) if self.submission_identity is not None else None
        if selection_proof is not None:
            if submitted is not None and any(submitted.get(key) != selection_proof[key]
                                             for key in ("code_sha256", "bundle_signature")):
                raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
            submitted = {**(submitted or {}), "code_sha256": selection_proof["code_sha256"],
                         "bundle_signature": selection_proof["bundle_signature"], "selection_proof": selection_proof}
        row = db.execute("""
            INSERT INTO bt_runs (run_id,request_key,request_digest,source_run_id,created_at,updated_at,
                status,phase,config,submission_identity) VALUES (?,?,?,?,?,?,'QUEUED','QUEUED',?,?) RETURNING *
            """, (uuid4().hex, request_key, identity, source_run_id, now, now, encode(config),
                  encode(submitted) if submitted is not None else None)).fetchone()
        if incremental is not None:
            db.execute("INSERT INTO bt_run_extensions VALUES (?,?)", (row["run_id"], encode(incremental)))
        _record_event(db, row)
        return _read_run(db, row["run_id"])

    def extend(self, run_id: str, end: date, request_key: str, *, extension_plan=None) -> dict:
        with bundle_access(self.bundle), self.connection(write=True) as db:
            source = db.execute("SELECT * FROM bt_runs WHERE run_id=?", (run_id,)).fetchone()
            if source is None:
                raise BacktestError("BACKTEST_RUN_NOT_FOUND")
            config = json.loads(source["config"])
            require_backtest_product(config["product"])
            if config["sample_type"] == "oos":
                raise BacktestError("BACKTEST_HOLDOUT_EXTENSION_UNAVAILABLE")
            if config["strategy_id"] in RETIRED_STRATEGIES:
                raise BacktestError("STRATEGY_ARCHIVED")
            if end <= date.fromisoformat(config["end"]):
                raise BacktestError("BACKTEST_EXTENSION_WINDOW_INVALID")
            submitted = json.loads(source["submission_identity"]) if source["submission_identity"] else {}
            timeline = (submitted.get("selection_proof", {}).get("rollover") or {}).get("checkpoint_policy")
            try:
                effective = RunConfig.model_validate({**config, "end": end}, context={
                    "physical_timeline": timeline == TIMELINE_VERSION,
                }).model_dump(mode="json")
            except ValidationError:
                raise BacktestError("BACKTEST_EXTENSION_WINDOW_INVALID") from None
            if submitted.get("selection_proof") is not None:
                if extension_plan is None or effective != extension_plan[0].model_dump(mode="json"):
                    raise BacktestError("BACKTEST_EXTENSION_SELECTION_CHANGED")
            return self._queue(db, request_key, effective, run_id, extension_source=source,
                               selection_proof=extension_plan[1] if extension_plan is not None else None)

    def rerun(self, run_id: str, request_key: str) -> dict:
        run = self.get(run_id)
        if run is None:
            raise BacktestError("BACKTEST_RUN_NOT_FOUND")
        require_backtest_product(run["config"]["product"])
        if run["config"]["strategy_id"] == "bd_luyao" and run["config"]["sample_type"] == "experiment":
            raise BacktestError("BD_LUYAO_STUDY_READ_ONLY")
        if run["status"] not in ("SUCCEEDED", "FAILED", "CANCELED"):
            raise BacktestError("BACKTEST_RERUN_REQUIRES_TERMINAL")
        if run["incremental"] is not None:
            raise BacktestError("BACKTEST_INCREMENTAL_RERUN_UNAVAILABLE")
        selected = (run["submission_identity"] or {}).get("selection_proof")
        return self._submit(request_key, run["config"], run_id, selection_proof=selected)

    def cancel(self, run_id: str) -> dict:
        with self.connection(write=True) as db:
            row = db.execute("""
                UPDATE bt_runs SET status=CASE status WHEN 'QUEUED' THEN 'CANCELED' ELSE 'CANCELING' END,
                    phase=CASE status WHEN 'QUEUED' THEN 'CANCELED' ELSE 'STOPPING_ENGINE' END, updated_at=?
                WHERE run_id=? AND status IN ('QUEUED','RUNNING') RETURNING *
                """, (_now(), run_id)).fetchone()
            if row is not None:
                _record_event(db, row)
            else:
                row = db.execute("SELECT * FROM bt_runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise BacktestError("BACKTEST_RUN_NOT_FOUND")
            return _read_run(db, run_id)

    def recover(self) -> None:
        """Called under the exclusive worker lock after the previous engine has exited."""
        with self.connection(write=True) as db:
            rows = db.execute("""
                UPDATE bt_runs SET status=CASE status WHEN 'CANCELING' THEN 'CANCELED' ELSE 'FAILED' END,
                    diagnostic='BACKTEST_INTERRUPTED_BEFORE_PUBLICATION', phase='RECOVERY', updated_at=?
                WHERE status IN ('RUNNING','CANCELING') RETURNING *
                """, (_now(),)).fetchall()
            for row in rows:
                _record_event(db, row)

    def claim(self) -> dict | None:
        with self.connection(write=True) as db:
            row = db.execute("""
                UPDATE bt_runs SET status='RUNNING', phase='CHECKING_INPUT', updated_at=?
                WHERE seq=(SELECT MIN(seq) FROM bt_runs WHERE status='QUEUED') RETURNING *
                """, (_now(),)).fetchone()
            if row is not None:
                _record_event(db, row)
            return _read_run(db, row["run_id"]) if row is not None else None

    def admit(self, run_id: str, snapshot: dict) -> bool:
        with self.connection(write=True) as db:
            row = db.execute("""
                UPDATE bt_runs SET snapshot=?,phase='EXECUTING_PLUS',updated_at=?
                WHERE run_id=? AND status='RUNNING' AND snapshot IS NULL RETURNING *
                """, (encode(snapshot), _now(), run_id)).fetchone()
            if row is None:
                return False
            _record_event(db, row)
            return True

    def phase(self, run_id: str, phase: str) -> None:
        with self.connection(write=True) as db:
            row = db.execute("""
                UPDATE bt_runs SET phase=?,updated_at=? WHERE run_id=? AND status='RUNNING' AND phase<>? RETURNING *
                """, (phase, _now(), run_id, phase)).fetchone()
            if row is not None:
                _record_event(db, row)

    def finish_stopped(self, run_id: str, diagnostic: str, *, interruption: dict | None = None) -> None:
        with self.connection(write=True) as db:
            row = db.execute("""
                UPDATE bt_runs SET status=CASE status WHEN 'CANCELING' THEN 'CANCELED' ELSE 'FAILED' END,
                    phase='ENGINE_STOPPED', diagnostic=?, updated_at=?
                WHERE run_id=? AND status IN ('RUNNING','CANCELING') RETURNING *
                """, (diagnostic, _now(), run_id)).fetchone()
            if row is None:
                return
            if (
                row["status"] == "FAILED" and diagnostic == "ROLLOVER_INTERRUPTED"
                and interruption is not None and interruption.get("status") == diagnostic
                and isinstance(contract := interruption.get("contract"), str) and contract
                and row["snapshot"] is not None and json.loads(row["snapshot"]).get("physical_contract") == contract
            ):
                db.execute("INSERT INTO bt_run_interruptions (run_id, evidence) VALUES (?,?)",
                           (run_id, encode(interruption)))
            _record_event(db, row)

    def _checkpoint(self, db, source) -> dict | None:
        if source["status"] != "SUCCEEDED" or json.loads(source["config"])["sample_type"] != "historical":
            return None
        row = db.execute("SELECT * FROM bt_run_checkpoints WHERE run_id=?", (source["run_id"],)).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["checkpoint"])
            if (isinstance(payload, dict) and payload.get("through") == row["through"]
                    and _checkpoint_digest(source, payload) == row["checkpoint_digest"]):
                return payload
        except (TypeError, ValueError):
            return None
        return None

    def extension_source(self, run_id: str) -> dict | None:
        with self.connection() as db:
            row = db.execute("SELECT * FROM bt_runs WHERE run_id=?", (run_id,)).fetchone()
            checkpoint = self._checkpoint(db, row) if row is not None else None
            if checkpoint is None:
                return None
            try:
                result = self._artifact(db, row)
                if digest(result) != row["result_digest"] or checkpoint["through"] != _equity_days(result)[-1]:
                    return None
            except (KeyError, TypeError, ValueError):
                return None
            return {"run": _read_run(db, run_id), "checkpoint": checkpoint, "result": result}

    def _record_incremental_result(self, db, row, result):
        scope_row = db.execute("SELECT incremental FROM bt_run_extensions WHERE run_id=?", (row["run_id"],)).fetchone()
        if scope_row is None:
            return
        scope = json.loads(scope_row["incremental"])
        reported = result["report"].get("incremental")
        try:
            days = _equity_days(result)
            through = scope["through"]
            appended = [day for day in days if day > through]
            prefix = self._rows(db, scope["source_run_id"], "equity")
            if (not isinstance(reported, dict) or through not in days or not appended or not prefix
                    or result["equity"][:len(prefix)] != prefix
                    or not all(reported.get(key) == value for key, value in scope.items())
                    or reported.get("appended_trading_days") != appended
                    or type(reported.get("executed_minutes")) is not int or reported["executed_minutes"] <= 0):
                raise ValueError("invalid extension scope")
            snapshot = json.loads(row["snapshot"])
            if snapshot.get("continuation_policy") == TIMELINE_VERSION:
                source = self._succeeded(db, scope["source_run_id"])
                previous_report = json.loads(source["report"])
                for key in ("native_fills", "native_settlements"):
                    if [item for item in result["report"][key] if item["trading_day"] <= through] != previous_report[key]:
                        raise ValueError("invalid published history prefix")
        except (KeyError, TypeError, ValueError):
            raise BacktestError("BACKTEST_EXTENSION_RESULT_INVALID") from None
        scope.update(appended_trading_days=appended, executed_minutes=reported["executed_minutes"])
        db.execute("UPDATE bt_run_extensions SET incremental=? WHERE run_id=?", (encode(scope), row["run_id"]))

    def publish(self, run_id: str, result: dict, *, checkpoint: dict | None = None) -> bool:
        result_digest = digest(result)
        summary, report = encode(result["summary"]), encode(result["report"])
        with self.connection(write=True) as db:
            row = db.execute("""
                UPDATE bt_runs SET status='SUCCEEDED',phase='PUBLISHED',updated_at=?,result_digest=?,summary=?,report=?
                WHERE run_id=? AND status='RUNNING' AND snapshot IS NOT NULL RETURNING *
                """, (_now(), result_digest, summary, report, run_id)).fetchone()
            if row is None:
                return False
            snapshot = json.loads(row["snapshot"])
            proof = (json.loads(row["submission_identity"]) if row["submission_identity"] else {}).get("selection_proof", {})
            _validate_rollover_publication(json.loads(row["config"]), snapshot, result, proof)
            self._record_incremental_result(db, row, result)
            if checkpoint is not None:
                try:
                    config = json.loads(row["config"])
                    through = _equity_days(result)[-1]
                    if (config["sample_type"] != "historical" or not isinstance(checkpoint, dict)
                            or checkpoint.get("through") != through):
                        raise ValueError("invalid checkpoint scope")
                    checkpoint_data = encode(checkpoint)
                    checkpoint_digest = _checkpoint_digest(row, checkpoint)
                except (KeyError, TypeError, ValueError):
                    raise BacktestError("BACKTEST_EXTENSION_CHECKPOINT_INVALID") from None
                db.execute("INSERT INTO bt_run_checkpoints VALUES (?,?,?,?)",
                           (run_id, through, checkpoint_digest, checkpoint_data))
            for kind in _RESULT_FIELDS:
                db.executemany("INSERT INTO bt_rows VALUES(?,?,?,?,?)", (
                    (run_id, kind, seq, payload.get("trade_id") if kind == "trades" else None, encode(payload))
                    for seq, payload in enumerate(result.get(kind, ()))
                ))
            self._index_native_fills(db, run_id, result_digest, result["report"])
            _record_event(db, row)
        return True

    @staticmethod
    def _index_native_fills(db, run_id, result_digest, report):
        by_contract = defaultdict(list)

        def records():
            for contract, at, identity, fill in _fill_index(report):
                payload_digest = digest(fill)
                by_contract[contract].append((at, identity, payload_digest))
                yield run_id, contract, at, identity, encode(fill), payload_digest

        db.executemany("INSERT INTO bt_native_fills VALUES (?,?,?,?,?,?)", records())
        manifest = {contract: _fill_day_manifest(rows) for contract, rows in by_contract.items()}
        db.execute("INSERT INTO bt_native_fill_index VALUES (?,?,?)", (run_id, result_digest, encode(manifest)))

    def events(self, run_id: str) -> dict:
        with self.connection() as db:
            rows = db.execute("""
                SELECT at,status,phase,diagnostic FROM bt_events WHERE run_id=? ORDER BY seq DESC LIMIT 32
                """, (run_id,)).fetchall()
            if not rows:
                # Runs archived before the event journal still have a persisted last stage.
                current = db.execute("""
                    SELECT updated_at AS at,status,phase,diagnostic FROM bt_runs WHERE run_id=?
                    """, (run_id,)).fetchone()
                if current is None:
                    raise BacktestError("BACKTEST_RUN_NOT_FOUND")
                rows = [current]
            return {"run_id": run_id, "items": [dict(row) for row in reversed(rows)]}

    def _succeeded(self, db, run_id):
        row = db.execute("SELECT * FROM bt_runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise BacktestError("BACKTEST_RUN_NOT_FOUND")
        if row["status"] != "SUCCEEDED":
            raise BacktestError("BACKTEST_RESULT_UNAVAILABLE")
        return row

    def _rows(self, db, run_id, kind, limit=-1, offset=0):
        return [json.loads(row[0]) for row in db.execute("""
            SELECT payload FROM bt_rows WHERE run_id=? AND kind=? ORDER BY seq LIMIT ? OFFSET ?
            """, (run_id, kind, limit, offset))]

    def _artifact(self, db, row):
        return {"summary": json.loads(row["summary"]), "report": json.loads(row["report"]),
                **{kind: self._rows(db, row["run_id"], kind) for kind in _RESULT_FIELDS}}

    def _verified_artifact(self, db, row):
        try:
            artifact = self._artifact(db, row)
            artifact_digest = digest(artifact)
        except (TypeError, ValueError):
            raise BacktestError("BACKTEST_RESULT_DIGEST_MISMATCH") from None
        if artifact_digest != row["result_digest"]:
            raise BacktestError("BACKTEST_RESULT_DIGEST_MISMATCH")
        return artifact

    def page(self, run_id: str, kind: str, offset: int, limit: int) -> dict:
        with self.connection() as db:
            self._succeeded(db, run_id)
            total = db.execute("SELECT COUNT(*) FROM bt_rows WHERE run_id=? AND kind=?", (run_id, kind)).fetchone()[0]
            return {"run_id": run_id, "items": self._rows(db, run_id, kind, limit, offset), "total": total}

    def result(self, run_id: str) -> dict | None:
        with self.connection() as db:
            try:
                row = self._succeeded(db, run_id)
            except BacktestError:
                return None
            return {"summary": json.loads(row["summary"]), "report": json.loads(row["report"]),
                    **{kind: self._rows(db, run_id, kind) for kind in ("trades", "equity")}}

    def report(self, run_id: str) -> dict:
        with self.connection() as db:
            row = self._succeeded(db, run_id)
            return json.loads(row["report"])

    def latest_chart_run(self, product: str, strategy_id: str, signal_frequency: str) -> dict | None:
        """Return the newest completed publication for the exact chart identity."""
        with self.connection() as db:
            rows = db.execute("""
                SELECT run_id, config, snapshot, result_digest,
                    (SELECT at FROM bt_events WHERE run_id=bt_runs.run_id
                     AND status='SUCCEEDED' AND phase='PUBLISHED' ORDER BY seq DESC LIMIT 1) AS completed_at
                FROM bt_runs
                WHERE status='SUCCEEDED' AND phase='PUBLISHED' AND result_digest IS NOT NULL
                    AND snapshot IS NOT NULL AND report IS NOT NULL AND summary IS NOT NULL
                    AND json_extract(config, '$.product')=?
                    AND json_extract(config, '$.strategy_id')=?
                    AND json_extract(config, '$.signal_frequency')=?
                ORDER BY completed_at DESC, run_id DESC
                """, (product, strategy_id, signal_frequency))
            for row in rows:
                try:
                    completed = datetime.fromisoformat(row["completed_at"])
                    config, snapshot = json.loads(row["config"]), json.loads(row["snapshot"])
                    contracts = physical_scope(config, snapshot)
                    since, through = date.fromisoformat(config["start"]), date.fromisoformat(config["end"])
                    if (completed.utcoffset() is None or not _RESULT_DIGEST.fullmatch(row["result_digest"])
                            or since > through or not contracts
                            or not all(_PHYSICAL_CONTRACT.fullmatch(contract)
                                       and contract.rstrip("0123456789").lower() == product for contract in contracts)
                            or not all(snapshot.get(key) for key in ("data_revision", "input_sha256"))):
                        continue
                except (KeyError, TypeError, ValueError):
                    continue
                return {
                    "run_id": row["run_id"], "result_digest": row["result_digest"],
                    "product": product, "strategy_id": strategy_id, "signal_frequency": signal_frequency,
                    "completed_at": completed.astimezone(UTC).isoformat(),
                    "since": since.isoformat(), "through": through.isoformat(), "contracts": list(contracts),
                }
        return None

    def native_fills(self, run_id: str, contract: str, after: datetime, through: datetime,
                     offset: int, limit: int, *, include_product: bool = False,
                     expected_result_digest: str | None = None) -> dict:
        """Read (after, through] by physical contract from an immutable Run."""
        if (not _PHYSICAL_CONTRACT.fullmatch(contract)
                or after.utcoffset() is None or through.utcoffset() is None
                or not timedelta(0) < through - after <= timedelta(days=31)):
            raise BacktestError("BACKTEST_FILL_WINDOW_INVALID")
        start_key, end_key = _fill_time_key(after), _fill_time_key(through)
        with self.connection() as db:
            row = db.execute(
                "SELECT status,config,snapshot,result_digest FROM bt_runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise BacktestError("BACKTEST_RUN_NOT_FOUND")
            if row["status"] != "SUCCEEDED":
                raise BacktestError("BACKTEST_RESULT_UNAVAILABLE")
            if expected_result_digest is not None and row["result_digest"] != expected_result_digest:
                raise BacktestError("BACKTEST_RESULT_DIGEST_MISMATCH")
            config, snapshot = json.loads(row["config"]), json.loads(row["snapshot"])
            try:
                contracts = physical_scope(config, snapshot)
            except (KeyError, TypeError, ValueError):
                raise BacktestError("BACKTEST_FILL_CONTRACT_MISMATCH") from None
            if ((expected_result_digest is not None and not contracts)
                    or contracts is not None and contract not in contracts):
                raise BacktestError("BACKTEST_FILL_CONTRACT_MISMATCH")
            manifest = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='bt_native_fill_index'"
            ).fetchone() and db.execute(
                "SELECT result_digest,manifest FROM bt_native_fill_index WHERE run_id=?", (run_id,)
            ).fetchone()
            artifact, published_fills = None, None
            if manifest:
                if manifest["result_digest"] != row["result_digest"]:
                    raise BacktestError("BACKTEST_NATIVE_FILL_INDEX_INVALID")
                expected = {
                    day: checksum for day, checksum in json.loads(manifest["manifest"]).get(contract, {}).items()
                    if start_key[:10] <= day <= end_key[:10]
                }
                keys = db.execute(
                    "SELECT at,fill_id,payload_digest FROM bt_native_fills WHERE run_id=? AND contract=? AND at>=? AND at<=?",
                    (run_id, contract, start_key[:10], end_key[:10] + "T23:59:59.999999+00:00"),
                )
                if _fill_day_manifest(keys) != expected:
                    raise BacktestError("BACKTEST_NATIVE_FILL_INDEX_INVALID")
                where = "FROM bt_native_fills WHERE run_id=? AND contract=? AND at>? AND at<=?"
                params = (run_id, contract, start_key, end_key)
                total = db.execute("SELECT COUNT(*) " + where, params).fetchone()[0]
                items = [_verified_index_fill(record) for record in db.execute(
                    "SELECT contract,at,fill_id,payload,payload_digest " + where + " ORDER BY at, fill_id LIMIT ? OFFSET ?",
                    (*params, limit, offset),
                )]
            else:
                # Archived Runs predate the index. Integrity-check the original publication.
                artifact = self._verified_artifact(db, self._succeeded(db, run_id))
                published_fills = _contract_fill_index(artifact["report"], contract)
                matches = sorted(
                    (at, identity, fill) for at, identity, fill in published_fills if start_key < at <= end_key
                )
                total = len(matches)
                items = [fill for _, _, fill in matches[offset:offset + limit]]
            if expected_result_digest is not None and any(fill.get("position_effect") in _CLOSE_EFFECTS for fill in items):
                if artifact is None:
                    # The native index verifies fills. The publication digest separately covers net PnL.
                    artifact = self._verified_artifact(db, self._succeeded(db, run_id))
                    published_fills = _contract_fill_index(artifact["report"], contract)
                linked = {identity: fill for _, identity, fill in published_fills}
                if any(linked.get(fill["native_trade_id"]) != fill for fill in items):
                    raise BacktestError("BACKTEST_NATIVE_FILL_INDEX_INVALID")
                trades = (trade for trade in artifact["trades"]
                          if trade.get("contract") == contract and trade.get("status") == "CLOSED")
                items = _closed_trade_pnl(items, trades, linked)
        return {
            "run_id": run_id, "contract": contract, "signal_frequency": config["signal_frequency"],
            "data_revision": snapshot["data_revision"], "input_sha256": snapshot["input_sha256"],
            "result_digest": row["result_digest"], "after": after.isoformat(), "through": through.isoformat(),
            "items": items, "total": total,
            **({"product": config["product"]} if include_product else {}),
            **({"strategy_id": config["strategy_id"]} if expected_result_digest is not None else {}),
        }

    def research_publication(self, run_id: str) -> dict:
        """Read one intact immutable Run and its source identity in the same transaction."""
        with self.connection() as db:
            row = self._succeeded(db, run_id)
            artifact = self._verified_artifact(db, row)
            try:
                snapshot = json.loads(row["snapshot"])
                config = json.loads(row["config"])
            except (TypeError, ValueError):
                raise BacktestError("BACKTEST_RESULT_DIGEST_MISMATCH") from None
            if not isinstance(snapshot, dict) or not isinstance(config, dict):
                raise BacktestError("BACKTEST_RESULT_DIGEST_MISMATCH")
            return {
                **artifact,
                "run_id": run_id,
                "result_digest": row["result_digest"],
                "snapshot": snapshot,
                "config": config,
            }

    def replay(self, run_id: str, trade_id: str) -> dict:
        """Read only the publication's own chart, including when the native bundle changes later."""
        with self.connection() as db:
            row = self._succeeded(db, run_id)
            record = db.execute("""
                SELECT payload FROM bt_rows WHERE run_id=? AND kind='trades' AND identity=?
                """, (run_id, trade_id)).fetchone()
            if record is None:
                raise BacktestError("BACKTEST_TRADE_NOT_FOUND")
            trade = json.loads(record[0])
            config, snapshot = json.loads(row["config"]), json.loads(row["snapshot"])
            report = json.loads(row["report"])
            artifact = self._artifact(db, row)
            intact = digest(artifact) == row["result_digest"]

        contract, frequency, revision = trade["contract"], config["signal_frequency"], snapshot["data_revision"]
        fills, attempts = [], []
        reason = "RUN_CHART_WINDOW_UNAVAILABLE"
        try:
            if not intact:
                raise ValueError("RUN_CHART_EVIDENCE_MISMATCH")
            contracts = physical_scope(config, snapshot)
            if contracts is not None and contract not in contracts:
                raise ValueError("RUN_CHART_EVIDENCE_MISMATCH")
            roles = fill_roles(trade)
            fills = [fill for fill in report.get("native_fills", ()) if fill.get("native_trade_id") in roles
                     and fill.get("contract") == contract]
            signal_ids = {trade[key] for key in ("entry_signal_id", "exit_signal_id") if trade.get(key)}
            signal_ids.update(fill["signal_id"] for fill in fills if fill.get("signal_id"))
            default_contract = None if contracts and len(contracts) > 1 else contract
            attempts = [item for item in report.get("attempts", ()) if item.get("signal_id") in signal_ids
                        and item.get("contract", default_contract) == contract]
            series, events = scoped_chart(artifact["bars"], artifact["markers"], contract, config, snapshot)
            bars, markers = chart_window(series, events, trade, fills, roles, frequency)
        except (KeyError, TypeError, ValueError):
            bars, markers = [], []
            reason = "RUN_CHART_EVIDENCE_MISMATCH"

        return {"run_id": run_id, "trade": trade, "contract": contract, "frequency": frequency,
                "revision": revision, "input_sha256": snapshot.get("input_sha256"),
                "available": bool(bars), "reason": None if bars else reason, "bars": bars, "markers": markers,
                "native_fills": fills, "attempts": attempts}


@contextmanager
def _read_publication(path: Path):
    with _sqlite_connection(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=2) as db:
        db.execute("PRAGMA query_only=ON")
        yield db


def read_published_runs(path: Path, day: date, contract: str) -> list[tuple[str, str]]:
    """List successful publications for one physical contract and trading day."""
    from .rollover_identity import product_policy

    key = day.isoformat()
    with _read_publication(path) as db:
        return db.execute("""
            SELECT run_id, json_extract(config, '$.strategy_id')
            FROM bt_runs WHERE status='SUCCEEDED'
                AND json_extract(config, '$.start')<=? AND json_extract(config, '$.end')>=?
                AND CASE WHEN json_type(snapshot, '$.contract_segments') IS NULL
                         THEN upper(json_extract(config, '$.contract'))=?
                         ELSE json_extract(snapshot, '$.rollover_policy')=? AND EXISTS (
                             SELECT 1 FROM json_each(snapshot, '$.contract_segments')
                             WHERE json_extract(value, '$.contract')=?
                                 AND json_extract(value, '$.start')<=? AND json_extract(value, '$.end')>=?
                         ) END
            ORDER BY seq DESC LIMIT 100
        """, (key, key, contract, product_policy(contract[:-4].lower()), contract, key, key)).fetchall()


def read_published_trades(path: Path, run_id: str, day: date, trade_id: str | None, *,
                          contract: str | None = None) -> list[dict]:
    """Read completed native result rows without opening a writer or starting a worker."""
    with _read_publication(path) as db:
        rows = db.execute("""
            SELECT trades.payload
            FROM bt_runs runs
            JOIN bt_rows trades ON trades.run_id=runs.run_id AND trades.kind='trades'
            JOIN json_each(runs.report, '$.native_fills') fills
                ON json_extract(fills.value, '$.native_trade_id')=
                COALESCE(json_extract(trades.payload, '$.native_entry_id'), trades.identity)
                AND (json_extract(fills.value, '$.contract') IS NULL
                     OR json_extract(fills.value, '$.contract')=COALESCE(json_extract(trades.payload, '$.contract'),
                                                                         json_extract(runs.config, '$.contract')))
            WHERE runs.run_id=? AND runs.status='SUCCEEDED'
                AND json_extract(fills.value, '$.trading_day')=?
                AND (? IS NULL OR COALESCE(json_extract(trades.payload, '$.contract'),
                                           json_extract(runs.config, '$.contract'))=?)
                AND (? IS NULL OR trades.identity=?)
            ORDER BY trades.seq LIMIT 201
        """, (run_id, day.isoformat(), contract, contract, trade_id, trade_id)).fetchall()
        return [json.loads(row[0]) for row in rows]

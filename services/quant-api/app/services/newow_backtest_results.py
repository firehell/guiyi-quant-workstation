"""Read-only access to retained Newow experiment results."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
import json
import re

from sqlalchemy import Date, Numeric, column, create_engine, func, select, table, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.pool import NullPool

from app.db.url import normalize_database_url


_DATABASES = {"guiyi_newow_backtest", "guiyi_newow_backtest_test"}


_DIGEST = re.compile(r"[0-9a-f]{64}")


_MONEY = Numeric(28, 8)


_EQUITY_FIELDS = ("equity", "cash", "margin", "fees", "unrealized_pnl", "drawdown")


_TRADE_FIELDS = ("physical_contract", "side", "position_effect", "quantity")


_TRADE_AMOUNTS = ("price", "fee", "commission", "tax", "gross_pnl", "net_pnl")


_SERIES = table(
    "newow_backtest_series",
    *(column(name) for name in (
        "id", "product", "strategy", "frequency", "research_profile_id",
        "generation", "published_run_id", "last_attempt_id",
    )),
)


_RUNS = table(
    "newow_backtest_runs",
    *(column(name) for name in (
        "run_id", "series_id", "generation", "eligible", "status", "error_code",
        "result_digest", "started_at", "finished_at",
    )),
    column("as_of_trading_day", Date),
    column("manifest", JSONB),
    column("summary", JSONB),
)


_TRADES = table(
    "newow_backtest_trades",
    column("run_id"), column("seq"),
    *(column(name) for name in _TRADE_FIELDS),
    *(column(name, _MONEY) for name in _TRADE_AMOUNTS),
    column("detail", JSONB),
)


_EQUITY = table(
    "newow_backtest_equity",
    column("run_id"), column("seq"), column("trading_day", Date),
    *(column(name, _MONEY) for name in _EQUITY_FIELDS),
    column("detail", JSONB),
)


class ResultStoreError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class SeriesKey:
    product: str
    strategy: str
    frequency: str
    research_profile_id: str

    def __post_init__(self) -> None:
        if (
            not re.fullmatch(r"[a-z]{1,12}", self.product)
            or self.strategy not in {"trend", "oscillation", "dual_fusion"}
            or self.frequency not in {"5m", "15m", "30m", "60m", "1d", "1w"}
            or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", self.research_profile_id)
        ):
            raise ResultStoreError("BACKTEST_SERIES_INVALID")

    @property
    def is_trial(self) -> bool:
        return self.research_profile_id == f"{self.strategy}_{self.frequency}_rqalpha_trial_v1"


def _json_default(value: object) -> str:
    if isinstance(value, Decimal) and value.is_finite():
        return format(value, "f")
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("BACKTEST_VALUE_INVALID")


def _json(value: object) -> str:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False,
            default=_json_default,
        )
    except (TypeError, ValueError, OverflowError):
        raise ResultStoreError("BACKTEST_VALUE_INVALID") from None


def _encode_cursor(run_id: str, kind: str, seq: int) -> str:
    return base64.urlsafe_b64encode(f"1:{kind}:{run_id}:{seq}".encode()).decode().rstrip("=")


def _decode_cursor(value: str | None, run_id: str, kind: str) -> int:
    if value is None:
        return -1
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,140}", value):
        raise ResultStoreError("BACKTEST_CURSOR_INVALID")
    try:
        version, resource, run, seq_text = base64.b64decode(
            value + "=" * (-len(value) % 4), altchars=b"-_", validate=True,
        ).decode().split(":")
        seq = int(seq_text)
        if (
            (version, resource, run) != ("1", kind, run_id)
            or not 0 <= seq <= 2**31 - 1
            or value != _encode_cursor(run_id, kind, seq)
        ):
            raise ValueError
        return seq
    except ValueError:
        raise ResultStoreError("BACKTEST_CURSOR_INVALID") from None


def _attempt(row: Mapping[str, object] | None) -> dict | None:
    if row is None:
        return None
    return {
        key: _json_default(row[key]) if isinstance(row[key], date) else row[key]
        for key in ("run_id", "generation", "status", "error_code", "as_of_trading_day",
                    "started_at", "finished_at")
    }


class ResultStore:
    """Published P3/P4 results from the isolated historical database."""

    def __init__(self, dsn: str) -> None:
        try:
            url = make_url(normalize_database_url(dsn))
            if (
                url.drivername != "postgresql+psycopg" or url.query
                or url.host not in {"127.0.0.1", "::1", "localhost"}
                or not url.port or url.port == 5432 or not url.username
                or url.database not in _DATABASES
            ):
                raise ArgumentError
            self._engine = create_engine(
                url, poolclass=NullPool, hide_parameters=True,
                connect_args={
                    "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
                    "connect_timeout": 3,
                    "options": "-c statement_timeout=10000",
                },
            )
        except (ArgumentError, ValueError, TypeError):
            raise ResultStoreError("BACKTEST_DATABASE_UNAVAILABLE") from None
        self._database = url.database


    def close(self) -> None:
        self._engine.dispose()


    def _verify_database(self, conn: Connection) -> None:
        if conn.execute(select(func.current_database())).scalar_one() != self._database:
            raise ResultStoreError("BACKTEST_DATABASE_UNAVAILABLE")


    def _reader(self) -> Connection:
        return self._engine.connect().execution_options(
            isolation_level="REPEATABLE READ", postgresql_readonly=True,
        )

    def verify_release_reader(self) -> None:
        """Prove the archive schema and a reader role before the API port is handed over."""
        code = "WORKSTATION_NEWOW_ARCHIVE_READER_UNPROVEN"
        try:
            with self._reader() as conn:
                self._verify_database(conn)
                if (self._database != "guiyi_newow_backtest"
                        or conn.execute(text("SHOW transaction_read_only")).scalar_one() != "on"):
                    raise ResultStoreError(code)
                for relation in (_SERIES, _RUNS, _TRADES, _EQUITY):
                    readable, writable, column_writable = conn.execute(select(
                        func.has_table_privilege(relation.name, "SELECT"),
                        func.has_table_privilege(relation.name, "INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER"),
                        func.has_any_column_privilege(relation.name, "INSERT,UPDATE"),
                    )).one()
                    if not readable or writable or column_writable:
                        raise ResultStoreError(code)
                    conn.execute(select(relation).limit(0))
        except SQLAlchemyError:
            raise ResultStoreError(code) from None


    @staticmethod
    def _get_run(conn: Connection, run_id: str | None) -> Mapping | None:
        if run_id is None:
            return None
        return conn.execute(select(_RUNS).where(_RUNS.c.run_id == run_id)).mappings().one_or_none()


    def latest(self, key: SeriesKey) -> dict:
        where = [getattr(_SERIES.c, name) == value for name, value in asdict(key).items()]
        try:
            with self._reader() as conn:
                self._verify_database(conn)
                series = conn.execute(select(_SERIES).where(*where)).mappings().one_or_none()
                if series is None:
                    return {"result": None, "last_attempt": None}
                published = self._get_run(conn, series["published_run_id"])
                result = self._published(published) if published is not None else None
                return {"result": result, "last_attempt": _attempt(self._get_run(conn, series["last_attempt_id"]))}
        except SQLAlchemyError:
            raise ResultStoreError("BACKTEST_DATABASE_UNAVAILABLE") from None


    @staticmethod
    def _published(run: Mapping) -> dict:
        if run["status"] != "SUCCEEDED":
            raise ResultStoreError("BACKTEST_RUN_NOT_FOUND")
        return {
            "run_id": run["run_id"],
            "as_of_trading_day": run["as_of_trading_day"].isoformat(),
            "finished_at": run["finished_at"].isoformat(),
            "qualification": "QUALIFIED" if run["eligible"] else "TRIAL",
            "manifest": run["manifest"],
            "summary": run["summary"],
        }

    def by_run(self, run_id: str) -> dict:
        if not _DIGEST.fullmatch(run_id):
            raise ResultStoreError("BACKTEST_RUN_NOT_FOUND")
        try:
            with self._reader() as conn:
                self._verify_database(conn)
                run = self._get_run(conn, run_id)
                if run is None:
                    raise ResultStoreError("BACKTEST_RUN_NOT_FOUND")
                return {"result": self._published(run), "last_attempt": None}
        except SQLAlchemyError:
            raise ResultStoreError("BACKTEST_DATABASE_UNAVAILABLE") from None

    def page(self, run_id: str, kind: str, limit: int = 50, cursor: str | None = None) -> dict:
        if not _DIGEST.fullmatch(run_id):
            raise ResultStoreError("BACKTEST_RUN_NOT_FOUND")
        if kind not in {"trades", "equity"} or not 1 <= limit <= 200:
            raise ResultStoreError("BACKTEST_PAGE_INVALID")
        seq = _decode_cursor(cursor, run_id, kind)
        child = _TRADES if kind == "trades" else _EQUITY
        try:
            with self._reader() as conn:
                self._verify_database(conn)
                run = self._get_run(conn, run_id)
                if run is None or run["status"] != "SUCCEEDED":
                    raise ResultStoreError("BACKTEST_RUN_NOT_FOUND")
                rows = conn.execute(select(child).where(
                    child.c.run_id == run_id, child.c.seq > seq,
                ).order_by(child.c.seq).limit(limit + 1)).mappings().all()
        except SQLAlchemyError:
            raise ResultStoreError("BACKTEST_DATABASE_UNAVAILABLE") from None
        items = [
            json.loads(_json(row["detail"] | {
                name: value for name, value in row.items() if name not in {"run_id", "detail"}
            }))
            for row in rows[:limit]
        ]
        next_cursor = _encode_cursor(run_id, kind, rows[limit - 1]["seq"]) if len(rows) > limit else None
        return {"run_id": run_id, "items": items, "next_cursor": next_cursor}

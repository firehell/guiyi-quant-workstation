"""Account-isolated PostgreSQL persistence and read-only workstation queries."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from datetime import UTC, date, datetime, timedelta
import re

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.simulation_center.config import ACCOUNT_ALIAS, ObserverConfig, native_account_key
from app.simulation_center.readback import ReadbackError

SOURCE = "SIMNOW_CTP"
MAX_READ_AGE = timedelta(seconds=120)


def connect(dsn: str):
    return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=3,
                           options="-c statement_timeout=4000 -c lock_timeout=1500")


def register_account(conn, alias: str, native_key: str) -> None:
    """Bind an existing SimNow identity without starting an observer or changing its state."""
    if not re.fullmatch(ACCOUNT_ALIAS, alias) or not re.fullmatch(r"[0-9a-f]{64}", native_key):
        raise ReadbackError("ACCOUNT_BINDING_INVALID")
    with conn.transaction():
        conn.execute(
            """INSERT INTO guiyi_simulation.accounts (alias, native_key, status)
               VALUES (%s, %s, 'REGISTERED') ON CONFLICT DO NOTHING""", (alias, native_key))
        account = conn.execute("SELECT native_key FROM guiyi_simulation.accounts WHERE alias = %s",
                               (alias,)).fetchone()
        if account is None or account["native_key"] != native_key:
            raise ReadbackError("ACCOUNT_BINDING_CONFLICT")


def _local_database(dsn):
    local = {"localhost", "127.0.0.1", "::1"}
    settings = conninfo_to_dict(dsn)
    if settings.get("host") not in local or settings.get("hostaddr", settings["host"]) not in local:
        raise ReadbackError("SIMULATION_DATABASE_NOT_LOCAL")
    return settings


def preflight_writer(dsn: str, reader_dsn: str, config: ObserverConfig, *, pilot=False):
    """Check an existing registration and least-privilege local writer without claiming it."""
    writer_settings = _local_database(dsn)
    reader_settings = _local_database(reader_dsn)
    endpoint = ("host", "hostaddr", "port", "dbname")
    if (tuple(writer_settings.get(key) for key in endpoint) != tuple(reader_settings.get(key) for key in endpoint)
            or not writer_settings.get("dbname")):
        raise ReadbackError("SIMULATION_READER_WRITER_TARGET_MISMATCH")
    identity_sql = """SELECT current_database() AS database, inet_server_addr() AS server,
                      inet_server_port() AS port, current_user AS role"""
    with connect(reader_dsn) as reader:
        reader.read_only = True
        reader_identity = reader.execute(identity_sql).fetchone()
        tables = ["accounts", "readbacks", "fills"]
        if pilot:
            tables.append("pilot_evidence")
        for table in tables:
            columns = {"accounts": ("alias", "deployment", "status", "status_at", "last_readback_failure"),
                       "readbacks": ("alias", "observed_at", "facts"),
                       "fills": ("alias", "native_id", "occurred_at", "facts"),
                       "pilot_evidence": ("alias", "kind", "identity", "observed_at", "facts")}[table]
            qualified = f"guiyi_simulation.{table}"
            allowed = reader.execute("""SELECT bool_and(COALESCE(has_column_privilege(%s, attribute.attnum, 'SELECT'), false)) AS readable,
                NOT (has_any_column_privilege(%s, 'INSERT, UPDATE') OR
                     has_table_privilege(%s, 'DELETE, TRUNCATE, TRIGGER')) AS readonly
                FROM unnest(%s::text[]) AS name LEFT JOIN pg_attribute attribute
                  ON attribute.attrelid = %s::regclass AND attribute.attname = name
                  AND attribute.attnum > 0 AND NOT attribute.attisdropped""",
                (qualified, qualified, qualified, list(columns), qualified)).fetchone()
            if not allowed or not allowed["readable"] or not allowed["readonly"]:
                raise ReadbackError("SIMULATION_READER_GRANTS_UNPROVEN")
    with connect(dsn) as conn:
        conn.read_only = True
        writer_identity = conn.execute(identity_sql).fetchone()
        if (not reader_identity or not writer_identity or reader_identity["role"] == writer_identity["role"]
                or any(reader_identity[key] != writer_identity[key] for key in ("database", "server", "port"))):
            raise ReadbackError("SIMULATION_READER_WRITER_TARGET_MISMATCH")
        role = conn.execute("""SELECT rolname, rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication
                              OR rolbypassrls AS privileged FROM pg_roles WHERE rolname = current_user""").fetchone()
        if not role or role["privileged"]:
            raise ReadbackError("SIMULATION_WRITER_ROLE_UNPROVEN")
        permissions = {
            "accounts": ({"SELECT"}, {"INSERT", "UPDATE", "DELETE", "TRUNCATE", "TRIGGER"}),
            "readbacks": ({"SELECT", "INSERT"}, {"UPDATE", "DELETE", "TRUNCATE", "TRIGGER"}),
            "fills": ({"SELECT", "INSERT"}, {"UPDATE", "DELETE", "TRUNCATE", "TRIGGER"}),
        }
        if pilot:
            permissions["pilot_evidence"] = permissions["fills"]
        for table, (required, forbidden) in permissions.items():
            privileges = conn.execute("""SELECT perm, has_table_privilege(%s, perm) AS allowed
                                         FROM unnest(%s::text[]) AS perm""",
                                      (f"guiyi_simulation.{table}", list(required | forbidden))).fetchall()
            if {item["perm"] for item in privileges if item["allowed"]} != required:
                raise ReadbackError("SIMULATION_WRITER_GRANTS_UNPROVEN")
        account_columns = conn.execute("""SELECT attname,
            has_column_privilege(attrelid, attnum, 'UPDATE') AS can_update,
            has_column_privilege(attrelid, attnum, 'INSERT') AS can_insert
            FROM pg_attribute WHERE attrelid = 'guiyi_simulation.accounts'::regclass
              AND attnum > 0 AND NOT attisdropped""").fetchall()
        if ({item["attname"] for item in account_columns if item["can_update"]} != {"status", "status_at", "last_readback_failure"}
                or any(item["can_insert"] for item in account_columns)
                or any(conn.execute("SELECT has_any_column_privilege(%s, 'UPDATE') AS allowed",
                                    (f"guiyi_simulation.{table}",)).fetchone()["allowed"]
                       for table in tables[1:])):
            raise ReadbackError("SIMULATION_WRITER_GRANTS_UNPROVEN")
        account = conn.execute("SELECT native_key FROM guiyi_simulation.accounts WHERE alias = %s",
                               (config.alias,)).fetchone()
        if account is None or account["native_key"] != native_account_key(config.user):
            raise ReadbackError("ACCOUNT_BINDING_CONFLICT")


class Writer:
    def __init__(self, connection, alias: str):
        self.connection = connection
        self.alias = alias

    @classmethod
    @contextmanager
    def claim(cls, dsn: str, config: ObserverConfig, *, registered_only: bool = False) -> Iterator["Writer"]:
        native_key = native_account_key(config.user)
        with connect(dsn) as conn:
            with conn.transaction():
                locked = conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS locked",
                                      ("guiyi_simulation:" + native_key,)).fetchone()
                if not locked["locked"]:
                    raise ReadbackError("ACCOUNT_ALREADY_OWNED")
                if registered_only:
                    updated = conn.execute("""UPDATE guiyi_simulation.accounts SET status = 'CONNECTING',
                        status_at = clock_timestamp() WHERE alias = %s AND native_key = %s""",
                        (config.alias, native_key))
                    if updated.rowcount != 1:
                        raise ReadbackError("ACCOUNT_BINDING_CONFLICT")
                else:
                    register_account(conn, config.alias, native_key)
                    deployment = asdict(config.deployment) if config.deployment else None
                    conn.execute("""UPDATE guiyi_simulation.accounts SET deployment = %s, status = 'CONNECTING',
                                    status_at = clock_timestamp() WHERE alias = %s""",
                                 (Jsonb(deployment), config.alias))
            yield cls(conn, config.alias)

    def status(self, status: str):
        with self.connection.transaction():
            self.connection.execute(
                """UPDATE guiyi_simulation.accounts SET status = %s, status_at = clock_timestamp()
                   WHERE alias = %s""", (status, self.alias))

    def failed_readback(self, failure: dict):
        with self.connection.transaction():
            self.connection.execute(
                """UPDATE guiyi_simulation.accounts SET status = 'READBACK_FAILED',
                   status_at = clock_timestamp(), last_readback_failure = %s WHERE alias = %s""",
                (Jsonb(failure), self.alias))

    def publish(self, *snapshots: dict):
        """Persist one round or a verified pair with their immutable fills atomically."""
        with self.connection.transaction():
            for snapshot in snapshots:
                self._persist(snapshot)
            self.status("OBSERVING")

    def _persist(self, snapshot: dict):
        with self.connection.transaction():
            previous = self.connection.execute(
                """SELECT facts FROM guiyi_simulation.readbacks WHERE alias = %s
                   ORDER BY observed_at DESC LIMIT 1""", (self.alias,)).fetchone()
            if previous:
                check_order_prefix(previous["facts"], snapshot)
            self.connection.execute(
                """INSERT INTO guiyi_simulation.fills (alias, native_id, occurred_at, facts)
                   SELECT %s, item->>'id', (item->>'occurred_at')::timestamptz, item
                   FROM jsonb_array_elements(%s) AS item
                   ON CONFLICT DO NOTHING""", (self.alias, Jsonb(snapshot["fills"])))
            day_prefix = snapshot["trading_day"] + ":"
            recorded = self.connection.execute(
                """SELECT native_id, facts FROM guiyi_simulation.fills
                   WHERE alias = %s AND native_id >= %s AND native_id < %s""",
                (self.alias, day_prefix, snapshot["trading_day"] + ";")).fetchall()
            if {row["native_id"]: row["facts"] for row in recorded} != {
                fill["id"]: fill for fill in snapshot["fills"]
            }:
                raise ReadbackError("RETAINED_FILL_CONFLICT")
            self.connection.execute(
                """INSERT INTO guiyi_simulation.readbacks (alias, observed_at, facts)
                   VALUES (%s, %s, %s)""",
                (self.alias, datetime.fromisoformat(snapshot["observed_at"]), Jsonb(snapshot)))


def check_order_prefix(previous: dict, current: dict):
    if (current["trading_day"] < previous["trading_day"]
            or datetime.fromisoformat(current["observed_at"]) <= datetime.fromisoformat(previous["observed_at"])):
        raise ReadbackError("READBACK_REGRESSION")
    if previous["trading_day"] != current["trading_day"]:
        return
    current_orders = {order["id"]: order for order in current["orders"]}
    for old in previous["orders"]:
        new = current_orders.get(old["id"])
        if (not new or new["filled"] < old["filled"]
                or old["system_id"] and new["system_id"] != old["system_id"]
                or any(new[field] != old[field] for field in ("contract", "direction", "offset", "quantity", "price"))
                or old["status"] in {"0", "2", "4", "5"} and new != old):
            raise ReadbackError("RETAINED_ORDER_REGRESSION")


def _has_pilot(conn):
    return conn.execute(
        "SELECT to_regclass('guiyi_simulation.pilot_evidence') IS NOT NULL AS present"
    ).fetchone()["present"]


def _annotate(conn, alias, kind, records):
    if not records:
        return
    traces = conn.execute(
        """SELECT identity, facts FROM guiyi_simulation.pilot_evidence
           WHERE alias=%s AND kind=%s AND identity=ANY(%s)""",
        (alias, kind, [row["id"] for row in records]),
    ).fetchall()
    by_id = {row["identity"]: row["facts"] for row in traces}
    for row in records:
        trace = by_id.get(row["id"])
        if (trace and trace["contract"] == row["contract"]
                and trace["order_id"] == (row["id"] if kind == "order" else row["order_id"])):
            row["attribution"] = trace


def _shared_accounts(conn, accounts, now):
    states = conn.execute(
        """SELECT DISTINCT ON (alias) alias, facts, observed_at
           FROM guiyi_simulation.pilot_evidence WHERE kind='checkpoint'
           ORDER BY alias, observed_at DESC"""
    ).fetchall()
    by_alias = {row["alias"]: row for row in states}
    for account in accounts:
        state = by_alias.get(account["alias"])
        if not state or account["deployment"]:
            continue
        status = account["status"]
        current = state["observed_at"] == account["observed_at"]
        if status == "OBSERVING":
            status = "RUNNING" if current and timedelta(0) <= now - state["observed_at"] <= MAX_READ_AGE else (
                "STALE" if current else "OBSERVING")
        account["pilot"] = {**state["facts"], "status": status, "current": current}


def _verified_wait(conn, account, now):
    # Keep the execution writer independent of the workstation's market DB.
    from sqlalchemy.exc import SQLAlchemyError

    from app.db.readonly import readonly_transaction
    from app.db.session import SessionLocal
    from app.market_data.market_phase import MarketPhaseResolver

    pilot = account.get("pilot") or {}
    observed = account["observed_at"]
    minute = (pilot.get("evaluations") or {}).get("subing_portfolio_16") or {}
    if (not pilot.get("current") or not observed or not minute.get("reconciled")
            or not re.fullmatch(r"JM[0-9]{4}", pilot.get("contract") or "")
            or not observed <= account["status_at"] <= now):
        return False
    try:
        closed = datetime.fromisoformat(minute["at"])
        failure = account.get("last_readback_failure")
        if (not closed <= observed or datetime.fromisoformat(pilot["observed_at"]) != observed
                or (failure and not failure.get("recovered_at")
                    and datetime.fromisoformat(failure["failed_at"]) >= observed)):
            return False
        row = conn.execute(
            """SELECT facts->>'trading_day' AS day FROM guiyi_simulation.readbacks
               WHERE alias=%s AND observed_at=%s""", (account["alias"], observed)
        ).fetchone()
        if not row:
            return False
        with SessionLocal() as session, readonly_transaction(session, timeout_seconds=1):
            # Resolve the minute ending at close, not a new interval at that endpoint.
            phase = MarketPhaseResolver(session).resolve("jm", closed - timedelta(microseconds=1))
            return (phase.trading_day == date.fromisoformat(row["day"])
                    and phase.current_session is not None and phase.current_session.end == closed
                    and phase.next_session_start is not None and now < phase.next_session_start)
    except (KeyError, TypeError, ValueError, OverflowError, OSError, SQLAlchemyError):
        return False


def _accounts(conn, now):
    diagnostic = conn.execute("""SELECT EXISTS (
        SELECT 1 FROM pg_attribute WHERE attrelid = 'guiyi_simulation.accounts'::regclass
        AND attname = 'last_readback_failure' AND attnum > 0 AND NOT attisdropped
    ) AS present""").fetchone()
    failure = sql.SQL("a.last_readback_failure" if diagnostic["present"] else "NULL::jsonb")
    rows = conn.execute(
        sql.SQL("""SELECT a.alias, a.deployment, a.status, a.status_at,
                  {} AS last_readback_failure,
                  (SELECT max(observed_at) FROM guiyi_simulation.readbacks r WHERE r.alias = a.alias) AS observed_at
           FROM guiyi_simulation.accounts a ORDER BY a.alias LIMIT 128""").format(failure)
    ).fetchall()
    return [
        {**row, "status": "STALE" if row["status"] not in {"REGISTERED", "MANUAL_REQUIRED", "WAITING_SESSION"}
         and now - row["status_at"] > MAX_READ_AGE
         else row["status"]}
        for row in rows
    ]


def read_workstation(dsn: str, alias: str | None, before: str | None, *,
                     now: datetime | None = None, days: int | None = None):
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        now = now or datetime.now(UTC)
        accounts = _accounts(conn, now)
        pilot = _has_pilot(conn)
        if pilot:
            _shared_accounts(conn, accounts, now)
        for account in accounts:
            if account["status"] == "WAITING_SESSION" and not _verified_wait(conn, account, now):
                account["status"] = "STALE"
                if "pilot" in account:
                    account["pilot"]["status"] = "STALE"
        if alias is not None and not any(account["alias"] == alias for account in accounts):
            raise LookupError("SIMULATION_ACCOUNT_NOT_FOUND")
        selected = alias if alias is not None else (accounts[0]["alias"] if accounts else None)
        result = {"source": SOURCE, "status": "AVAILABLE", "accounts": accounts, "selected": selected,
                  "readback": None, "equity": [], "fills": [], "next_fill": None}
        if days is not None:
            result["daily_equity"] = []
        if selected is None:
            return result
        latest = conn.execute(
            """SELECT facts FROM guiyi_simulation.readbacks WHERE alias = %s
               ORDER BY observed_at DESC LIMIT 1""", (selected,)).fetchone()
        result["readback"] = {key: value for key, value in latest["facts"].items() if key != "fills"} if latest else None
        result["equity"] = conn.execute(
            """SELECT observed_at, facts->'account'->>'equity' AS equity
               FROM guiyi_simulation.readbacks WHERE alias = %s ORDER BY observed_at DESC LIMIT 120""",
            (selected,)).fetchall()[::-1]
        if days is not None and before is None:
            if latest:
                try:
                    floating = sum((Decimal(row["pnl"]) for row in latest["facts"]["positions"]), Decimal(0))
                    result["floating"] = format(floating, "f") if floating.is_finite() else None
                except (KeyError, TypeError, InvalidOperation):
                    result["floating"] = None
            result["daily_equity"] = conn.execute("""
                SELECT DISTINCT ON (facts->>'trading_day')
                    facts->>'trading_day' AS trading_day, observed_at,
                    facts->'account'->>'equity' AS equity,
                    facts->'account'->>'deposits' AS deposits,
                    facts->'account'->>'withdrawals' AS withdrawals
                FROM guiyi_simulation.readbacks
                WHERE alias = %s AND facts->>'trading_day' IS NOT NULL
                    AND facts->'account'->>'equity' IS NOT NULL
                ORDER BY facts->>'trading_day' DESC, observed_at DESC
                LIMIT %s
            """, (selected, days)).fetchall()[::-1]
        if before is None:
            fills = conn.execute(
                """SELECT native_id, facts FROM guiyi_simulation.fills WHERE alias = %s
                   ORDER BY occurred_at DESC, native_id DESC LIMIT 101""", (selected,)).fetchall()
        else:
            fills = conn.execute(
                """SELECT native_id, facts FROM guiyi_simulation.fills
                   WHERE alias = %s AND (occurred_at, native_id) <
                       (SELECT occurred_at, native_id FROM guiyi_simulation.fills WHERE alias = %s AND native_id = %s)
                   ORDER BY occurred_at DESC, native_id DESC LIMIT 101""", (selected, selected, before)).fetchall()
        result["fills"] = [row["facts"] for row in fills[:100]]
        if pilot:
            _annotate(conn, selected, "fill", result["fills"])
            if result["readback"]:
                _annotate(conn, selected, "order", result["readback"]["orders"])
        result["next_fill"] = fills[99]["native_id"] if len(fills) > 100 else None
        return result


def read_committed_fills(dsn: str, trading_day: str, alias: str | None, native_id: str | None):
    """Read the day's registered evidence, with an exact lookup independent of UI pagination."""
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        accounts = [account["alias"] for account in _accounts(conn, datetime.now(UTC))]
        if alias is None:
            return accounts, None, []
        if alias not in accounts:
            raise LookupError("SIMULATION_ACCOUNT_NOT_FOUND")
        sampled = conn.execute("""
            SELECT 1 FROM guiyi_simulation.readbacks
            WHERE alias=%s AND facts->>'trading_day'=%s LIMIT 1
        """, (alias, trading_day)).fetchone()
        fills = conn.execute("""
            SELECT facts FROM guiyi_simulation.fills
            WHERE alias=%s AND native_id >= %s AND native_id < %s
                AND (%s::text IS NULL OR native_id=%s)
            ORDER BY occurred_at, native_id LIMIT 201
        """, (alias, trading_day + ":", trading_day + ";", native_id, native_id)).fetchall()
        records = [fill["facts"] for fill in fills]
        if _has_pilot(conn):
            _annotate(conn, alias, "fill", records)
        return accounts, sampled is not None, records


def read_sample(dsn: str, alias: str, observed_at: datetime):
    """Only expose facts from the requested committed native query round."""
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        row = conn.execute("""
            SELECT facts FROM guiyi_simulation.readbacks WHERE alias=%s AND observed_at=%s
        """, (alias, observed_at)).fetchone()
    if row is None:
        raise LookupError("SIMULATION_SAMPLE_NOT_FOUND")
    return _verified_sample(alias, observed_at, row["facts"])


def read_fill_sample(dsn: str, alias: str, native_id: str):
    """Resolve an archived fill to the first retained complete round containing it."""
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        row = conn.execute("""
            SELECT sample.observed_at, sample.facts
            FROM guiyi_simulation.fills AS fill
            JOIN guiyi_simulation.readbacks AS sample ON sample.alias = fill.alias
            WHERE fill.alias = %s AND fill.native_id = %s
              AND sample.facts->>'trading_day' = %s
              AND EXISTS (SELECT 1 FROM jsonb_array_elements(sample.facts->'fills') AS captured(value)
                          WHERE captured.value = fill.facts)
            ORDER BY sample.observed_at LIMIT 1
        """, (alias, native_id, native_id.split(":", 1)[0])).fetchone()
    if row is None:
        raise LookupError("SIMULATION_SAMPLE_NOT_FOUND")
    return _verified_sample(alias, row["observed_at"], row["facts"])


def _verified_sample(alias: str, observed_at: datetime, sample: dict):
    if (datetime.fromisoformat(sample["observed_at"]) != observed_at
            or not isinstance(sample.get("account"), dict) or "equity" not in sample["account"]
            or not all(isinstance(sample.get(k), list) for k in ("orders", "fills", "positions"))
            or type(sample.get("generation")) is not int):
        raise ReadbackError("SIMULATION_SAMPLE_UNVERIFIED")
    orders = {row["id"]: row for row in sample["orders"]}
    fill_ids = set()
    quantities = Counter()
    for fill in sample["fills"]:
        order = orders.get(fill["order_id"])
        if (order is None or fill["id"] in fill_ids or type(fill["quantity"]) is not int
                or fill["quantity"] <= 0 or any(order[k] != fill[k] for k in ("contract", "direction", "offset"))):
            raise ReadbackError("SIMULATION_FILL_LINK_UNVERIFIED")
        fill_ids.add(fill["id"])
        quantities[order["id"]] += fill["quantity"]
    if len(orders) != len(sample["orders"]) or any(o["filled"] != quantities[o["id"]] for o in orders.values()):
        raise ReadbackError("SIMULATION_FILL_LINK_UNVERIFIED")
    return {"source": SOURCE, "alias": alias, "sample": sample}


def read_execution_days(dsn: str, start: str, end: str, alias: str | None):
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        accounts = [account["alias"] for account in _accounts(conn, datetime.now(UTC))]
        if alias not in accounts:
            return accounts, {}
        days = {row["day"]: [] for row in conn.execute("""
            SELECT DISTINCT facts->>'trading_day' AS day FROM guiyi_simulation.readbacks
            WHERE alias=%s AND facts->>'trading_day' BETWEEN %s AND %s
        """, (alias, start, end))}
        for row in conn.execute("""
            SELECT substring(native_id, 1, 10) AS day, facts FROM guiyi_simulation.fills
            WHERE alias=%s AND native_id >= %s AND native_id < %s
        """, (alias, start + ":", end + ";")):
            if row["day"] in days:
                days[row["day"]].append(row["facts"])
        if start == end and start in days and _has_pilot(conn):
            _annotate(conn, alias, "fill", days[start])
        return accounts, days

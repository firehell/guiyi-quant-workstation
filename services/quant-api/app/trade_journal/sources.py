"""Project individually owned evidence onto the journal's read interface."""

from datetime import date, datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sqlite3
from stat import S_ISREG

import psycopg
from fastapi import HTTPException, Request
from pydantic import TypeAdapter
from sqlalchemy.exc import SQLAlchemyError

from app.api import subing_portfolio
from app.backtest_center.store import read_published_runs, read_published_trades, retired_run_ids
from app.backtest_center.worker import Settings
from app.simulation_center import htdy_paper
from app.simulation_center.store import read_committed_fills, read_execution_days
from guiyi_quant.htdy_account_execution.store import LocalStore
from guiyi_quant.htdy_account_execution.tq_types import TqKqFill
from guiyi_quant.tq_simulation.gateway import instant_ns
from guiyi_quant.tq_simulation.manual_reconcile import validate_snapshot

from .contracts import Contract, PAPER_SOURCES, SourceKey
from .store import JournalError

_LIMIT = 200
_ACCOUNT = re.compile(r"^[0-9a-f]{64}$")
_PHYSICAL = TypeAdapter(Contract)
_SOURCE_ERRORS = (OSError, RuntimeError, ValueError, TypeError, ArithmeticError, LookupError,
                  AttributeError, SQLAlchemyError, psycopg.Error, sqlite3.Error, HTTPException)


def _amount(value):
    if value is None:
        return None
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError("JOURNAL_NATIVE_AMOUNT_INVALID")
    return str(amount)


def _direction(side: str, opening: bool):
    if side in ("BUY", "LONG"):
        return "LONG" if opening else "SHORT"
    if side in ("SELL", "SHORT"):
        return "SHORT" if opening else "LONG"
    raise ValueError("JOURNAL_NATIVE_SIDE_INVALID")


def _row(native_id, contract, occurred_at, direction, action, *, price=None, fee=None, quantity=None, **details):
    if not isinstance(contract, str) or not contract or not isinstance(native_id, str) or not native_id:
        raise ValueError("JOURNAL_NATIVE_IDENTITY_INVALID")
    at = occurred_at if isinstance(occurred_at, datetime) else datetime.fromisoformat(occurred_at)
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("JOURNAL_NATIVE_TIME_INVALID")
    return {"native_id": native_id, "contract": contract.upper(), "occurred_at": at.isoformat(),
            "direction": direction, "action": action, "price": _amount(price), "fee": _amount(fee),
            "quantity": quantity, **details}


def _result(scope, rows=(), *, status=None, scopes=(), scope_labels=None):
    return {"scope": scope, "scopes": list(scopes), "status": status or ("AVAILABLE" if rows else "VERIFIED_EMPTY"),
            "scope_labels": scope_labels or {}, "items": list(rows[:_LIMIT]), "has_more": len(rows) > _LIMIT}


def _simnow_row(fill):
    return _row(fill["id"], fill["contract"], fill["occurred_at"],
                _direction(fill["direction"], fill["offset"] == "OPEN"), fill["offset"],
                price=fill["price"], fee=fill.get("fee"), quantity=fill["quantity"],
                **({"attribution": fill["attribution"]} if "attribution" in fill else {}))


def _simnow(day, scope, native_id):
    dsn = os.getenv("GUIYI_SIMULATION_READER_DSN")
    if not dsn:
        return _result(scope, status="NOT_CONFIGURED")
    scopes, sampled, rows = read_committed_fills(dsn, day.isoformat(), scope, native_id)
    if scope is None:
        return _result(scope, status="SCOPE_REQUIRED" if scopes else "NO_EVIDENCE", scopes=scopes)
    if not sampled:
        return _result(scope, status="NO_EVIDENCE", scopes=scopes)
    return _result(scope, [_simnow_row(fill) for fill in rows], scopes=scopes)


def _paper_row(source, day, fill):
    contract = _PHYSICAL.validate_python(fill["contract"])
    if fill["trading_day"] != day:
        raise ValueError("JOURNAL_FILL_DAY_MISMATCH")
    if source == "HTDY_LOCAL_PAPER":
        sequence, signed = fill["sequence"], fill["signed_quantity"]
        if type(sequence) is not int or sequence <= 0 or type(signed) is not int or not signed:
            raise ValueError("JOURNAL_FILL_INVALID")
        action = {"open": "OPEN", "close": "CLOSE", "close_today": "CLOSETODAY"}[fill["effect"]]
        direction = _direction("BUY" if signed > 0 else "SELL", action == "OPEN")
        details = dict(signal=fill.get("signal"), role=fill.get("role"),
                       commission=_amount(fill["commission"]), execution_cost=_amount(fill["execution_cost"]))
        native_id, quantity = str(sequence), abs(signed)
    else:
        native_id, quantity = fill["fill_id"], fill["quantity"]
        direction, action = fill["side"], fill["action"]
        details = dict(decision_id=fill.get("decision_id"))
    if (direction not in ("LONG", "SHORT") or type(quantity) is not int or quantity <= 0
            or not isinstance(native_id, str) or native_id.strip() != native_id or len(native_id) > 256):
        raise ValueError("JOURNAL_FILL_INVALID")
    return _row(native_id, contract, fill["fill_at"], direction, action,
                price=fill["price"], fee=fill["fee"], quantity=quantity, trading_day=day,
                gross_realized=_amount(fill.get("gross_realized")), **details)


def account_days(source, start, end, scope, *, calendar=False):
    """One bounded owner read per Run. Only observed trading days can be empty."""
    try:
        if source in PAPER_SOURCES:
            owner = htdy_paper if source == "HTDY_LOCAL_PAPER" else subing_portfolio
            actual, days = owner.read_execution_days(start, end, scope)
            if not actual or (scope is not None and actual != scope):
                return scope, [], {}, "NO_EVIDENCE"
            scope, scopes = actual, [actual]
        else:
            dsn = os.getenv("GUIYI_SIMULATION_READER_DSN")
            if not dsn:
                return scope, [], {}, "NOT_CONFIGURED"
            scopes, days = read_execution_days(dsn, start, end, scope)
            if scope not in scopes:
                return scope, scopes, {}, "SCOPE_REQUIRED" if scopes else "NO_EVIDENCE"
        if not calendar:
            days = {day: [_simnow_row(row) if source == "SIMNOW" else _paper_row(source, day, row)
                          for row in rows] for day, rows in days.items()}
        return scope, scopes, days, "AVAILABLE" if days else "NO_EVIDENCE"
    except _SOURCE_ERRORS as exc:
        return scope, [], {}, "NO_EVIDENCE" if type(exc) is LookupError else "UNAVAILABLE"


def _paper(source, day, scope, native_id, contract):
    if contract is None:
        return _result(scope, status="CONTRACT_REQUIRED")
    key = day.isoformat()
    if source == "HTDY_LOCAL_PAPER":
        scope, scopes, days, status = account_days(source, key, key, scope)
        if key not in days:
            return _result(scope, scopes=scopes, status=status)
        return _result(scope, [item for item in days[key] if item["contract"] == contract
                               and (native_id is None or native_id == item["native_id"])], scopes=scopes)
    scope, sampled, rows = subing_portfolio.read_committed_fills(day, contract, scope, native_id)
    if not sampled:
        return _result(scope, status="NO_EVIDENCE")
    return _result(scope, [_paper_row(source, key, fill) for fill in rows])


def _backtest_path(request):
    attached = getattr(request.app.state, "backtest_store", None)
    return attached.path if attached is not None else Settings.local().path


def hidden_comparisons(request, run_ids):
    if not run_ids:
        return set()
    try:
        return retired_run_ids(_backtest_path(request), run_ids)
    except (OSError, sqlite3.Error):
        return run_ids


def _backtest(request, day, scope, native_id, contract):
    path = _backtest_path(request)
    if not path.is_file():
        return _result(scope, status="NOT_CONFIGURED")
    if scope is None:
        if contract is None:
            return _result(scope, status="CONTRACT_REQUIRED")
        labels = dict(read_published_runs(path, day, contract))
        return _result(scope, status="SCOPE_REQUIRED" if labels else "NO_EVIDENCE", scopes=labels, scope_labels=labels)
    rows = read_published_trades(path, scope, day, native_id, contract=contract)
    return _result(scope, [
        _row(trade["trade_id"], trade["contract"], trade["entry_at"], trade["direction"], trade["status"],
             price=trade["entry_price"], fee=trade.get("fees"), quantity=trade["quantity"],
             exit_price=_amount(trade.get("exit_price")), net_pnl=_amount(trade.get("net_pnl")))
        for trade in rows
    ], status=None if rows else "NO_EVIDENCE")


def _tq_archive(day, scope, native_id):
    configured = os.getenv("GUIYI_TRADE_JOURNAL_TQKQ_ARCHIVE")
    if not configured:
        return _result(scope, status="NOT_CONFIGURED")
    root = Path(configured)
    account_path, dispatch_path = root / "account.sqlite", root / "dispatch.sqlite"
    for path in (account_path, dispatch_path):
        info = path.lstat()
        if (path.resolve(strict=True) != path or not S_ISREG(info.st_mode)
                or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077):
            raise ValueError("TQ_PRIVATE_JOURNAL_REQUIRED")
        with path.open("rb") as stream:
            header = stream.read(20)
        if header[:16] != b"SQLite format 3\x00" or header[18:20] != b"\x01\x01":
            raise ValueError("TQ_JOURNAL_MODE_UNSUPPORTED")
    state = LocalStore.inspect_tip(account_path)
    if not _ACCOUNT.fullmatch(state.account_id) or (scope is not None and state.account_id != scope):
        return _result(scope, status="NO_EVIDENCE")
    db = sqlite3.connect(dispatch_path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)
    try:
        db.execute("PRAGMA query_only=ON")
        if db.execute("SELECT account,profile FROM identity").fetchall() != [(state.account_id, "TQKQ:htdy_tqkq_v1")]:
            raise ValueError("TQ_JOURNAL_IDENTITY_MISMATCH")
        snapshots = {}
        for (payload,) in db.execute("""
            SELECT payload FROM events WHERE kind='snapshot'
                AND json_extract(payload, '$.trading_day') IN (?, ?)
        """, (day.isoformat(), day.strftime("%Y%m%d"))):
            snapshot = json.loads(payload)
            validate_snapshot(snapshot)
            if snapshot["account_id"] != state.account_id:
                raise ValueError("TQ_ACCOUNT_IDENTITY_MISMATCH")
            snapshots[snapshot["snapshot_id"]] = {trade["trade_id"]: trade for trade in snapshot["trades"]}
    finally:
        db.close()
    orders = {order.order_id: order for order in state.orders}
    rows = []
    for fill in state.fills:
        if (not isinstance(fill, TqKqFill) or fill.trade_id in state.unresolved_fill_ids
                or native_id is not None and native_id != fill.trade_id):
            continue
        trade = snapshots.get(fill.snapshot_sha256, {}).get(fill.native_trade_id)
        order = orders.get(fill.order_id)
        if (trade is None or order is None or trade["order_id"] != fill.native_order_id
                or instant_ns(trade["trade_date_time"]) != fill.filled_at or trade["direction"] != order.side
                or (trade["offset"] != order.offset and not (
                    order.offset == "CLOSE" and trade["offset"] == "CLOSETODAY"
                    and trade["exchange_id"] in {"SHFE", "INE"}
                ))
                or Decimal(str(trade["price"])) != fill.price):
            continue
        rows.append(_row(fill.trade_id, fill.contract, fill.filled_at, _direction(order.side, order.offset == "OPEN"),
                         trade["offset"], price=fill.price, fee=fill.fee, quantity=fill.quantity))
    return _result(state.account_id, rows, status=None if rows else "NO_EVIDENCE")


def read_evidence(request: Request, source: str, day: date, scope: str | None, *,
                  contract: str | None = None, native_id: str | None = None):
    try:
        if source == "SIMNOW":
            return _simnow(day, scope, native_id)
        if source in PAPER_SOURCES:
            return _paper(source, day, scope, native_id, contract)
        if source == "TQKQ_HISTORY":
            return _tq_archive(day, scope, native_id)
        if source == "NEWOW_REFERENCE":
            return _result(scope, status="REFERENCE_STRATEGY_RETIRED")
        return _backtest(request, day, scope, native_id, contract)
    except _SOURCE_ERRORS as exc:
        return _result(scope, status="NO_EVIDENCE" if type(exc) is LookupError else "UNAVAILABLE")


def resolve(request: Request, key: SourceKey, contract: str):
    result = read_evidence(request, key.source, key.trading_day, key.scope, contract=contract, native_id=key.native_id)
    rows = [row for row in result["items"] if row["native_id"] == key.native_id]
    if len(rows) != 1 or result["scope"] != key.scope:
        status = result["status"]
        raise JournalError("JOURNAL_SOURCE_" + status if status in {"UNAVAILABLE", "NOT_CONFIGURED"}
                           else "JOURNAL_EVIDENCE_NOT_FOUND", 503 if status == "UNAVAILABLE" else 404)
    return rows[0]

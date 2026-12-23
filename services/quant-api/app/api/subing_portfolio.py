"""Read committed portfolio snapshots without running the model in HTTP requests."""

import hashlib
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.research_result_files import read_result_file, safe_result_root
from app.private_settings import read_private_settings_content
from app.subing_model.store import ModelStore, events, runs
from app.subing_portfolio_paths import ACTIVE_PORTFOLIO, HEARTBEAT, HISTORY, DB_PATH
from app.subing_portfolio_journal import KIND, LEGACY_KIND
from guiyi_quant.subing_one_lot import EXPANDED_PORTFOLIO_PRODUCTS, PORTFOLIO_PRODUCTS, portfolio_policy

router = APIRouter(prefix="/api/v1/subing-portfolio", tags=["subing-portfolio"])


def read_registration(path):
    if not path.exists() and not path.is_symlink():
        return None
    return json.loads(read_private_settings_content(path))


def verified_scope(policy):
    products = tuple(policy.get("products", PORTFOLIO_PRODUCTS))
    if policy != portfolio_policy(products):
        raise ValueError("PORTFOLIO_POLICY_INVALID")
    return products


def project(result, *, products, status, display_products=None, **metadata):
    day = result.get("daily", {}).get(metadata.get("trading_day"))
    day_net = str(Decimal(day["equity"]) - Decimal(day["day_start"])) if day else None
    charts = metadata.pop("charts", {})
    gap = metadata.get("observation_gap")
    gaps = metadata.get("observation_gaps") or ([gap] if gap else [])
    if gaps:
        result = dict(result, daily=dict(result.get("daily", {})))
    for gap in gaps:
        if gap["day"] in result["daily"]:
            result["daily"][gap["day"]] = dict(result["daily"][gap["day"]], equity=None, incomplete=True)
        if result.get("valuation_unproven"):
            result.update(equity=None, margin=None)
            day_net = None
        if gap["day"] == metadata.get("trading_day"):
            day_net = None
            if "simulation" in metadata:
                metadata["simulation"]["realized"] = None
        if "simulation" in metadata:
            for point in metadata["simulation"]["daily_equity"]:
                if point["trading_day"] == gap["day"]:
                    point["equity"] = None
    if "simulation" in metadata:
        keys = ("cash", "equity", "margin", "policy", "pending_exit_contracts", "valuation_unproven")
        account = {key: result[key] for key in keys if key in result}
        if account.get("valuation_unproven"):
            account.update(equity=None, margin=None)
            day_net = None
        return dict(**metadata, status=status, day_net=day_net, products=[], account=account, auto_order=False)
    accounts = result["accounts"]
    by_product = {}
    rows = []
    fields = ("contract", "valuation_at", "status", "summary", "open_layers", "pending",
              "latest_decision", "decision_state")
    for product in EXPANDED_PORTFOLIO_PRODUCTS if display_products is None else display_products:
        contracts = [
            {**{key: row.get(key) for key in fields},
             **{key: row.get(key, [])[-100:] for key in ("fills", "decisions_with_actions")}}
            for contract, row in accounts.items() if contract[:-4].lower() == product
        ]
        contracts.sort(key=lambda row: (row.get("valuation_at") or "", row["contract"]), reverse=True)
        rows.append(dict(product=product, enabled=product in products, accounts=contracts))
        if contracts:
            contract = contracts[0]["contract"]
            by_product[product] = charts.get(contract, [])
    return dict(
        **metadata,
        status=status,
        charts=by_product,
        day_net=day_net,
        products=rows,
        account={key: value for key, value in result.items() if key not in ("accounts", "risk_records")},
        auto_order=False,
    )


def _run_fills(accounts, daily, *, run_id, products, display=False):
    """Verify identities across the entire Run before filtering a day or truncating a display."""
    if any(not isinstance(day, str) or date.fromisoformat(day).isoformat() != day or row is None
           for day, row in daily.items()):
        raise ValueError("PORTFOLIO_DAY_INVALID")
    seen, rows = set(), []
    for contract, account in accounts.items():
        if (not re.fullmatch(r"[A-Z]{1,3}[0-9]{2}(?:0[1-9]|1[0-2])", contract)
                or products is not None and contract[:-4].lower() not in products
                or account.get("contract", contract) != contract
                or run_id is not None and account.get("run_id", f"{run_id}:{contract}") != f"{run_id}:{contract}"):
            raise ValueError("PORTFOLIO_ACCOUNT_MISMATCH")
        fills = account.get("fills", ()) if display else account["fills"]
        for fill in fills:
            native_id = fill.get("fill_id")
            if fill.get("contract", contract) != contract:
                raise ValueError("PORTFOLIO_FILL_CONTRACT_MISMATCH")
            # A historical row without an identifier is display-only. It cannot
            # be looked up, linked or counted as a journal assignment.
            if display and native_id in (None, ""):
                rows.append(fill)
                continue
            if ("contract" not in fill or fill.get("trading_day") not in daily
                    or not isinstance(native_id, str) or not 1 <= len(native_id) <= 256
                    or native_id.strip() != native_id or native_id in seen):
                raise ValueError("PORTFOLIO_FILL_IDENTITY_INVALID")
            seen.add(native_id)
            rows.append(fill)
    return rows


def simulation_projection(result, days, trading_day, *, run_id=None, products=None):
    """Read-only view of the current committed Paper projection."""
    positions, intents = [], []
    accounts = result["accounts"]
    fills = _run_fills(accounts, result.get("daily", {}), run_id=run_id, products=products, display=True)
    unproven = set(result.get("valuation_unproven", ()))
    for contract, account in accounts.items():
        layers = account.get("open_layers", ())
        if layers:
            sides = {layer.get("side") for layer in layers}
            direction = next(iter(sides)) if len(sides) == 1 else None
            average = None
            if direction is not None:
                try:
                    prices = [Decimal(layer["price"]) for layer in layers]
                    if all(price.is_finite() for price in prices):
                        average = format(sum(prices, Decimal(0)) / len(prices), "f")
                except (KeyError, TypeError, InvalidOperation):
                    pass
            layer_days = [layer.get("trading_day") for layer in layers]
            dated = trading_day is not None and all(day and day <= trading_day for day in layer_days)
            positions.append({
                "contract": contract, "direction": direction, "quantity": len(layers),
                "average": average,
                "today": layer_days.count(trading_day) if dated else None,
                "yesterday": sum(day < trading_day for day in layer_days) if dated else None,
                "mark": None if contract in unproven else account.get("valuation_price"),
                "floating": None if contract in unproven else account.get("unrealized"),
                "valuation_at": account.get("valuation_at"),
            })
        pending = account.get("pending")
        if pending:
            intents.append({"contract": contract, **{key: pending.get(key) for key in ("kind", "side", "at", "cancel_requested")}})
    day_fills = [fill for fill in fills if trading_day is not None and fill.get("trading_day") == trading_day]
    fills.sort(key=lambda row: datetime.fromisoformat(row["fill_at"]), reverse=True)
    days_available = sorted(result.get("daily", {}).items())[-days:]
    risk = result.get("risk_records", [])[-50:][::-1]
    realized = None
    if trading_day in result.get("daily", {}) and all(
        row.get("gross_realized") is not None and row.get("fee") is not None for row in day_fills
    ):
        realized = format(sum((Decimal(row["gross_realized"]) - Decimal(row["fee"])
                               for row in day_fills), Decimal(0)), "f")
    return {
        "positions": positions, "intents": intents,
        "fills": [{key: row.get(key) for key in
                   ("contract", "fill_id", "decision_id", "decision_at", "reasons", "fill_at", "trading_day",
                    "action", "side", "order_side", "price", "quantity", "fee")}
                  for row in fills[:100]],
        "daily_equity": [
            {"trading_day": day, "equity": row.get("equity") if day == trading_day and not unproven else None}
            for day, row in days_available
        ],
        "risk_records": [{key: row.get(key) for key in ("at", "contract", "reason")} for row in risk],
        "realized": realized,
        "floating": None if unproven or result.get("equity") is None or result.get("cash") is None
                    else str(Decimal(result["equity"]) - Decimal(result["cash"])),
    }


@router.get("/status")
def status(simulation_days: Literal["5", "20"] | None = None):
    if simulation_days is None:
        return read_status()
    return read_status(include_charts=False, simulation_days=int(simulation_days))


def read_status(*, include_charts=True, simulation_days=None):
    """Project the existing committed state, optionally omitting the chart payload."""
    store = None
    try:
        active = read_registration(ACTIVE_PORTFOLIO)
        if active is None:
            heartbeat = read_registration(HEARTBEAT) or {}
            if heartbeat.get("status") == "SCOPE_HANDOFF_PENDING":
                return project({"accounts": {}}, products=(), status="SCOPE_HANDOFF_PENDING",
                    worker_code=heartbeat.get("code"), run_id=heartbeat.get("run_id"))
            if heartbeat.get("run_id") is None and heartbeat.get("at"):
                seen_at = datetime.fromisoformat(heartbeat["at"])
                fresh = 0 <= (datetime.now(UTC) - seen_at).total_seconds() < 90
                return project({"accounts": {}}, products=(),
                    status=heartbeat["status"] if fresh else "STALE_OR_STOPPED",
                    worker_status=heartbeat["status"], worker_code=heartbeat.get("code"), worker_at=seen_at,
                    missing_observations=heartbeat.get("missing", []) if fresh else [],
                    next_open=heartbeat.get("next_open") if fresh else None, run_id=None)
            return project({"accounts": {}}, products=(), status="NOT_STARTED", worker_code=None, run_id=None)
        run_id = active["run_id"]
        store = ModelStore(read_private_settings_content(DB_PATH).decode())
        with Session(store.engine, autoflush=False) as session, readonly_transaction(
            session, timeout_seconds=5
        ) as connection:
            row = connection.execute(
                select(runs.c.identity, runs.c.sequence, runs.c.state, events.c.payload)
                .select_from(runs.outerjoin(events, (runs.c.run_id == events.c.run_id) &
                                           (runs.c.sequence == events.c.sequence)))
                .where(runs.c.run_id == run_id)
            ).one()
        identity, sequence, state, last = row
        if identity["kind"] not in (KIND, LEGACY_KIND) or state["kind"] != identity["kind"] or state["sequence"] != sequence:
            raise ValueError("PORTFOLIO_SNAPSHOT_INVALID")
        products = verified_scope(identity["policy"])
        if state["result"]["policy"] != identity["policy"]:
            raise ValueError("PORTFOLIO_SNAPSHOT_POLICY_MISMATCH")
        handoff_pending = products != EXPANDED_PORTFOLIO_PRODUCTS
        if not handoff_pending and state["result"].get("auto_order") is not False:
            raise ValueError("PORTFOLIO_ACTIVE_SCOPE_UNVERIFIED")
        if simulation_days is None:
            _run_fills(state["result"]["accounts"], state["result"].get("daily", {}),
                       run_id=run_id, products=products, display=True)
        heartbeat = read_registration(HEARTBEAT) or {}
        same_run = heartbeat.get("run_id") == run_id
        worker_at = datetime.fromisoformat(heartbeat["at"]) if same_run and heartbeat.get("at") else None
        fresh = worker_at is not None and 0 <= (datetime.now(UTC) - worker_at).total_seconds() < 30
        return project(
            state["result"], products=() if handoff_pending else products, display_products=products,
            status="SCOPE_HANDOFF_PENDING" if handoff_pending else heartbeat["status"] if fresh else "STALE_OR_STOPPED",
            run_id=run_id, sequence=sequence,
            observed_at=last.get("last_observed_at", last["observed_at"]) if last else None,
            observation_gap=state.get("night_gap") or state.get("observation_gap"),
            observation_gaps=[state[k] for k in ("observation_gap", "night_gap") if state.get(k)],
            predecessor=identity.get("predecessor"),
            trading_day=last["day"] if last else None,
            worker_at=worker_at, worker_status=heartbeat.get("status") if same_run else None,
            worker_code=("PORTFOLIO_SCOPE_HANDOFF_PENDING" if handoff_pending
                         else heartbeat.get("code") if same_run else None),
            missing_observations=heartbeat.get("missing", []) if fresh and not handoff_pending else [],
            charts=state.get("charts", {}) if include_charts else {},
            **({"simulation": simulation_projection(state["result"], simulation_days, last["day"] if last else None,
                                                     run_id=run_id, products=products)}
               if simulation_days is not None else {}),
        )
    except Exception:
        raise HTTPException(503, detail={"code": "PORTFOLIO_STATUS_UNAVAILABLE"}) from None
    finally:
        if store:
            store.engine.dispose()


@router.get("/history")
def history(index: int | None = Query(default=None, ge=0)):
    try:
        entry = read_registration(HISTORY)
        if entry is None:
            return project({"accounts": {}}, products=(), status="NOT_REGISTERED", run_id=None)
        path = Path(entry["path"])
        safe_result_root(path.parent)
        raw = read_result_file(path)
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError("PORTFOLIO_HISTORY_HASH_MISMATCH")
        asset = json.loads(raw)
        result = asset["result"]
        products = verified_scope(result["policy"])
        timeline = asset.get("timeline", [])
        if index is not None and index >= len(timeline):
            raise HTTPException(404, detail={"code": "PORTFOLIO_CURSOR_UNAVAILABLE"})
        position = (len(timeline) - 1 if index is None else index) if timeline else None
        charts = {}
        metadata = {}
        if position is not None:
            frame = timeline[position]
            at = datetime.fromisoformat(frame["at"])
            daily = frame["daily"]
            accounts = {}
            for mark in frame["accounts"].values():
                contract = mark["contract"]
                try:
                    final = result["accounts"][contract]
                except KeyError:
                    continue
                accounts[contract] = dict(
                    contract=contract, valuation_at=frame["at"],
                    status="OPEN" if mark["quantity"] else "PENDING" if mark["pending"] else "COMPLETED",
                    summary={"open_quantity": mark["quantity"]},
                    open_layers=mark["layers"], pending=mark["pending"],
                    latest_decision=mark["decision"],
                    decision_state={"initial_stop": mark["stop"], "profit_target": mark["target"]},
                    **{key: [r for r in final[key] if datetime.fromisoformat(r[field]) <= at][-100:]
                       for key, field in (("decisions_with_actions", "at"), ("fills", "fill_at"))},
                )
            result = {**result, "accounts": accounts, "equity": daily["equity"],
                      "margin": daily["margin"], "daily": {frame["day"]: daily},
                      "pending_exit_contracts": frame["pending_exit_contracts"],
                      "valuation_unproven": frame["valuation_unproven"]}
            # Final cash is not known at the playback cursor.
            result.pop("cash", None)
            for points in asset.get("charts", {}).values():
                for point in points:
                    if datetime.fromisoformat(point["at"]) <= at:
                        charts.setdefault(point["contract"], []).append(point)
            charts = {contract: points[-128:] for contract, points in charts.items()}
            metadata = dict(index=position, length=len(timeline), observed_at=frame["at"], trading_day=frame["day"])
        return project(
            result, products=products, display_products=products, status="HISTORICAL_RESULT", run_id=entry["sha256"],
            window=asset["requested"], coverage=asset["coverage"], charts=charts, **metadata,
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, detail={"code": "PORTFOLIO_HISTORY_UNAVAILABLE"}) from None


def _read_committed_execution(run_id):
    current = run_id is None
    if current:
        active = read_registration(ACTIVE_PORTFOLIO)
        if active is None:
            return None, None
        run_id = active["run_id"]
        if not isinstance(run_id, str) or not run_id or run_id.strip() != run_id:
            raise ValueError("PORTFOLIO_REGISTRATION_INVALID")
    store = ModelStore(read_private_settings_content(DB_PATH).decode())
    try:
        result = runs.c.state["result"]
        with Session(store.engine, autoflush=False) as session, readonly_transaction(
            session, timeout_seconds=5
        ) as connection:
            row = connection.execute(
                select(runs.c.identity, runs.c.sequence, runs.c.state["kind"], runs.c.state["sequence"],
                       result["policy"], result["auto_order"], result["daily"], result["accounts"])
                .where(runs.c.run_id == run_id)
            ).one_or_none()
        if row is None:
            raise LookupError("PORTFOLIO_RUN_NOT_FOUND")
        identity, sequence, kind, state_sequence, policy, auto_order, daily, accounts = row
        if (identity["kind"] not in (KIND, LEGACY_KIND) or kind != identity["kind"]
                or sequence != state_sequence or policy != identity["policy"]):
            raise ValueError("PORTFOLIO_SNAPSHOT_INVALID")
        products = verified_scope(policy)
        # An explicit retained Run remains auditable during a scope handoff.
        if current and (products != EXPANDED_PORTFOLIO_PRODUCTS or auto_order is not False):
            raise ValueError("PORTFOLIO_ACTIVE_SCOPE_UNVERIFIED")
        if auto_order is not None and auto_order is not False:
            raise ValueError("PORTFOLIO_SNAPSHOT_INVALID")
        return run_id, (daily, _run_fills(accounts, daily, run_id=run_id, products=products))
    finally:
        store.engine.dispose()


def read_committed_fills(trading_day, contract: str, run_id: str | None, native_id: str | None):
    """Resolve one physical leg only after proving the Run-wide assignment key."""
    key = trading_day.isoformat()
    scope, days = read_execution_days(key, key, run_id)
    return scope, key in days, [fill for fill in days.get(key, ()) if fill["contract"] == contract
                               and (native_id is None or fill["fill_id"] == native_id)]


def read_execution_days(start, end, run_id):
    scope, values = _read_committed_execution(run_id)
    if values is None:
        return scope, {}
    daily, fills = values
    days = {day: [] for day in daily if start <= day <= end}
    for fill in fills:
        if fill["trading_day"] in days:
            days[fill["trading_day"]].append(fill)
    return scope, days


@router.get("/runs/{run_id}/commits/{sequence}")
def portfolio_commit(run_id: str, sequence: int):
    """Read one immutable event and, when still retained, its matching projection."""
    from app.services.simulation_evidence import verify_journal

    if len(run_id) > 100 or not 1 <= sequence <= 2147483647:
        raise HTTPException(422, detail={"code": "PORTFOLIO_COMMIT_INVALID"})
    store = None
    try:
        store = ModelStore(read_private_settings_content(DB_PATH).decode())
        with Session(store.engine) as session, readonly_transaction(session, timeout_seconds=5) as connection:
            row = connection.execute(select(
                runs.c.identity, runs.c.sequence.label("tail_sequence"), runs.c.tail_hash,
                events.c.event_id, events.c.input_hash, events.c.event_hash, events.c.previous_hash, events.c.payload,
            ).select_from(runs.join(events, runs.c.run_id == events.c.run_id))
                .where(runs.c.run_id == run_id, events.c.sequence == sequence)).mappings().one_or_none()
            if row is None or row["identity"]["kind"] not in (KIND, LEGACY_KIND):
                raise HTTPException(404, detail={"code": "PORTFOLIO_COMMIT_NOT_FOUND"})
            verified_scope(row["identity"]["policy"])
            payload = row["payload"]
            journal = connection.execute(
                select(events).where(events.c.run_id == run_id).order_by(events.c.sequence)
                .execution_options(yield_per=64)
            ).mappings()
            verify_journal(run_id, journal, row["tail_sequence"], row["tail_hash"])
            if row["event_id"] != payload["event_id"]:
                raise ValueError("PORTFOLIO_EVENT_INVALID")
            account = None
            if row["tail_sequence"] == sequence:
                state = connection.scalar(select(runs.c.state).where(runs.c.run_id == run_id,
                                                                      runs.c.sequence == sequence))
                if (row["tail_hash"] != row["event_hash"] or state["sequence"] != sequence
                        or state["kind"] != row["identity"]["kind"]
                        or state["result"]["policy"] != row["identity"]["policy"]):
                    raise ValueError("PORTFOLIO_SNAPSHOT_INVALID")
                account = {key: state["result"].get(key) for key in ("cash", "equity", "margin", "valuation_unproven")}
        return dict(source="SUBING_PORTFOLIO_JOURNAL", run_id=run_id, sequence=sequence,
                    trading_day=payload["day"], observed_at=payload["observed_at"], event_id=row["event_id"],
                    event_hash=row["event_hash"], policy=row["identity"]["policy"]["version"], account=account)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, detail={"code": "PORTFOLIO_COMMIT_UNVERIFIED"}) from None
    finally:
        if store:
            store.engine.dispose()

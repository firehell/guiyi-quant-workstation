"""Read-only simulation views over the existing local HTDY forward accounts."""

from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
import json

from app.runtime_handover import runtime_directory
from guiyi_quant.htdy_paper import CAPITAL, FOUR, SHARED_LIMITS, frequencies, product, require
from guiyi_quant.htdy_paper.execution import LEGACY
from guiyi_quant.htdy_paper.journal import journal
from guiyi_quant.htdy_paper.local import _restore
from guiyi_quant.htdy_paper.session import ROLL_EVIDENCE

from .htdy_forward_store import GROUPS, books, identity, minute_account, open_db, safe_file, stamp, summary

PAGE_SIZE = 50


def _fills(entries):
    for seq, (_, event) in enumerate(entries, 1):
        if event["operation"] != "execute" or event["effect"] is None:
            continue
        fill = _restore(event["effect"])
        bar = _restore(event["facts"]["bar"])
        yield dict(
            sequence=seq, trading_day=str(bar.day), contract=fill["contract"],
            signed_quantity=fill["signed_quantity"], effect=fill["effect"],
            price=str(fill["price"]), fee=str(fill["fee"]), fill_at=stamp(fill["fill_at"]),
            execution_policy=fill.get("execution_policy", LEGACY),
            commission=str(fill.get("commission", fill["fee"])),
            execution_cost=str(fill.get("execution_cost", 0)),
            known_at=stamp(fill["known_at"]),
        )


def _valuation(db, state, day, fills, entries):
    if day is None:
        require(all(e["operation"] == "switch_execution" for _, e in entries), "FORWARD_DAY_MISSING")
        return "INITIAL", state, {}
    trading_day = date.fromisoformat(day["day"])
    require(not state.open_day or state.open_day == trading_day, "FORWARD_DAY_MISMATCH")
    require(not state.settled_day or state.settled_day <= trading_day, "FORWARD_DAY_MISMATCH")
    require(bool(day["settled"]) == (state.settled_day == trading_day), "FORWARD_SETTLEMENT_PENDING")
    if day["settled"]:
        return "SETTLEMENT", state, {}
    if not state.positions:
        return "LEDGER", state, {}
    scope = json.loads(day["scope"])
    estimate = minute_account(db, state, trading_day)
    if estimate is None:
        return "MISSING", None, {}
    marked, endpoints = estimate
    latest = {f["contract"]: f["fill_at"] for f in fills if f["effect"] == "open"}
    for contract, endpoint in endpoints.items():
        symbol = product(contract)
        require(scope["contracts"][symbol] == contract, "FORWARD_CONTRACT_MISMATCH")
        require(endpoint in scope["sessions"][symbol] and endpoint >= latest[contract],
                "FORWARD_MARK_UNBOUND")
    return "MINUTE", marked, endpoints


def _returns(equity):
    net = equity - CAPITAL
    return dict(equity=str(equity), net=str(net), return_pct=str(net * 100 / CAPITAL))


def _intraday_example(db, entries, fills):
    """Last flat-to-flat same-day trade in the audited single-lot-per-contract journal."""
    held = {}
    pair = None
    for fill in fills:
        contract = fill["contract"]
        if fill["effect"] == "open":
            require(contract not in held, "FORWARD_DUPLICATE_OPEN")
            held[contract] = fill
        else:
            leg = held.pop(contract)
            require(leg["signed_quantity"] == -fill["signed_quantity"], "FORWARD_SIZE_MISMATCH")
            if fill["effect"] == "close_today":
                pair = leg, fill
    if not pair:
        return None
    entry, exit_fill = pair
    day, symbol = entry["trading_day"], product(entry["contract"])
    require(day == exit_fill["trading_day"], "FORWARD_DAY_MISMATCH")
    scope = json.loads(db.execute("SELECT scope FROM days WHERE day=?", (day,)).fetchone()["scope"])
    require(scope["contracts"][symbol] == entry["contract"], "FORWARD_CONTRACT_MISMATCH")
    session = scope["sessions"][symbol]
    lo, hi = (session.index(leg["fill_at"]) for leg in pair)
    require(lo < hi, "FORWARD_ORDER_INVALID")
    rows = db.execute(
        "SELECT endpoint, source, price FROM bars WHERE day=? AND symbol=? AND period='1m' "
        "AND endpoint BETWEEN ? AND ? ORDER BY endpoint",
        (day, symbol, session[max(0, lo - 25)], session[min(len(session) - 1, hi + 12)]),
    ).fetchall()
    sources = {row["endpoint"]: row["source"] for row in rows}
    bars = []
    for leg in pair:
        event = entries[leg["sequence"] - 1][1]
        require(sources.get(leg["fill_at"]) == event["effect"]["source"], "FORWARD_SOURCE_PENDING")
        bars.append(_restore(event["facts"]["bar"]))
    require(bars[0].multiplier == bars[1].multiplier, "FORWARD_MULTIPLIER_MISMATCH")
    points = []
    for row in rows:
        price = Decimal(row["price"])
        require(price.is_finite() and price > 0 and row["endpoint"] in session, "FORWARD_MARK_INVALID")
        points.append(dict(at=row["endpoint"], close=str(price)))
    with localcontext() as ctx:
        ctx.prec = 38
        gross = (Decimal(exit_fill["price"]) - Decimal(entry["price"])) * entry["signed_quantity"] * bars[0].multiplier
        net = gross - Decimal(entry["fee"]) - Decimal(exit_fill["fee"])
    return dict(entry=entry, exit=exit_fill, net=str(net), points=points)


def four_runtime(root, profile, day, now):
    """A stale or unrelated heartbeat cannot establish liveness for this journal."""
    unknown = dict(status="UNKNOWN", heartbeat_at=None, ready=None)
    try:
        heartbeat = json.loads(safe_file(root / "heartbeat.json").read_bytes())
        if (heartbeat["id"] != profile["id"] or heartbeat["revision"] != profile["revision"]
                or heartbeat["activated_revision"] != profile["revision"]):
            return unknown
        at = datetime.fromisoformat(heartbeat["at"])
        if not datetime.fromisoformat(profile["activated"]) <= at <= now:
            return unknown
        status = heartbeat["status"]
        ready = None
        if now - at >= timedelta(seconds=90):
            status = "STALE"
        elif status.startswith("BLOCKED:"):
            status = "BLOCKED"
        elif status != "STOPPED":
            if not day or heartbeat["day"] != day["day"]:
                return unknown
            terms = heartbeat["terms"]
            if terms.keys() == frequencies(FOUR).keys():
                ready = sum(value == "READY" for value in terms.values())
            if status not in {"RUNNING", "RUNNING_WAITING_DAY_SESSION", "RUNNING_PARTIAL",
                              "OBSERVING_TERMS_BLOCKED", "WAITING_SETTLEMENT", "SETTLED",
                              "RUNNING_ROLL_PENDING"} or (status == "RUNNING" and ready != 4):
                status = "UNKNOWN"
        return dict(status=status, heartbeat_at=stamp(at), ready=ready)
    except (OSError, KeyError, ValueError, AttributeError, TypeError, OverflowError):
        return unknown


def read_paper(group: str, before: int | None = None, *, include_example: bool = False):
    shared = group in SHARED_LIMITS
    four = group == FOUR
    require(shared or four or group in GROUPS, "FORWARD_GROUP_INVALID")
    root = runtime_directory() / ("htdy-four-forward" if four else "shared-forward" if shared else "htdy-forward") / "accounts"
    profile = identity(root, shared=shared, four=four)
    book = books(root, profile)[group]
    state, entries = book.audit()
    fills = list(_fills(entries))
    totals = summary(state, entries)
    with closing(open_db(root, profile, readonly=True)) as db:
        db.execute("BEGIN")
        day = db.execute("SELECT day, scope, settled, issues FROM days ORDER BY day DESC LIMIT 1").fetchone()
        settled = {row["day"]: bool(row["qualified"]) for row in db.execute(
            "SELECT day, qualified FROM days WHERE settled=1 ORDER BY day"
        )}
        require(settled.keys() == totals["daily_equity"].keys(), "FORWARD_SETTLEMENT_MISMATCH")
        kind, marked, endpoints = _valuation(db, state, day, fills, entries)
        # The host commits a fill before publishing its minute in signals.sqlite.
        # Never combine a newer book with a still-uncommitted source.
        if fills:
            last = fills[-1]
            event = entries[last["sequence"] - 1][1]
            if event["effect"].get("role") == "ROLL_CLOSE":
                # The exact old-contract minute lives in the replayed command, not
                # in the symbol-indexed stream of the new main contract.
                minute = _restore(event["facts"]["bar"])
                row = db.execute("SELECT scope FROM days WHERE day=?", (last["trading_day"],)).fetchone()
                require(row, "FORWARD_SOURCE_PENDING")
                scope = json.loads(row["scope"])
                p = product(last["contract"])
                require(last["effect"] == "close" and minute.contract == last["contract"]
                        and ROLL_EVIDENCE.fullmatch(minute.source_id)
                        and minute.source_id == event["effect"]["source"]
                        and event["effect"]["successor"] == scope["contracts"][p]
                        and stamp(minute.bar_end) == last["fill_at"] in scope["sessions"][p],
                        "FORWARD_SOURCE_PENDING")
            else:
                require(db.execute(
                    "SELECT 1 FROM bars WHERE source=? AND day=? AND symbol=? AND period='1m' AND endpoint=?",
                    (event["effect"]["source"], last["trading_day"], product(last["contract"]), last["fill_at"]),
                ).fetchone(), "FORWARD_SOURCE_PENDING")
        # The HTDY example requires one opening and one full closing fill.
        # JM may scale out across multiple closing fills.
        extra = {"example": None if shared else _intraday_example(db, entries, fills)} if include_example else {}
        if four:
            extra["runtime"] = four_runtime(root, profile, day, datetime.now(UTC))
        if shared or four:
            extra.update(
                margin_cap=str(state.margin_limit) if state.margin_limit < 1 else None,
                margin_rejections=totals["margin_rejections"], rejected=totals["rejected"],
                pending=totals["pending"], frozen=totals["frozen"],
                paired_days=sum(settled.values()),
            )
        with journal(book.path, readonly=True) as ledger:
            require(ledger.execute("SELECT event_count FROM paper_binding").fetchall() == [(len(entries),)],
                    "FORWARD_SNAPSHOT_CHANGED")

    page = [f for f in reversed(fills) if before is None or f["sequence"] < before]
    with localcontext() as ctx:
        ctx.prec = 38
        positions = []
        for lot in (marked or state).positions:
            positions.append(dict(
                contract=lot.contract, entered=str(lot.entered), signed_quantity=lot.signed,
                basis=str(lot.basis), mark=str(lot.mark) if marked else None,
                mark_at=endpoints.get(lot.contract),
                floating=str((lot.mark - lot.basis) * lot.signed * lot.multiplier) if marked else None,
            ))
        return dict(
            source="SHARED_LOCAL_PAPER" if shared else "HTDY_LOCAL_PAPER", account=group, run_id=profile["id"], activated=profile["activated"],
            trading_day=day["day"] if day else None, observed_at=stamp(datetime.now(UTC)),
            last_command_at=totals["last_command_at"], capital=str(CAPITAL),
            partial_day=bool(day and "PARTIAL_ACTIVATION_DAY" in json.loads(day["issues"])),
            execution_transition_day=bool(day and "PARTIAL_EXECUTION_POLICY_DAY" in json.loads(day["issues"])),
            valuation=kind, metrics=dict(
                **_returns(marked.equity), floating=str(marked.unrealized), margin=str(marked.margin),
            ) if marked else None,
            positions=positions, fees=totals["fees"], fill_count=totals["fills"], closed=totals["closed"],
            execution_policy=totals["execution_policy"], commission=totals["commission"],
            execution_cost=totals["execution_cost"],
            fills=page[:PAGE_SIZE], next_before=page[PAGE_SIZE - 1]["sequence"] if len(page) > PAGE_SIZE else None,
            settlements=[dict(day=d, qualified=settled[d], **_returns(Decimal(value)))
                         for d, value in list(totals["daily_equity"].items())[-60:]],
            frequencies=frequencies(group), **extra,
        )

"""Read-only simulation views over the existing local HTDY forward accounts."""

from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal, localcontext
import json

from app.runtime_handover import runtime_directory
from guiyi_quant.htdy_paper import CAPITAL, frequencies, product, require
from guiyi_quant.htdy_paper.journal import journal
from guiyi_quant.htdy_paper.local import _restore

from .htdy_forward_store import GROUPS, books, identity, minute_account, open_db, stamp, summary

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
            known_at=stamp(fill["known_at"]),
        )


def _valuation(db, state, day, fills):
    if day is None:
        require(state.last_event is None, "FORWARD_DAY_MISSING")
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


def read_paper(group: str, before: int | None = None):
    require(group in GROUPS, "FORWARD_GROUP_INVALID")
    root = runtime_directory() / "htdy-forward" / "accounts"
    profile = identity(root)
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
        kind, marked, endpoints = _valuation(db, state, day, fills)
        # The host commits a fill before publishing its minute in signals.sqlite.
        # Never combine a newer book with a still-uncommitted source.
        if fills:
            last = fills[-1]
            event = entries[last["sequence"] - 1][1]
            require(db.execute(
                "SELECT 1 FROM bars WHERE source=? AND day=? AND symbol=? AND period='1m' AND endpoint=?",
                (event["effect"]["source"], last["trading_day"], product(last["contract"]), last["fill_at"]),
            ).fetchone(), "FORWARD_SOURCE_PENDING")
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
            source="HTDY_LOCAL_PAPER", account=group, run_id=profile["id"], activated=profile["activated"],
            trading_day=day["day"] if day else None, observed_at=stamp(datetime.now(UTC)),
            last_command_at=totals["last_command_at"], capital=str(CAPITAL),
            partial_day=bool(day and "PARTIAL_ACTIVATION_DAY" in json.loads(day["issues"])),
            valuation=kind, metrics=dict(
                **_returns(marked.equity), floating=str(marked.unrealized), margin=str(marked.margin),
            ) if marked else None,
            positions=positions, fees=totals["fees"], fill_count=totals["fills"], closed=totals["closed"],
            fills=page[:PAGE_SIZE], next_before=page[PAGE_SIZE - 1]["sequence"] if len(page) > PAGE_SIZE else None,
            settlements=[dict(day=d, qualified=settled[d], **_returns(Decimal(value)))
                         for d, value in list(totals["daily_equity"].items())[-60:]],
            frequencies=frequencies(group),
        )

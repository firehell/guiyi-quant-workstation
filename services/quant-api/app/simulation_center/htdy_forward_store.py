"""Shared bindings and projections for local Paper forward journals."""

import json
import os
import re
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal as D, localcontext

from guiyi_quant.htdy_paper import CAPITAL, FOUR, FOUR_BRAKE, FOUR_CAPS, FOUR_MARGIN, FOUR_STEP, SHARED_LIMITS, frequencies, product, require
from guiyi_quant.htdy_paper.execution import INDEPENDENT, LEGACY
from guiyi_quant.htdy_paper.journal import canonical
from guiyi_quant.htdy_paper.local import LocalPaper
from guiyi_quant.htdy_paper.session import Account, FourAccount

GROUPS = ("A", "B")
PROFILE = dict(
    version="htdy_prefix32_live_minimum_v1",
    capital=str(CAPITAL),
    slip=1,
    frequencies={g: frequencies(g) for g in GROUPS},
    auto_order=False,
    mode="LOCAL_PAPER_FORWARD",
    fee_policy="rqdata_observed_simulation_fee_v1",
)


# Old profile.json and signals.metadata are immutable. Validate the full original
# binding, but only open the two continuing journals for projection and execution.
ORIGINAL_GROUPS = (*GROUPS, "B_SECTOR")
ORIGINAL_PROFILE = {
    **PROFILE,
    "frequencies": {g: frequencies(g) for g in ORIGINAL_GROUPS},
}

SHARED_PROFILE = {
    **PROFILE,
    "version": "htdy_a_subing_v5_shared_paper_v1",
    "frequencies": {g: frequencies(g) for g in SHARED_LIMITS},
    "execution_policy": INDEPENDENT,
    "jm_open_lots": 4,
    "opening_margin_fraction": {g: str(cap) for g, cap in SHARED_LIMITS.items()},
}


FOUR_PROFILE = {
    **PROFILE,
    "version": "htdy_four644_prefix32_v1",
    "formula": "huotian_dayou_original_v0",
    "frequencies": {FOUR: frequencies(FOUR)},
    "directions": "both",
    "execution_policy": INDEPENDENT,
    "signal_delay_seconds": 2,
    "opening_margin_fraction": str(FOUR_MARGIN),
    "settled_step": str(FOUR_STEP),
    "settled_brake": str(FOUR_BRAKE),
    "caps_if_minimum_one": FOUR_CAPS,
    "larger_minimum": "minimum_only",
    "portfolio_guard": "none",
    "reference_run": "574c210bb7f22735007926972133a1b496b6267d6319b2e21c476bfbcec96cef",
    "archive_sha256": "05f08eab35b75728672fa408eb5b7ce288bc074811f1067b49e11237ad5f7b62",
    "eb_daily_limit": "observed_numeric_or_frozen_null_model",
}


def stamp(t):
    return t.astimezone(UTC).isoformat(timespec="microseconds")


def safe_file(p):
    st = p.lstat()
    require(
        p.is_file()
        and p.resolve() == p
        and st.st_nlink == 1
        and st.st_uid == os.getuid()
        and not st.st_mode & 0o077,
        "UNSAFE_FORWARD_FILE",
    )
    return p


def identity(root, *, shared=False, four=False):
    require(not (shared and four), "FORWARD_PROFILE_MISMATCH")
    data = json.loads(safe_file(root / "profile.json").read_bytes())
    require(
        data["policy"] in ((FOUR_PROFILE,) if four else (SHARED_PROFILE,) if shared else (PROFILE, ORIGINAL_PROFILE))
        and re.fullmatch("[0-9a-f]{32}", data["id"]),
        "FORWARD_PROFILE_MISMATCH",
    )
    return data


def books(root, profile):
    start = datetime.fromisoformat(profile["activated"])
    if profile["policy"] == FOUR_PROFILE:
        initial = FourAccount(FOUR, start, FOUR_MARGIN, 1, execution_policy=INDEPENDENT)
        return {FOUR: LocalPaper(root / (FOUR + ".sqlite"), initial, strict_existing=True)}
    if profile["policy"] == SHARED_PROFILE:
        return {
            g: LocalPaper(
                root / (g + ".sqlite"),
                Account(g, start, cap, 1, execution_policy=INDEPENDENT),
                strict_existing=True,
            )
            for g, cap in SHARED_LIMITS.items()
        }
    require(profile["policy"] in (PROFILE, ORIGINAL_PROFILE), "FORWARD_PROFILE_MISMATCH")
    return {
        g: LocalPaper(
            root / (g + ".sqlite"), Account(g, start, D(1), 1), strict_existing=True
        )
        for g in GROUPS
    }


def open_db(root, profile, *, readonly=False):
    path = safe_file(root / "signals.sqlite")
    db = sqlite3.connect(
        path.as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True, timeout=5
    )
    db.execute("PRAGMA trusted_schema=OFF")
    require(
        db.execute("SELECT profile FROM metadata").fetchall()
        == [(canonical(profile),)],
        "FORWARD_IDENTITY_CONFLICT",
    )
    db.row_factory = sqlite3.Row
    return db


def summary(state, entries):
    fills = [
        e["effect"]
        for _, e in entries
        if e["operation"] == "execute" and e["effect"] is not None
    ]
    daily = [
        e["effect"]
        for _, e in entries
        if e["operation"] == "mark" and e["effect"]["settlement"]
    ]
    peak = CAPITAL
    dd = D(0)
    for item in daily:
        value = D(item["equity"][1])
        peak = max(peak, value)
        dd = max(dd, (peak - value) / peak)
    # Legacy fills already include their slippage in the trade price.
    with localcontext() as ctx:
        ctx.prec = 38
        fees = sum((D(x["fee"][1]) for x in fills), D(0))
        commission = sum((D(x.get("commission", x["fee"])[1]) for x in fills), D(0))
        execution_cost = sum(
            (D(x["execution_cost"][1]) for x in fills if x.get("execution_policy", LEGACY) != LEGACY), D(0)
        )
        require(fees == commission + execution_cost, "FORWARD_COST_MISMATCH")
    return dict(
        **({"previous_settlement": str(state.previous), "settled_peak": str(state.peak)}
           if state.group == FOUR else {}),
        last_command_at=stamp(state.last_event) if state.last_event else None,
        daily_drawdown=str(dd),
        daily_equity={x["day"][1]: x["equity"][1] for x in daily},
        execution_policy=state.execution_policy,
        commission=str(commission),
        execution_cost=str(execution_cost),
        fees=str(fees),
        rejected=sum(
            e["operation"] == "plan" and e["effect"][1]["role"] == "REJECT"
            for _, e in entries
        ),
        margin_rejections=sum(
            e["operation"] == "plan" and e["effect"][1]["reason"] == "ESTIMATED_MARGIN_LIMIT"
            for _, e in entries
        ),
        no_fill=sum(
            e["operation"] == "execute" and e["effect"] is None for _, e in entries
        ),
        net_at_last_mark=str(state.equity - CAPITAL),
        equity=str(state.equity),
        available=str(state.available),
        margin=str(state.margin),
        frozen=str(state.frozen),
        positions={x.contract: x.signed for x in state.positions},
        pending=len(state.pending),
        deferred=len(state.deferred),
        ledger_entries=len(entries),
        fills=len(fills),
        # Only the shared JM policy permits partial exits.
        closed=sum(f["effect"] != "open" for f in fills) if state.group in GROUPS else sum(
            e["operation"] == "execute" and bool(e["effect"]) and e["effect"]["effect"] != "open"
            and not any(lot[1]["contract"] == e["effect"]["contract"]
                        for lot in e["state"][1]["positions"][1])
            for _, e in entries
        ),
        settled=str(state.settled_day) if state.settled_day else None,
    )


def minute_account(db, state, day):
    """Revalue only an in-memory copy. Each position needs its own physical mark."""
    if not state.positions or not day:
        return None
    daily = db.execute("SELECT scope FROM days WHERE day=?", (str(day),)).fetchone()
    if daily is None:
        return None
    mapping = json.loads(daily["scope"])["contracts"]
    positions, endpoints = [], {}
    for lot in state.positions:
        # bars is indexed by symbol and contains only that day's rank-1 contract.
        # An old lot awaiting a roll must not be marked with its successor price.
        if mapping.get(product(lot.contract)) != lot.contract:
            return None
        row = db.execute(
            "SELECT endpoint, price FROM bars WHERE day=? AND symbol=? AND period='1m' "
            "ORDER BY endpoint DESC LIMIT 1",
            (str(day), product(lot.contract)),
        ).fetchone()
        if not row:
            return None
        price = D(row["price"])
        require(price.is_finite() and price > 0, "FORWARD_MARK_INVALID")
        positions.append(replace(lot, mark=price))
        endpoints[lot.contract] = row["endpoint"]
    return replace(state, positions=tuple(positions)), endpoints


def recent_value(db, state):
    """Read-only mark based on the latest recorded physical prices. Never a settlement."""
    estimate = minute_account(db, state, state.open_day)
    if estimate is None:
        return None
    marked, dates = estimate
    return dict(
        endpoints=dates, equity=str(marked.equity), margin=str(marked.margin), net=str(marked.equity - CAPITAL)
    )

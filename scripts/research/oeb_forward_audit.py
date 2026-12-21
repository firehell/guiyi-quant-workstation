"""Offline acceptance against the sealed twelve-day exercise, never the live account."""

import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from app.market_data.option_observation import check
from app.simulation_center.option_paper import replay, summaries
from guiyi_quant.htdy_paper.journal import append, inspect, journal

from scripts.option_forward import FORWARD, ROOT, events_for, sync


def verify_preflight(state, folder):
    """Exercise earlier quotes assuming zero transport delay. Never mark them as live."""
    from datetime import timedelta
    from app.market_data.option_observation import local
    from app.simulation_center.option_preflight import prepare, preflight
    from scripts.option_forward import validated_frame

    plan = json.loads((folder / "signals.json").read_bytes())["plan"]
    filters = json.loads((folder / "filters.json").read_bytes())
    total = 0
    for key, account in state["accounts"].items():
        groups = {r["组"] for r in account["逐笔"] if r["手数"]}
        for g in groups:
            rows = [r for r in account["逐笔"] if r["组"] == g]
            ids = [r["编号"] for r in rows]
            x = next(z for z in plan if z["id"] == g)
            entry = local(x["entry"])
            prior = [r for r in account["逐笔"] if local(r["开仓"]) < entry]
            fills = [r for r in account["成交"] if local(r[1]) < entry]
            check(
                all(r["平仓"] and local(r["平仓"]) < entry for r in prior),
                "EXERCISE_FLAT",
            )
            cash = fills[-1][6] if fills else "100000"
            report = dict(account=key, cash=cash, premium_at_risk="0", hold_new=[])
            (item,) = prepare(
                key,
                dict(逐笔=prior, 成交=fills),
                cash,
                report,
                plan,
                [f for f in filters if f["编号"] in ids],
                x["day"],
                entry - timedelta(seconds=1),
            )
            market = ROOT.parent / "oeb-oos-20261220"

            def frame(kind):
                return validated_frame(
                    market / kind / (x["option"] + "_" + x["day"] + ".parquet"),
                    state["source"],
                )

            raw = frame("tick")
            tick = raw[raw.datetime < entry].iloc[-1]
            limits = frame("limit").iloc[0]
            q = dict(
                day=x["day"],
                symbol=x["option"],
                exchange_at=tick.datetime.isoformat(),
                received_at=tick.datetime.isoformat(),
                status="OK",
                ask=str(tick.a1),
                bid=str(tick.b1),
                av=str(tick.a1_v),
                bv=str(tick.b1_v),
                low=str(limits.limit_down),
                high=str(limits.limit_up),
            )
            result = preflight(item, q, entry, halted=False, reconciled=True)
            check(
                not result["executable"]
                and result["planned"] == rows[0]["预定手数"]
                and set(result["ids"]) == set(ids),
                "EXERCISE_LIMIT",
            )
            check(
                preflight(item, q, entry, halted=True, reconciled=True)["checked_lots"]
                == 0,
                "HALT",
            )
            total += 1
    check(total == 10, "EXERCISE_COUNT")
    return total


def main():
    sample = sync(sample=True)
    check(sample == sync(sample=True), "NOT_IDEMPOTENT")
    state = json.loads((FORWARD / "演练进度.json").read_bytes())
    profile, events = events_for(state, FORWARD / "演练" / state["through"], "演练")
    check(
        profile["mode"] == "演练"
        and len(events) == 13
        and state["through"] == "2026-12-18",
        "EXERCISE",
    )
    with TemporaryDirectory(dir=ROOT / "演练账户") as folder:
        path = Path(folder) / "restart.sqlite"
        # Close and reopen the database after each new trading date.
        for end in range(1, len(events) + 1):
            with journal(path) as db:
                append(db, profile, events[:end])
            with journal(path, readonly=True) as db:
                rows, sha = inspect(db, profile)
                check(rows == events[:end], "PREFIX")
                checkpoint = summaries(
                    replay(profile, rows), rows[-1][1].get("marks", {})
                )
        check(sha == sample["sha"], "JOURNAL_HASH")
        for key, account in checkpoint.items():
            check(
                all(
                    sample["accounts"][key][k] == value for k, value in account.items()
                ),
                "BALANCE",
            )
        bad = deepcopy(events)
        bad[1][1]["day"] = "2026-12-02"
        with journal(path) as db:
            try:
                append(db, profile, bad)
            except ValueError as err:
                check(str(err) == "PAPER_EVENT_CONFLICT", "WRONG_REJECTION")
            else:
                raise ValueError("OPTION_REWRITE")
        with journal(path, readonly=True) as db:
            check(inspect(db, profile) == (rows, sha), "HISTORY_CHANGED")
    print(
        json.dumps(
            dict(
                mode="exercise",
                preflight_groups=verify_preflight(
                    state, FORWARD / "演练" / state["through"]
                ),
                days=len(events) - 1,
                sha=sha,
                balances={k: r["equity"] for k, r in checkpoint.items()},
                account_fill_rows=sum(z["fills"] for z in checkpoint.values()),
                rewrite_rejected=True,
            )
        )
    )


if __name__ == "__main__":
    main()

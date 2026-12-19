"""Read-only reconciliation. Distinguish actual Paper, later canonical bars and Plus accounts."""

from collections import Counter
from dataclasses import replace
from contextlib import closing
import csv
from datetime import date, datetime
from decimal import Decimal as D
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.htdy_execution import htdy_window_digest
from app.market_data.domain import (
    ActualDominantTradingDayQuery,
    BarFrequency,
    ContractTradingDayQuery,
)
from app.market_data.htdy_observation import HtdyOriginalEvaluator
from app.market_data.market_read_service import MarketReadWindow
from guiyi_quant.htdy_paper.execution import LEGACY, INDEPENDENT
from scripts.research import sprint_paper as paper
from scripts.research.sprint_portfolio_audit import load, check
from scripts.research.subing_adaptive_universe47 import local_market

ROOT = Path(__file__).resolve().parents[2] / "output"
DEST = ROOT / "sprint8/reconcile"
MODE = {LEGACY: "range", INDEPENDENT: "separate"}


def publish(name, rows):
    check(rows and DEST.resolve() == DEST, "OUTPUT")
    with NamedTemporaryFile(
        "w", encoding="utf-8-sig", dir=DEST, delete=False, newline=""
    ) as f:
        writer = csv.DictWriter(f, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    Path(f.name).replace(DEST / name)


def historical(market, p, period, start, end):
    for _ in range(10 if period == "60m" else 2):
        start = market.previous_trading_day(p, start)
    series = market.query_actual_dominant_trading_days(
        ActualDominantTradingDayQuery(p, BarFrequency(period), start, end)
    )
    bars = series.bars
    contracts = []
    for bar in bars:
        (c,) = [
            s.contract
            for s in series.resolved_contract_segments
            if s.start_trading_day <= bar.trading_day <= s.end_trading_day
        ]
        contracts.append(c)
    return bars, tuple(contracts), {b.bar_end: i for i, b in enumerate(bars)}


def signal_check(obs, series):
    bars, contracts, by_time = series
    i = by_time.get(obs.end)
    if i is None or i < 31:
        return "PREFIX_MISSING", "", ""
    if bars[i].trading_day != obs.day or obs.contract != contracts[i]:
        return "OWNER_DRIFT", "", ""
    window = MarketReadWindow(
        paper.product(obs.contract),
        "actual_dominant",
        obs.period,
        obs.day,
        obs.contract,
        obs.end,
        bars[i - 31 : i + 1],
        contracts[i - 31 : i + 1],
    )
    fingerprint = htdy_window_digest(window)
    direction = HtdyOriginalEvaluator().evaluate(window).observation_types
    state = (
        "DIRECTION_DIFF"
        if direction != obs.directions
        else "IDENTICAL"
        if fingerprint == obs.window_digest
        else "SAME_DIRECTION_DIFFERENT_DIGEST"
    )
    return state, fingerprint, ",".join(direction)


def original_window(obs, series, stream, deltas):
    """Use the original same-day completed rows, never promote a live bar to historical."""
    from app.market_data.observation_stream import completed_observation_id
    from app.compute_runtime.owned_live import (
        verify_minute_original,
        verify_minute_provenance,
    )
    from app.subing_model.pipeline import bar

    bars, contracts, by_time = series
    i = by_time[obs.end]
    original = []
    changed = set()
    window = MarketReadWindow(
        paper.product(obs.contract),
        "actual_dominant",
        obs.period,
        obs.day,
        obs.contract,
        obs.end,
        bars[i - 31 : i + 1],
        contracts[i - 31 : i + 1],
    )
    numerical = set()
    for b in window.bars:
        if b.trading_day != obs.day:
            original.append(b)
            continue
        oid = completed_observation_id(obs.day, obs.contract, obs.period, b.bar_end)
        try:
            raw = stream.read_original(obs.day, oid)
        except ValueError:
            return "ORIGINAL_UNAVAILABLE", "", ""
        # Context rows attest only to original values. Only the decision endpoint must be forward-admissible.
        verify = (
            verify_minute_original if b.bar_end == obs.end else verify_minute_provenance
        )
        try:
            end = verify(raw, window.symbol, obs.contract, obs.period, obs.day)
        except ValueError:
            return (
                ("ENDPOINT_INELIGIBLE" if b.bar_end == obs.end else "PREFIX_UNPROVEN"),
                "",
                "",
            )
        if end != b.bar_end or raw.confirmed_at > obs.seen:
            return "ORIGINAL_CLOCK_DRIFT", "", ""
        if b.bar_end == obs.end:
            check(
                oid == obs.source_id and raw.confirmed_at == obs.confirmed,
                "ORIGINAL_ID",
            )
        v = bar(raw.data)
        original.append(v)
        for k in (
            "open",
            "high",
            "low",
            "close",
            "volume",
            "turnover",
            "open_interest",
        ):
            x, y = getattr(v, k), getattr(b, k)
            if x != y:
                numerical.add(k)
                row = dict(
                    day=str(obs.day),
                    contract=obs.contract,
                    period=obs.period,
                    endpoint=paper.stamp(b.bar_end),
                    field=k,
                    original=str(x),
                    historical=str(y),
                    eligible=raw.notification_eligible,
                    confirmed=paper.stamp(raw.confirmed_at),
                )
                check(deltas.setdefault((oid, k), row) == row, "INCONSISTENT_ORIGINAL")
            elif str(x) != str(y):
                changed.add(k)
    replay = replace(window, bars=tuple(original))
    if htdy_window_digest(replay) != obs.window_digest:
        status = "WINDOW_UNBOUND"
    elif HtdyOriginalEvaluator().evaluate(replay).observation_types != obs.directions:
        status = "ORIGINAL_DIRECTION_DIFF"
    else:
        status = "ORIGINAL_MATCH"
    return status, ",".join(sorted(numerical)), ",".join(sorted(changed))


def observe(db, market, days, stream, deltas):
    groups = []
    for day in days:
        for row in db.execute(
            "SELECT book,signal,status FROM observations WHERE day=? ORDER BY book,source",
            (day,),
        ):
            if not row["signal"]:
                groups.append((day, row["book"], None, row["status"]))
            else:
                obs = paper._restore(json.loads(row["signal"]))
                check(obs.group == row["book"] and str(obs.day) == day, "SIGNAL_ORIGIN")
                groups.append((day, obs.group, obs, row["status"]))
    cache = {}
    output = []
    for day, g, obs, status in groups:
        state, fp, direction = "NO_OBSERVATION", "", ""
        raw, changed, format_only = "NOT_CHECKED", "", ""
        if obs and not obs.contract.startswith("JM"):
            k = (paper.product(obs.contract), obs.period)
            if k not in cache:
                cache[k] = historical(
                    market,
                    *k,
                    date.fromisoformat(days[0]),
                    date.fromisoformat(days[-1]),
                )
            state, fp, direction = signal_check(obs, cache[k])
            if fp:
                raw, changed, format_only = original_window(
                    obs, cache[k], stream, deltas
                )
        elif obs:
            state = "JM_POSITION_DEPENDENT"
        output.append(
            dict(
                day=day,
                group=g,
                contract=obs.contract if obs else "",
                period=obs.period if obs else "",
                endpoint=paper.stamp(obs.end) if obs else "",
                status=status,
                comparison=state,
                paper_direction=",".join(obs.directions) if obs else "",
                historical_direction=direction,
                paper_sha=obs.window_digest if obs else "",
                historical_sha=fp,
                original=raw,
                changed_values=changed,
                different_format=format_only,
            )
        )
    return output


def roll_receipt(root, day, event):
    if event["role"] != "ROLL_CLOSE":
        return ""
    from scripts.research.htdy_forward_roll import PREFIX
    from scripts.research import htdy_forward_terms as t

    folder = t._folder(root.parent / "terms" / "roll", date.fromisoformat(day))
    at = datetime.fromisoformat(event["endpoint"])
    c = event["contract"]
    payload = t._read(folder / f"{c}-exit-{at:%Y%m%dT%H%M}Z.json")
    check(
        payload["contract"] == c
        and payload["day"] == day
        and datetime.fromisoformat(payload["end"]) == at
        and payload["source"] == "rqdata.get_price.1m.none"
        and payload["purpose"] == "exit"
        and payload["terms"] == event["terms"]
        and PREFIX + t._digest(payload) == event["source"]
        and datetime.fromisoformat(payload["known"])
        == datetime.fromisoformat(event["known"])
        and all(
            D(payload["values"][k]) == D(event["minute"][k])
            for k in ("open", "high", "low", "volume")
        ),
        "ROLL_RECEIPT",
    )
    return "MATCH"


def physical(market, cache, p, day, event):
    from app.market_data.market_data_service import MarketDataError

    try:
        return compare_minute(market, cache, p, day, event)
    except MarketDataError as e:
        return "UNVERIFIED_" + e.code


def compare_minute(market, cache, p, day, event):
    c = event["contract"]
    key = (day, c)
    if key not in cache:
        d = date.fromisoformat(day)
        series = market.query_contract_trading_days(
            ContractTradingDayQuery(p, c, BarFrequency("1m"), d, d)
        )
        cache[key] = {
            paper.stamp(b.bar_end): b for b in series.bars if b.trading_day == d
        }
    b = cache[key].get(event["endpoint"])
    if b is None:
        return "MINUTE_MISSING"
    diff = [
        k
        for k in ("open", "low", "high", "volume")
        if D(event["minute"][k]) != getattr(b, k)
    ]
    return ",".join(diff) or "MATCH"


def native(group, policy):
    if group in paper.SHARED_LIMITS:
        check(policy == INDEPENDENT, "SHARED_POLICY")
        base = ROOT / "sprint43/portfolio/v2"
        sha = json.loads((base / "audit.json").read_bytes())["sha256"]["summary.csv"]
        check(
            hashlib.sha256((base / "summary.csv").read_bytes()).hexdigest() == sha,
            "SUMMARY_DRIFT",
        )
        profile = "risk" if group == "CAP30" else "both"
        with (base / "summary.csv").open() as f:
            (row,) = [
                r
                for r in csv.DictReader(f)
                if r["group"] == profile
                and r["tick"] == "1"
                and r["capital"] == "200000"
            ]
        uid = row["run_id"]
        path = ROOT.parent / row["artifact"]
        check(
            path.parent == base.parent
            and path.name == f"{profile}-200000-1-{uid}.json.gz",
            "NATIVE_FILE",
        )
        raw = load(path)
        s = raw["snapshot"]
        check(
            (s["policy"], s["profile"], s["max_margin"])
            == (
                "htdy_A_jm_V5_independent_cost_v2",
                profile,
                "0.3" if group == "CAP30" else "1",
            ),
            "NATIVE_IDENTITY",
        )
    else:
        base = ROOT / "htdy-slippage-20261218"
        name = f"{group}-{MODE[policy]}-1"
        uid = json.loads((base / (name + ".json")).read_bytes())["uid"]
        path = base / "native" / (name + "-" + uid + ".json.gz")
        check(path.parent == base / "native", "NATIVE_FILE")
        raw = load(path)
        s = raw["snapshot"]
        check(
            (s["policy"], s["group"], s["risk_policy"], s["execution_model"])
            == (
                "htdy_slippage_comparison_v1",
                group.split("_")[0],
                "sector" if group == "B_SECTOR" else "none",
                MODE[policy],
            ),
            "NATIVE_IDENTITY",
        )
    check(
        uid == raw["run_id"]
        and s["capital"] == (200000 if group in paper.SHARED_LIMITS else "200000")
        and type(s["slip"]) is int
        and s["slip"] == 1,
        "NATIVE_IDENTITY",
    )
    return raw


def key(contract, role, at, side):
    mapped = {
        "ROLL_CLOSE_OLD": "ROLL_CLOSE",
        "OPEN": "SIGNAL_OPEN",
        "REDUCE": "JM_REDUCE",
        "CLEAR": "JM_CLOSE",
    }.get(role, role)
    return (
        contract,
        mapped,
        paper.stamp(datetime.fromisoformat(at))
        if at and mapped != "ROLL_CLOSE"
        else None,
        side,
    )


def native_orders(result):
    events = {}
    for row in result["attempts"]:
        for order in row["orders"]:
            if not order.get("filled"):
                continue
            uid = order["native_order_id"]
            check(uid not in events, "NATIVE_ORDER_DUPLICATE")
            events[uid] = row
    indexed = {}
    for f in result["fills"]:
        a = events[f["native_order_id"]]
        check(
            a["contract"] == f["contract"] and a["role"] == f["role"], "NATIVE_ORIGIN"
        )
        check(
            f["side"] in ("BUY", "SELL")
            and D(f["commission"]) + D(f["execution_cost"]) == D(f["fee"]),
            "NATIVE_COST",
        )
        k = key(f["contract"], f["role"], a.get("signal_bar_end"), f["side"])
        bucket = indexed.setdefault(f["trading_day"], {})
        check(k not in bucket, "AMBIGUOUS_FILL")
        bucket[k] = f
    return indexed


def differences(event, f):
    fill = event["fill"]
    if not fill:
        return "PAPER_UNFILLED"
    out = []
    for k, b in [
        ("submitted", "native_order_at"),
        ("endpoint", "native_fill_at"),
        ("confirmed", "signal_available_at"),
    ]:
        if event[k] and datetime.fromisoformat(event[k]) != datetime.fromisoformat(
            f[b]
        ):
            out.append(k)
    if abs(fill["signed_quantity"]) != int(f["quantity"]):
        out.append("quantity")
    for k in ("price", "commission", "execution_cost"):
        if D(fill[k]) != D(f[k]):
            out.append(k)
    return ",".join(out) or "SAME_FILL_FIELDS"


def main():
    DEST.mkdir(exist_ok=True, parents=True)
    signals, executions, cohorts = [], [], []

    @lru_cache(maxsize=8)
    def baseline(group, policy):
        raw = native(group, policy)
        result = raw["result"]
        index = native_orders(result)
        days = {r["day"]: r for r in result["daily"]}
        check(set(index) <= set(days), "NATIVE_DAYS")
        return raw["run_id"], index, days

    for group in (*paper.GROUPS, *paper.SHARED_LIMITS):
        uid, index, days = baseline(group, INDEPENDENT)
        print(group, len(days), sum(map(len, index.values())), flush=True)
    deltas = {}
    for shared, root in [
        (False, paper.host.ROOT),
        (True, paper.host.BASE.parent / "shared-forward" / "accounts"),
    ]:
        profile = paper.identity(root, shared=shared)
        with (
            closing(paper.open_db(root, profile, readonly=True)) as db,
            local_market() as market,
        ):
            db.execute("BEGIN")
            days = [
                r[0]
                for r in db.execute("SELECT day FROM days WHERE settled=1 ORDER BY day")
            ]
            if not days:
                for g in paper.SHARED_LIMITS if shared else paper.GROUPS:
                    uid, _, calendar = baseline(g, INDEPENDENT)
                    cohorts.append(
                        dict(
                            group=g,
                            day="",
                            native_last=max(calendar),
                            run_id=uid,
                            status="NO_SETTLEMENT",
                            matched="",
                            native_only="",
                            paper_fills="",
                            daily_delta="",
                            position_match="",
                        )
                    )
                continue
            from scripts.research.htdy_forward_feed import Feed

            with closing(Feed()) as feed:
                signals.extend(observe(db, market, days, feed.stream, deltas))
            for day in days:
                review = paper.review(root, day, shared=shared)
                check(review["profile"] == profile["id"], "PROFILE")
                cache = {}
                for g, account in review["accounts"].items():
                    policy = account["policy_at_settlement"]
                    uid, index, calendar = baseline(g, policy)
                    remaining = index.get(day, {}).copy()
                    daily = calendar.get(day)
                    matched = 0
                    for p, prod in account["products"].items():
                        for a in prod["attempts"]:
                            k = key(
                                a["contract"],
                                a["role"],
                                a["signal_end"],
                                "BUY" if a["delta"] > 0 else "SELL",
                            )
                            f = (
                                remaining.pop(k, None)
                                if a["policy"] == policy
                                else None
                            )
                            matched += int(bool(f and a["fill"]))
                            executions.append(
                                dict(
                                    day=day,
                                    group=g,
                                    sequence=a["sequence"],
                                    contract=a["contract"],
                                    role=a["role"],
                                    signal_end=a["signal_end"],
                                    confirmed=a["confirmed"],
                                    received=a["received"],
                                    created=a["created"],
                                    submitted=a["submitted"],
                                    endpoint=a["endpoint"],
                                    known=a["known"],
                                    policy=a["policy"],
                                    roll_receipt=roll_receipt(root, day, a),
                                    minute_comparison=physical(
                                        market, cache, p, day, a
                                    ),
                                    outcome=a.get("reason", "FILLED"),
                                    price=(a["fill"] or {}).get("price", ""),
                                    commission=(a["fill"] or {}).get("commission", ""),
                                    slippage=(a["fill"] or {}).get(
                                        "execution_cost", ""
                                    ),
                                    native="OTHER_POLICY"
                                    if a["policy"] != policy
                                    else "NO_NATIVE_DAY"
                                    if not daily
                                    else differences(a, f)
                                    if f
                                    else "NO_MATCHING_FILL",
                                )
                            )
                    positions = {
                        c: q
                        for r in account["products"].values()
                        for c, q in r["positions"].items()
                    }
                    cohorts.append(
                        dict(
                            group=g,
                            day=day,
                            native_last=max(calendar),
                            run_id=uid,
                            status="DIAGNOSTIC_ONLY" if daily else "NO_NATIVE_DAY",
                            matched=matched if daily else "",
                            native_only=len(remaining) if daily else "",
                            paper_fills=account["fills"],
                            daily_delta=account["daily_change"]
                            - sum(map(D, daily["changes"].values()))
                            if daily
                            else "",
                            position_match=positions == daily["after"]["positions"]
                            if daily
                            else "",
                        )
                    )
    if deltas:
        publish("original_deltas.csv", [deltas[k] for k in sorted(deltas)])
    for file, rows in (
        ("signals", signals),
        ("executions", executions),
        ("accounts", cohorts),
    ):
        publish(file + ".csv", rows)
        print(
            file,
            len(rows),
            Counter(
                r.get(
                    "comparison",
                    r.get("minute_comparison", r["status"] if "status" in r else ""),
                )
                for r in rows
            ),
        )


if __name__ == "__main__":
    main()

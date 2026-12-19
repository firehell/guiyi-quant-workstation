"""Recheck frozen V5 windows and PS. Merge diagnostic rows without changing the original matrix."""

from collections import Counter
import csv
import gzip
from hashlib import sha256
from datetime import date
import json
import sys

from app.backtest_center.codec import digest
from app.backtest_center.native_products import index_combination_admitted
from app.backtest_center.plus_costs import reviewed_cost_path
from scripts.research import subing_adaptive_universe47 as u
from scripts.research import subing_v5_universe as v5
from scripts.research.s8_coverage import ROOT, OUT, require, matrix, save


def read(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def warmup(market, p, code, item):
    rank, *_ = v5.source(p, item)
    days = [date.fromisoformat(r["trading_day"]) for r in rank if r["contract"] == code]
    first, last = days[0], days[-1]
    listed = market.catalog.contract_fact(p, code).listed_date
    span = market.catalog.trading_days(p, first, last)
    stream = u._frequency(
        market, p, code, "1d", listed, first, last, u.payload_hash(span), None
    )
    require(stream.get("owned_status") == "VERIFIED", "V5_OWNED_MISSING")
    clean = 0
    bad = None
    for bar in stream["bars"]:
        if bar["phase"] == "LISTING_PREFIX":
            if bar["completed"] and bar["quality"] == "VERIFIED":
                clean += 1
            else:
                clean = 0
                bad = bar
    require(bad and clean < 120, "V5_RECHECK_INPUTS")
    return f"{code} {bad['trading_day']} {bad['quality']} {clean}/120"


def dce(market, p, item):
    start, end = (date.fromisoformat(item[k]) for k in ("start", "end"))
    segments = u.phase2.ActualDominantResearchSegmentLoader(market).owner_segments(
        symbol=p, since=start, through=end
    )
    rank = {}
    missing = Counter()
    for day in market.catalog.trading_days(p, start, end):
        (c,) = [
            s.contract
            for s in segments
            if s.start_trading_day <= day <= s.end_trading_day
        ]
        rank[day] = c
    require(len(rank) == 300, "DCE_WINDOW")
    for c in sorted(set(rank.values())):
        paths = {
            reviewed_cost_path(c, minimum_order_size=flag) for flag in (False, True)
        } - {None}
        found = False
        for path in paths:
            doc = json.loads(path.read_bytes())
            rule = doc.get("evidence", {}).get("dce_market_order_quantity", {})
            found |= rule.get("order_type") == "MarketOrder" and c in rule.get(
                "contracts", ()
            )
        if not found:
            missing[c] = sum(v == c for v in rank.values())
    require(missing, "V5_ORDER_RECHECK")
    return (
        f"No verified market order rule for {sum(missing.values())}/300 days: "
        + ",".join(missing)
    )


def scan():
    pins = read(ROOT / "docs/research/subing-v5-universe.csv")
    items = v5.scope()
    rows = []
    with u.local_market() as market:
        mapping = json.loads(
            (ROOT / "output/htdy43-complete-20261218/maps/ps.json").read_bytes()
        )
        first = min(mapping)
        require(
            "2023-12-04" < first
            and market.catalog.contract_fact("ps", mapping[first]).listed_date
            > date(2023, 12, 4),
            "PS_RECHECK",
        )
        rows.append(
            dict(
                strategy="htdy",
                product="PS",
                reason="NO_RANK1",
                detail="first archived rank " + first,
            )
        )
        for pin in pins:
            p = pin["product"]
            item = items[p]
            reason = pin["status"]
            detail = pin["detail"]
            if reason in ("COMPLETE", "PRICE_MISMATCH"):
                continue
            if reason == "INDEX_NOT_ADMITTED":
                require(
                    not index_combination_admitted(p, "subing15_V5", "15m"),
                    "V5_INDEX_GATE_CHANGED",
                )
            elif reason == "WARMUP":
                detail = warmup(market, p, detail.split()[0], item)
            elif reason == "LIMIT_ONLY":
                rank, _, _, profiles = v5.source(p, item)
                codes = sorted(
                    {
                        r["contract"]
                        for r in rank
                        if "limit_" in profiles[r["contract"]].get("order_policy", "")
                    }
                )
                require(
                    codes or (p == "ao" and rank[0]["contract"] == "AO2311"),
                    "V5_LIMIT_RECHECK",
                )
                if codes:
                    detail = "limit only: " + ",".join(codes)
            elif reason == "NO_DATED_TERMS":
                reason = "ORDER_RULES_UNVERIFIED"
                detail = dce(market, p, pin)
            elif reason == "ROLL_EXIT_UNFILLED":
                for tick in (1, 2):
                    uid = pin["tick" + str(tick)]
                    raw = json.loads(
                        (v5.OUT / "blocked" / (uid + ".json")).read_bytes()
                    )
                    require(
                        raw["run_id"] == uid == digest(raw["snapshot"])
                        and raw["snapshot"]["slippage_ticks"] == tick
                        and raw["failure"] == "ROLLOVER_OLD_CLOSE_UNFILLED"
                        and raw["contract"] == "LC2401",
                        "V5_RUN",
                    )
                    orders = raw["attempts"][-1]["orders"]
                    require(
                        all(o["filled"] == 0 for o in orders)
                        and Counter(o["candidate_guard"] for o in orders)
                        == {
                            "FIRST_CANDIDATE_AT_LIMIT": 176,
                            "FIRST_CANDIDATE_ZERO_VOLUME": 45,
                        },
                        "V5_ROLL",
                    )
            else:
                raise ValueError("V5_UNKNOWN")
            rows.append(
                dict(strategy="subing", product=p.upper(), reason=reason, detail=detail)
            )
            print(p, reason, detail, flush=True)
    require(len(rows) == 23, "GAP_SCOPE")
    save("v5_ps.csv", rows)


def merge():
    extra = {(r["strategy"], r["product"]): r for r in read(OUT / "v5_ps.csv")}
    retries = {
        (r["product"].upper(), r["ticks"]): r for r in read(OUT / "donchian.csv")
    }
    from argparse import ArgumentParser

    parser = ArgumentParser()
    parser.add_argument("action", choices=("merge",))
    parser.parse_args()
    baseline = matrix()
    updated = set()
    for a in read(OUT / "dated.csv"):
        key = (a["product"].upper(), a["ticks"])
        old = retries[key]
        require(
            key not in updated
            and old["status"] == "BLOCKED"
            and old["reason"] == a["prior"] == "DONCHIAN_DATED_QUANTITY_LIMITS_MISSING"
            and old["input_sha"] == a["input_sha"],
            "WRONG_SUPPLEMENT",
        )
        updated.add(key)
        if a["status"] == "COMPLETED":
            path = OUT / a["artifact"]
            require(
                path.parent == OUT
                and path.resolve() == path
                and path.name == a["run_id"] + ".json.gz",
                "ARCHIVE_PATH",
            )
            raw = path.read_bytes()
            require(sha256(raw).hexdigest() == a["sha256"], "ARCHIVE_SHA")
            run = json.loads(gzip.decompress(raw))
            require(
                run["input_manifest_sha256"] == old["input_sha"]
                and run["snapshot"]["stress"] == {"1": 0, "2": 3}[a["ticks"]]
                and run["snapshot"]["quantity_evidence"]
                == "same_file_daily_symmetric_v1"
                and digest(run["snapshot"]) == run["configuration_id"]
                and digest(run["result"]) == run["result_sha256"]
                and run["run_id"]
                == a["run_id"]
                == digest([run["configuration_id"], run["result_sha256"]])
                and "diagnostic" not in run["result"]
                and int(a["days"]) == 12,
                "UNVERIFIED_RETRY",
            )
            retries[key] = a
        else:
            require(
                a["status"] == "BLOCKED" and a["reason"] and not a["net"],
                "FAILED_ACCOUNT",
            )
            old["artifact"] = a["reason"]
    require(len(updated) == 26, "ORDER_SCOPE")
    rows = []
    for r in baseline:
        s, p, t = r["strategy"], r["product"], r["ticks"]
        row = dict(
            strategy=s,
            net=r["net_pnl"],
            product=p,
            ticks=t,
            original=r["status"],
            current=r["status"],
            reason=r["reason"],
            detail="",
            run_id=r["run_id"],
        )
        if r["status"] == "BLOCKED":
            if s == "donchian":
                a = retries.pop((p, t))
                row.update(
                    current=a["status"],
                    net=a["net"],
                    reason=a["reason"],
                    run_id=a["run_id"],
                    detail=a["artifact"],
                )
            else:
                a = extra[s, p]
                require(s == "htdy" or a["reason"] == r["reason"], "GAP_CHANGED")
                row.update(reason=a["reason"], detail=a["detail"])
        rows.append(row)
    require(
        not retries
        and len(rows) == 258
        and sum(r["original"] == "BLOCKED" for r in rows) == 104,
        "MATRIX",
    )
    save("matrix.csv", rows)
    print(Counter((r["strategy"], r["current"]) for r in rows))


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    require(OUT.resolve() == OUT, "OUTPUT")
    scan() if len(sys.argv) == 1 else merge()

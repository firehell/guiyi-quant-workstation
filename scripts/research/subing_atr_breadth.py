"""Attribute archived V5+ATR rounds by earlier activity and sector direction. No trading or replays."""
import csv
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path

from app.backtest_center.codec import digest
from app.market_data.product_taxonomy import load_product_taxonomy
from scripts.research.subing_v5_audit import check, load, reconcile
from scripts.research.subing_v5_revision import PRODUCTS as REVISED, REV
from scripts.research.subing_v5_universe import OUT as ARCHIVE, source

ROOT = Path(__file__).resolve().parents[2] / "output"
GATES = ROOT / "strategy-gates-20261218"
OUT = ROOT / "subing-attribution-20261222/breadth"
PRODUCTS = "ap c cf cj fg i j jm lh m ma oi p pk pp sa sr ta ur v".split()
# Pins cover the 40 Run IDs, 20 rank hashes and 94 physical contract digests, including revision-02.
PIN = "6621f7764375d4c72eea03c46e1e694ccdbe325f6fb4e3b6ac19d44baec52473"
AT = datetime.fromisoformat


def directory(p):
    return REV if p in REVISED else ARCHIVE


def evidence():
    with (GATES / "独立核算.csv").open(encoding="utf-8-sig") as stream:
        selected = [x for x in csv.DictReader(stream) if x["过滤"] == "atr" and x["账户"] in PRODUCTS]
    ids = {x["账户"] + "/" + x["跳"]: x["Run"] for x in selected}
    manifests = {p: json.loads((directory(p) / "inputs" / (p + ".json")).read_bytes()) for p in PRODUCTS}
    check(len(selected) == len(ids) == 40 and digest([ids, manifests]) == PIN, "ARCHIVE_CHANGED")
    return ids, manifests


def verified(bar):
    return (bar["quality"] == "VERIFIED" and bar["completed"] is True
            and AT(bar["bar_end"]) <= AT(bar["confirmed_at"]))


def change(today, previous, owner):
    """Same-contract daily change on the rank-1 day. Never splice two contracts across a roll."""
    if not (today and previous and verified(today) and verified(previous)):
        return None
    check(today["trading_day"] == owner["trading_day"] and today["phase"] == "OWNED"
          and previous["trading_day"] == owner["source_day"] < today["trading_day"]
          and AT(previous["confirmed_at"]) < AT(owner["first_session_open"]) < AT(today["bar_end"]),
          "DAILY_PREFIX")
    a, b = D(previous["close"]), D(today["close"])
    check(a > 0 and b > 0, "INVALID_CLOSE")
    return b / a - 1


def market(p, manifest, scope):
    rank, *_ = source(p, scope)
    owners = {r["trading_day"]: r for r in rank}
    days = list(owners)
    check(len(days) == 300 and days == sorted(days) and (days[0], days[-1]) == ("2023-01-03", "2024-03-29")
          and digest(rank) == manifest["rank"]
          and {x["contract"] for x in rank} == manifest["pins"].keys(), "RANK_SCOPE")
    daily, signals = {}, {}
    for contract, pin in manifest["pins"].items():
        raw = gzip.decompress((directory(p) / "segments" / (pin + ".gz")).read_bytes())
        check(sha256(raw).hexdigest() == pin, "SEGMENT_HASH")
        data = json.loads(raw)
        series = data["frequencies"]
        check(data["product"] == p and data["physical_contract"] == contract
              and all(series[f]["owned_status"] == "VERIFIED" for f in ("1d", "15m")), "SEGMENT_IDENTITY")
        bars = series["1d"]["bars"]
        by_day = {b["trading_day"]: b for b in bars}
        check(len(bars) == len(by_day), "DAILY_DUPLICATE")
        for day, owner in owners.items():
            if owner["contract"] == contract:
                bar = by_day.get(day)
                rate = change(bar, by_day.get(owner["source_day"]), owner)
                daily[day] = (rate, AT(bar["confirmed_at"]) if rate is not None else None)
        for b in series["15m"]["bars"]:
            if b["phase"] != "OWNED":
                continue
            day, at = b["trading_day"], b["bar_end"]
            check(verified(b) and owners[day]["contract"] == contract
                  and AT(owners[day]["first_session_open"]) < AT(at) and at not in signals, "SIGNAL_CLOCK")
            signals[at] = (day, contract, b["source"])
    return days, daily, signals


def account(p, tick, uid, manifest, days, signals):
    snap, result = load(uid, GATES / "subing/output/subing-v5-universe/runs")
    study = snap["universe"]
    check(snap["product"] == study["factor_name"] == p and study["factor_gate"] == "atr"
          and snap["variant"] == "V5" and snap["decision_policy"] == "subing15_V5"
          and snap["slippage_ticks"] == tick and snap["rank"] == study["rank"] == manifest["rank"]
          and snap["factors"] == manifest["pins"] and [v["trading_day"] for v in result["equity"]] == days,
          "RUN_IDENTITY")
    pin = study["factor_pin"]
    factors = json.loads((GATES / f"{p}-{pin}.json").read_bytes())
    check(digest(factors) == pin, "FACTOR_PIN")
    report = result["report"]
    candidates, used = [], set()
    for a in report["filters"]:
        origin = a["origin"]
        check(origin == a["at"] and signals[origin][1:] == (a["contract"], a["source"]), "SOURCE_SIGNAL")
        if a["side"] == "LONG" or a["color"] == "SHORT":
            key = f"{a['contract']}@{int(AT(origin).timestamp())}"
            used.add(key)
            allow = factors[key][1]
            check(allow is None or type(allow) is bool, "ATR_FLAG")
            if allow is False:  # Explicit unknowns were retained in the original study.
                continue
        candidates.append(a)
    check(used == factors.keys(), "ATR_SCOPE")
    _, rounds, _ = reconcile(dict(result, report=dict(report, filters=candidates)), "V5")
    return [dict(tick=tick, product=p, day=signals[at][0], contract=signals[at][1],
                 origin=at, side=side, closed=closed, net=net, run=uid)
            for at, (net, closed, side) in rounds.items()]


def active_names(moves):
    """Rank 1 + count strictly greater. Equal magnitudes share a rank."""
    if None in moves.values():
        return None
    return {p for p, r in moves.items() if abs(r) > D(".01")
            and sum(abs(other) > abs(r) for other in moves.values()) < 10}


def classify(row, days, returns, sectors):
    p, i = row["product"], days.index(row["day"])
    peers = {q for q in sectors if q != p and sectors[q] == sectors[p]}
    hits, same = [], None
    direction = 1 if row["side"] == "LONG" else -1
    for day in days[max(0, i - 5):i]:
        moves = {}
        for q, history in returns.items():
            rate, known = history[day]
            if rate is not None:
                check(known < AT(row["origin"]), "FUTURE_CLOSE")
            moves[q] = rate
        top = active_names(moves)
        if top is not None:
            hits.append(p in top)
        if day == days[i - 1] and peers and all(moves[q] is not None for q in peers):
            same = sum(direction * moves[q] > 0 for q in peers)
    return dict(row, hits=sum(hits) if len(hits) == 5 else None,
                active=sum(hits) >= 2 if len(hits) == 5 else None, sector=sectors[p],
                peers=len(peers), agreeing=same, aligned=same * 2 > len(peers) if same is not None else None)


def stats(rows):
    closed = [r for r in rows if r["closed"]]
    wins = sum(r["net"] > 0 for r in closed)
    losses = sum(r["net"] < 0 for r in closed)
    net = sum((r["net"] for r in closed), D(0))
    return dict(closed=len(closed), wins=wins, losses=losses, flat=len(closed)-wins-losses,
                win_pct=round(D(wins)*100/len(closed), 2) if closed else None, net=net,
                unclosed=len(rows)-len(closed), open_mark=sum((r["net"] for r in rows), D(0))-net)


def groups(rows):
    yield "all", rows
    for key in ("active", "aligned"):
        for val in (True, False, None):
            yield f"{key}_{val}", [r for r in rows if r[key] is val]
    yield "both", [r for r in rows if r["active"] and r["aligned"]]


def summary(rows):
    for tick in (1, 2):
        for key, group in groups([r for r in rows if r["tick"] == tick]):
            by = Counter()
            for r in group:
                if r["closed"]:
                    by[r["product"]] += r["net"]
            best = max(by, key=by.get) if by and max(by.values()) > 0 else None
            excluded = [r for r in group if r["product"] != best]
            yield dict(tick=tick, group=key, **stats(group), best=best,
                       **{"ex_best_"+k: v for k, v in stats(excluded).items()})


def write(name, rows):
    path = OUT / name
    check(path.resolve() == path, "REPORT_PATH")
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    ids, manifests = evidence()
    scope = json.loads((ARCHIVE / "scope.json").read_bytes())
    taxonomy = load_product_taxonomy()
    sectors = {p: taxonomy[p].sector for p in PRODUCTS}
    check(digest(sectors) == "4bbbb8b1840b1f53dc0f3b68bd3cdc9186fd3fcf72a8ad116d61ef6806fb6c8c", "SECTOR_DRIFT")
    days, returns, rounds = None, {}, []
    for p in PRODUCTS:
        calendar, returns[p], signals = market(p, manifests[p], scope[p])
        check(days is None or days == calendar, "COMMON_WINDOW")
        days = calendar
        for tick in (1, 2):
            rounds.extend(account(p, tick, ids[f"{p}/{tick}"], manifests[p], days, signals))
    rows = [classify(r, days, returns, sectors) for r in rounds]
    summary_rows = list(summary(rows))
    products = [dict(tick=t, group=k, product=p, **stats([r for r in g if r["product"] == p]))
                for t in (1, 2) for k, g in groups([r for r in rows if r["tick"] == t]) for p in PRODUCTS]
    check(OUT.resolve() == OUT, "OUTPUT_PATH")
    OUT.mkdir(parents=True, exist_ok=True)
    write("rounds.csv", rows)
    write("attribution.csv", summary_rows)
    write("products.csv", products)
    print("Archived V5+ATR attribution only. Closed net excludes open rounds. No selection backtest.")
    print("Missing daily returns:", sum(r is None for history in returns.values() for r, _ in history.values()))
    for s in summary_rows:
        print(s["tick"], s["group"], s["closed"], s["wins"], s["losses"], s["net"], s["best"], s["ex_best_net"])


if __name__ == "__main__":
    main()

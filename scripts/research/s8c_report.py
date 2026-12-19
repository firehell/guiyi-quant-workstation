"""Audit batch 8.5 native results and summarize independent scan coverage."""

from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta
from decimal import Decimal as D
import gzip
from hashlib import sha256
import io
import json
import re
import sys

from app.backtest_center.codec import digest
from app.research_center.htdy_portfolios import NATIVE, project
from scripts.research import sprint_factors
from scripts.research.s8c_bench import (
    CODE,
    ROOT,
    OUT,
    CASES,
    POLICY,
    accept,
    key,
    pin,
    require,
    seal,
)
from scripts.research.sprint_matrix import lifecycle
from scripts.research.sprint_stress import impact
from scripts.research.sprint_compare import execution, submissions

ARCHIVE = ROOT / "output"
TOTAL_SCAN = "8f3644c338c0c33c4529e78e6f4ad1774c16066748f78cc2e118cefdd5fc2053"
INPUT_INDEX = "cff7ca69ef4bdd669014578bcb2d031c7834f6ee8d7fd4a5a8f8b84f2fd543c5"
IRON_INDEX = "a972e603ba2e66e8918d20328d0fa3960d25bc4347cae3b2e3e734c33f2685eb"
A_INDEX = "7d0c384d7955c632ce6208d8a29b515e921fb47f76720639773dc5275b088538"
SOURCE = ARCHIVE / "strategy-gates-20261218"
SEEN = {"UR": ("base", "ur_volume"), "JM": ("base", "atr")}
AMPLITUDE = set("atr stddev volume_ratio vol1 xma_width er20".split())
DIRECTION = AMPLITUDE | set(
    "ema10 ema21 ema60 trend_direction macd obv boll channel20 xma_pos breakout b10 ma35_45 cross near_cross htdy".split()
)


def emit(name, rows):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(dict.fromkeys(k for r in rows for k in r)))
    writer.writeheader()
    writer.writerows(rows)
    seal(OUT / name, buf.getvalue().encode("utf-8-sig"))


def csv_rows(path, sha):
    require(pin(path) == sha, "INDEX_DRIFT")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def classification(r):
    if not r["p"]:
        return "样本不足"
    sign = D(r["diff3"])
    if not all(
        r[k] and sign * D(r[k]) > 0
        for k in ("ic1", "ic2", "ic3", "diff1", "diff2", "half1", "half2", "adjusted")
    ):
        return "未通过"
    if D(r["q"]) > D(".05"):
        return "同向线索"
    if (
        r["bonf"] == "True"
        and r["q_adj"]
        and D(r["q_adj"]) <= D(".05")
        and D(r["offsets"]) == 5
    ):
        return "严格复验"
    return "通过主检"


def sample(r):
    if any(not r[k] or D(r[k]) < 30 for k in ("H1", "L1", "H2", "L2", "H3", "L3")):
        return "counts"
    if any(not r[k] or D(r[k]) < 20 for k in ("weeksH", "weeksL")):
        return "weeks"
    return "eligible" if r["p"] else "undefined"


def scan():
    folder = ARCHIVE / "factor-scan-20261218"
    rows = csv_rows(folder / "all.csv", TOTAL_SCAN)
    files = csv_rows(folder / "输入核对.csv", INPUT_INDEX)
    meta = {(r["product"].upper(), r["frequency"]): r for r in files}
    require(len(meta) == len(files) == 172, "INPUT_COUNT")
    for r in files:
        path = folder / "inputs" / f"{r['product']}-{r['frequency']}.json.gz"
        require(
            path.resolve() == path
            and sha256(gzip.decompress(path.read_bytes())).hexdigest() == r["sha256"],
            "INPUT_DRIFT",
        )
    groups = defaultdict(Counter)
    counts = defaultdict(Counter)
    names = defaultdict(list)
    seen = set()
    for r in rows:
        k = tuple(r[t] for t in ["product", "frequency", "regime", "target"])
        require(
            r["status"] == classification(r)
            and (*k, r["factor"]) not in seen
            and r["factor"] in {"方向": DIRECTION, "幅度": AMPLITUDE}[k[3]]
            and r["h"] == "5",
            "SCAN_MISMATCH",
        )
        reason = sample(r)
        require((reason == "eligible") == bool(r["p"]), "ELIGIBILITY")
        counts[k][reason] += 1
        seen.add((*k, r["factor"]))
        status = r["status"]
        groups[k][status] += 1
        if status in ("严格复验", "通过主检"):
            names[k].append(
                r["factor"]
                + ("+" if D(r["diff3"]) > 0 else "-")
                + ("*" if status == "严格复验" else "")
            )
    products = set(
        (ROOT / "data/universe/active_products.txt").read_text().upper().split()
    )
    require(
        len(seen) == 23220
        and len(groups) == 1720
        and {k[0] for k in groups} == products
        and len(products) == 43,
        "SCOPE",
    )
    require(
        {k[1] for k in groups} == {"5m", "15m", "30m", "60m"}
        and {k[2] for k in groups}
        == {"全部", "往返低波", "往返高波", "趋势低波", "趋势高波"},
        "PERIOD",
    )
    output = []
    for k, c in sorted(groups.items()):
        source = meta[k[:2]]
        require(c.total() == {"方向": 21, "幅度": 6}[k[3]], "FACTOR_COUNT")
        output.append(
            dict(
                product=k[0],
                frequency=k[1],
                regime=k[2],
                target=k[3],
                first=source["first"],
                last=source["last"],
                days=source["days"],
                input_sha=source["sha256"],
                total=c.total(),
                insufficient=c["样本不足"],
                below_30=counts[k]["counts"],
                below_20_weeks=counts[k]["weeks"],
                undefined=counts[k]["undefined"],
                failed=c["未通过"],
                weak=c["同向线索"],
                main=c["通过主检"] + c["严格复验"],
                strict=c["严格复验"],
                passed=" ".join(sorted(names[k])),
            )
        )
    emit("coverage.csv", output)
    for t in ["方向", "幅度"]:
        print(t, Counter(r["status"] for r in rows if r["target"] == t))


def payload(path):
    require(path.resolve() == path, "PATH")
    raw = path.read_bytes()
    run = json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)
    require(
        digest(run["snapshot"]) == run["run_id"]
        and path.stem.split(".")[0].endswith(run["run_id"])
        and digest(run["result"]) == run.get("sha", run.get("result_sha256")),
        "RUN_INVALID",
    )
    return run["snapshot"], run["result"]


def transcript(group):
    text = (OUT / (group + ".log")).read_text()
    lines = re.findall(r"^DONE ([AI])([12]) ([a-f0-9]{64})$", text, re.M)
    expected = [(group, str(t)) for g in CASES[group] for t in (1, 2)]
    require(
        [(a, b) for a, b, _ in lines] == expected
        and len({uid for _, _, uid in lines}) == len(expected),
        "RUN_COUNT",
    )
    return {
        (g, t): uid
        for (g, t), (_, _, uid) in zip(
            [(g, t) for g in CASES[group] for t in (1, 2)], lines, strict=True
        )
    }


def records(r):
    return r["fills"] if "fills" in r else r["report"]["native_fills"]


def entries(r):
    """Group reductions by entry, and keep all still-open lifecycle marks."""
    by_id = {}
    totals = defaultdict(D)
    quantities = Counter()
    open_keys = set()
    for f in records(r):
        if f["position_effect"] == "OPEN":
            require(f["native_trade_id"] not in by_id, "DUPLICATE_FILL")
            by_id[f["native_trade_id"]] = f
    for t in r["trades"]:
        uid = t["native_entry_id"]
        f = by_id[uid]
        k = (t["contract"], t["direction"], f["signal_available_at"])
        require((f["contract"], f["direction"]) == k[:2], "ENTRY_MISMATCH")
        quantities[uid] += t["quantity"]
        if t["status"] == "OPEN":
            open_keys.add(k)
            totals[k] += D(t["unrealized_pnl"]) - D(t["fees"])
        else:
            require(t["status"] == "CLOSED", "STATE")
            totals[k] += D(t["net_pnl"])
    require(
        len(by_id) == len(totals)
        and all(quantities[uid] == f["quantity"] for uid, f in by_id.items()),
        "ENTRY_COLLISION",
    )
    return dict(totals), open_keys


def economics(r):
    return (
        execution({"fills": records(r)}),
        submissions(r.get("report", r)),
        curve(r),
    )


def original(group, tick):
    if group == "A":
        table = csv_rows(ARCHIVE / "sprint43/stress.csv", A_INDEX)
        (row,) = [
            r for r in table if r["case"] == "baseline" and r["tick"] == str(tick)
        ]
        return payload(ARCHIVE / NATIVE / f"A{tick}-{row['run_id']}.json.gz")
    table = csv_rows(ARCHIVE / "sprint43/htdy/summary.csv", IRON_INDEX)
    (row,) = [r for r in table if r["product"] == "I" and r["ticks"] == str(tick)]
    path = ROOT / row["artifact"]
    require(pin(path) == row["sha256"], "IRON_CONTROL")
    return payload(path)


def curve(r):
    if "daily" in r:
        return [(x["day"], D(x["after"]["equity"])) for x in r["daily"]]
    return [
        (x["trading_day"], D(x["equity"])) for x in r["report"]["native_settlements"]
    ]


def check_gate(group, gate, r, features):
    attempts = r.get("report", r)["attempts"]
    skipped = set()
    for a in attempts:
        if a["role"] != "SIGNAL_OPEN" or not (
            a["orders"] or a.get("reason") == "FACTOR_SKIP"
        ):
            continue
        end = a["signal_bar_end"]
        require(
            datetime.fromisoformat(end) + timedelta(seconds=2)
            == datetime.fromisoformat(a["signal_available_at"])
            < datetime.fromisoformat(a["intent_created_at"]),
            "INTENT_CLOCK",
        )
        obs = features[key(a["contract"], end)]
        if group == "UR":
            accepted = (
                gate == "base"
                or not a["contract"].startswith("UR")
                or obs[3] is not False
            )
        else:
            accepted = accept(obs, gate, a["side"])
        require(
            accepted == bool(a["orders"])
            and accepted != (a.get("reason") == "FACTOR_SKIP"),
            "GATE_DRIFT",
        )
        if not accepted:
            skipped.add(
                (
                    a["contract"],
                    "LONG" if a["side"] == 1 else "SHORT",
                    a["signal_available_at"],
                )
            )
    return skipped


def historical_ur(snapshot):
    path = ARCHIVE / "stage-review-20261218" / f"A-{snapshot['factor_pin']}.json"
    features = json.loads(path.read_bytes())
    require(digest(features) == snapshot["factor_pin"], "UR_FEATURE")
    return features


def feature_parity(current, prior):
    require(current.keys() == prior.keys(), "FEATURE_COUNT")
    for k, v in current.items():
        previous = prior[k]
        require(
            all(
                previous[i] is None or v.get(g) == previous[i]
                for i, g in enumerate(["atr", "width", "volume"], start=1)
            ),
            "FEATURE_DRIFT",
        )


def read_run(group, gate, tick, uid, features):
    from htdy_universe import summary
    from htdy_universe_audit import reconcile

    path = (
        OUT / NATIVE / f"A{tick}-{uid}.json.gz"
        if group == "A"
        else OUT / "iron" / f"i-{tick}-{uid}.json.gz"
    )
    s, r = payload(path)
    require(
        s["slip"] == tick
        and s["factor_gate"] == gate
        and s["factor_pin"] == digest(features)
        and s["gate_code"] == pin(CODE / "s8c_bench.py")
        and s["bar_code"] == pin(CODE / "phase1_newow_prefix.py")
        and s["factor_study"] == POLICY,
        "STUDY_DRIFT",
    )
    if group == "A":
        projected = project(OUT, "A" + str(tick), uid, NATIVE)
        require(projected["net"] == curve(r)[-1][1] - D(200000), "PROJECTION")
    else:
        data = json.loads((ARCHIVE / "htdy60-43-3y-20261215/i.json").read_bytes())
        require(
            s["product"] == "i"
            and digest(data["payload"]) == s["signal_sha256"] == data["sha256"],
            "IRON_INPUT",
        )
        reconcile(r, "i", data["payload"])
        summary(r, tick)
    if gate == "base":
        old, control = original(group, tick)
        require(
            old["input_sha256"] == s["input_sha256"]
            and economics(control) == economics(r),
            "BASELINE_DRIFT",
        )
        if group == "A":
            _, snap, reference, _ = previous("UR", "base", tick)
            feature_parity(features, historical_ur(snap))
            require(economics(reference) == economics(r), "UR_BASE_DRIFT")
    blocked = check_gate(group, gate, r, features)
    return path, s, r, blocked


def previous(group, gate, tick):
    h = group == "UR"
    study = "A" if h else "JM"
    index = int(gate != "base")
    dates, eq, _, _ = sprint_factors.source(study, index, tick)
    uid = sprint_factors.IDS[study][index][tick - 1]
    path = (
        ARCHIVE / "stage-review-20261218/回测原件" / f"A{tick}-{uid}.json.gz"
        if h
        else SOURCE / "long" / (uid + ".json")
    )
    s, r = payload(path)
    require(list(zip(dates, eq[1:], strict=True)) == curve(r), "HISTORY_CURVE")
    if h:
        skipped = check_gate("UR", gate, r, historical_ur(s))
    else:
        skipped = set()
        features = json.loads((SOURCE / f"jm_long-{s['factor_pin']}.json").read_bytes())
        require(digest(features) == s["factor_pin"], "JM_FEATURE")
        rep = r["report"]
        require(
            len(rep["filters"]) == 121
            and all(len(row["checks"]) == 1 for row in rep["filters"]),
            "JM_COVERAGE",
        )
        if gate == "base":
            from scripts.research.subing_v5_audit import reconcile

            reconcile(r, "V5", jm_full=True)
        fees = Counter()
        for f in records(r):
            fees[f["trading_day"]] += D(f["fee"])
            require(
                datetime.fromisoformat(f["signal_bar_end"])
                < datetime.fromisoformat(f["signal_available_at"])
                < datetime.fromisoformat(f["native_order_at"])
                < datetime.fromisoformat(f["native_fill_at"]),
                "JM_CLOCK",
            )
        require(
            all(
                fees[day["trading_day"]] == D(day["fees"])
                for day in rep["native_settlements"]
            ),
            "JM_FEES",
        )
        checks = [row["checks"][0] for row in rep["filters"]]
        eligible = [a for a in checks if a["side"] == "LONG" or a["color"] == "SHORT"]
        admitted = [
            a
            for a in eligible
            if (gate == "base" or features[key(a["contract"], a["at"])][1] is not False)
        ]
        require(
            admitted
            == [
                {k: v for k, v in a.items() if k != "status"}
                for a in rep["applications"]
            ],
            "JM_GATE",
        )
        require(
            all(
                datetime.fromisoformat(a["known60"]) < datetime.fromisoformat(a["at"])
                for a in checks
            ),
            "JM_SIGNAL",
        )
        if gate != "base":
            _, _, prior, _ = previous("JM", "base", tick)
            require(rep["filters"] == prior["report"]["filters"], "JM_TRACE_DRIFT")
            blocked_origins = {a["origin"] for a in eligible if a not in admitted}
            skipped = {
                (f["contract"], f["direction"], f["signal_available_at"])
                for f in records(prior)
                if f["position_effect"] == "OPEN" and f["origin"] in blocked_origins
            }
    return path, s, r, skipped


def partition(before, after):
    n = len(before) - 1
    require(n == len(after) - 1 and n in (726, 783), "CALENDAR")

    def change(i, j):
        return (after[j] - before[j]) - (after[i] - before[i])

    return {
        **{f"year{k + 1}": change(242 * k, 242 * (k + 1)) for k in range(3)},
        **{f"fold{k + 1}": change(242 + 121 * k, 363 + 121 * k) for k in range(4)},
        "tail57": change(726, 783) if n == 783 else None,
    }


def compare(group, gate, tick, old, new, details):
    base, base_open = old["pnl"], old["open"]
    target, target_open = new["pnl"], new["open"]
    diff = impact(base, target)
    periods = partition(old["equity"], new["equity"])
    require(
        sum(periods[f"year{i}"] for i in (1, 2, 3)) + (periods["tail57"] or 0)
        == diff["delta"]
        and diff["delta"] == new["net"] - old["net"],
        "ATTRIBUTION",
    )
    for k in sorted(set(base) | set(target)):
        if k not in target:
            kind = "avoided" if base[k] < 0 else "missed" if base[k] > 0 else "flat"
            cause = "gate" if k in new["blocked"] else "path"
        elif k not in base:
            kind, cause = "new", "path"
        else:
            kind, cause = "kept", "common"
        details.append(
            dict(
                group=group,
                gate=gate,
                tick=tick,
                contract=k[0],
                direction=k[1],
                known=k[2],
                kind=kind,
                source=cause,
                base_net=base.get(k),
                new_net=target.get(k),
                delta=target.get(k, D(0)) - base.get(k, D(0)),
                base_open=k in base_open,
                new_open=k in target_open,
                base_run=old["run_id"],
                new_run=new["run_id"],
            )
        )
    return dict(
        base_run=old["run_id"],
        dd_delta_pp=new["dd"] - old["dd"],
        **diff,
        **periods,
        improved_folds=sum(periods[f"fold{i}"] > 0 for i in range(1, 5)),
    )


def summarize(group):
    seen = group in SEEN
    if not seen:
        ids = transcript(group)
        features = json.loads((OUT / (group + ".json")).read_bytes())
    output, details = [], []
    seals = set()
    for tick in (1, 2):
        for gate in (SEEN if seen else CASES)[group]:
            path, s, r, skipped = (
                previous(group, gate, tick)
                if seen
                else read_run(group, gate, tick, ids[gate, tick], features)
            )
            days = curve(r)
            dates = [x[0] for x in days]
            require(
                len(dates) == (783 if group == "JM" else 726)
                and dates == sorted(set(dates)),
                "DAYS",
            )
            inputs = (
                (s["input_sha256"], s["factor_pin"], digest(dates))
                if seen
                else (
                    digest(
                        {k: v for k, v in s.items() if k not in ("factor_gate", "slip")}
                    ),
                    digest(dates),
                )
            )
            seals.add(inputs)
            require(len(seals) == 1, "UNPAIRED")
            equity = [D(200000 if group in ("A", "UR") else 1000000)] + [
                x[1] for x in days
            ]
            peak = equity[0]
            dd = D(0)
            for value in equity[1:]:
                peak = max(peak, value)
                dd = max(dd, 100 * (peak - value) / peak)
            pnl, open_keys = entries(r)
            closed, n, net = lifecycle(r["trades"])
            require(
                net == sum(pnl.values(), D(0)) == equity[-1] - equity[0]
                and n == len(open_keys),
                "NET",
            )
            uid = digest(s)
            record = dict(
                run_id=uid,
                pnl=pnl,
                open=open_keys,
                net=net,
                dd=dd,
                equity=equity,
                blocked=skipped,
            )
            row = dict(
                group=group,
                gate=gate,
                tick=tick,
                days=len(days),
                start=dates[0],
                end=dates[-1],
                capital=equity[0],
                net=net,
                dd_pct=dd,
                closed=len(closed),
                marked=n,
                fills=len(records(r)),
                skipped_signals=len(skipped) if group != "JM" else None,
                single_action_signals=len(features) if not seen else None,
                unknown=len([a for a in features.values() if gate not in a])
                if not seen and gate != "base"
                else None,
                run_id=uid,
                artifact=str(path.relative_to(ROOT)),
                sha256=pin(path),
            )
            if gate == "base":
                base = record
            else:
                row.update(compare(group, gate, tick, base, record, details))
            print(
                group,
                gate,
                tick,
                net,
                round(dd, 3),
                row.get("delta"),
                row.get("improved_folds"),
                flush=True,
            )
            output.append(row)
    return output, details


if __name__ == "__main__":
    require(sys.argv[1:] in ([], ["history"]), "ARGS")
    scan()
    rows, details = [], []
    for group in tuple(SEEN) if sys.argv[1:] else (*SEEN, *CASES):
        batch, trades = summarize(group)
        rows.extend(batch)
        details.extend(trades)
    prefix = "history_" if sys.argv[1:] else ""
    emit(prefix + "accounts.csv", rows)
    emit(prefix + "pairs.csv", details)

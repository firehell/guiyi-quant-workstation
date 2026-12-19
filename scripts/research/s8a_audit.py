"""Read back the exact native 8.2 accounts. No fill or balance simulation."""

import csv
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
import os
import re
from statistics import median
from tempfile import NamedTemporaryFile
from types import FunctionType

from app.backtest_center.codec import digest
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from app.research_center import htdy_portfolios as report
from app.research_result_files import safe_result_root, read_result_file
from htdy_universe import ARCHIVE_SHA, SOURCE
from s8a_universe import BASE, CAPITAL, CASES, CODE, CONTROL, EXTRA, OUT, config
from sprint_compare import execution, submissions
from sprint_portfolio_audit import check, verify_retries
from sprint_stress import impact

# code_digest includes all quant-core sources. Replacing just the three
# htdy_paper/{__init__,local,session}.py files from 4e2e22042 with their
# 7d7d110bb versions recovers the older digest. Both are independently pinned.
CONTROL_CODE = "4c638dcec80c365c1f90d581d9f581365c6756a3ed7576531e141edba9cbb10d"
STUDY_CODE = "82d8043b3d599cd482f9960978e53f26d740f26bc6cef5ffd0929a1de5c844fb"


def read(file):
    safe_result_root(file.parent)
    return read_result_file(file)


def artifact(folder, case, tick, uid):
    check(
        case in CASES and tick in CONTROL and re.fullmatch("[a-f0-9]{64}", uid),
        "INVALID_RUN",
    )
    stem = folder / f"{case}{tick}-{uid}"
    original = read(stem.with_suffix(".json.gz"))
    obj = json.loads(report.unpack(original))
    s, r = obj["snapshot"], obj["result"]
    stream = read(stem.with_suffix(".minutes.gz"))
    check(
        digest(s) == obj["run_id"] == uid
        and digest(r) == obj["sha"]
        and sha256(stream).hexdigest() == r["minute_sha"]
        and s["group"] == case
        and s["policy"] == report.NATIVE_POLICY
        and s["reservation_policy"] == "native_accepted_open_v1"
        and s["since"] == "2023-12-03"
        and s["through"] == "2026-12-02"
        and s["input_sha256"] == digest(s["inputs"])
        and set(s["inputs"]) == set(s["execution_slices"]) == set(CASES[case])
        and all(
            s[k] == (str(v) if k == "capital" else v)
            for k, v in config(case, tick).items()
        ),
        "ACCOUNT_DRIFT",
    )
    return s, r, stream, sha256(original).hexdigest()


def verify_inputs(s, prior):
    check(
        s["script"] == sha256(read(CODE / "s8a_universe.py")).hexdigest()
        and s["study"] == "s8a_fixed_six_slots_v1"
        and prior["native_code_sha256"] == CONTROL_CODE
        and s["native_code_sha256"] == STUDY_CODE
        and s["extra_terms_adapter"]
        == ARCHIVE_SHA
        == sha256(read(SOURCE / "run.py")).hexdigest()
        and s["adapters"]["htdy_portfolio_native.py"] == prior["script"]
        and set(s["adapters"])
        == set(prior["adapters"])
        | {"htdy_portfolio_native.py", "htdy_universe.py", "newow_period_native.py"}
        and all(
            s[k] == prior[k]
            for k in (
                "bundle_revision",
                "engine",
                "rollover",
                "runner",
                "terms_code",
            )
        )
        and all(s["adapters"][p] == v for p, v in prior["adapters"].items())
        and all(
            sha256(read(CODE / p)).hexdigest() == v for p, v in s["adapters"].items()
        ),
        "ENGINE_DRIFT",
    )
    for p, pin in s["inputs"].items():
        slices = s["execution_slices"][p]
        if p in BASE:
            check(
                pin == prior["inputs"][p] and slices == prior["execution_slices"][p],
                "INPUT_DRIFT",
            )
        else:
            check(
                EXTRA[p + ".60m"]
                == digest(
                    [pin, slices, s["bundle_revision"], s["engine"], s["rollover"]]
                ),
                "EXTENSION_DRIFT",
            )


def verify_control(r, stream, old, old_stream):
    check(
        execution(r) == execution(old)
        and submissions(r) == submissions(old)
        and r["daily"] == old["daily"]
        and report.unpack(stream) == report.unpack(old_stream),
        "A_CONTROL_DRIFT",
    )


def scoped_projection(products, r, stream, cfg):
    # Reuse the research center's trade, settlement and minute-level verifiers
    # with only their six-symbol namespace changed, never its live registry.
    scope = {**vars(report), "PRODUCTS": tuple(sorted(products))}
    for f in (report.product, report.verify_trades, report.minutes, report.settlements):
        scope[f.__name__] = FunctionType(f.__code__, scope)
    verify_retries(r["attempts"])
    trades, flow, inventory = scope["verify_trades"](r, cfg, independent=True)
    risk, peaks = scope["minutes"](stream, r, D(CAPITAL), flow)
    perf = scope["settlements"](r, D(CAPITAL), peaks, inventory)
    check(
        risk["max_held"] <= cfg["max_positions"]
        and perf["days"][0]["day"] == "2023-12-04"
        and perf["days"][-1]["day"] == "2026-12-02"
        and sum(perf["contribution"].values()) == trades["net"]
        and all(
            sum(t["net"] for t in trades["trades"] if t["product"] == p) == n
            for p, n in perf["contribution"].items()
        ),
        "ATTRIBUTION_DRIFT",
    )
    return trades | risk | perf


def cohort(result, positions):
    signals = {
        f["native_trade_id"]: f["signal_available_at"]
        for f in result["fills"]
        if f["position_effect"] == "OPEN"
    }
    trades = {}
    for t in positions:
        key = (t["contract"], t["direction"], signals.pop(t["entry_id"]))
        check(key not in trades, "DUPLICATE_SIGNAL")
        trades[key] = t["net"]
    check(not signals, "DANGLING_FILL")
    return trades


def attribution(before, after, original, trades):
    """Separate constituent P&L from changes in the surviving contracts.

    The concentration diagnostic omits winning signal differences only from the
    arithmetic total. It does not regenerate any trading or account path.
    """
    diff = impact(original, trades)
    zero = D(0)
    direct = sum((after[p] for p in after.keys() - before.keys()), zero) - sum(
        (before[p] for p in before.keys() - after.keys()), zero
    )
    spillover = sum((after[p] - before[p] for p in after.keys() & before.keys()), zero)
    check(direct + spillover == diff["delta"], "MARGINAL_DRIFT")
    uplifts = sorted(
        (
            trades.get(key, zero) - original.get(key, zero)
            for key in original.keys() | trades.keys()
            if trades.get(key, zero) > original.get(key, zero)
        ),
        reverse=True,
    )
    return dict(
        **diff,
        direct=direct,
        spillover=spillover,
        delta_ex_best=diff["delta"] - sum(uplifts[:1], zero),
        delta_ex_top5=diff["delta"] - sum(uplifts[:5], zero),
    )


def segment_changes(daily):
    equity = [D(CAPITAL), *(r["equity"] for r in daily)]
    check(len(daily) == 726, "PARTIAL_PERIOD")
    periods = {
        f"block{j + 1}": equity[i + 242] - equity[i]
        for j, i in enumerate(range(0, 726, 242))
    }
    folds = {
        f"fold{j + 1}": equity[i + 121] - equity[i]
        for j, i in enumerate(range(242, 726, 121))
    }
    check(periods["block2"] + periods["block3"] == sum(folds.values()), "FOLD_DRIFT")
    return periods | folds


def rolling(daily, reference, width):
    """Settled P&L changes and paired deltas over overlapping windows."""
    check(0 < width <= len(daily) == len(reference), "ROLLING_SPAN")
    equity = [D(CAPITAL), *(day["equity"] for day in daily)]
    base = [D(CAPITAL), *(day["equity"] for day in reference)]
    ends = range(width, len(equity))
    net = [equity[i] - equity[i - width] for i in ends]
    delta = [v - (base[i] - base[i - width]) for i, v in zip(ends, net, strict=True)]
    worst = delta.index(min(delta))
    return dict(
        width=width,
        windows=len(net),
        positive=sum(v > 0 for v in net),
        worst_net=min(net),
        median_net=median(net),
        ahead=sum(v > 0 for v in delta),
        tied=delta.count(0),
        worst_delta=min(delta),
        median_delta=median(delta),
        best_delta=max(delta),
        worst_delta_from=daily[worst]["day"],
        worst_delta_to=daily[worst + width - 1]["day"],
    )


def classify(rows):
    check(
        len(rows) == 2
        and {r["tick"] for r in rows} == {1, 2}
        and rows[0]["case"] == rows[1]["case"],
        "NOT_PAIRED",
    )
    if rows[0]["case"] == "A":
        return "原版"
    if all(
        r["delta"] > 0 and r["positive_folds"] >= 3 and r["dd_delta_pp"] <= 0
        for r in rows
    ):
        return "优先复验"
    return "未达优先条件"


def write(name, rows):
    check(rows and OUT.resolve() == OUT, "EMPTY_OR_INVALID_OUTPUT")
    with NamedTemporaryFile(
        dir=OUT, mode="w", encoding="utf-8-sig", newline="", delete=False
    ) as tmp:
        writer = csv.DictWriter(tmp, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp.name, OUT / name)


def audit():
    done = re.findall(
        r"^DONE (\w+) ([a-f0-9]{64})$", read(OUT / "engine.log").decode(), re.M
    )
    check(
        [label for label, _ in done] == [f"{c}{t}" for c in CASES for t in CONTROL],
        "INCOMPLETE_GRID",
    )
    controls, snapshots = {}, {}
    summary, contribution, affected, daily, windows = [], [], [], [], []
    for label, uid in done:
        case, tick = label[:-1], int(label[-1])
        ident = dict(case=case, tick=tick, run_id=uid)
        s, r, stream, sha = artifact(OUT, case, tick, uid)
        if case == "A":
            prior, old, old_stream, _ = artifact(
                report.OUTPUT / report.NATIVE, case, tick, CONTROL[tick]
            )
            verify_control(r, stream, old, old_stream)
            snapshots[tick] = prior
        verify_inputs(s, snapshots[tick])
        d = scoped_projection(CASES[case], r, stream, config(case, tick))
        trades = cohort(r, d["trades"])
        segments = segment_changes(d["days"])
        if case == "A":
            controls[tick] = d, trades, segments
        reference, original, original_segments = controls[tick]
        folds = {
            f"{key}_delta": value - original_segments[key]
            for key, value in segments.items()
            if key.startswith("fold")
        }
        diff = attribution(
            reference["contribution"], d["contribution"], original, trades
        )
        check(diff["delta"] == d["net"] - reference["net"], "CHANGE_MISMATCH")
        for contract, direction, signal in sorted(original.keys() | trades.keys()):
            key = contract, direction, signal
            if trades.get(key) != original.get(key):
                affected.append(
                    dict(
                        **ident,
                        contract=contract,
                        direction=direction,
                        signal=signal,
                        original=original.get(key),
                        current=trades.get(key),
                        delta=trades.get(key, D(0)) - original.get(key, D(0)),
                    )
                )
        for p in sorted(set(BASE) | set(CASES[case])):
            before, after = reference["contribution"].get(p), d["contribution"].get(p)
            contribution.append(
                dict(
                    **ident,
                    product=p.upper(),
                    original=before,
                    current=after,
                    delta=(after or D(0)) - (before or D(0)),
                    closed=sum(
                        t["exit_id"] is not None
                        for t in d["trades"]
                        if t["product"] == p
                    ),
                )
            )
        for row, base in zip(d["days"], reference["days"], strict=True):
            check(base["day"] == row["day"], "CALENDAR_DRIFT")
            daily.append(
                dict(
                    **ident,
                    **{k: v for k, v in row.items() if k != "changes"},
                    vs_A=row["pnl"] - base["pnl"],
                    **{p: row["changes"].get(p) for p in (*BASE, "ma", "pp")},
                )
            )
        for width in (121, 242):
            windows.append(ident | rolling(d["days"], reference["days"], width))
        summary.append(
            dict(
                **ident,
                net=d["net"],
                dd_pct=d["drawdown"] * 100,
                minute_dd_pct=d["minute_drawdown"] * 100,
                peak_usage_pct=d["peak_usage"] * 100,
                min_cash=d["min_cash"],
                max_held=d["max_held"],
                minutes=d["minutes"],
                days=len(d["days"]),
                attempts=len(r["attempts"]),
                fills=len(r["fills"]),
                closed=d["closed"],
                open=len(d["trades"]) - d["closed"],
                position_limit=sum(
                    a.get("reason") == "POSITION_LIMIT" for a in r["attempts"]
                ),
                commission=d["commission"],
                slippage=d["execution_cost"],
                dd_delta_pp=(d["drawdown"] - reference["drawdown"]) * 100,
                **segments,
                **folds,
                positive_folds=sum(v > 0 for v in folds.values()),
                **diff,
                artifact=f"{label}-{uid}.json.gz",
                sha256=sha,
                minute_sha256=r["minute_sha"],
            )
        )
        if tick == 2:
            for row in summary[-2:]:
                row["assessment"] = classify(summary[-2:])
        print(label, d["net"], diff["delta"], flush=True)
    for name, rows in (
        ("daily.csv", daily),
        ("rolling.csv", windows),
        ("contribution.csv", contribution),
        ("affected.csv", affected),
        ("summary.csv", summary),
    ):
        write(name, rows)


if __name__ == "__main__":
    with localcontext(MONEY_CONTEXT):
        audit()

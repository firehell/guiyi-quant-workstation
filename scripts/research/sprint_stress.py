"""Paired A-only diagnostics through the native portfolio entry point, with no change to the account."""

import csv
import fcntl
import io
import os
import sys
import sysconfig
import json
import re
from decimal import Decimal
from pathlib import Path

from scripts.research.htdy_portfolio import configurations, ROOT, require

CASES = {
    "baseline": "--ticks 1 2",
    "fee150": "--commission 1.5 --ticks 2",
    "fee200": "--commission 2 --ticks 3",
    "delay": "--delay 62 --ticks 1 2",
    "atr_equity": "--risk-policy atr_equity --ticks 1 2",
    "atr_fixed": "--risk-policy atr_fixed --ticks 1 2",
    "sector": "--risk-policy sector --ticks 1 2",
    "pause": "--risk-policy pause --ticks 1 2",
    "max3": "--max-positions 3 --ticks 1 2",
    "max4": "--max-positions 4 --ticks 1 2",
    "max5": "--max-positions 5 --ticks 1 2",
}
OUT = ROOT / "output/sprint43"


def plan():
    return [
        (name, config)
        for name, opts in CASES.items()
        for _, config in configurations(["--group", "A", *opts.split()])
    ]


def run():
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory
    from app.research_center.htdy_portfolios import frozen_bundle

    values, _ = profile(runtime_directory() / PROFILE)
    python = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    cfg = [("A", c) for _, c in plan()]
    env = {
        **os.environ,
        **{k: values[k] for k in PLUS},
        "GUIYI_BACKTEST_PLUS_BUNDLE": str(frozen_bundle(ROOT / "output")),
        "HTDY_API_LIB": sysconfig.get_path("purelib"),
    }
    os.chdir(ROOT)
    OUT.mkdir(parents=True, exist_ok=True)
    # Capture only the explicit run keys returned by the native driver.
    log = OUT / "stress.log"
    require(log.resolve() == log)
    with log.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print("PLAN", len(cfg), file=f, flush=True)
        os.dup2(f.fileno(), 1)
    os.execve(
        python,
        [
            python,
            "-B",
            "-u",
            str(Path(__file__).with_name("htdy_portfolio_native.py")),
            json.dumps(cfg),
        ],
        env,
    )


def positions(report, identities):
    from app.research_center.htdy_portfolios import NATIVE, unpack
    from app.research_result_files import read_result_file, safe_result_root
    from hashlib import sha256

    base = safe_result_root(ROOT / "output" / NATIVE)
    raw = read_result_file(
        base / (report["label"] + "-" + report["run_id"] + ".json.gz")
    )
    require(sha256(raw).hexdigest() == report["sha"], "RAW_DRIFT")
    from app.backtest_center.codec import digest

    obj = json.loads(unpack(raw))
    s = obj["snapshot"]
    identities.add(
        digest(
            [
                s[k]
                for k in (
                    "policy",
                    "script",
                    "runner",
                    "adapters",
                    "engine",
                    "input_sha256",
                    "execution_slices",
                    "since",
                    "through",
                )
            ]
        )
    )
    require(len(identities) == 1, "STRESS_INPUT_DRIFT")
    fills = obj["result"]["fills"]
    signals = {
        f["native_trade_id"]: f["signal_available_at"]
        for f in fills
        if f["position_effect"] == "OPEN"
    }
    trades = report["trades"]
    by_key = {}
    for t in trades:
        key = (t["contract"], t["direction"], signals.pop(t["entry_id"]))
        require(key not in by_key, "DUPLICATE_ACCOUNT_ENTRY")
        by_key[key] = t["net"]
    require(not signals, "UNBOUND_ENTRY")
    return by_key


def impact(before, after):
    missing = before.keys() - after.keys()
    extra = after.keys() - before.keys()
    kept = after.keys() & before.keys()
    zero = Decimal(0)
    avoided = [-before[k] for k in missing if before[k] < 0]
    missed = [before[k] for k in missing if before[k] > 0]
    avoid = sum(avoided, zero)
    miss = sum(missed, zero)
    change = sum((after[k] - before[k] for k in kept), zero)
    new = sum((after[k] for k in extra), zero)
    delta = sum(after.values(), zero) - sum(before.values(), zero)
    require(change + new + avoid - miss == delta, "IMPACT_DRIFT")
    return dict(
        avoided_n=len(avoided),
        avoided=avoid,
        missed_n=len(missed),
        missed=miss,
        unchanged_or_modified=len(kept),
        kept_delta=change,
        new_n=len(extra),
        new_net=new,
        delta=delta,
    )


def report():
    from app.research_center.htdy_portfolios import project, NATIVE
    from scripts.research.sprint_matrix import publish

    log = OUT / "stress.log"
    require(log.resolve() == log)
    with log.open() as f:
        fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        transcript = f.read().split("PLAN ")[-1]
    ids = re.findall(
        r"^DONE (A[123]) ([a-f0-9]{64})$",
        transcript,
        re.M,
    )
    require(len(ids) == len(set(ids)) == len(plan()))
    rows = []
    baselines = {}
    identities = set()
    for (label, uid), (case, c) in zip(ids, plan(), strict=True):
        d = project(ROOT / "output", label, uid, NATIVE)
        from guiyi_quant.htdy_paper.execution import INDEPENDENT

        require(
            d["config"] == c
            and d["execution_policy"] == INDEPENDENT
            and len(d["days"]) == 726
        )
        eq = [Decimal(c["capital"])] + [r["equity"] for r in d["days"]]
        test = {
            f"fold{j}": eq[i + 121] - eq[i]
            for j, i in enumerate(range(242, 726, 121), 1)
        }
        row = dict(
            case=case,
            tick=c["slip"],
            net=d["net"],
            dd_pct=d["drawdown"] * 100,
            minute_dd_pct=d["minute_drawdown"] * 100,
            peak_usage_pct=d["peak_usage"] * 100,
            closed=d["closed"],
            commission=d["commission"],
            slippage=d["execution_cost"],
            **test,
            run_id=uid,
        )
        by_signal = positions(d, identities)
        if case == "baseline":
            baselines[c["slip"]] = by_signal
        elif case not in ("fee150", "fee200", "delay"):
            row.update(impact(baselines[c["slip"]], by_signal))
        print(case, c["slip"], d["net"], flush=True)
        rows.append(row)
    buf = io.StringIO()
    w = csv.DictWriter(buf, list(dict.fromkeys(k for r in rows for k in r)))
    w.writeheader()
    w.writerows(rows)
    publish("stress.csv", buf.getvalue().encode("utf-8-sig"))


if __name__ == "__main__":
    require(sys.argv[1:] in ([], ["--report"]))
    report() if len(sys.argv) > 1 else run()

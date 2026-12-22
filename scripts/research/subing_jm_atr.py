"""Read back the sole SuBing research candidate from pinned Backtest Center results."""
import argparse
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path

from app.backtest_center.codec import digest
from app.research_center.subing_jm_atr import RESEARCH_ID, RUNS

OUTPUT = Path(__file__).resolve().parents[2] / "output"
WINDOWS = {
    "holdout": ("jm-v5-oos-20261222/runs", "2022-01-04", "2022-12-30", 242),
    "development": ("strategy-gates-20261218/long", "2023-01-03", "2026-03-31", 783),
}


def atr_entries(candidates: list[dict], factors: dict) -> list[dict]:
    """Apply the frozen 5m decision to new V5 entries only. Missing evidence is an error."""
    from scripts.research.subing_v5_transfer import entry_schedule

    by_time = {datetime.fromisoformat(row["at"]): row for row in candidates}
    if len(by_time) != len(candidates) or any(
        not row["contract"].startswith("JM") or row["wait"] != 0 or row["v2"] is not True
        or at.utcoffset() is None or datetime.fromisoformat(row["known60"]) >= at
        for at, row in by_time.items()
    ):
        raise ValueError("SUBING_ATR_SIGNAL")
    accepted = []
    used = set()
    for at, row in sorted(entry_schedule(by_time, "V5").items()):
        key = f"{row['contract']}@{int(at.timestamp())}"
        used.add(key)
        if key not in factors or len(factors[key]) != 4:
            raise ValueError("SUBING_ATR_EVIDENCE")
        decision = factors[key][1]
        if decision is not True and decision is not False and decision is not None:
            raise ValueError("SUBING_ATR_EVIDENCE")
        # The original experiment retained an entry when it explicitly recorded unknown.
        if decision is not False:
            accepted.append(row)
    if used != set(factors):
        raise ValueError("SUBING_ATR_SCOPE")
    return accepted


def verify_entries(window: str, snap: dict, report: dict) -> None:
    candidates = report["filters"]
    if window == "holdout":
        pin = snap["universe"]["factors"]
        path = OUTPUT / "jm-v5-oos-20261222/gates.json"
    else:
        pin = snap["factor_pin"]
        path = OUTPUT / "strategy-gates-20261218" / f"jm_long-{pin}.json"
        if any(len(row["checks"]) != 1 for row in candidates):
            raise ValueError("SUBING_ATR_CHECKS")
        candidates = [row["checks"][0] for row in candidates]
    if path.resolve() != path:
        raise ValueError("SUBING_ATR_PATH")
    factors = json.loads(path.read_bytes())
    actual = [{k: v for k, v in row.items() if k != "status"} for row in report["applications"]]
    if digest(factors) != pin or atr_entries(candidates, factors) != actual:
        raise ValueError("SUBING_ATR_APPLICATIONS")


def read_account(window: str, ticks: int) -> dict:
    directory, start, end, days = WINDOWS[window]
    if ticks not in (1, 2):
        raise ValueError("SUBING_ATR_COST")
    uid = RUNS[window][ticks - 1]
    path = OUTPUT / directory / (uid + ".json")
    if path.resolve() != path or not path.is_file():
        raise ValueError("SUBING_ATR_MISSING")
    data = json.loads(path.read_bytes())
    snap, result = data["snapshot"], data["result"]
    if not (digest(snap) == data["run_id"] == uid and digest(result) == data["result_sha256"]
            and snap["factor_gate"] == "atr" and snap["variant"] == "V5"
            and snap["slippage_ticks"] == ticks and snap["money_policy"]["initial"] == "1000000"):
        raise ValueError("SUBING_ATR_IDENTITY")
    verify_entries(window, snap, result["report"])
    curve = result["equity"]
    dates = [row["trading_day"] for row in curve]
    if (len(dates) != days or dates != sorted(set(dates)) or (dates[0], dates[-1]) != (start, end)
            or result["report"]["terminal_position"] is not None):
        raise ValueError("SUBING_ATR_WINDOW")
    metrics = result["summary"]["metrics"]
    initial = peak = Decimal("1000000")
    drawdown = Decimal(0)
    for mark in curve:
        equity = Decimal(mark["equity"])
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
    if (equity - initial != Decimal(metrics["net_return"]["value"]) * initial
            or abs(drawdown - Decimal(metrics["max_drawdown"]["value"])) > Decimal("1e-15")):
        raise ValueError("SUBING_ATR_EQUITY")
    return dict(window=window, ticks=ticks, days=days, net=str(equity - initial),
                max_drawdown_pct=str(drawdown * 100), closed=metrics["trade_count"]["value"], run_id=uid)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        accounts = [read_account(window, ticks) for window in RUNS for ticks in (1, 2)]
    except (OSError, ValueError, KeyError, ArithmeticError, TypeError, IndexError, AttributeError):
        raise SystemExit("SUBING_ATR_ARCHIVE_UNVERIFIED") from None
    print(json.dumps(dict(research_id=RESEARCH_ID, accounts=accounts)))

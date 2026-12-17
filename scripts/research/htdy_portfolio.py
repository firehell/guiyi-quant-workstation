"""Run an isolated HTDY six-product study against the pinned 726-day research set.

Launch with the quant-api interpreter. No SimNow readback, notifications, real
orders, or regular Backtest Center strategy registration. Examples:
  python scripts/research/htdy_portfolio.py --group D --ticks 1 2
  python scripts/research/htdy_portfolio.py --group B --period zn=60m --max-positions 4
"""

import argparse
from decimal import Decimal, InvalidOperation
import json
import os
import re
from pathlib import Path
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "output/htdy-stage2-20261216/native"
PRODUCTS = ("al", "oi", "pk", "ta", "ur", "zn")
PERIODS = ("5m", "15m", "30m", "60m")
MODES = ("both", "long_only", "short_only")


def require(valid, code="CONFIG_INVALID"):
    if not valid:
        raise ValueError(code)


POLICIES = ("none", "atr_equity", "atr_fixed", "sector", "pause")
RISK_DEFAULTS = dict(
    commission="1",
    max_margin="1",
    delay=2,
    max_positions=6,
    max_lots=100,
    risk_policy="none",
)


def validate(raw):
    require(
        type(raw) is dict
        and set(raw).difference(RISK_DEFAULTS)
        == {"capital", "slip", "frequencies", "modes"}
    )
    require(type(raw["capital"]) is int and 10000 <= raw["capital"] <= 10000000)
    require(type(raw["slip"]) is int and 1 <= raw["slip"] <= 3)
    for k, allowed in [("frequencies", PERIODS), ("modes", MODES)]:
        values = raw[k]
        require(
            type(values) is dict
            and set(values) == set(PRODUCTS)
            and all(v in allowed for v in values.values())
        )
    result = RISK_DEFAULTS | raw
    for k, lo, hi in [("max_positions", 1, 6), ("max_lots", 1, 100), ("delay", 2, 600)]:
        require(type(result[k]) is int and lo <= result[k] <= hi)
    for k, lo, hi in [("commission", 1, 10), ("max_margin", Decimal("0.0001"), 1)]:
        v = result[k]
        require(
            type(v) is str
            and re.fullmatch(r"(?:0|[1-9][0-9]?)(?:[.][0-9]{1,4})?", v)
            and lo <= Decimal(v) <= hi
        )
        result[k] = format(Decimal(v).normalize(), "f")
    require(result["risk_policy"] in POLICIES)
    return result


def override(values, items):
    seen = set()
    for item in items:
        k, sep, v = item.partition("=")
        require(k in PRODUCTS and sep and k not in seen)
        values[k] = v
        seen.add(k)
    return values


def configurations(argv):
    if "--config" in argv:
        require(len(argv) == 2 and argv[0] == "--config")
        return [("U", validate(json.loads(argv[1])))]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices="ABCD", default="B")
    parser.add_argument("--ticks", type=int, nargs="+", default=[1])
    parser.add_argument("--capital", type=int, default=200000)
    parser.add_argument("--commission", type=Decimal, default=Decimal(1))
    parser.add_argument(
        "--delay",
        type=int,
        default=2,
        help="seconds after signal-bar end before a signal can be consumed",
    )
    parser.add_argument("--max-positions", type=int, default=6)
    parser.add_argument("--max-lots", type=int, default=100)
    parser.add_argument("--max-margin", type=Decimal, default=Decimal(1))
    parser.add_argument("--risk-policy", choices=POLICIES, default="none")
    parser.add_argument("--period", action="append", default=[])
    parser.add_argument("--direction", action="append", default=[])
    args = parser.parse_args(argv)
    require(len(set(args.ticks)) == len(args.ticks))
    group = args.group
    periods = {p: "60m" for p in PRODUCTS}
    if group != "A":
        periods["zn"] = "5m"
    if group == "C":
        periods["ta"] = "30m"
    modes = dict.fromkeys(PRODUCTS, "both")
    if group == "D":
        modes.update(al="long_only", oi="long_only", ur="short_only", pk="short_only")
    override(periods, args.period)
    override(modes, args.direction)
    cfg = []
    for tick in args.ticks:
        req = validate(
            dict(
                capital=args.capital,
                slip=tick,
                frequencies=periods,
                modes=modes,
                commission=str(args.commission),
                delay=args.delay,
                max_positions=args.max_positions,
                max_lots=args.max_lots,
                max_margin=str(args.max_margin),
                risk_policy=args.risk_policy,
            )
        )
        cfg.append((group, req))
    return cfg


def open_risk(*, qty, exposure, limit, rate, price, units, capital, committed):
    """Estimate margin at entry only. A limit of 1 leaves admission to the native engine."""
    projected = committed + price * units * qty * rate
    if qty > limit["max_lots"]:
        return "MINIMUM_LOT_OVER_BUDGET"
    if exposure >= limit["max_positions"]:
        return "POSITION_LIMIT"
    if Decimal(limit["max_margin"]) < 1 and projected > capital * Decimal(
        limit["max_margin"]
    ):
        return "ESTIMATED_MARGIN_LIMIT"
    return None


def submitted_at(attempt, at):
    """Only a newly accepted native order can consume the same-minute budget."""
    if not attempt["orders"]:
        return False
    child = attempt["orders"][-1]
    return (
        bool(child.get("native_order_id"))
        and child.get("native_order_at") == at.isoformat()
    )


def main(argv):
    configs = configurations(argv)
    sys.path.insert(0, str(ROOT / "services/quant-api"))
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory
    from app.research_center.htdy_portfolios import frozen_bundle

    v, _ = profile(runtime_directory() / PROFILE)
    exe = v["GUIYI_BACKTEST_PLUS_PYTHON"]
    env = {
        **os.environ,
        **{k: v[k] for k in PLUS},
        "GUIYI_BACKTEST_PLUS_BUNDLE": str(frozen_bundle(ROOT / "output")),
        "OPENBLAS_NUM_THREADS": "1",
        "HTDY_API_LIB": sysconfig.get_path("purelib"),
    }
    os.chdir(ROOT)
    os.execve(
        exe,
        [
            exe,
            "-B",
            "-u",
            str(Path(__file__).with_name("htdy_portfolio_native.py")),
            json.dumps(configs),
        ],
        env,
    )


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Exception, InvalidOperation) as exc:
        print("STOP", type(exc).__name__, file=sys.stderr)
        sys.exit(1)

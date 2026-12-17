"""Capture the Backtest Center's pit rank-one and session evidence, no price feed."""

import os
from pathlib import Path
from datetime import date
from app.private_settings import load_private_readonly_settings
from app.api.workstation_settings import PROFILE, RANK1_REPLAY, profile
from app.runtime_handover import runtime_directory


def configure():
    v, _ = load_private_readonly_settings(
        Path.home() / "Library/Application Support/GuiyiQuant/project.env"
    )
    os.environ.update({k: v[k] for k in ("DATABASE_URL", "GUIYI_CANONICAL_DATA_ROOT")})
    values, _ = profile(runtime_directory() / PROFILE)
    os.environ.update({k: values[k] for k in RANK1_REPLAY if k in values})


def collect(p, since, through):
    from app.backtest_center.contracts import BacktestSelection
    from app.backtest_center.selection import _dated_sessions, load_selection_plan
    from app.db.readonly import readonly_transaction
    from app.db.session import SessionLocal
    from app.market_data.composition import build_market_data_service

    # Existing selection supplies only calendar and owners. No formula or account is reused.
    plan = load_selection_plan(
        BacktestSelection(
            product=p,
            signal_frequency="60m",
            strategy_id="newow_trend",
            start=since,
            end=through,
        ),
        checkpointed=True,
    )
    sessions = {}
    parts = []
    with SessionLocal() as db, readonly_transaction(db, timeout_seconds=90):
        market = build_market_data_service(db)
        for i, part in enumerate(plan.segments):
            first = date.fromisoformat(part["start"])
            warm = first
            for _ in range(15):
                warm = market.previous_trading_day(p, warm)
            last = (
                plan.segments[i + 1]["start"]
                if i + 1 < len(plan.segments)
                else part["end"]
            )
            parts.append(
                dict(
                    contract=part["contract"],
                    start=part["start"],
                    end=part["end"],
                    through=last,
                    warmup=str(warm),
                )
            )
        for day, trading in market.calendar_day_facts(
            symbol=p, since=date.fromisoformat(parts[0]["warmup"]), through=through
        ):
            if trading:
                sessions[str(day)] = _dated_sessions(market, p, day)
    return dict(
        product=p,
        since=str(since),
        through=str(through),
        sessions=sessions,
        segments=parts,
        rank1=list(plan.rank1_proof),
        mapping_sha256=plan.mapping_sha256,
    )


def main():
    import argparse
    from app.backtest_center.codec import digest, encode
    from app.market_data.operational_universe import load_operational_products

    configure()
    parser = argparse.ArgumentParser()
    parser.add_argument("--years", type=int, choices=(1, 3, 5), default=1)
    args = parser.parse_args()
    dest = (
        Path(__file__).resolve().parents[2]
        / "output/lxj-original"
        / f"{args.years}y"
        / "selection"
    )
    dest.mkdir(parents=True, exist_ok=True)
    for p in sorted(set(load_operational_products()) - {"ic", "im"}):
        path = dest / f"{p}.json"
        if path.exists():
            continue
        try:
            x = collect(p, date(2026 - args.years, 12, 3), date(2026, 12, 2))
            with path.open("x") as f:
                f.write(encode(dict(payload=x, sha256=digest(x))))
            print(p, len(x["rank1"]), len(x["segments"]))
        except Exception as e:
            print(
                p, getattr(e, "code", type(e).__name__), getattr(e, "trading_day", None)
            )
            if type(e).__name__ in (
                "OperationalError",
                "ImportError",
                "ModuleNotFoundError",
            ):
                raise SystemExit(1)


if __name__ == "__main__":
    main()

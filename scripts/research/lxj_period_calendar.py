"""Extend the existing session calendar for indicator warmup only."""

from datetime import date
import json
from lxj_calendar import configure
from lxj_report import ROOT, BASE, SCOPE, require
from app.backtest_center.codec import digest, encode

DEST = ROOT / "output/lxj-periods/1y/calendar"


def main():
    configure()
    from app.backtest_center.selection import _dated_sessions
    from app.db.readonly import readonly_transaction
    from app.db.session import SessionLocal
    from app.market_data.composition import build_market_data_service

    DEST.mkdir(parents=True, exist_ok=True)
    for p in SCOPE:
        prior = json.loads((BASE / "selection" / f"{p}.json").read_text())
        plan = prior["payload"]
        require(digest(plan) == prior["sha256"] and plan["product"] == p, "PLAN")
        path = DEST / f"{p}.json"
        if path.exists():
            continue
        day = date.fromisoformat(min(plan["sessions"]))
        sessions = {}
        with SessionLocal() as db, readonly_transaction(db, timeout_seconds=90):
            market = build_market_data_service(db)
            for _ in range(30):
                day = market.previous_trading_day(p, day)
                sessions[str(day)] = _dated_sessions(market, p, day)
        result = dict(input_sha256=digest(plan), sessions=sessions)
        with path.open("x") as f:
            f.write(encode(dict(data=result, sha=digest(result))))
        print(p, len(sessions))


if __name__ == "__main__":
    main()

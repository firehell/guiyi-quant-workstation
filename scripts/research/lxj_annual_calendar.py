"""Annual rank-one and session inputs from the Backtest Center, no prices."""

from datetime import date, datetime
import json
from lxj_calendar import collect, configure
from lxj_report import SCOPE, ROOT, BASE, require, digest
from app.backtest_center.codec import encode

HOME = ROOT / "output/lxj-3y"
DAYS = {2024: 241, 2025: 243, 2026: 242}


def window(year):
    return f"{year - 1}-12-03", f"{year}-12-02"


def verify(s, p, y):
    since, through = window(y)
    days = [r["trading_day"] for r in s["rank1"]]
    require(
        s["product"] == p
        and (s["since"], s["through"]) == (since, through)
        and len(days) == DAYS[y]
        and days == sorted(d for d in s["sessions"] if since <= d <= through),
        "ANNUAL_CALENDAR",
    )
    for r in s["rank1"]:
        require(
            datetime.fromisoformat(
                r.get("source_available_at")
                or r.get("readback_by")
                or r["source_closed_at"]
            )
            < datetime.fromisoformat(r["first_session_open"]),
            "RANK1_CLOCK",
        )
    return s


def load(p, y):
    path = (BASE if y == 2026 else HOME / str(y)) / "selection" / f"{p}.json"
    raw = json.loads(path.read_bytes())
    require(raw["sha256"] == digest(raw["payload"]), "SELECTION_HASH")
    return verify(raw["payload"], p, y)


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = encode(dict(payload=data, sha256=digest(data)))
    if path.exists():
        require(path.read_text() == raw, "REPLAY_DRIFT")
    else:
        with path.open("x") as file:
            file.write(raw)


def main():
    configure()
    from app.backtest_center.selection import _dated_sessions
    from app.db.readonly import readonly_transaction
    from app.db.session import SessionLocal
    from app.market_data.composition import build_market_data_service

    for p in SCOPE:
        load(p, 2026)
        for y in (2024, 2025):
            dest = HOME / str(y)
            path = dest / "selection" / f"{p}.json"
            try:
                if not path.exists():
                    s = collect(p, *map(date.fromisoformat, window(y)))
                    save(path, verify(s, p, y))
                s = load(p, y)
                cal = dest / "calendar" / f"{p}.json"
                if not cal.exists():
                    d = date.fromisoformat(min(s["sessions"]))
                    extra = {}
                    with (
                        SessionLocal() as db,
                        readonly_transaction(db, timeout_seconds=90),
                    ):
                        market = build_market_data_service(db)
                        for _ in range(30):
                            d = market.previous_trading_day(p, d)
                            extra[str(d)] = _dated_sessions(market, p, d)
                    save(cal, dict(sessions=extra, input_sha256=digest(s)))
                print(y, p, len(s["rank1"]), len(s["segments"]))
            except Exception as e:
                print(
                    y,
                    p,
                    "BLOCK",
                    getattr(e, "code", type(e).__name__),
                    getattr(e, "trading_day", None),
                )
                if type(e).__name__ in (
                    "OperationalError",
                    "ImportError",
                    "ModuleNotFoundError",
                ):
                    raise SystemExit(1)


if __name__ == "__main__":
    main()

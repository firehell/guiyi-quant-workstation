from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest

from app.backtest_center import luyao_pair_market as pm
from app.backtest_center.errors import BacktestError
from app.market_data.aggregation import SessionWindow


def test_intraday_request_never_asks_for_the_unfinished_thirty_minute_bar():
    start = datetime.combine(date(2025, 8, 4), time(9), pm.ZONE)
    cutoff = start + timedelta(minutes=52)
    session = SessionWindow(start, start + timedelta(minutes=75))

    def query(req):
        assert req.end == start + timedelta(minutes=30) and req.start == start
        return NS(bars=[NS(bar_end=req.end, low=1, is_strict_no_trade=False)])

    rows = pm._intraday(
        NS(query=query), "c", "C2509", (session,), pm.BarFrequency.M30, cutoff
    )
    assert rows[-1].bar_end < cutoff
    with pytest.raises(BacktestError, match="PAIR_INTRADAY_COVERAGE"):
        pm._intraday(
            NS(query=lambda req: NS(bars=[])),
            "c",
            "C2509",
            (session,),
            pm.BarFrequency.M30,
            cutoff,
        )


def test_select_stops_on_first_eligible_clock_and_does_not_share_products(monkeypatch):
    m = NS()
    monkeypatch.setattr(pm, "SessionLocal", lambda: nullcontext(m))
    monkeypatch.setattr(pm, "readonly_transaction", lambda db: nullcontext())
    monkeypatch.setattr(pm, "build_market_data_service", lambda db: m)
    monkeypatch.setattr(pm, "_preview_reader", lambda store: nullcontext(None))
    monkeypatch.setattr(pm, "_check_unseen", lambda *args: None)
    monkeypatch.setattr(pm, "PRODUCTS", ["c", "rm"])
    monkeypatch.setattr(pm, "QUOTA", 1)
    calls = {}

    def prior(m, product, day):
        prev = day - timedelta(days=3)
        return (
            product.upper() + "2509",
            prev,
            [NS(trading_day=prev)],
            [NS(trading_day=prev)],
            (),
        )

    monkeypatch.setattr(pm, "_prior", prior)

    def at(m, prior, p, route, t, case_id):
        clock = calls.setdefault((p, route), [])
        assert len(clock) < 2 and (not clock or clock[-1] < t)
        clock.append(t)
        return {"case_id": case_id, "direction": "LONG"} if len(clock) == 2 else None

    monkeypatch.setattr(pm, "_at", at)
    windows, _, audit = pm.select_pairs(NS(connection=lambda: nullcontext(None)))
    assert len(windows) == 2 and all(len(c) == 2 for c in calls.values())
    assert {w["product"] for w in windows} == {"c", "rm"}
    for w in windows:
        assert (
            datetime.fromisoformat(w["trigger_at"])
            == calls[(w["product"], w["route"])][-1]
        )
        assert w["trigger_at"] < w["cutoff"]
    assert audit["counts"]["ANCHOR"]["selected"] == 1


def test_close_rechecks_trigger_digest_before_asking_for_any_later_price(monkeypatch):
    market = NS()
    monkeypatch.setattr(pm, "SessionLocal", lambda: nullcontext(market))
    monkeypatch.setattr(pm, "readonly_transaction", lambda db: nullcontext())
    monkeypatch.setattr(pm, "build_market_data_service", lambda db: market)
    monkeypatch.setattr(
        pm, "_prior", lambda *args: ("C2509", date(2025, 8, 1), (), (), ())
    )
    clock = "2025-08-04T10:00:00+08:00"
    w = dict(
        case_id="W01",
        through="2025-08-04",
        product="c",
        contract="C2509",
        prior_rank_day="2025-08-01",
        route="ANCHOR",
        direction="LONG",
        trigger_at=clock,
        cutoff="2025-08-04T15:00:00+08:00",
    )
    times = []

    def at(*args, **kwargs):
        times.append(args[4].isoformat())
        return {"current": "101"}

    monkeypatch.setattr(pm, "_at", at)
    with pytest.raises(BacktestError, match="PAIR_TRIGGER_PREFIX_CHANGED"):
        pm.close_packets([w], [{"current": "100"}])
    assert times == [clock]
    assert pm.close_packets([w], [{"current": "101"}]) == [{"current": "101"}]
    assert times[-2:] == [clock, w["cutoff"]]

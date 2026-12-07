from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.backtest_center import ao_listing
from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_inputs import Session

DAY = date(2023, 9, 27)
OUTGOING = date(2023, 10, 10)
TERMS = {"commission_type": "by_money", "open_commission": ".0001", "close_commission": ".0001",
         "close_commission_today": ".0001", "long_margin_ratio": ".09", "short_margin_ratio": ".09",
         "min_order_quantity": "1", "max_order_quantity": None}
SESSION = Session(DAY, datetime.fromisoformat("2023-09-27T09:00:00+08:00"),
                  datetime.fromisoformat("2023-09-27T10:15:00+08:00"))


def history():
    costs = SimpleNamespace(
        member_sha256="1e216bafa2a6a3924b2618cff4aa90859407234bb7e46315321bb40b44b4fdae", rows={DAY: TERMS},
    )
    return SimpleNamespace(historical_costs=costs,
                           margin_at_settlement={DAY: {"long_margin_ratio": ".11", "short_margin_ratio": ".11"}})


def test_ao_listing_checks_dated_intraday_and_close_margin():
    terms = history()
    sources = ao_listing.check_order_terms((DAY,), terms, "30m", (SESSION,))
    assert any(url.endswith("/Settlement20230927.dat") for url in sources)
    assert any(url.endswith("/kx20230927.dat") for url in sources)
    terms.margin_at_settlement[DAY]["long_margin_ratio"] = ".09"
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_COST_CONFLICT"):
        ao_listing.check_order_terms((DAY,), terms, "30m", (SESSION,))


def test_ao_listing_limits_stop_at_last_rank1_and_require_dated_sessions():
    terms = history()
    for day, windows in ((DAY, None), (OUTGOING, (SESSION,))):
        with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
            ao_listing.check_order_terms((day,), terms, "30m", windows)
    day_fact = SimpleNamespace(day=DAY, limit_down=Decimal("2725"), limit_up=Decimal("3050"))
    assert ao_listing.limit_price(DAY, day_fact, buy=True, policy=ao_listing.POLICY) == Decimal("3050")
    assert ao_listing.limit_price(DAY, day_fact, buy=False, policy=ao_listing.POLICY) == Decimal("2725")


def test_ao_listing_source_pin_fails_before_and_during_run(tmp_path, monkeypatch):
    altered = tmp_path / ao_listing.PROOF_PATH.name
    altered.write_bytes(ao_listing.PROOF_PATH.read_bytes() + b"\n")
    monkeypatch.setattr(ao_listing, "PROOF_PATH", altered)
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
        ao_listing.check_order_terms((DAY,), history(), "30m", (SESSION,))
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_CHANGED_DURING_RUN"):
        ao_listing.verify_unchanged()

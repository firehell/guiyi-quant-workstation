from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from types import SimpleNamespace

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.execution_ticks import bind_native_tick, execution_tick, tick_identity


@pytest.mark.parametrize(("product", "effective", "before", "after"), [
    ("p", date(2026, 4, 10), "2", "1"),
    ("y", date(2026, 4, 10), "2", "1"),
    ("ec", date(2026, 5, 11), "0.1", "0.5"),
    ("lc", date(2024, 12, 18), "50", "20"),
])
def test_tick_transition_uses_exchange_trading_day(product, effective, before, after):
    assert execution_tick(product, effective - timedelta(days=1)) == Decimal(before)
    assert execution_tick(product, effective) == Decimal(after)
    assert "tick_change" not in tick_identity(product, effective - timedelta(days=1))
    assert tick_identity(product, effective)["tick_change"]["first_trading_day"] == effective.isoformat()


def test_native_matcher_and_slippage_share_instrument_trading_day_tick(monkeypatch):
    with localcontext():
        pytest.importorskip("rqalpha")
        from rqalpha.const import INSTRUMENT_TYPE, POSITION_EFFECT, SIDE
        from rqalpha.data.data_proxy import DataProxy
        from rqalpha.environment import Environment
        from rqalpha.model.instrument import Instrument
        from rqalpha.mod.rqalpha_mod_sys_simulation.slippage import TickSizeSlippage

        instrument = Instrument({"order_book_id": "P2605", "type": INSTRUMENT_TYPE.FUTURE.value}, lambda _: 1)
        proxy = SimpleNamespace(instruments=lambda _: instrument, instrument=lambda _: instrument)
        env = SimpleNamespace(data_proxy=proxy, trading_dt=datetime(2026, 4, 9, 15),
                              calendar_dt=datetime(2026, 4, 9, 15))
        monkeypatch.setattr(Environment, "get_instance", staticmethod(lambda: env))
        bind_native_tick(env, instrument, "p", "UNVERIFIED")
        order = SimpleNamespace(order_book_id="P2605", side=SIDE.BUY, position_effect=POSITION_EFFECT.OPEN)
        slippage = TickSizeSlippage(1)
        assert DataProxy.get_tick_size(proxy, "P2605") == 2
        assert slippage.get_trade_price(order, 9000) == 9002

        env.trading_dt = datetime(2026, 4, 10, 21, 1)
        env.calendar_dt = datetime(2026, 4, 9, 21, 1)
        assert DataProxy.get_tick_size(proxy, "P2605") == 1
        assert slippage.get_trade_price(order, 9000) == 9001


def test_dated_tick_rejects_an_unverified_native_instrument():
    instrument = SimpleNamespace(order_book_id="P2605", tick_size=lambda: 5)
    with pytest.raises(BacktestError, match="UNVERIFIED"):
        bind_native_tick(None, instrument, "p", "UNVERIFIED")


def test_guided_entry_lists_active_products_with_execution_support():
    from pathlib import Path

    from app.backtest_center.contracts import guided_choices
    from app.backtest_center.native_products import GUIDED_SIGNAL_PERIODS

    root = Path(__file__).resolve().parents[4]
    scope_file = root / "data/universe/active_products.txt"
    products = {line.strip().lower() for line in scope_file.read_text().splitlines()
                if line.strip() and not line.startswith("#")}
    choices = guided_choices()
    assert {choice["product"] for choice in choices} == products
    assert len({(choice["product"], choice["strategy_id"]) for choice in choices}) == 41 * 4 + 2 * 2 + 4
    assert {row["product"] for row in choices if row["strategy_id"] == "bd_luyao"} == {"rb", "ur", "i", "jm"}
    for choice in choices:
        if choice["strategy_id"] == "bd_luyao":
            assert choice["frequencies"] == ["30m"]
        elif choice["product"] in {"ic", "im"}:
            assert choice["strategy_id"] in {"newow_trend", "newow_oscillation"}
            assert choice["frequencies"] == ["15m", "30m", "60m"]
        else:
            assert tuple(choice["frequencies"]) == GUIDED_SIGNAL_PERIODS

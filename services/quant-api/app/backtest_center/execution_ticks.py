"""Effective exchange price grids for physical Newow executions."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from .errors import BacktestError
from .native_products import GUIDED_PRODUCTS

POLICY = "newow_exchange_trading_day_tick_v1"


@dataclass(frozen=True, slots=True)
class TickChange:
    first_trading_day: date
    previous: Decimal
    current: Decimal
    source: str


_DCE_OILS = TickChange(date(2026, 4, 10), Decimal(2), Decimal(1),
                       "https://futures.cmschina.com/main/a/20260402/15796.shtml")
CHANGES = {
    "p": _DCE_OILS,
    "y": _DCE_OILS,
    "ec": TickChange(date(2026, 5, 11), Decimal("0.1"), Decimal("0.5"),
                     "https://www.shfe.com.cn/publicnotice/notice/202601/t20260116_830124.html"),
    "lc": TickChange(date(2024, 12, 18), Decimal(50), Decimal(20),
                     "https://www.guoshengqh.com/jiaoyisuotongzhi/6064.html"),
}

# INE notice [2026] 3 distinguishes the 5/8 raw settlement from the
# normalized 5/11 display/limit reference. Plus exposes a single prior
# settlement value and the current bundle replaces the raw settlement for
# some contracts. The two exchange facts must be recovered before replay.
EC_SETTLEMENT_BRIDGE_DAYS = (date(2026, 5, 8), date(2026, 5, 11))


def execution_tick(product: str, trading_day: date) -> Decimal:
    if change := CHANGES.get(product):
        return change.previous if trading_day < change.first_trading_day else change.current
    return GUIDED_PRODUCTS[product].tick


def tick_identity(product: str, through: date) -> dict:
    change = CHANGES.get(product)
    if change is None:
        return {}
    if through < change.first_trading_day:
        return {"tick_policy_version": POLICY}
    return {"tick_policy_version": POLICY, "tick_change": {
        "first_trading_day": change.first_trading_day.isoformat(),
        "previous": str(change.previous),
        "current": str(change.current),
        "source": change.source,
    }}


def bind_native_tick(env, instrument, product: str, spec_error: str) -> None:
    expected = GUIDED_PRODUCTS[product].tick
    try:
        observed = Decimal(str(instrument.tick_size()))
    except (InvalidOperation, TypeError, ValueError):
        raise BacktestError(spec_error) from None
    if not observed.is_finite():
        raise BacktestError(spec_error)
    change = CHANGES.get(product)
    if change is None:
        if observed != expected:
            raise BacktestError(spec_error)
        return
    if expected != change.current or observed not in (change.previous, change.current):
        raise BacktestError(spec_error)
    if env.data_proxy.instruments(instrument.order_book_id) is not instrument:
        raise BacktestError(spec_error)
    # Plus's per-instrument futures tick getter is shared by the native
    # limit matcher and TickSizeSlippage. Its clock is the exchange trading day.
    instrument._futures_tick_size_getter = lambda _: float(execution_tick(product, env.trading_dt.date()))

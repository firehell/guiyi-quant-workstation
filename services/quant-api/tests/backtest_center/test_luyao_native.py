from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.backtest_center import luyao_native
from app.backtest_center.luyao_native import LuyaoLeg
from app.backtest_center.rollover_trial import settlement_attribution
from app.backtest_center.settlement import _verify_rollover_settlement

NOW = datetime(2025, 6, 3, 10, tzinfo=ZoneInfo("Asia/Shanghai"))


def observation(side, pattern):
    return SimpleNamespace(setup=SimpleNamespace(side=side, bar_end=NOW, available_at=NOW + timedelta(seconds=2),
        reference_price=Decimal(1000), pattern_id=pattern, trigger="TOUCH", input_prefix_digest="abc"),
        obstacle=Decimal(1050))


def leg_for(candidates, quantity):
    leg = object.__new__(LuyaoLeg)
    leg.manager = SimpleNamespace(identity="dataset")
    leg.witness = SimpleNamespace(quantity=lambda: quantity)
    leg.config = SimpleNamespace(execution_delay_minutes=0)
    leg.levels = SimpleNamespace(side="SHORT", initial_stop=Decimal(1100), profit_review_trigger=Decimal(800))
    leg.index, leg.contract, leg.signals = 0, "JM2509", {NOW: candidates}
    leg.orders, leg.pending, leg.entry_group, leg.attempts = {}, None, [], []
    return leg


def minute(at=NOW):
    return SimpleNamespace(end=at, session=SimpleNamespace(day=at.date(), end=NOW + timedelta(minutes=15)),
                           close=Decimal(950), high=Decimal(1105), low=Decimal(780))


def test_same_direction_uses_first_qualified_anchor_after_availability(monkeypatch):
    leg = leg_for([observation("SHORT", x) for x in ("C", "B", "A")], 0)
    chosen = []
    leg.submit = lambda row, attempt, obs: chosen.append((row.end, obs.setup.pattern_id))
    def gate(_, obs, *args):
        if obs.setup.pattern_id == "A":
            raise ValueError("STRUCTURAL_STOP_OUTSIDE_BUDGET")
    monkeypatch.setattr(luyao_native, "_levels", gate)
    leg.drive(minute(), True, False)
    assert chosen == []
    leg.drive(minute(NOW + timedelta(minutes=1)), True, False)
    assert chosen == [(NOW + timedelta(minutes=1), "B")]
    assert [attempt.get("reason") for attempt in leg.attempts] == [
        "STRUCTURAL_STOP_OUTSIDE_BUDGET", None, "SIMULTANEOUS_SAME_SIDE_ANCHOR",
    ]


def test_opposite_directions_do_not_open_and_double_touch_exits_stop_first():
    leg = leg_for([observation("LONG", "X"), observation("SHORT", "Y")], 0)
    leg.drive(minute(), True, False)
    assert not leg.entry_group and all(a["reason"] == "CONFLICTING_ANCHOR_DIRECTIONS" for a in leg.attempts)
    leg = leg_for([], 5)
    leg.drive(minute(), True, False)
    assert leg.pending[0]["role"] == "FIXED_STOP"
    assert leg.pending[0]["signal_available_at"] == (NOW + timedelta(seconds=2)).isoformat()


def test_signed_daily_margin_attribution_replays_native_short_fills():
    contract = "JM2509"
    mark = {"contract": contract, "quantity": -3, "previous_settlement": "1000", "settlement": "995"}
    fills = [{"side": "SELL", "quantity": 3, "price": "1001", "fee": "3", "contract": contract}]
    assert settlement_attribution([mark], fills, {}, multiplier=60) == Decimal(1077)
    settlement = {"contract": contract, "trading_day": "2025-06-03", "settlement_price": "995",
                  "marks": [mark], "positions": {contract: -3}}
    args = ({"rollovers": []}, settlement, fills, [contract], None, Decimal(1077), 60)
    assert _verify_rollover_settlement(*args, signed=True) == [contract]
    with pytest.raises(ValueError):
        _verify_rollover_settlement(*args)


def test_store_admits_buy_to_close_three_short_lots_before_a_fresh_short_entry():
    from app.backtest_center.errors import BacktestError
    from app.backtest_center.rollover_identity import product_policy
    from app.backtest_center.store import _validate_rollover_publication

    old, new = "JM2509", "JM2601"
    first, second = "2025-06-03", "2025-06-04"
    config = {"product": "jm", "contract": old, "contract_selection": "physical", "strategy_id": "luyao_mechanical",
              "start": first, "end": second}
    snapshot = {"rollover_policy": product_policy("jm"), "physical_contract": old, "physical_contracts": [old, new],
                "contract_segments": [{"contract": old, "start": first, "end": first},
                                      {"contract": new, "start": second, "end": second}]}
    def fill(contract, identity, quantity, effect, side, role, clock):
        at = f"{second}T09:{clock}:00+08:00"
        return {"contract": contract, "quantity": quantity, "native_trade_id": identity, "trading_day": second,
                "side": side, "direction": "SHORT", "role": role, "modeled_fill_at": at, "native_fill_at": at,
                "position_effect": effect}

    close = fill(old, "11", 3, "CLOSE", "BUY", "ROLL_CLOSE_OLD", "03")
    close.update(positions_before={old: -3}, positions_after={})
    opening = fill(new, "12", 4, "OPEN", "SELL", "ROLL_OPEN_NEW", "34")
    opening.update(positions_before={}, positions_after={new: -4}, signal_available_at=f"{second}T09:30:02+08:00")
    switch = {"old_contract": old, "new_contract": new, "trading_day": second, "old_close": close, "new_entry": opening,
              "switch_at": f"{second}T09:00:00+08:00", "old_flat_at": close["native_fill_at"], "outcome": "REOPENED"}
    result = {"report": {"rollovers": [switch], "native_fills": [close, opening]}, "trades": [], "bars": [], "markers": []}
    _validate_rollover_publication(config, snapshot, result, {})
    close["side"] = "SELL"
    with pytest.raises(BacktestError, match="BACKTEST_ROLLOVER_PUBLICATION_INVALID"):
        _validate_rollover_publication(config, snapshot, result, {})

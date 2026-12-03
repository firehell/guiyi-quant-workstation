from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.native_strategy import strategy_for
from app.backtest_center.plus_costs import RESEARCH_PROFILE
from guiyi_quant.newow.decision_adapter import CompletedMarketPayload, MarketSource, V2Strategy
from guiyi_quant.newow.models import NewowDailyBar
from guiyi_quant.newow.product_contracts import ActionKind, MainState, ProductBar, ProductFrequency


def _bar(index, price, *, frequency="1d", eligible=True, spread=1):
    end = datetime(2026, 1, 1, 7, tzinfo=UTC) + timedelta(days=index)
    raw = NewowDailyBar(
        product="rb", physical_contract="RB2705", segment_id="owner", trading_day=end.date(), bar_end=end,
        open=Decimal(price), high=Decimal(price + spread), low=Decimal(price - spread), close=Decimal(price),
        volume=10, open_interest=None, source_identity="test-bundle", observation_eligible=eligible,
        completed=True, series_kind="physical_futures",
    )
    available = end + timedelta(seconds=2)
    return CompletedMarketPayload(
        ProductBar(raw, ProductFrequency(frequency), series_kind="physical_futures"),
        MarketSource.RQALPHA_PLUS, "test-bundle", f"raw:{index}", "owner", (end - timedelta(hours=1), end),
        available, "test-availability", confirmed_at=available, observed_at=end,
    )


def _advance(strategy, state, item, *, position=0, contract="RB2705", **overrides):
    context = dict(scope_id="scope", config_revision="config", account_as_of=item.bar.bar.bar_end,
                   fill_prefix_ref="verified-fills", position=Decimal(position), position_contract=contract)
    return strategy.advance(state, item, **(context | overrides))


@pytest.mark.parametrize("strategy_id, mode", (
    ("newow_oscillation", V2Strategy.OSCILLATION), ("newow_dual_fusion", V2Strategy.DUAL_FUSION),
))
def test_new_completed_modes_use_a_single_confirmed_physical_target(strategy_id, mode):
    strategy = strategy_for(strategy_id)
    state = strategy.seed()
    for index in range(10):
        state, event = _advance(strategy, state, _bar(index, 100, frequency="5m", spread=0))
    assert event.strategy is mode
    assert (event.main_action, event.execution_candidate) == (ActionKind.BUILD, True)
    assert "newow_oscillation_trueup_kernel111_v1" in event.formula_versions
    next_bar = _bar(10, 100, frequency="5m", spread=0)
    _, flat = _advance(strategy, state, next_bar, position=0)
    _, held = _advance(strategy, state, next_bar, position=1)
    assert (held.main_action, held.execution_candidate) == (ActionKind.CLEAR, True)
    assert (flat.main_action, flat.execution_candidate, flat.reason) == (
        ActionKind.CLEAR, False, "NO_CONFIRMED_POSITION",
    )
    assert not strategy.incremental_supported


def test_main_rise_reduction_is_archived_as_a_hint_without_liquidating_one_lot():
    strategy = strategy_for("newow_main_rise")
    state = strategy.seed()
    price_path = ([160 - min(i, 120) // 2 for i in range(145)] + [100 + i for i in range(45)]
                  + [130, 125, 120, 115, 110] + [113 + i for i in range(45)])
    position = 0
    fills, held_hints = [], []
    for index, price in enumerate(price_path):
        item = _bar(index, price, eligible=index >= strategy.warmup_bars)
        state, decision = _advance(strategy, state, item, position=position)
        if index < strategy.warmup_bars:
            assert decision.reason == "WARMUP_ONLY" and not decision.hints and not decision.execution_candidate
        if position and any(hint.kind == "J" for hint in decision.hints):
            assert decision.state is MainState.HOLD and decision.main_action is None
            assert not decision.execution_candidate
            assert all(hint.quantity_effect == "none" for hint in decision.hints)
            held_hints.append(index)
        if decision.execution_candidate:
            fills.append((index, decision.main_action))
            position = int(decision.main_action is ActionKind.BUILD)
    assert fills == [(157, ActionKind.BUILD), (212, ActionKind.CLEAR), (230, ActionKind.BUILD)]
    assert held_hints == [203]
    assert not strategy.incremental_supported


def test_strategy_binding_stays_conservative_and_preserves_original_trend_identity():
    trend = strategy_for("newow_trend")
    assert trend.research_profile("fu", "5m") == RESEARCH_PROFILE
    assert trend.research_profile("rb", "5m") != RESEARCH_PROFILE
    assert trend.incremental_supported
    main_rise = strategy_for("newow_main_rise")
    assert main_rise.periods == frozenset(("60m", "1d", "1w"))
    with pytest.raises(BacktestError, match="STRATEGY_COMBINATION_UNVERIFIED"):
        _advance(main_rise, main_rise.seed(), _bar(0, 100, frequency="15m"))
    item = _bar(0, 100)
    with pytest.raises(BacktestError, match="STRATEGY_COMBINATION_UNVERIFIED"):
        _advance(main_rise, main_rise.seed(), replace(item, source=MarketSource.CANONICAL,
                 bar=replace(item.bar, series_kind="actual_dominant",
                             bar=replace(item.bar.bar, series_kind="actual_dominant"))))
    with pytest.raises(BacktestError, match="PLUS_NATIVE_DECISION_ACCOUNT_PREFIX_INVALID"):
        _advance(main_rise, main_rise.seed(), item, account_as_of=item.available_at + timedelta(seconds=1))
    state, _ = _advance(main_rise, main_rise.seed(), item)
    with pytest.raises(BacktestError, match="PLUS_NATIVE_DECISION_PREFIX_INVALID"):
        _advance(main_rise, state, _bar(1, 100, eligible=False))

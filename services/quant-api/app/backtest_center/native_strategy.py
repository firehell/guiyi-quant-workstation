"""Versioned Newow decisions consumed by the native futures account."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from guiyi_quant import bd_luyao, luyao_mechanical
from guiyi_quant.newow.decision_adapter import (
    CompletedMarketPayload,
    Decision,
    DecisionState,
    ExecutionContext,
    MarketSource,
    V2Strategy,
    seed_decision_state,
    step_completed,
)
from guiyi_quant.newow.main_rise import MAIN_RISE_PAGE_V1
from guiyi_quant.newow.oscillation_trueup import OSCILLATION_FORMULA_VERSION
from guiyi_quant.newow.product_adapters import (
    ProductReplayState,
    build_product_identity,
    replay_step,
    seed_replay_state,
)
from guiyi_quant.newow.product_contracts import (
    ActionKind,
    FeatureRuntimeStatus,
    MainState,
    ProductStrategy,
    StrategyHint,
    TradeEligibility,
)
from guiyi_quant.newow.profile import NEWOW_TREND_D1_PAGE_V2

from .codec import digest
from .errors import BacktestError
from .plus_costs import RESEARCH_PROFILE


ALL_SIGNAL_FREQUENCIES = frozenset(("5m", "15m", "30m", "60m", "1d", "1w"))


@dataclass(frozen=True, slots=True)
class MainRisePrefix:
    replay: ProductReplayState
    binding: tuple = ()
    through: datetime | None = None
    available_through: datetime | None = None
    eligible_started: bool = False


def encode_strategy_state(state):
    from guiyi_quant.newow.decision_checkpoint import encode_decision_checkpoint
    from guiyi_quant.reference_trading.strategy_checkpoint import _wire

    if isinstance(state, MainRisePrefix):
        return {"replay": _wire(state.replay), "binding": list(state.binding),
                "through": _wire(state.through), "available": _wire(state.available_through),
                "eligible": state.eligible_started}
    return encode_decision_checkpoint(state)


def decode_strategy_state(raw):
    from guiyi_quant.newow.decision_checkpoint import decode_decision_checkpoint
    from guiyi_quant.newow.product_contracts import ProductFrequency
    from guiyi_quant.newow.product_identity import InputQualityPolicy
    from guiyi_quant.reference_trading.strategy_checkpoint import _restore

    if isinstance(raw, str):
        return decode_decision_checkpoint(raw)
    replay = _restore(raw["replay"])
    if not isinstance(replay, ProductReplayState) or type(raw["eligible"]) is not bool:
        raise ValueError("Invalid main rise prefix")
    binding = ()
    if raw["binding"]:
        scope, revision, product, frequency, data_revision, quality = raw["binding"]
        binding = (scope, revision, product, ProductFrequency(frequency), data_revision, InputQualityPolicy(quality))
    return MainRisePrefix(replay, binding, _restore(raw["through"]), _restore(raw["available"]), raw["eligible"])


@dataclass(frozen=True, slots=True)
class MainRiseDecision:
    decision_id: str
    input_ref: str
    state: MainState
    main_action: ActionKind | None
    reason: str
    execution_candidate: bool
    formula_versions: tuple[str, ...]
    profiles: tuple[str, ...]
    hints: tuple[StrategyHint, ...]


@dataclass(frozen=True, slots=True)
class NativeStrategy:
    strategy_id: str
    formula_version: str
    profile_id: str
    decision_policy: str
    warmup_bars: int
    periods: frozenset[str]
    mode: V2Strategy | None
    incremental_supported: bool = False

    def selects(self, frequency: str) -> bool:
        return frequency in self.periods

    def research_profile(self, product: str, frequency: str) -> str:
        if (self.strategy_id, product, frequency) == ("newow_trend", "fu", "5m"):
            return RESEARCH_PROFILE
        return f"{self.strategy_id}_{product}_{frequency}_rqalpha_plus_dated_costs_trial_v1"

    def seed(self) -> DecisionState | MainRisePrefix:
        if self.strategy_id in (FUSION, luyao_mechanical.STRATEGY_ID):
            raise BacktestError("PLUS_SIGNAL_SELECTION_REQUIRED")
        return seed_decision_state() if self.mode is not None else MainRisePrefix(seed_replay_state())

    def advance(
        self, state: DecisionState | MainRisePrefix, payload: CompletedMarketPayload, *,
        scope_id: str, config_revision: str, account_as_of: datetime, fill_prefix_ref: str,
        position: Decimal, position_contract: str,
    ) -> tuple[DecisionState | MainRisePrefix, Decision | MainRiseDecision]:
        if not self.selects(payload.bar.frequency.value) or payload.source is not MarketSource.RQALPHA_PLUS:
            raise BacktestError("STRATEGY_COMBINATION_UNVERIFIED")
        if (not scope_id or not config_revision or not fill_prefix_ref or not position_contract
                or account_as_of.utcoffset() is None or account_as_of > payload.available_at
                or not isinstance(position, Decimal) or not position.is_finite() or position not in (0, 1)):
            raise BacktestError("PLUS_NATIVE_DECISION_ACCOUNT_PREFIX_INVALID")
        if self.mode is not None and not isinstance(state, MainRisePrefix):
            context = ExecutionContext(
                scope_id, config_revision, (self.mode,), self.mode, account_as_of,
                fill_prefix_ref, fill_prefix_ref, position, position_contract,
            )
            next_state, decisions = step_completed(state, payload.completed_input(), context)
            if len(decisions) != 1:
                raise BacktestError("PLUS_NATIVE_DECISION_MISSING")
            return next_state, decisions[0]
        if self.mode is None and isinstance(state, MainRisePrefix):
            return self._advance_main_rise(state, payload, scope_id, config_revision, position, position_contract)
        raise BacktestError("PLUS_NATIVE_DECISION_STRATEGY_STATE_INVALID")

    def _advance_main_rise(self, state, payload, scope_id, config_revision, position, position_contract):
        typed_bar, completed = payload.bar, payload.completed_input()
        raw = typed_bar.bar
        binding = (scope_id, config_revision, raw.product, typed_bar.frequency, payload.revision, payload.quality_policy)
        if (state.binding and state.binding != binding
                or state.through is not None and completed.bar_end <= state.through
                or state.available_through is not None and payload.available_at < state.available_through
                or state.eligible_started and not raw.observation_eligible):
            raise BacktestError("PLUS_NATIVE_DECISION_PREFIX_INVALID")
        identity = build_product_identity(
            raw.product, ProductStrategy.MAIN_RISE, typed_bar.frequency,
            input_quality_policy=payload.quality_policy, series_kind=typed_bar.series_kind,
        )
        replay, frame, _ = replay_step(identity, state.replay, typed_bar, verified_lifecycle=payload.verified_lifecycle)
        if frame is None:
            raise BacktestError("PLUS_NATIVE_DECISION_MISSING")
        action = None
        executable = False
        if not raw.observation_eligible:
            reason = "WARMUP_ONLY"
        elif frame.availability.status is not FeatureRuntimeStatus.READY:
            reason = frame.availability.reason_code or "FORMULA_UNAVAILABLE"
        elif frame.actions:
            latest = frame.actions[-1]
            action = latest.kind
            if latest.trade_eligibility is not TradeEligibility.ELIGIBLE:
                reason = latest.trade_eligibility.value
            elif raw.physical_contract != position_contract:
                reason = "ACCOUNT_CONTRACT_MISMATCH"
            elif action is ActionKind.BUILD and position:
                reason = "POSITION_ALREADY_LONG"
            elif action is ActionKind.CLEAR and not position:
                reason = "NO_CONFIRMED_POSITION"
            else:
                reason = action.value
                executable = True
        else:
            reason = frame.main_state.value
        decision = MainRiseDecision(
            digest({"policy": self.decision_policy, "scope": scope_id, "config": config_revision,
                    "input": payload.market_key(), "sequence": 0}),
            completed.fingerprint, frame.main_state, action, reason, executable,
            identity.formula_versions, (identity.profile_id,), frame.hints if raw.observation_eligible else (),
        )
        return MainRisePrefix(replay, binding, completed.bar_end, payload.available_at,
                              state.eligible_started or raw.observation_eligible), decision


FUSION = bd_luyao.STRATEGY_ID
FUSION_STUDIES = {
    f"bd_luyao_study_{stage}_{direction}_v1": (stage, direction)
    for stage in "ABCDEFGHI" for direction in (("BOTH", "LONG", "SHORT") if stage == "F" else ("BOTH",))
}
FUSION_PRODUCTS = ("rb", "ur", "i", "jm")
_TREND = NEWOW_TREND_D1_PAGE_V2
_STRATEGIES = {rule.strategy_id: rule for rule in (
    NativeStrategy(FUSION, bd_luyao.FORMULA_VERSION, bd_luyao.PROFILE_ID,
                   "bd_luyao_dual_risk_v1", bd_luyao.WARMUP_BARS, frozenset({"30m"}), None),
    NativeStrategy(luyao_mechanical.STRATEGY_ID, luyao_mechanical.FORMULA_VERSION, luyao_mechanical.PROFILE_ID,
                   "luyao_fixed_bracket_v1", luyao_mechanical.WARMUP_BARS, frozenset({"30m"}), None),
    NativeStrategy("newow_trend", _TREND.trend_band_formula, _TREND.profile_id,
                   "newow_trend_completed_one_lot_v1", _TREND.ma120_period,
                   ALL_SIGNAL_FREQUENCIES, V2Strategy.TREND, incremental_supported=True),
    NativeStrategy("newow_oscillation", OSCILLATION_FORMULA_VERSION, "newow_oscillation_completed_long_v1",
                   "newow_trueup_completed_one_lot_target_v1", 14,
                   ALL_SIGNAL_FREQUENCIES, V2Strategy.OSCILLATION),
    NativeStrategy("newow_dual_fusion", "newow_dual_fusion_completed_long_target_v1",
                   "newow_dual_fusion_completed_long_v1", "newow_dual_fusion_completed_one_lot_target_v1",
                   max(_TREND.ma120_period, 14), ALL_SIGNAL_FREQUENCIES, V2Strategy.DUAL_FUSION),
    NativeStrategy("newow_main_rise", MAIN_RISE_PAGE_V1.band_formula, "newow_main_rise_completed_long_v1",
                   "newow_main_rise_band_j_hint_one_lot_v1", 120, ALL_SIGNAL_FREQUENCIES, None),
)}


def strategy_for(strategy_id: str) -> NativeStrategy:
    try:
        return _STRATEGIES[strategy_id]
    except KeyError:
        raise BacktestError("STRATEGY_COMBINATION_UNVERIFIED") from None

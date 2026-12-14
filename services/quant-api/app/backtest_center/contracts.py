from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from guiyi_quant import bd_strategy
from app.backtest_center import luyao_mechanical
from guiyi_quant.newow.profile import NEWOW_TREND_D1_PAGE_V2

from app.services.strategy_center.catalog import CATALOG

from .bd_inputs import BD_COST_WINDOWS
from .errors import BacktestError as BacktestError
from .native_products import GUIDED_PRODUCTS, GUIDED_SIGNAL_PERIODS, PRODUCT_LABELS, index_combination_admitted, require_backtest_product, supported_history_window
from .native_strategy import strategy_for
from .plus_costs import uses_minimum_size

TREND = NEWOW_TREND_D1_PAGE_V2
EXECUTION_POLICY = "single_physical_long_next_same_session_1m_v1"
BD_EXECUTION_POLICY = "bd_next_same_session_1m_v1"
DELAY_PARAMETER = "execution_delay_minutes"


Key = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")]
Policy = Annotated[str, Field(max_length=96, pattern=r"^[A-Za-z0-9_-]+$")]
Frequency = Literal["5m", "15m", "30m", "60m", "1d", "1w"]
Status = Literal["QUEUED", "RUNNING", "CANCELING", "SUCCEEDED", "FAILED", "CANCELED"]


class RunConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    strategy_id: Policy = "newow_trend"
    formula_version: Policy | None = None
    profile_id: Policy | None = None
    product: str = Field(pattern=r"^[a-zA-Z]{1,8}$")
    contract: str = Field(pattern=r"^[a-zA-Z]{1,8}[0-9]{3,4}$")
    warmup_start: date
    start: date
    end: date
    signal_frequency: Frequency = "5m"
    execution_frequency: Literal["1m"] = "1m"
    initial_capital: Decimal = Field(default=Decimal("100000"), ge=1, le=1_000_000_000, decimal_places=2)
    commission_multiplier: Decimal = Field(default=Decimal("1"), ge=0, le=10, decimal_places=4)
    slippage_ticks: int = Field(default=0, ge=0, le=20, strict=True)
    parameters: dict[Policy, Decimal] = Field(default_factory=dict, max_length=8)
    sample_type: Literal["historical", "experiment", "train", "oos"] = "historical"
    benchmark: Literal["cash"] = "cash"
    contract_selection: Literal["physical", "dominant"] = "physical"
    rollover_policy: Literal["interrupt"] = "interrupt"

    @model_validator(mode="after")
    def resolve(self, info: ValidationInfo):
        if self.strategy_id not in CATALOG:
            raise ValueError("STRATEGY_NOT_FOUND")
        product, contract = self.product.lower(), self.contract.upper()
        if contract.rstrip("0123456789").lower() != product:
            raise ValueError("PHYSICAL_CONTRACT_PRODUCT_MISMATCH")
        if not date(2000, 1, 1) <= self.warmup_start < self.start <= self.end:
            raise ValueError("BACKTEST_WINDOW_INVALID")
        if (not (info.context or {}).get("physical_timeline")
                and not supported_history_window(self.warmup_start, self.start, self.end, self.signal_frequency)):
            raise ValueError("BACKTEST_WINDOW_TOO_LARGE")
        object.__setattr__(self, "product", product)
        object.__setattr__(self, "contract", contract)
        for field in ("initial_capital", "commission_multiplier"):
            value = format(getattr(self, field), "f")
            if "." in value:
                value = value.rstrip("0").rstrip(".")
            object.__setattr__(self, field, Decimal(value))
        if DELAY_PARAMETER in self.parameters:
            delay = self.parameters[DELAY_PARAMETER]
            if delay != delay.to_integral_value() or not 0 <= delay <= 3:
                raise ValueError("BACKTEST_EXECUTION_DELAY_OUT_OF_RANGE")
            parameters = {name: value for name, value in self.parameters.items() if name != DELAY_PARAMETER}
            if delay:
                parameters[DELAY_PARAMETER] = Decimal(int(delay))
            object.__setattr__(self, "parameters", parameters)
        if self.strategy_id.startswith("newow_") or self.strategy_id == luyao_mechanical.STRATEGY_ID:
            strategy = strategy_for(self.strategy_id)
            object.__setattr__(self, "formula_version", self.formula_version or strategy.formula_version)
            object.__setattr__(self, "profile_id", self.profile_id or strategy.profile_id)
        elif self.strategy_id == bd_strategy.STRATEGY_ID:
            object.__setattr__(self, "formula_version", self.formula_version or bd_strategy.FORMULA_VERSION)
            object.__setattr__(self, "profile_id", self.profile_id or bd_strategy.PROFILE_ID)
        return self


class SubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: Key
    config: RunConfig


class BacktestSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)
    product: str = Field(pattern=r"^[a-zA-Z]{1,8}$")
    strategy_id: Policy
    signal_frequency: Frequency
    start: date
    end: date

    @field_validator("product")
    @classmethod
    def normalize_product(cls, value: str) -> str:
        return value.lower()


    @field_validator("start", "end", mode="before")
    @classmethod
    def date_only(cls, value):
        if type(value) is date:
            return value
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError("BACKTEST_WINDOW_INVALID")
        return value


class SelectionSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: Key
    selection: BacktestSelection
    preflight_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class HoldoutPreflightRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: date
    end: date

    date_only = field_validator("start", "end", mode="before")(BacktestSelection.date_only)


class HoldoutRequest(HoldoutPreflightRequest):
    request_key: Key
    previously_reviewed: bool = Field(default=False, strict=True)
    preflight_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: Key


class ExtendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: Key
    end: date
    preflight_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @field_validator("end", mode="before")
    @classmethod
    def date_only(cls, value):
        if type(value) is date:
            return value
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError("BACKTEST_EXTENSION_WINDOW_INVALID")
        return value


class TemplateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    config: RunConfig


REASONS = {
    "htdy_60m": "HTDY_LOOKBACK_REPAINTS",
    "subing_portfolio_16": "SUBING_DOMAIN_REPLAY_AND_PAPER",
    "luyao_price_action": "LUYAO_BLIND_REPLAY_ONLY",
}


def guided_choices() -> list[dict]:
    strategies = (strategy_for(key) for key in CATALOG if key.startswith("newow_") or key == luyao_mechanical.STRATEGY_ID)
    return [{"product": product, "product_label": PRODUCT_LABELS[product], "strategy_id": strategy.strategy_id,
             "strategy_label": CATALOG[strategy.strategy_id].name,
             "frequencies": [period for period in GUIDED_SIGNAL_PERIODS if strategy.selects(period) and index_combination_admitted(product, strategy.strategy_id, period)]}
            for strategy in strategies for product in (("jm",) if strategy.strategy_id == luyao_mechanical.STRATEGY_ID else GUIDED_PRODUCTS)
            if any(index_combination_admitted(product, strategy.strategy_id, period) for period in GUIDED_SIGNAL_PERIODS)]


def eligibility() -> list[dict]:
    items = []
    for strategy in CATALOG.values():
        key = strategy.strategy_id
        if key == bd_strategy.STRATEGY_ID:
            for product in ("rb", "i", "ur"):
                windows = {contract: [start.isoformat(), end.isoformat()]
                           for contract, (start, end) in BD_COST_WINDOWS.items() if contract[:-4].lower() == product}
                items.append({
                    "strategy_id": key, "label": strategy.name, "status": "TRIAL" if windows else "UNAVAILABLE",
                    "reason": ("BD_NATIVE_COVERAGE_REQUIRED" if windows
                               else "PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE"),
                    "daily_bundle_update": False, "cost_windows": windows, "formula_version": bd_strategy.FORMULA_VERSION,
                    "profile_id": bd_strategy.PROFILE_ID, "research_profile_id": bd_strategy.PROFILE_ID,
                    "product": product, "signal_frequency": "30m", "execution_frequency": "1m",
                    "dependencies": strategy.dependencies, "research_parameters": {}, "links": {},
                })
            continue
        links = {}
        if key == "subing_portfolio_16":
            links = {"history": "/research/subing-decision?mode=history", "paper": "/research/subing-decision"}
        elif key == "luyao_price_action":
            links = {"进入路遥盲标回放": "/backtests?view=luyao-blind", "触发与收盘配对盲评": "/backtests?view=luyao-pair"}
        elif key == "htdy_60m":
            links = {"查看焦煤 60m 历史观察": "/market/chart?view=htdy&symbol=jm&frequency=60m&series_kind=actual_dominant"}
        trend = key == "newow_trend"
        mechanical = key == luyao_mechanical.STRATEGY_ID
        native = strategy_for(key) if key.startswith("newow_") or mechanical else None
        product = "jm" if mechanical else "fu"
        period = next((p for p in GUIDED_SIGNAL_PERIODS if native and native.selects(p)), None)
        items.append({
            "strategy_id": key, "label": strategy.name,
            "status": "TRIAL" if native else "UNAVAILABLE",
            "reason": "PLUS_INPUT_AND_EXECUTION_COVERAGE_REQUIRED" if native else REASONS[key],
            "daily_bundle_update": trend,
            "formula_version": native.formula_version if native else None,
            "profile_id": native.profile_id if native else None,
            "research_profile_id": native.research_profile(product, period) if native else None,
            "product": product if native else None, "signal_frequency": period,
            "execution_frequency": "1m" if native else None, "dependencies": strategy.dependencies,
            "research_parameters": {DELAY_PARAMETER: {"default": 0, "min": 0, "max": 3}} if trend else {},
            "links": links,
        })
    return items


def admission_code(config: RunConfig) -> str | None:
    try:
        require_backtest_product(config.product)
    except BacktestError as exc:
        return exc.code
    if config.strategy_id in REASONS:
        return REASONS[config.strategy_id]
    if config.contract_selection == "dominant":
        return "POINT_IN_TIME_RANK1_EVIDENCE_MISSING"
    if config.strategy_id == bd_strategy.STRATEGY_ID:
        if config.formula_version != bd_strategy.FORMULA_VERSION or config.profile_id != bd_strategy.PROFILE_ID:
            return "STRATEGY_FORMULA_OR_PROFILE_UNVERIFIED"
        if config.product not in ("rb", "i", "ur") or config.signal_frequency != "30m":
            return "STRATEGY_COMBINATION_UNVERIFIED"
        if config.parameters:
            return "STRATEGY_PARAMETERS_UNSUPPORTED"
        if config.contract not in BD_COST_WINDOWS:
            return "PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE"
        return None
    if config.strategy_id == luyao_mechanical.STRATEGY_ID:
        if config.product != "jm" or config.slippage_ticks != 1 or config.commission_multiplier != 1 or config.parameters:
            return "STRATEGY_COMBINATION_UNVERIFIED"
    strategy = strategy_for(config.strategy_id)
    if config.formula_version != strategy.formula_version or config.profile_id != strategy.profile_id:
        return "STRATEGY_FORMULA_OR_PROFILE_UNVERIFIED"
    if (config.product not in GUIDED_PRODUCTS or config.signal_frequency not in GUIDED_SIGNAL_PERIODS
            or not strategy.selects(config.signal_frequency)
            or not index_combination_admitted(config.product, config.strategy_id, config.signal_frequency)):
        return "STRATEGY_COMBINATION_UNVERIFIED"
    supported = {DELAY_PARAMETER}
    if (uses_minimum_size(config.product, config.strategy_id, config.signal_frequency)
            and config.parameters.get("minimum_order_size") == Decimal(1)):
        supported.add("minimum_order_size")
    if config.parameters.keys() - supported:
        return "STRATEGY_PARAMETERS_UNSUPPORTED"
    return None

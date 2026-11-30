"""HTDY observations shared by research and simulation input admission."""
from dataclasses import dataclass
from datetime import date, datetime

from app.market_data.domain import INTRADAY_FREQUENCIES, BarFrequency
from app.market_data.market_read_service import MarketReadService, MarketReadWindow
from guiyi_quant.compute.owned import owned_indicator
from guiyi_quant.indicators import HTDY_ALERT_OBSERVATION_CONSUMER, get_indicator, require_formal_policy
from guiyi_quant.indicators.htdy_original import HtdyOriginalResult

CURRENT_BAR_CONTEXT_BARS = 32

@dataclass(frozen=True, slots=True)
class HtdyEvaluation:
    observation_types: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HtdyFirstSeenObservation:
    bar_end: datetime
    trading_day: date
    contract: str
    observation_types: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HtdyObservationCandidate:
    bar_end: datetime
    trading_day: date
    contract: str
    observation_types: tuple[str, ...]
    input_policy_version: str | None = None


class HtdyEvaluationError(RuntimeError):
    """HTDY observation input or formula binding is invalid."""


class HtdyOriginalEvaluator:
    indicator_code = "huotian_dayou_original_v0"
    context_bars = CURRENT_BAR_CONTEXT_BARS

    def evaluate(self, window: MarketReadWindow) -> HtdyEvaluation:
        formula_version = self._validate_policy()
        self._validate_window(window, minimum=CURRENT_BAR_CONTEXT_BARS)
        result = self._compute(window, formula_version=formula_version)
        return HtdyEvaluation(observation_types=_observation_types(result, -1))

    def evaluate_first_seen(
        self,
        window: MarketReadWindow,
    ) -> tuple[HtdyFirstSeenObservation, ...]:
        return self._latest_candidate(window, self.evaluate(window).observation_types)

    def evaluate_candidates(
        self,
        market_read: MarketReadService,
        window: MarketReadWindow,
    ) -> tuple[HtdyObservationCandidate, ...]:
        if window.frequency in {item.value for item in INTRADAY_FREQUENCIES}:
            market_read.validate_observation_window(
                window,
                context_bars=self.context_bars,
            )
        return tuple(
            HtdyObservationCandidate(
                bar_end=candidate.bar_end,
                trading_day=candidate.trading_day,
                contract=candidate.contract,
                observation_types=candidate.observation_types,
            )
            for candidate in self.evaluate_first_seen(window)
        )

    def _validate_policy(self) -> str:
        definition = get_indicator(self.indicator_code)
        if definition.alert_capable is not True:
            raise HtdyEvaluationError("ALERT_EVALUATION_CAPABILITY_DISABLED")
        try:
            require_formal_policy(
                definition.formal_policy_id,
                consumer=HTDY_ALERT_OBSERVATION_CONSUMER,
            )
        except (KeyError, ValueError):
            raise HtdyEvaluationError("ALERT_EVALUATION_POLICY_DISABLED") from None
        return definition.indicator_version

    @staticmethod
    def _validate_window(window: MarketReadWindow, *, minimum: int) -> None:
        if (
            window.series_kind != "actual_dominant"
            or window.frequency not in {frequency.value for frequency in BarFrequency}
            or len(window.bars) < minimum
            or not window.bars
            or window.bars[-1].bar_end != window.cutoff
            or len(window.bar_contracts) != len(window.bars)
            or window.bar_contracts[-1] != window.contract
        ):
            raise HtdyEvaluationError("ALERT_EVALUATION_INPUT_INVALID")

    @staticmethod
    def _compute(window: MarketReadWindow, *, formula_version: str) -> HtdyOriginalResult:
        try:
            feature = owned_indicator(
                "htdy_original", frequency=window.frequency, use=HTDY_ALERT_OBSERVATION_CONSUMER,
            )
        except ValueError:
            raise HtdyEvaluationError("ALERT_EVALUATION_POLICY_DISABLED") from None
        if not feature.repainting or feature.formula_version != formula_version or feature.calculate is None:
            raise HtdyEvaluationError("ALERT_EVALUATION_FAILED")
        bars = window.bars[-CURRENT_BAR_CONTEXT_BARS:]
        return feature.calculate(
            [bar.bar_end for bar in bars],
            [float(bar.open) for bar in bars],
            [float(bar.high) for bar in bars],
            [float(bar.low) for bar in bars],
            [float(bar.close) for bar in bars],
            [float(bar.volume) for bar in bars],
        )

    @staticmethod
    def _latest_candidate(
        window: MarketReadWindow,
        observations: tuple[str, ...],
    ) -> tuple[HtdyFirstSeenObservation, ...]:
        if not observations:
            return ()
        bar = window.bars[-1]
        return (
            HtdyFirstSeenObservation(
                bar_end=bar.bar_end,
                trading_day=bar.trading_day,
                contract=window.bar_contracts[-1],
                observation_types=observations,
            ),
        )


def _observation_types(result: HtdyOriginalResult, index: int) -> tuple[str, ...]:
    observations: list[str] = []
    if bool(result.buy_observation[index]):
        observations.append("buy")
    if bool(result.sell_observation[index]):
        observations.append("sell")
    return tuple(observations)

"""Observation-only directory. No ReferenceTrading stream is opened by the workstation."""
from app.market_data.newow.product_release import OPEN_INTRADAY_PRODUCTS, OPEN_WEEKLY_PRODUCTS
from app.market_data.operational_universe import load_operational_products
from app.reference_trading.recording_scope import FREQUENCIES
from .reads import projection

CAPABILITY = "Canonical / MarketDataService"
RUNTIME = "Newow historical observation"
BINDINGS = EVIDENCE = CAPABILITY


class Newow:
    def runtime(self):
        return projection(RUNTIME, "OBSERVATION_ONLY", executable=False)

    def capability(self, strategy):
        products = load_operational_products()
        intraday = [p for p in products if p in OPEN_INTRADAY_PRODUCTS]
        weekly = [p for p in products if p in OPEN_WEEKLY_PRODUCTS]
        inventory = {"1d": products, "1w": weekly}
        return {frequency: inventory.get(frequency, intraday) for frequency in FREQUENCIES}

    def overview(self, strategy):
        return {
            "source": "Canonical / MarketDataService",
            "capability": self.capability(strategy),
            "capability_version": "canonical_recompute",
            "input_requirements": ["completed", "actual_dominant", "Canonical / MarketDataService"],
            "allowed_uses": ["historical_observation", "backtest_preflight"],
            "result_owner": "Market / Backtest Center",
        }

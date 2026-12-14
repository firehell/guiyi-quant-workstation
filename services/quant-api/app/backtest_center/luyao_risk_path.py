"""Post-lock price observations for a joint entry idea, measured from its cutoff close."""

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from app.backtest_center.luyao_strategy import CASH_RISK
from app.market_data.domain import (
    BarFrequency,
    ContractTradingDayQuery,
    canonical_bar_source_sha256,
)
from app.market_data.market_data_service import MarketDataError
from .codec import digest


def _resolution(product, contract, cutoff, bars, market):
    minutes = []
    try:
        for day in sorted({b.trading_day for b in bars}):
            minutes.extend(
                market.query_contract_trading_days(
                    ContractTradingDayQuery(
                        product, contract, BarFrequency.M1, day, day
                    )
                ).bars
            )
    except MarketDataError as exc:
        return None, exc.code
    previous = cutoff
    parts = []
    for bar in bars:
        inside = [m for m in minutes if previous < m.bar_end <= bar.bar_end]
        if (
            not inside
            or inside[-1].bar_end != bar.bar_end
            or any(m.is_strict_no_trade for m in inside)
            or (
                inside[0].open,
                max(m.high for m in inside),
                min(m.low for m in inside),
                inside[-1].close,
                sum(m.volume for m in inside),
            )
            != (bar.open, bar.high, bar.low, bar.close, bar.volume)
        ):
            return None, "MINUTE_AGGREGATION_MISMATCH"
        parts.extend(inside)
        previous = bar.bar_end
    return parts, None


def _observe(path, side, levels):
    sign = 1 if side == "LONG" else -1
    crossed = {}
    for index, bar in enumerate(path):
        for key, px in levels.items():
            if key in crossed:
                continue
            direction = -sign if key == "initial_stop" else sign
            extreme = bar.high if direction == 1 else bar.low
            if direction * (extreme - px) >= 0:
                crossed[key] = (index, 0 if direction * (bar.open - px) >= 0 else 1)

    def order(left, right):
        a, b = crossed.get(left), crossed.get(right)
        if a is None or b is None:
            return (
                "BOTH_UNSEEN" if a is b else "STOP_ONLY" if b is None else "TARGET_ONLY"
            )
        if a == b:
            return "ORDER_UNKNOWN"
        return "STOP_FIRST" if a < b else "TARGET_FIRST"

    return (
        {k: path[v[0]].bar_end.isoformat() for k, v in crossed.items()},
        {key: order("initial_stop", key) for key in levels if key != "initial_stop"},
    )


def reference_path(market, product, contract, cutoff, bars, prefix, side):
    risk = prefix["risk_distance"][side]
    if risk is None:
        return {"status": "RISK_DISTANCE_UNAVAILABLE"}
    entry, tick, risk = (Decimal(v) for v in (prefix["current"], prefix["tick"], risk))
    ticks = risk / tick
    sign = 1 if side == "LONG" else -1
    stop = ticks.to_integral_value(rounding=ROUND_FLOOR) * tick
    if stop <= 0:
        return {"status": "RISK_BELOW_ONE_TICK"}

    def favorable(amount):
        return (
            entry
            + sign
            * (ticks * amount / CASH_RISK).to_integral_value(rounding=ROUND_CEILING)
            * tick
        )

    levels = dict(
        initial_stop=entry - sign * stop,
        protect_1r=favorable(CASH_RISK),
        review_44000=favorable(Decimal(44000)),
        review_2r=entry + sign * Decimal(prefix["reward_distance"][side]),
    )
    used = bars
    hits, sequence = _observe(bars, side, levels)
    diagnostic = None
    if "ORDER_UNKNOWN" in sequence.values():
        minutes, diagnostic = _resolution(product, contract, cutoff, bars, market)
        if minutes:
            used = minutes
            hits, sequence = _observe(minutes, side, levels)
    return dict(
        status="REFERENCE_OBSERVATION",
        basis="cutoff_close",
        side=side,
        reference_price=str(entry),
        levels={key: str(value) for key, value in levels.items()},
        first_crossing_bar_end=hits,
        initial_stop_vs_threshold=sequence,
        frequency="30m" if used is bars else "1m",
        source_digest=digest([canonical_bar_source_sha256(b) for b in used]),
        diagnostic=diagnostic,
    )

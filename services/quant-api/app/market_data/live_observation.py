"""Decode the shared completed Live Bar envelope without starting a consumer."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, DecimalException
import json

from app.market_data.domain import BarFrequency, CanonicalBar, INTRADAY_FREQUENCIES
from app.market_data.product_retirement import normalize_symbol


@dataclass(frozen=True, slots=True)
class LiveBarTrigger:
    symbol: str
    frequency: BarFrequency
    bar: CanonicalBar
    contract: str | None = None


def parse_live_bar_trigger(channel: object, payload: object) -> LiveBarTrigger | None:
    try:
        if isinstance(channel, bytes):
            channel = channel.decode("utf-8")
        if not isinstance(channel, str):
            return None
        parts = channel.split(":")
        if len(parts) != 4 or parts[:2] != ["live", "bar"]:
            return None
        frequency = BarFrequency(parts[3])
        if frequency not in INTRADAY_FREQUENCIES:
            return None
        symbol = normalize_symbol(parts[2])
        if not symbol:
            return None
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8")
        raw = json.loads(payload) if isinstance(payload, str) else payload
        if not isinstance(raw, Mapping):
            return None
        bar = CanonicalBar(
            bar_end=datetime.fromisoformat(str(raw["bar_end"]).replace("Z", "+00:00")),
            trading_day=date.fromisoformat(str(raw["trading_day"])),
            open=Decimal(str(raw["open"])),
            high=Decimal(str(raw["high"])),
            low=Decimal(str(raw["low"])),
            close=Decimal(str(raw["close"])),
            volume=Decimal(str(raw["volume"])),
            turnover=None if raw["turnover"] is None else Decimal(str(raw["turnover"])),
            open_interest=(
                None
                if raw["open_interest"] is None
                else Decimal(str(raw["open_interest"]))
            ),
        )
    except (DecimalException, KeyError, TypeError, ValueError, UnicodeError):
        return None
    contract = raw.get("contract")
    return LiveBarTrigger(
        symbol=symbol, frequency=frequency, bar=bar,
        contract=contract if isinstance(contract, str) else None,
    )

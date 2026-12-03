"""Instrument families admitted by the guided Plus execution adapter."""

import re
from decimal import Decimal
from datetime import date


PRODUCT_LABELS = {"fu": "燃料油 · FU", "rb": "螺纹钢 · RB", "hc": "热卷 · HC", "bu": "沥青 · BU", "ru": "天然橡胶 · RU"}
GUIDED_PRODUCTS = tuple(PRODUCT_LABELS)
GUIDED_INTRADAY_PERIODS = ("5m", "15m", "30m", "60m")
GUIDED_SIGNAL_PERIODS = (*GUIDED_INTRADAY_PERIODS, "1d", "1w")
MAX_RUN_DAYS = 730
MAX_WEEKLY_WARMUP_DAYS = 3 * 366


def supported_history_window(warmup: date, start: date, end: date, frequency: str) -> bool:
    if frequency == "1w":
        # Weekly warmup can require 120 completed weeks. Keep the evaluation
        # cap separate while bounding the additional verified native prefix.
        return (end - start).days <= MAX_RUN_DAYS and (start - warmup).days <= MAX_WEEKLY_WARMUP_DAYS
    return (end - warmup).days <= MAX_RUN_DAYS


def physical_contract(product: str, contract: str) -> bool:
    return product in GUIDED_PRODUCTS and re.fullmatch(r"[A-Z]+[0-9]{2}(?:0[1-9]|1[0-2])", contract) is not None and (
        contract[:-4] == product.upper()
    )


def contract_price_tick(product: str) -> Decimal:
    return Decimal(5 if product == "ru" else 1)

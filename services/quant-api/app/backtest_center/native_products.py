"""Instrument families admitted by the guided Plus execution adapter."""

import re
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal


@dataclass(frozen=True)
class NativeProduct:
    label: str
    exchange: str
    tick: Decimal
    multiplier: int
    night_close: time | None


GUIDED_PRODUCTS = {
    "fu": NativeProduct("燃料油 · FU", "SHFE", Decimal(1), 10, time(23)),
    "rb": NativeProduct("螺纹钢 · RB", "SHFE", Decimal(1), 10, time(23)),
    "hc": NativeProduct("热卷 · HC", "SHFE", Decimal(1), 10, time(23)),
    "bu": NativeProduct("沥青 · BU", "SHFE", Decimal(1), 10, time(23)),
    "ru": NativeProduct("天然橡胶 · RU", "SHFE", Decimal(5), 10, time(23)),
    "al": NativeProduct("铝 · AL", "SHFE", Decimal(5), 5, time(1)),
    "zn": NativeProduct("锌 · ZN", "SHFE", Decimal(5), 5, time(1)),
    "cu": NativeProduct("铜 · CU", "SHFE", Decimal(10), 5, time(1)),
    "ni": NativeProduct("镍 · NI", "SHFE", Decimal(10), 1, time(1)),
    "sn": NativeProduct("锡 · SN", "SHFE", Decimal(10), 1, time(1)),
    "au": NativeProduct("黄金 · AU", "SHFE", Decimal("0.02"), 1000, time(2, 30)),
    "ag": NativeProduct("白银 · AG", "SHFE", Decimal(1), 15, time(2, 30)),
    "sc": NativeProduct("原油 · SC", "INE", Decimal("0.1"), 1000, time(2, 30)),
    "ec": NativeProduct("集运欧线 · EC", "INE", Decimal("0.5"), 50, None),
    "c": NativeProduct("玉米 · C", "DCE", Decimal(1), 10, time(23)),
    "i": NativeProduct("铁矿石 · I", "DCE", Decimal("0.5"), 100, time(23)),
    "j": NativeProduct("焦炭 · J", "DCE", Decimal("0.5"), 100, time(23)),
    "jm": NativeProduct("焦煤 · JM", "DCE", Decimal("0.5"), 60, time(23)),
    "m": NativeProduct("豆粕 · M", "DCE", Decimal(1), 10, time(23)),
    "p": NativeProduct("棕榈油 · P", "DCE", Decimal(1), 10, time(23)),
    "y": NativeProduct("豆油 · Y", "DCE", Decimal(1), 10, time(23)),
    "l": NativeProduct("聚乙烯 · L", "DCE", Decimal(1), 5, time(23)),
    "pp": NativeProduct("聚丙烯 · PP", "DCE", Decimal(1), 5, time(23)),
    "v": NativeProduct("聚氯乙烯 · V", "DCE", Decimal(1), 5, time(23)),
    "pg": NativeProduct("液化石油气 · PG", "DCE", Decimal(1), 20, time(23)),
    "lh": NativeProduct("生猪 · LH", "DCE", Decimal(5), 16, None),
    "cf": NativeProduct("棉花 · CF", "CZCE", Decimal(5), 5, time(23)),
    "fg": NativeProduct("玻璃 · FG", "CZCE", Decimal(1), 20, time(23)),
    "ma": NativeProduct("甲醇 · MA", "CZCE", Decimal(1), 10, time(23)),
    "ta": NativeProduct("PTA · TA", "CZCE", Decimal(2), 5, time(23)),
    "oi": NativeProduct("菜籽油 · OI", "CZCE", Decimal(1), 10, time(23)),
    "rm": NativeProduct("菜籽粕 · RM", "CZCE", Decimal(1), 10, time(23)),
    "sa": NativeProduct("纯碱 · SA", "CZCE", Decimal(1), 20, time(23)),
    "sm": NativeProduct("锰硅 · SM", "CZCE", Decimal(2), 5, None),
    "sr": NativeProduct("白糖 · SR", "CZCE", Decimal(1), 10, time(23)),
    "si": NativeProduct("工业硅 · SI", "GFEX", Decimal(5), 5, None),
    "lc": NativeProduct("碳酸锂 · LC", "GFEX", Decimal(20), 1, None),
    "ps": NativeProduct("多晶硅 · PS", "GFEX", Decimal(5), 3, None),
    "ao": NativeProduct("氧化铝 · AO", "SHFE", Decimal(1), 20, time(1)),
    "pb": NativeProduct("铅 · PB", "SHFE", Decimal(5), 5, time(1)),
    "ss": NativeProduct("不锈钢 · SS", "SHFE", Decimal(5), 5, time(1)),
}
PRODUCT_LABELS = {product: spec.label for product, spec in GUIDED_PRODUCTS.items()}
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

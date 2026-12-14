"""退役品种的精确拦截。

名单用于 active/retired 互斥与请求硬拒绝。退役登记不删除既有数据。
"""

from __future__ import annotations

from pathlib import Path

_RETIRED_PATH = Path(__file__).resolve().parents[4] / "data/universe/retired_products.txt"
_EXPECTED_RETIRED_COUNT = 26
MARKET_FOUNDATION_RETIRED_PRODUCTS = frozenset({"pd", "pt", "rs"})
RS_RETIREMENT_SCOPE_DELTA = frozenset({"rs"})
INDEX_FUTURES_SCOPE_ADDITIONS = frozenset({"ic", "im"})
PRODUCT_RETIREMENT_51_DELTA = frozenset({"bz", "pb", "pf", "pl", "pr", "px", "sn", "ss"})

PRODUCT_RETIREMENT_43_DELTA = frozenset({"rm"})
PRODUCT_RETIREMENT_44_DELTA = frozenset({"b", "bu", "hc", "l", "pg", "sf", "y"})


def predecessor_44_market_scope(products: tuple[str, ...] | frozenset[str] | set[str]) -> tuple[str, ...]:
    """The exact scope immediately preceding the current 43 products."""
    return tuple(sorted(set(products) | PRODUCT_RETIREMENT_43_DELTA))


def predecessor_51_market_scope(products: tuple[str, ...] | frozenset[str] | set[str]) -> tuple[str, ...]:
    return tuple(sorted(set(predecessor_44_market_scope(products)) | PRODUCT_RETIREMENT_44_DELTA))


def predecessor_59_market_scope(products: tuple[str, ...] | frozenset[str] | set[str]) -> tuple[str, ...]:
    """Exact predecessor of the 51-product Market scope, for retained proofs."""
    return tuple(sorted(set(predecessor_51_market_scope(products)) | PRODUCT_RETIREMENT_51_DELTA))


def retained_predecessor_market_scopes(products: tuple[str, ...] | frozenset[str] | set[str]) -> tuple[frozenset[str], ...]:
    earlier = frozenset(predecessor_59_market_scope(products))
    scopes = (frozenset(predecessor_44_market_scope(products)),
              frozenset(predecessor_51_market_scope(products)), earlier, earlier | RS_RETIREMENT_SCOPE_DELTA)
    if len(products) == 43 and INDEX_FUTURES_SCOPE_ADDITIONS.issubset(products):
        return (*scopes, earlier - INDEX_FUTURES_SCOPE_ADDITIONS)
    return scopes


class ProductRetiredError(ValueError):
    """公开错误：请求命中已退役品种。"""

    code = "PRODUCT_RETIRED"


def normalize_symbol(symbol: str) -> str:
    """品种代码规范化：strip + lower。"""
    return str(symbol or "").strip().lower()


def load_retired_products(path: Path | None = None) -> frozenset[str]:
    """加载退役名单并校验数量及唯一性。"""
    source = path or _RETIRED_PATH
    products = tuple(
        normalize_symbol(item)
        for item in source.read_text(encoding="utf-8").splitlines()
        if item.strip()
    )
    unique = frozenset(products)
    if len(products) != _EXPECTED_RETIRED_COUNT or len(unique) != _EXPECTED_RETIRED_COUNT:
        raise ValueError("RETIRED_UNIVERSE_INVALID")
    return unique


def is_retired(symbol: str, retired: frozenset[str] | None = None) -> bool:
    """精确成员判断；默认读取退役文件。"""
    codes = retired if retired is not None else load_retired_products()
    return normalize_symbol(symbol) in codes


def assert_not_retired(
    *symbols: str,
    retired: frozenset[str] | None = None,
) -> None:
    """任一 symbol 退役则抛 ``ProductRetiredError``。"""
    codes = retired if retired is not None else load_retired_products()
    for symbol in symbols:
        if normalize_symbol(symbol) in codes:
            raise ProductRetiredError("PRODUCT_RETIRED")


def assert_products_not_retired(
    products: tuple[str, ...],
    *,
    retired: frozenset[str] | None = None,
) -> None:
    """批量品种硬拦截。"""
    if products:
        assert_not_retired(*products, retired=retired)

"""Explicit public capability boundary for the staged Newow product release."""

from __future__ import annotations

from typing import Literal, cast
from datetime import UTC, datetime

from guiyi_quant.newow.product_contracts import ProductFrequency
from guiyi_quant.newow.product_identity import InputQualityPolicy
from guiyi_quant.newow.reference_pricing import GAP_FILL_PRICE_POLICY

from app.market_data.operational_universe import load_active_products

from .capability_contracts import capability_response, capability_intraday_scope

CAPABILITY_SCHEMA_VERSION: Literal["newow_product_capabilities_v39"] = "newow_product_capabilities_v39"
CANDIDATE_CAPABILITY_SCHEMA_VERSION: Literal["newow_product_capabilities_v40"] = "newow_product_capabilities_v40"
_CURRENT_CAPABILITY = capability_response(CAPABILITY_SCHEMA_VERSION)
_CANDIDATE_CAPABILITY = capability_response(CANDIDATE_CAPABILITY_SCHEMA_VERSION)
_ACTIVE_PRODUCTS = frozenset(load_active_products())


INTRADAY_BATCH_PREVIEW_SYMBOLS = capability_intraday_scope("newow_product_capabilities_v26")

# P7 candidate eligibility only; each non-batch preview selects one product.
INTRADAY_SINGLE_PREVIEW_SYMBOLS = capability_intraday_scope("newow_product_capabilities_v27")

# Released read-only historical scope; no forward stream activation.
OPEN_INTRADAY_PRODUCTS = tuple(_CURRENT_CAPABILITY["intraday_products"])
INTRADAY_HISTORY_AS_OF = datetime(2026, 9, 24, 7, 0, 0, 1, tzinfo=UTC)
INTRADAY_HISTORY_SCHEMA = "newow_intraday_pilot_20260927"
INTRADAY_HISTORY_FREQUENCIES = (ProductFrequency.FIVE_MINUTE, ProductFrequency.QUARTER_HOURLY, ProductFrequency.HALF_HOURLY, ProductFrequency.HOURLY)


def released_intraday_as_of(value: datetime | None) -> datetime:
    if value is None:
        return INTRADAY_HISTORY_AS_OF
    if value.utcoffset() is None or value > INTRADAY_HISTORY_AS_OF:
        raise ValueError("NEWOW_INVALID_AS_OF")
    return value


ProductSectionName = Literal[
    "chart", "auxiliary", "reference", "explanation", "comparator"
]

RELEASE_STAGE: Literal["daily_weekly_intraday_current"] = cast(Literal["daily_weekly_intraday_current"], _CURRENT_CAPABILITY["release_stage"])
OPEN_FREQUENCIES = tuple(ProductFrequency(value) for value in _CURRENT_CAPABILITY["latest_completed_frequencies"])
# Only these short-minute products retain the immutable v31 historical input boundary.
FROZEN_INTRADAY_FREQUENCIES = ()
MAIN_RISE_FREQUENCIES = tuple(ProductFrequency(value) for value in _CURRENT_CAPABILITY["strategy_frequencies"]["main_rise"])
LATEST_COMPLETED_FREQUENCIES = OPEN_FREQUENCIES
# On-demand chart reads do not select or migrate saved research snapshots.
WORKSTATION_REFERENCE_PRICE_POLICY = GAP_FILL_PRICE_POLICY
# Historical page assets and their refresh use one exact pricing policy.
# Change in the release that activates the verified, complete replacement scope.
FORMAL_HISTORICAL_REFERENCE_PRICE_POLICY: str | None = None
OPEN_SECTIONS: tuple[ProductSectionName, ...] = tuple(_CURRENT_CAPABILITY["open_sections"])
DEFERRED_FREQUENCIES: tuple[tuple[ProductFrequency, str], ...] = ()
DEFERRED_SECTIONS: tuple[tuple[ProductSectionName, str], ...] = tuple((item["section"], item["reason_code"]) for item in _CURRENT_CAPABILITY["deferred_sections"])

CANDIDATE_RELEASE_STAGE: Literal["daily_weekly_candidate"] = cast(Literal["daily_weekly_candidate"], _CANDIDATE_CAPABILITY["release_stage"])
CANDIDATE_OPEN_FREQUENCIES = tuple(ProductFrequency(value) for value in _CANDIDATE_CAPABILITY["open_frequencies"])
OPEN_WEEKLY_PRODUCTS = tuple(_CURRENT_CAPABILITY["weekly_products"])
REMAINING_WEEKLY_V2_PRODUCTS: tuple[str, ...] = ()
# Dated weekly publications retain the input policy recorded at publication.
_REGISTERED_WEEKLY_V2_PRODUCTS = ("b", "bz", "cj", "eb", "eg", "j", "oi", "pf", "pg", "pk", "pl", "pr", "px", "rs", "sf", "sh", "si", "sm", "sr")
CANDIDATE_WEEKLY_PRODUCTS = tuple(_CANDIDATE_CAPABILITY["weekly_products"])
if (
    not set(OPEN_WEEKLY_PRODUCTS + OPEN_INTRADAY_PRODUCTS).issubset(_ACTIVE_PRODUCTS)
    or set(CANDIDATE_WEEKLY_PRODUCTS) != set(OPEN_WEEKLY_PRODUCTS)
):
    raise RuntimeError("NEWOW_PRODUCT_SCOPE_INVALID")
CANDIDATE_DEFERRED_FREQUENCIES: tuple[tuple[ProductFrequency, str], ...] = ()
AU_PERIOD_PREVIEW_SCHEMA_VERSION = "newow_product_capabilities_v5"
AU_PERIOD_PREVIEW_STAGE = capability_response(AU_PERIOD_PREVIEW_SCHEMA_VERSION)["release_stage"]
AU_PERIOD_PREVIEW_FREQUENCIES = tuple(ProductFrequency(value) for value in capability_response(AU_PERIOD_PREVIEW_SCHEMA_VERSION)["open_frequencies"])
HOURLY_PRODUCT_PREVIEW_SCHEMA_VERSION = "newow_product_capabilities_v7"
HOURLY_PRODUCT_PREVIEW_STAGE = capability_response(HOURLY_PRODUCT_PREVIEW_SCHEMA_VERSION)["release_stage"]
PD_PT_HOURLY_PREVIEW_SCHEMA_VERSION = "newow_product_capabilities_v6"
PD_PT_HOURLY_PREVIEW_STAGE = capability_response(PD_PT_HOURLY_PREVIEW_SCHEMA_VERSION)["release_stage"]
HOURLY_PRODUCT_PREVIEW_FREQUENCIES = tuple(ProductFrequency(value) for value in capability_response(HOURLY_PRODUCT_PREVIEW_SCHEMA_VERSION)["open_frequencies"])
HOURLY_PRODUCT_PREVIEW_DEFERRED = (
    (ProductFrequency.WEEKLY, "NEWOW_WEEKLY_RELEASE_PENDING"),
)
PD_PT_HOURLY_PREVIEW_SYMBOLS = frozenset({"pd", "pt"})
HOURLY_PRODUCT_PREVIEW_SYMBOLS = PD_PT_HOURLY_PREVIEW_SYMBOLS | {"ap"}


def candidate_input_quality_policy(
    product: str,
    frequency: ProductFrequency | str,
    *,
    candidate_weekly: bool,
) -> InputQualityPolicy:
    """Resolve the one immutable input policy for a product-frequency scope."""
    selected = ProductFrequency(frequency)
    if selected is ProductFrequency.DAILY:
        return InputQualityPolicy.DAILY_V2
    if selected is not ProductFrequency.WEEKLY:
        return InputQualityPolicy.V1
    if product in _REGISTERED_WEEKLY_V2_PRODUCTS:
        return InputQualityPolicy.WEEKLY_V2
    if candidate_weekly and product in REMAINING_WEEKLY_V2_PRODUCTS:
        return InputQualityPolicy.WEEKLY_V2
    return InputQualityPolicy.V1


def require_open_frequency(
    frequency: ProductFrequency,
    *,
    candidate: bool = False,
    hourly_preview: bool = False,
) -> None:
    """Reject product requests outside the currently published frequency scope."""
    if hourly_preview:
        allowed = HOURLY_PRODUCT_PREVIEW_FREQUENCIES
    elif candidate:
        allowed = CANDIDATE_OPEN_FREQUENCIES
    else:
        allowed = OPEN_FREQUENCIES
    if ProductFrequency(frequency) not in allowed:
        raise ValueError("NEWOW_FREQUENCY_NOT_OPEN")


def require_candidate_weekly_product(product: str) -> None:
    if product not in CANDIDATE_WEEKLY_PRODUCTS:
        raise ValueError("NEWOW_PRODUCT_FREQUENCY_NOT_OPEN")


def require_open_weekly_product(product: str) -> None:
    if product not in OPEN_WEEKLY_PRODUCTS:
        raise ValueError("NEWOW_PRODUCT_FREQUENCY_NOT_OPEN")


def require_open_section(section: ProductSectionName) -> None:
    """Reject sections whose authoritative inputs are outside this release."""
    if section not in OPEN_SECTIONS:
        raise ValueError("NEWOW_SECTION_NOT_OPEN")


def deferred_frequency_reason(frequency: ProductFrequency) -> str | None:
    """Return the public staged-release reason without opening data readers."""
    selected = ProductFrequency(frequency)
    if selected is ProductFrequency.MINUTE:
        return "NEWOW_INTRADAY_RELEASE_PENDING"
    return next(
        (reason for item, reason in DEFERRED_FREQUENCIES if item == selected), None
    )


def deferred_section_reason(section: ProductSectionName) -> str | None:
    """Return the public staged-release reason without opening data readers."""
    return next(
        (reason for item, reason in DEFERRED_SECTIONS if item == section), None
    )

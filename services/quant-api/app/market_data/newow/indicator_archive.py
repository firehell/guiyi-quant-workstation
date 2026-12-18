"""Persist the four Newow indicator panes directly from verified Market archives."""

from __future__ import annotations

from datetime import date, datetime
import json
from pathlib import Path
import re

from guiyi_quant.newow.product_contracts import ProductFrequency

from guiyi_quant.compute.owned import owned_indicator

from app.db.readonly import readonly_transaction
from app.market_data.after_market_history import _bytes, _digest, publish_history
from app.market_data.after_market_limits import MAX_HISTORY_BYTES
from app.market_data.market_archive import MarketArchiveReceipt, current_retained_receipt, reference_catalog_revision
from app.market_data.operational_universe import load_operational_products
from app.market_data.product_retirement import (
    INDEX_FUTURES_SCOPE_ADDITIONS, RS_RETIREMENT_SCOPE_DELTA, assert_not_retired,
    retained_predecessor_market_scopes,
)
from app.market_data.session_clock import SHANGHAI

from .workstation_history import INDICATOR_COMPONENTS, indicator_window


INDICATOR_ARCHIVE_FREQUENCIES = (
    ProductFrequency.WEEKLY,
    ProductFrequency.DAILY,
    ProductFrequency.HOURLY,
    ProductFrequency.FIVE_MINUTE,
    ProductFrequency.QUARTER_HOURLY,
    ProductFrequency.HALF_HOURLY,
)

_SCHEMA = "newow_indicator_archive_v1"
_SHA256 = re.compile(r"[0-9a-f]{64}")
_PANES = frozenset(component.value for component in INDICATOR_COMPONENTS)


def admit_indicator_receipt(receipt: MarketArchiveReceipt | None, products: set[str]) -> MarketArchiveReceipt | None:
    if receipt is None:
        return None
    scope = set(receipt.revisions)
    if scope == products or (len(products) == 59 and INDEX_FUTURES_SCOPE_ADDITIONS <= products
                             and scope == products - INDEX_FUTURES_SCOPE_ADDITIONS):
        return receipt
    if scope == products | RS_RETIREMENT_SCOPE_DELTA or scope in retained_predecessor_market_scopes(products):
        return None
    raise ValueError("MARKET_ARCHIVE_RECEIPT_SCOPE_INVALID")


def _current_receipt(root: Path, now: datetime) -> MarketArchiveReceipt | None:
    return admit_indicator_receipt(current_retained_receipt(root, now=now), set(load_operational_products()))


def _path(root: Path, receipt: MarketArchiveReceipt, product: str, frequency: ProductFrequency) -> Path:
    if (not _SHA256.fullmatch(receipt.identity) or re.fullmatch(r"[a-z]{1,8}", product) is None
            or frequency not in INDICATOR_ARCHIVE_FREQUENCIES):
        raise ValueError("NEWOW_INDICATOR_ARCHIVE_IDENTITY_INVALID")
    return root / "newow-indicator-archive" / product / f"{frequency.value}.json"


def _read(root: Path, receipt: MarketArchiveReceipt, product: str, frequency: ProductFrequency) -> dict | None:
    path = _path(root, receipt, product, frequency)
    try:
        raw = _bytes(path, max_bytes=MAX_HISTORY_BYTES)
    except FileNotFoundError:
        return None
    try:
        document = json.loads(raw)
        if not isinstance(document, dict) or set(document) != {"body", "sha256"}:
            raise ValueError
        body = document["body"]
        if (not isinstance(body, dict) or set(body) != {"schema", "receipt", "catalog_revision", "product",
                "frequency", "cutoff", "trading_day", "revision", "pane_data"}
                or _digest(body) != document["sha256"]
                or body["schema"] != _SCHEMA or not _SHA256.fullmatch(body["receipt"])
                or body["product"] != product or body["frequency"] != frequency.value
                or not _SHA256.fullmatch(body["revision"])):
            raise ValueError
        if body["receipt"] != receipt.identity:
            return None
        if body["catalog_revision"] != receipt.revisions[product]:
            raise ValueError
        cutoff = datetime.fromisoformat(body["cutoff"])
        day = date.fromisoformat(body["trading_day"])
        if (cutoff.utcoffset() is None or cutoff > receipt.finished_at or day > receipt.trading_day
                or cutoff.astimezone(SHANGHAI).date() != day
                or (frequency is not ProductFrequency.WEEKLY and day != receipt.trading_day)):
            raise ValueError
        panes = body["pane_data"]
        if not isinstance(panes, dict) or set(panes) != _PANES:
            raise ValueError
        for component, pane in panes.items():
            expected = owned_indicator(f"newow.{component}", frequency=frequency.value, use="web")
            if (not isinstance(pane, dict) or set(pane) != {"availability", "formula_version", "value"}
                    or not isinstance(pane["availability"], dict)
                    or pane["formula_version"] != expected.formula_version
                    or not isinstance(pane["value"], dict) or pane["value"].get("component") != component
                    or pane["value"].get("formula_version") != pane["formula_version"]):
                raise ValueError
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("NEWOW_INDICATOR_ARCHIVE_INVALID") from error
    return {"status": "ready", **{key: body[key] for key in
        ("receipt", "cutoff", "trading_day", "revision", "pane_data")}}


def read_indicator_archive(root: Path, product: str, frequency: ProductFrequency, *, now: datetime) -> dict:
    """Expose only a complete artifact for the currently verified Market receipt."""
    assert_not_retired(product)
    receipt = _current_receipt(root, now)
    if receipt is None or product not in receipt.revisions:
        return {"status": "pending", "receipt": None}
    return _read(root, receipt, product, frequency) or {"status": "pending", "receipt": None}


def publish_indicator_window(root: Path, receipt: MarketArchiveReceipt, product: str,
                             frequency: ProductFrequency | str, *, session_factory, now: datetime, cancelled) -> bool:
    """Calculate and publish one bounded window without writing strategy records."""
    frequency = ProductFrequency(frequency)
    assert_not_retired(product)
    if cancelled() or receipt != _current_receipt(root, now):
        return False
    if product not in receipt.revisions:
        raise ValueError("NEWOW_INDICATOR_ARCHIVE_IDENTITY_INVALID")
    if _read(root, receipt, product, frequency) is not None:
        return True
    with session_factory() as session, readonly_transaction(session, timeout_seconds=90):
        catalog_revision = reference_catalog_revision(session, product, receipt.trading_day, archive_scope=True)
        if catalog_revision != receipt.revisions[product]:
            raise ValueError("MARKET_ARCHIVE_SOURCE_CHANGED")
        window = indicator_window(session, product, frequency,
                                  None if frequency is ProductFrequency.WEEKLY else receipt.trading_day,
                                  now=receipt.finished_at, cancelled=cancelled)
    if cancelled() or receipt != _current_receipt(root, now):
        return False
    body = {"schema": _SCHEMA, "receipt": receipt.identity, "catalog_revision": catalog_revision,
            "product": product, "frequency": frequency.value, **window}
    publish_history(_path(root, receipt, product, frequency), {"body": body, "sha256": _digest(body)},
                    replace_existing=True, compact=True)
    return _read(root, receipt, product, frequency) is not None

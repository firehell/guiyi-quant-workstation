"""Read frozen sections only when they match the archived reference identity."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re

from app.market_data.after_market_history import _bytes, _digest
from app.market_data.after_market_limits import MAX_HISTORY_BYTES
from app.market_data.newow.product_service import AuxiliaryComponent


_SCHEMA = "newow_market_archive_sections_v1"
_COMPARATOR_FREQUENCIES = {"1w", "1d", "60m"}


def _section_keys(strategy: str, frequency: str) -> tuple[str, ...]:
    # Dual presentation reads the existing trend and oscillator sections.
    if strategy == "dual_fusion":
        return ()
    auxiliary = tuple(
        f"auxiliary:{component.value}" for component in AuxiliaryComponent
        if component is not AuxiliaryComponent.CUP_HANDLE or (strategy, frequency) == ("trend", "1d")
    )
    comparator = strategy == "oscillation" and frequency in _COMPARATOR_FREQUENCIES
    return (*auxiliary, "comparator") if comparator else auxiliary


def _path(sandbox: Path, reference: dict) -> Path:
    stream = reference["stream_id"].removeprefix("reference-stream:")
    revision = reference["revision_id"]
    sequence = reference["seq"]
    if (not re.fullmatch(r"[0-9a-f]{64}", stream)
            or not isinstance(revision, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", revision)
            or type(sequence) is not int or sequence < 1):
        raise ValueError("MARKET_REFERENCE_SECTION_IDENTITY_INVALID")
    directory = sandbox / "newow-archive-sections" / stream
    receipt = reference.get("receipt")
    if receipt is not None:
        if not isinstance(receipt, str) or not re.fullmatch(r"[0-9a-f]{64}", receipt):
            raise ValueError("MARKET_REFERENCE_SECTION_IDENTITY_INVALID")
        directory /= receipt
    return directory / f"{revision}-{sequence}.json"


def _load(sandbox: Path, reference: dict) -> dict | None:
    try:
        data = json.loads(_bytes(_path(sandbox, reference), max_bytes=MAX_HISTORY_BYTES))
    except FileNotFoundError:
        # An immutable v1 section remains readable only under the receipt that created it.
        if reference.get("receipt") is None:
            return None
        legacy = _load(sandbox, {k: v for k, v in reference.items() if k != "receipt"})
        return legacy if legacy and legacy["receipt"] == reference["receipt"] else None
    if not isinstance(data, dict) or set(data) != {"schema", "receipt", "stream_id", "revision_id",
            "seq", "cutoff", "chart", "sections", "sha256"}:
        raise ValueError("MARKET_REFERENCE_SECTION_IDENTITY_INVALID")
    content_hash = data.pop("sha256")
    if (data["schema"] != _SCHEMA or data["stream_id"] != reference["stream_id"]
            or data["revision_id"] != reference["revision_id"] or data["seq"] != reference["seq"]
            or not isinstance(data["cutoff"], str) or datetime.fromisoformat(data["cutoff"]) != reference["cutoff"]
            or not isinstance(data["receipt"], str) or re.fullmatch(r"[0-9a-f]{64}", data["receipt"]) is None
            or not isinstance(data["chart"], dict) or not isinstance(data["sections"], dict)
            or reference.get("receipt", data["receipt"]) != data["receipt"]
            or _digest(data) != content_hash):
        raise ValueError("MARKET_REFERENCE_SECTION_IDENTITY_INVALID")
    return data


def saved_section(sandbox: Path, reference: dict, *, strategy: str, frequency: str,
                  section: str, component: str | None) -> dict:
    key = section if component is None else f"{section}:{component}"
    if key not in _section_keys(strategy, frequency):
        return {"status": "unavailable", "receipt": None, "result": None, "chart": None}
    data = _load(sandbox, reference)
    if data is None or key not in data["sections"]:
        return {"status": "pending", "receipt": None, "result": None, "chart": None}
    return {"status": "ready", "receipt": data["receipt"], "result": data["sections"][key], "chart": data["chart"]}

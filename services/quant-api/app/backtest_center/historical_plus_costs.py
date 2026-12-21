"""Read the reviewed, content-addressed historical cost archive."""

from dataclasses import dataclass
from datetime import date
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from zlib import error as ZlibError

from .errors import BacktestError
from .native_products import registered_product

INTRADAY_INDEX_SHA256 = "c099efd0bcadbf9439c23d2f641a393b38a51b19c3be85954ec0bfbfe81ee41a"
INTRADAY_PROFILE = "newow_dce_cffex_intraday_202611_v1"
COST_INDEX_SCHEMA = "newow_historical_settlement_terms_candidate_v1"
COST_INDEX_SHA256 = "0d6f76f0b052a457873994ebb7027a1fc96d0e296e6c9613a3e046db297ec043"
COMBINED_COST_INDEX_SHA256 = "178372a223c925ddcbdb4f1ba58e093f1a8b1286c69a330c47b9c2bf6338eb06"
CFFEX_COST_INDEX_SHA256 = "0d39fbb9087ab7402810a40114e676acc9452518702e172c46a05fc5575f9971"
CFFEX_COST_PROFILE = "cffex_index_dated_native_terms_2023_2026_v1"
CFFEX_HOURLY_TREND_COST_INDEX_SHA256 = "957fad12addfe9386c173c8c96547e45ac7ef596d1a4bce8aecebcb9f4a0151a"
CFFEX_HOURLY_TREND_COST_PROFILE = "cffex_index_hourly_trend_dated_terms_v1"
COST_PROFILE = "newow_historical_settlement_terms_2023_2026_v1"
COMBINED_COST_PROFILE = "newow_historical_settlement_terms_2023_2026_v2"
_INDEX_BYTES = 512 * 1024
_MEMBER_BYTES = 16 * 1024
_DECOMPRESSED_BYTES = 256 * 1024
_PHYSICAL_CONTRACT = re.compile(r"([A-Z]+)[0-9]{4}")


def _read_regular(path: Path, maximum: int) -> bytes:
    if not path.is_absolute() or path.resolve(strict=True) != path or not path.is_file():
        raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
    with path.open("rb") as stream:
        payload = stream.read(maximum + 1)
    if len(payload) > maximum:
        raise BacktestError("PLUS_COST_PROFILE_TOO_LARGE")
    return payload


@dataclass(frozen=True, slots=True)
class HistoricalCostSlice:
    index: Path
    index_sha256: str
    member: Path
    member_sha256: str
    rows: dict[date, dict]

    def verify_unchanged(self) -> None:
        try:
            index = _read_regular(self.index, _INDEX_BYTES)
            member = _read_regular(self.member, _MEMBER_BYTES)
            if sha256(index).hexdigest() == self.index_sha256 and sha256(member).hexdigest() == self.member_sha256:
                return
        except (OSError, BacktestError):
            pass
        raise BacktestError("PLUS_COST_PROFILE_CHANGED_DURING_RUN")


def read_cost_slice(
    index: Path, contract: str, days: tuple[date, ...], *, supplement_days: frozenset[date] = frozenset(),
) -> HistoricalCostSlice:
    match = _PHYSICAL_CONTRACT.fullmatch(contract)
    product = match[1].lower() if match else ""
    spec = registered_product(product)
    if spec is None or index.name != "index.json":
        raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
    try:
        index_data = _read_regular(index, _INDEX_BYTES)
        index_sha = sha256(index_data).hexdigest()
        trusted = ((CFFEX_COST_INDEX_SHA256, CFFEX_HOURLY_TREND_COST_INDEX_SHA256) if spec.exchange == "CFFEX"
                   else (COST_INDEX_SHA256, COMBINED_COST_INDEX_SHA256))
        if index_sha not in (*trusted, INTRADAY_INDEX_SHA256):
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
        manifest = json.loads(index_data)
        if manifest["schema"] != COST_INDEX_SCHEMA or manifest["unresolved_settlement_fields"]:
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
        entry = manifest["profiles"].get(contract)
        if entry is None:
            raise BacktestError("PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE")
        if entry["file"] != f"{contract}.json.gz" or entry["status"] != "cost_boundary_verified":
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
        member = index.with_name(entry["file"])
        compressed = _read_regular(member, _MEMBER_BYTES)
        member_sha = sha256(compressed).hexdigest()
        if member_sha != entry["compressed_sha256"]:
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
        with gzip.GzipFile(fileobj=BytesIO(compressed)) as stream:
            data = stream.read(_DECOMPRESSED_BYTES + 1)
        if len(data) > _DECOMPRESSED_BYTES:
            raise BacktestError("PLUS_COST_PROFILE_TOO_LARGE")
        if sha256(data).hexdigest() != entry["json_sha256"]:
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
        document = json.loads(data)
        rows = document["rows"]
        by_day = {date.fromisoformat(row["trading_date"]): row for row in rows}
        if (
            document["contract"] != contract or document["product"] != product or document["exchange"] != spec.exchange
            or document["status"] != entry["status"] or len(rows) != len(by_day) or len(rows) != entry["rows"]
            or any(row["contract"] != contract for row in rows)
        ):
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
        if not days or not set(days) <= by_day.keys() | supplement_days:
            raise BacktestError("PLUS_COST_PROFILE_COVERAGE_MISSING")
    except BacktestError:
        raise
    except (OSError, ValueError, KeyError, TypeError, EOFError, ZlibError):
        raise BacktestError("PLUS_COST_PROFILE_UNREADABLE") from None
    return HistoricalCostSlice(index, index_sha, member, member_sha, {day: by_day[day] for day in days if day in by_day})

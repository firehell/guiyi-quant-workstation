"""Frozen evidence for physical minute closes that differ from D1 settlement."""

from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from .errors import BacktestError

ARTIFACT = "inputs/reviewed-physical-close-versus-settlement-v1.json"
ARTIFACT_SHA256 = "bbb681ddd7bc7c8e6243a8ff6883cca14204b1b45cbc4d6f21d6040d4d1d1f57"
CARRY_ARTIFACT = "inputs/reviewed-zero-volume-previous-close-carry-v1.json"
CARRY_SHA256 = "ab80516ec4a2d2a06765d42e4bda4e64fd623552ca56d76901a34db0c47caed5"
DELIVERY_ARTIFACT = "inputs/reviewed-physical-delivery-settlement-v1.json"
DELIVERY_SHA256 = "2bc318fadf6423b25d5f172e1bc4aed5ec0ce714da23ccb7f36cad14881d6654"
POST_SESSION_ARTIFACT = "inputs/reviewed-post-session-reported-volume-v1.json"
POST_SESSION_SHA256 = "d1f609e11a086930b68871699f68c0b17a027cdfb3ed22ddc6876af666aadb75"


@lru_cache(maxsize=4)
def _proofs(name, fingerprint, schema) -> dict:
    try:
        with (Path(__file__).parent / name).open("rb") as source:
            data = source.read(256 * 1024)
        if sha256(data).hexdigest() != fingerprint:
            raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
        parsed = json.loads(data)
        records = parsed["records"]
        result = {(row["contract"], row["day"]): row for row in records}
        if len(result) != len(records) or parsed["schema"] != schema:
            raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
        return result
    except BacktestError:
        raise
    except (OSError, KeyError, TypeError, ValueError):
        raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID") from None


def confirmed_physical_close(contract, daily, daily_row, minute_rows, last):
    proof = _proofs(ARTIFACT, ARTIFACT_SHA256, "reviewed_physical_close_versus_settlement_v1").get(
        (contract, daily.day.isoformat())
    )
    if proof is None:
        return None
    if (last != Decimal(proof["physical_close"]) or daily.last_close != Decimal(proof["daily_close"])
            or daily.settlement != Decimal(proof["daily_settlement"])
            or Decimal(str(daily_row["volume"])) != Decimal(proof["physical_volume"])
            or sha256(minute_rows.tobytes()).hexdigest() != proof["physical_minutes_sha256"]):
        raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
    return ARTIFACT_SHA256


def confirmed_zero_carry(contract, daily, daily_row, minute_rows):
    proof = _proofs(CARRY_ARTIFACT, CARRY_SHA256, "reviewed_zero_volume_previous_close_carry_v1").get(
        (contract, daily.day.isoformat())
    )
    if proof is None:
        return None
    if (sha256(daily_row.tobytes()).hexdigest() != proof["native_daily_row_sha256"]
            or sha256(minute_rows.tobytes()).hexdigest() != proof["physical_minutes_sha256"]):
        raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
    return Decimal(proof["carry_price"])


def confirmed_delivery_settlement(contract, day, daily_row, minute_rows):
    proof = _proofs(DELIVERY_ARTIFACT, DELIVERY_SHA256, "reviewed_physical_delivery_settlement_v1").get(
        (contract, day.isoformat())
    )
    if proof is None:
        return None
    if (sha256(daily_row.tobytes()).hexdigest() != proof["native_daily_row_sha256"]
            or sha256(minute_rows.tobytes()).hexdigest() != proof["physical_minutes_sha256"]):
        raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
    return proof


def confirmed_post_session_report(contract, day, daily_row, minute_rows):
    """Verify that the last native minute consists solely of post-session reports."""
    proof = _proofs(POST_SESSION_ARTIFACT, POST_SESSION_SHA256, "reviewed_post_session_reported_volume_v1").get(
        (contract, day.isoformat())
    )
    if proof is None:
        return None
    try:
        last = minute_rows[-1]
        session_close = datetime.fromisoformat(proof["session_close_at"])
        reported_at = datetime.fromisoformat(proof["observed_after_session_at"])
        if (sha256(daily_row.tobytes()).hexdigest() != proof["native_daily_row_sha256"]
                or sha256(minute_rows.tobytes()).hexdigest() != proof["physical_minutes_sha256"]
                or session_close.utcoffset() is None or reported_at.utcoffset() is None
                or not session_close < reported_at or session_close.date() != day
                or int(session_close.strftime("%Y%m%d%H%M%S")) != proof["last_minute"]
                or last["datetime"] != proof["last_minute"]):
            raise ValueError
        for field, amount in (("volume", "volume"), ("total_turnover", "turnover")):
            session = Decimal(proof[f"session_{amount}"])
            reported = Decimal(proof[f"reported_{amount}"])
            if (not session.is_finite() or not reported.is_finite() or session < 0 or reported <= 0
                    or sum(Decimal(str(row[field])) for row in minute_rows[:-1]) != session
                    or Decimal(str(last[field])) != reported
                    or Decimal(str(daily_row[field])) != session + reported):
                raise ValueError
    except (KeyError, IndexError, ValueError, TypeError, ArithmeticError):
        raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID") from None
    return proof

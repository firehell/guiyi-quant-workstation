"""Verified physical SC2612 weekly warmup and its zero-trade settlement quotes."""

from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from .errors import BacktestError

CONTRACT = "SC2612"
SCOPE = "pre_activation_sc2612_weekly_settlement_readback_v1"
ARCHIVE_SHA256 = "d152e0213bd7a69e15839cd42676609131c2229a678bea001225528e1cd098e6"


@lru_cache(maxsize=1)
def archive():
    try:
        data = Path(__file__).with_name("inputs").joinpath("ine-sc2612-weekly-warmup-v1.json").read_bytes()
    except OSError:
        raise BacktestError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID") from None
    if sha256(data).hexdigest() != ARCHIVE_SHA256:
        raise BacktestError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
    document = json.loads(data)
    if document["contract"] != CONTRACT or document["schema"] != "sc2612_weekly_warmup_readback_v1":
        raise BacktestError("PLUS_SIGNAL_MAINTENANCE_EVIDENCE_INVALID")
    return (
        document["observed_at"], document["source_apply_sha256"],
        {record["date"]: record for record in document["weeks"]},
        {record["date"]: record for record in document["zero_volume_days"]},
    )


def confirmed_carry(contract, day, daily_row, minutes):
    if contract != CONTRACT or (proof := archive()[3].get(day.isoformat())) is None:
        return None
    if (sha256(daily_row.tobytes()).hexdigest() != proof["native_daily_row_sha256"]
            or sha256(minutes.tobytes()).hexdigest() != proof["physical_minutes_sha256"]):
        raise BacktestError("PLUS_PHYSICAL_CLOSE_EVIDENCE_INVALID")
    return Decimal(proof["carry_price"])

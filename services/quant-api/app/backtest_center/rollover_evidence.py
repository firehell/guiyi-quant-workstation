"""Read one explicitly configured native rollover trial by its artifact digest."""

from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

from .errors import BacktestError
from .rollover_trial import POLICY

_LIMIT = 2 * 1024 * 1024


def _validate_trial(result: dict) -> None:
    if (result["status"] != "PASSED" or result["qualification"] != "TRIAL" or result["execution_policy"] != POLICY
            or not re.fullmatch(r"[0-9a-f]{64}", result["run_id"])):
        raise ValueError
    old, new = result["old_contract"], result["new_contract"]
    contracts = {old, new}
    if len(contracts) != 2 or not all(re.fullmatch(r"FU[0-9]{4}", code) for code in contracts):
        raise ValueError
    roles = ("NATURAL_OPEN_OLD", "ROLL_CLOSE_OLD", "ROLL_OPEN_NEW")
    critical = [row for row in result["fills"] if row["role"] in roles]
    if (tuple(row["role"] for row in critical) != roles
            or [row["contract"] for row in critical] != [old, old, new]
            or [row["side"] for row in critical] != ["BUY", "SELL", "BUY"]
            or [row["positions_before"] for row in critical] != [{}, {old: 1}, {}]
            or [row["positions_after"] for row in critical] != [{old: 1}, {}, {new: 1}]):
        raise ValueError
    last_fill = None
    for row in critical:
        available, modeled, native = (datetime.fromisoformat(row[key])
                                      for key in ("signal_available_at", "modeled_fill_at", "native_fill_at"))
        if (not all(value.utcoffset() is not None for value in (available, modeled, native))
                or not available < modeled < native or (last_fill is not None and available <= last_fill)):
            raise ValueError
        last_fill = native
    settlements = result["settlements"]
    dates = [day["trading_day"] for day in settlements]
    if (len(dates) < 2 or dates != sorted(set(dates)) or (dates[0], dates[-1]) != (result["start"], result["end"])
            or any(len(day["marks"]) != 2 or {item["contract"] for item in day["marks"]} != contracts
                   for day in settlements)):
        raise ValueError


def load_rollover_evidence() -> dict:
    source = Path(os.getenv("GUIYI_BACKTEST_ROLLOVER_EVIDENCE", ""))
    expected = os.getenv("GUIYI_BACKTEST_ROLLOVER_EVIDENCE_SHA256", "")
    if not source.is_absolute() or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise BacktestError("ROLLOVER_EVIDENCE_NOT_CONFIGURED")
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _LIMIT:
                raise ValueError
            raw = file.read(_LIMIT + 1)
        if len(raw) > _LIMIT or sha256(raw).hexdigest() != expected:
            raise ValueError
        result = json.loads(raw)
        _validate_trial(result)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        raise BacktestError("ROLLOVER_EVIDENCE_INVALID") from None
    return result

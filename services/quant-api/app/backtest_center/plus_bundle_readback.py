"""Verify one downloaded Plus trading day in the Plus Python environment."""

from datetime import date, datetime
import json
from pathlib import Path
import re
import sys


def verify_day(root: Path, contract: str, day: date, ends: tuple[datetime, ...]) -> int:
    import h5py
    import numpy as np

    from app.backtest_center.errors import BacktestError
    from app.backtest_center.plus_inputs import BASE_FILES, _bundle_file, _cash_day, _day, _volume, finite

    if (re.fullmatch(r"[A-Z]{1,8}[0-9]{3,4}", contract) is None
            or not ends or tuple(sorted(set(ends))) != ends):
        raise BacktestError("PLUS_BUNDLE_TARGET_INVALID")
    files = tuple(_bundle_file(root, name, "PLUS_BASE_BUNDLE_INCOMPLETE") for name in BASE_FILES)
    minute_file = _bundle_file(root, f"h5/future/{contract}.h5", "PLUS_EXECUTION_MINUTES_MISSING")
    calendar = tuple(map(_day, np.load(files[1], allow_pickle=False)))
    if day not in calendar or tuple(sorted(set(calendar))) != calendar:
        raise BacktestError("PLUS_TRADING_CALENDAR_COVERAGE_MISSING")
    with h5py.File(files[3], "r") as daily, h5py.File(minute_file, "r") as minutes:
        if contract not in daily:
            raise BacktestError("PLUS_PHYSICAL_DAILY_FACTS_MISSING")
        day_rows = [row for row in daily[contract][:] if _day(int(row["datetime"]) // 1_000_000) == day]
        if len(day_rows) != 1:
            raise BacktestError("PLUS_PHYSICAL_DAILY_FACTS_MISSING")
        facts = _cash_day(day, day_rows[0])
        index = minutes["index"][:]
        dates = tuple(_day(row["date"]) for row in index)
        if tuple(sorted(set(dates))) != dates or day not in dates:
            raise BacktestError("PLUS_EXECUTION_MINUTE_COVERAGE_MISSING")
        data = minutes["data"]
        pos = dates.index(day)
        start = int(index[pos]["line_no"])
        stop = int(index[pos + 1]["line_no"]) if pos + 1 < len(index) else len(data)
        if not 0 <= start < stop <= len(data) or stop - start != len(ends):
            raise BacktestError("PLUS_EXECUTION_MINUTE_COVERAGE_MISSING")
        expected_day = int(day.strftime("%Y%m%d"))
        # The SDK can leave the per-row trading_date zero for recent futures
        # minutes. The native day index plus exact official endpoints proves
        # coverage without rewriting any field or relaxing Run admission.
        for end, row in zip(ends, data[start:stop], strict=True):
            if (int(row["datetime"]) != int(end.strftime("%Y%m%d%H%M%S"))
                    or int(row["trading_date"]) not in (0, expected_day)):
                raise BacktestError("PLUS_EXECUTION_MINUTE_COVERAGE_MISSING")
            o, h, low, close = (finite(row[field], positive=True) for field in ("open", "high", "low", "close"))
            if not facts.limit_down <= low <= min(o, close) <= max(o, close) <= h <= facts.limit_up:
                raise BacktestError("PLUS_MINUTE_PRICE_OR_LIMITS_INVALID")
            _volume(row["volume"])
            _volume(row["open_interest"])
            finite(row["total_turnover"])
        if close != facts.last_close:
            raise BacktestError("PLUS_DAILY_MINUTE_CLOSE_MISMATCH")
    return len(ends)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from app.backtest_center.errors import BacktestError

    try:
        request = json.load(sys.stdin)
        day = date.fromisoformat(request["day"])
        output = {
            contract: verify_day(Path(sys.argv[1]), contract, day, tuple(map(datetime.fromisoformat, ends)))
            for contract, ends in request["targets"].items()
        }
    except BacktestError as exc:
        output = {"error": exc.code}
    except (OSError, ValueError, ImportError, KeyError, TypeError):
        output = {"error": "PLUS_BUNDLE_READBACK_FAILED"}
    print(json.dumps(output))

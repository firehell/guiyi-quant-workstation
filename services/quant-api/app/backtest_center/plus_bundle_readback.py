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
    from app.backtest_center.plus_inputs import (
        BASE_FILES, _bundle_file, _cash_day, _day, _validate_minute_identity, _verified_minute_prices,
        _verify_dated_close, _volume, finite,
    )
    from app.backtest_center.verified_physical_close import (
        confirmed_delivery_settlement, confirmed_post_session_report, confirmed_zero_carry,
    )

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
        minute_rows = data[start:stop]
        delivery = confirmed_delivery_settlement(contract, day, day_rows[0], minute_rows)
        facts = _cash_day(day, day_rows[0], delivery=delivery is not None)
        carry = confirmed_zero_carry(contract, facts, day_rows[0], minute_rows)
        post_session = confirmed_post_session_report(contract, day, day_rows[0], minute_rows)
        for end, row in zip(ends, minute_rows, strict=True):
            _validate_minute_identity(end, day, row)
            _, _, _, close = _verified_minute_prices(row, facts, carry)
            _volume(row["volume"])
            _volume(row["open_interest"])
            finite(row["total_turnover"])
        _verify_dated_close(close, facts, day_rows[0], minute_rows, contract=contract, carry=carry, delivery=delivery,
                            post_session=post_session)
    return len(ends)


if __name__ == "__main__":
    api = Path(__file__).resolve().parents[2]
    core = api.parents[1] / "packages/quant-core"
    sys.path.insert(0, str(api))
    if core.exists():
        sys.path.insert(0, str(core))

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

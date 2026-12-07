from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_bundle_readback import verify_day
from app.backtest_center.plus_inputs import _cash_day, _verify_dated_close


@pytest.mark.parametrize("changes", [{"volume": 1}, {"total_turnover": 1}, {"open": 8221}])
def test_dated_close_divergence_is_only_valid_for_a_native_no_trade_carry(changes):
    raw = {"limit_up": 8826, "limit_down": 7518, "settlement": 8370, "prev_settlement": 8172,
           "close": 8172, "prev_close": 8222, "volume": 0, "total_turnover": 0}
    day = _cash_day(date(2026, 12, 2), raw)
    minute = {"open": 8222, "high": 8222, "low": 8222, "close": 8222, "volume": 0, "total_turnover": 0}
    _verify_dated_close(Decimal(8222), day, raw, [minute, minute])
    captured = replace(day, minute_close=Decimal(8222))
    assert (captured.last_close, captured.pre_settlement_close, captured.settlement) == (8172, 8222, 8370)
    with pytest.raises(BacktestError, match="PLUS_DAILY_MINUTE_CLOSE_MISMATCH"):
        _verify_dated_close(Decimal(8222), day, raw, [minute | changes, minute])


@pytest.mark.parametrize(
    ("second_time", "raw_day", "expected"),
    [(20261130090200, 0, 2), (20261130090100, 0, None), (20261130090200, 20261201, None)],
)
def test_native_day_index_needs_exact_minute_endpoints(tmp_path, second_time, raw_day, expected):
    h5py = pytest.importorskip("h5py")
    np = pytest.importorskip("numpy")
    root = tmp_path.resolve()
    for name in ("instruments.pk", "future_info.json", "yield_curve.h5"):
        (root / name).touch()
    np.save(root / "trading_dates.npy", [20261127, 20261130])
    with h5py.File(root / "futures.h5", "w") as daily:
        daily["FU2701"] = np.array(
            [(20261130000000, 3000, 2000, 2500, 2500, 2500)],
            dtype=[("datetime", "i8")] + [
                (name, "i8") for name in ("limit_up", "limit_down", "settlement", "prev_settlement", "close")
            ],
        )
    minute_root = root / "h5" / "future"
    minute_root.mkdir(parents=True)
    with h5py.File(minute_root / "FU2701.h5", "w") as minutes:
        minutes["index"] = np.array([(20261130, 0)], dtype=[("date", "i8"), ("line_no", "i8")])
        minutes["data"] = np.array(
            [(20261130090100, 0, 2500, 2500, 2500, 2500, 1, 10, 2500),
             (second_time, raw_day, 2500, 2500, 2500, 2500, 1, 10, 2500)],
            dtype=[(name, "i8") for name in (
                "datetime", "trading_date", "open", "high", "low", "close", "volume", "open_interest", "total_turnover",
            )],
        )
    ends = tuple(datetime.fromisoformat(f"2026-11-30T09:0{i}:00+08:00") for i in (1, 2))
    args = (root, "FU2701", date(2026, 11, 30), ends)
    if expected is None:
        with pytest.raises(BacktestError, match="PLUS_EXECUTION_MINUTE_COVERAGE_MISSING"):
            verify_day(*args)
    else:
        assert verify_day(*args) == expected
        with h5py.File(minute_root / "FU2701.h5", "r") as minutes:
            assert all(row["trading_date"] == 0 for row in minutes["data"])


def test_standalone_readback_loads_worktree_core(tmp_path):
    pytest.importorskip("h5py")
    from app.backtest_center import plus_bundle_readback

    script = Path(plus_bundle_readback.__file__).resolve()
    bootstrap = """
import runpy
import sys
from pathlib import Path

script, bundle = sys.argv[1:3]
source_core = str(Path(script).parents[4] / "packages/quant-core")

class PlusImportBoundary:
    def find_spec(self, name, path=None, target=None):
        if name == "guiyi_quant" and source_core not in sys.path:
            raise ModuleNotFoundError(name)

sys.meta_path.insert(0, PlusImportBoundary())
sys.argv = [script, bundle]
runpy.run_path(script, run_name="__main__")
"""
    request = {"day": "2026-12-03", "targets": {"JM2701": ["2026-12-03T09:01:00+08:00"]}}
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", bootstrap, str(script), str(tmp_path)],
        input=json.dumps(request), text=True, capture_output=True, check=True, timeout=30,
    )
    assert json.loads(result.stdout) == {"error": "PLUS_BASE_BUNDLE_INCOMPLETE"}

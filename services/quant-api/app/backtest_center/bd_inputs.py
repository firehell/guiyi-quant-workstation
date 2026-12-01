"""Physical-contract admission and historical execution costs for BD research."""

from datetime import date
from decimal import InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re

from guiyi_quant.bd_strategy import FORMULA_VERSION, PROFILE_ID, STRATEGY_ID

from .codec import digest
from .errors import BacktestError
from .plus_costs import SOURCE, DatedCosts, _read
from .plus_inputs import NativeConfig, finite

BD_COST_WINDOWS = {"RB2605": (date(2026, 1, 5), date(2026, 1, 30))}
TERMS_PATH = Path.home() / ".local/state/guiyi/backtest-center/inputs/BD-RB2605-reviewed-dated-parameters.json"
COST_PROFILE = "bd_rb2605_rqdata_202601_dated_terms_v1"
ROWS_DIGEST = "f7491a68c0149738caa2544037321e8e46a9ce080fa707fbf683ff3d4d48f44e"
SOURCE_ARTIFACT = "4e528e033fe328882717de64ad22621a85f45ef4ec4859bcfe941098e800cf35"
# The published Jan 28 exchange notice (SHFE No. 41) takes effect at Jan 30 settlement.
MARGIN_CHANGE = {date(2026, 1, 30): date(2026, 2, 2)}
EVIDENCE = (
    "https://www.ricequant.com/doc/rqdata/python/futures-mod.html",
    "https://www.shfe.com.cn/regulation/exchangerules/productrules/202512/t20251231_829962.html",
    "https://www.guoshengqh.com/jiaoyisuotongzhi/9163.html",
)


def native_config(raw: dict) -> NativeConfig:
    """Validate again in the isolated Plus Python, which does not import Pydantic."""
    try:
        contract = raw["contract"]
        warmup, start, end = (date.fromisoformat(raw[k]) for k in ("warmup_start", "start", "end"))
        capital = finite(raw["initial_capital"], positive=True)
        commission = finite(raw["commission_multiplier"])
        slip = raw["slippage_ticks"]
        sample = raw["sample_type"]
        if (
            not re.fullmatch(r"(?:RB|I)\d{2}(?:0[1-9]|1[0-2])", contract)
            or raw["product"] != contract[:-4].lower()
            or raw["strategy_id"] != STRATEGY_ID or raw["formula_version"] != FORMULA_VERSION
            or raw["profile_id"] != PROFILE_ID or raw["parameters"] != {}
            or raw["signal_frequency"] != "30m" or raw["execution_frequency"] != "1m"
            or raw["contract_selection"] != "physical" or raw["rollover_policy"] != "interrupt"
            or raw["benchmark"] != "cash" or sample not in ("historical", "experiment", "train", "oos")
            or not date(2000, 1, 1) <= warmup < start <= end or (end - warmup).days > 730
            or not 1 <= capital <= 1_000_000_000 or commission > 10
            or type(slip) is not int or not 0 <= slip <= 20
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise BacktestError("PLUS_NATIVE_CONFIG_NOT_ADMITTED") from None
    return NativeConfig(contract, warmup, start, end, capital, commission, slip, sample)


def dated_costs(contract: str, days, *, path: Path | None = None) -> DatedCosts:
    """Use the inspected physical window only, including its last settlement."""
    path = TERMS_PATH if path is None else path
    if contract not in BD_COST_WINDOWS or not path.is_absolute() or not path.is_file():
        raise BacktestError("PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE")
    try:
        data = _read(path)
        source = json.loads(data)
        rows = source["rows"]
        if (source["source"] != SOURCE or source["source_artifact_sha256"] != SOURCE_ARTIFACT
                or digest(rows) != ROWS_DIGEST):
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
        by_day = {date.fromisoformat(row["trading_date"]): row for row in rows}
        needed = tuple(days)
        first, last = BD_COST_WINDOWS[contract]
        if not needed or any(not first <= day <= last or day not in by_day for day in needed):
            raise BacktestError("PLUS_COST_PROFILE_COVERAGE_MISSING")
        effective = {day: nxt for day, nxt in MARGIN_CHANGE.items() if day in needed}
        settlement = {day: by_day[effective.get(day, day)] for day in needed}
    except BacktestError:
        raise
    except (OSError, KeyError, ValueError, TypeError):
        raise BacktestError("PLUS_COST_PROFILE_UNREADABLE") from None
    return DatedCosts(
        path, sha256(data).hexdigest(), ROWS_DIGEST, {day: by_day[day] for day in needed},
        settlement, contract, COST_PROFILE, EVIDENCE, effective,
    )

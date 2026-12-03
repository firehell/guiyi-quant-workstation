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

BD_COST_WINDOWS = {
    "RB2605": (date(2026, 1, 5), date(2026, 1, 30)),
    "UR2605": (date(2026, 1, 5), date(2026, 1, 30)),
}
TERMS_PATH = Path.home() / ".local/state/guiyi/backtest-center/inputs/BD-RB2605-reviewed-dated-parameters.json"
UR_TERMS_PATH = TERMS_PATH.with_name("BD-UR2605-CZCE-202601-reviewed-dated-parameters.json")
UR_COST_SOURCE = "czce.FutureDataClearParams"
UR_ROWS_DIGEST = "9b637eeac749252a35aeb4652757f82329f77167762acc400d5cf00571a2f565"
UR_SOURCE_ARTIFACT = "2d0be25b7ebc16f27094825da5658449e8118be63dbeaded452cfb24df571d34"
UR_COST_PROFILE = "bd_ur2605_czce_202601_dated_terms_v1"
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
            not re.fullmatch(r"(?:RB|I|UR)\d{2}(?:0[1-9]|1[0-2])", contract)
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
    if contract == "UR2605":
        default_path, profile, provider = UR_TERMS_PATH, UR_COST_PROFILE, UR_COST_SOURCE
        source_digest, rows_digest = UR_SOURCE_ARTIFACT, UR_ROWS_DIGEST
        changes = {}
    else:
        default_path, profile, provider = TERMS_PATH, COST_PROFILE, SOURCE
        source_digest, rows_digest = SOURCE_ARTIFACT, ROWS_DIGEST
        changes = MARGIN_CHANGE
    path = default_path if path is None else path
    if contract not in BD_COST_WINDOWS or not path.is_absolute() or not path.is_file():
        raise BacktestError("PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE")
    try:
        data = _read(path)
        source = json.loads(data)
        rows = source["rows"]
        if (source["source"] != provider or source["source_artifact_sha256"] != source_digest
                or digest(rows) != rows_digest):
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
        evidence = EVIDENCE
        if contract == "UR2605":
            documents = source["source_documents"]
            if digest(documents) != source_digest:
                raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
            evidence = tuple(doc["url"] for doc in documents)
        by_day = {date.fromisoformat(row["trading_date"]): row for row in rows}
        needed = tuple(days)
        first, last = BD_COST_WINDOWS[contract]
        if not needed or any(not first <= day <= last or day not in by_day for day in needed):
            raise BacktestError("PLUS_COST_PROFILE_COVERAGE_MISSING")
        effective = {day: nxt for day, nxt in changes.items() if day in needed}
        settlement = {day: by_day[effective.get(day, day)] for day in needed}
        intraday = {day: by_day[day] for day in needed}
        reference_dates = None
        if contract == "UR2605":
            # The clearing file is published after trading. Use the preceding exchange
            # close for the next session, and reject changes without a timed rule notice.
            chronological = sorted(by_day)
            predecessors = dict(zip(chronological[1:], chronological[:-1], strict=True))
            rate_fields = ("long_margin_ratio", "short_margin_ratio", "commission_type",
                           "open_commission", "close_commission", "close_commission_today")
            if any(day not in predecessors or any(by_day[predecessors[day]][key] != by_day[day][key]
                                                  for key in rate_fields) for day in needed):
                raise BacktestError("PLUS_COST_EFFECTIVE_TIME_UNVERIFIED")
            reference_dates = {day: predecessors[day] for day in needed}
            intraday = {day: by_day[previous] for day, previous in reference_dates.items()}
    except BacktestError:
        raise
    except (OSError, KeyError, ValueError, TypeError):
        raise BacktestError("PLUS_COST_PROFILE_UNREADABLE") from None
    return DatedCosts(
        path, sha256(data).hexdigest(), rows_digest, intraday,
        settlement, contract, profile, evidence, effective, source=provider, intraday_reference_dates=reference_dates,
    )

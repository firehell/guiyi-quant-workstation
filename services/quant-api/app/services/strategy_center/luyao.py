"""Read-only directory projection of the Luyao research profile."""

from collections import Counter
from importlib.resources import files
import json
import sqlite3

from app.backtest_center.errors import BacktestError

from app.backtest_center.luyao_intraday import FLOW_PROFILE_ID
from guiyi_quant.luyao_strategy import FORMULA_VERSION, PATTERN_VERSION, PROFILE_ID, STRATEGY_ID

from .reads import projection

SAMPLE_SOURCE = "原路遥研究 · 历史形态与分时样本"


def _pattern_samples():
    samples = []
    try:
        reports = json.loads(files(__package__).joinpath("luyao_samples.json").read_text(encoding="utf-8"))
        for report in reports:
            identity = tuple(report[key] for key in ("strategy", "formula_version", "profile_id", "pattern_version"))
            if identity != (STRATEGY_ID, FORMULA_VERSION, PROFILE_ID, PATTERN_VERSION):
                raise ValueError("SAMPLE_VERSION_MISMATCH")
            for segment in report["segments"]:
                setups = segment["setups"]
                if (Counter(row["trigger"] for row in setups) != segment["counts_by_trigger"]
                        or Counter(row["kind"] for row in setups) != segment["counts_by_pattern"]
                        or segment["source"]["frequency"] != "30m"):
                    raise ValueError("SAMPLE_SEGMENT_MISMATCH")
                samples.append({
                    **segment["source"], "since": report["since"], "through": report["through"],
                    "bars": segment["sample_bars"], "warmup_bars": segment["bars"] - segment["sample_bars"],
                    "setups": setups,
                })
        if not samples:
            raise ValueError("SAMPLES_EMPTY")
    except (KeyError, OSError, TypeError, ValueError):
        return projection(SAMPLE_SOURCE, "UNAVAILABLE", diagnostic="LUYAO_SAMPLES_UNAVAILABLE")
    return projection(SAMPLE_SOURCE, "RESEARCH_SAMPLE", samples=samples, formula_version=FORMULA_VERSION,
                      profile_id=PROFILE_ID, pattern_version=PATTERN_VERSION)


def _flow_sample():
    source = "归一分时反转研究探针"
    try:
        sample = json.loads(files(__package__).joinpath("luyao_flow_sample.json").read_text(encoding="utf-8"))
        if (sample["profile_id"] != FLOW_PROFILE_ID or sample["frequency"] != "1m"
                or sum(sample["counts_by_side"].values()) != sample["count"]
                or len(sample["examples"]) > sample["count"]):
            raise ValueError("FLOW_SAMPLE_MISMATCH")
        return projection(source, "RESEARCH_SAMPLE", sample=sample)
    except (KeyError, OSError, TypeError, ValueError):
        return projection(source, "UNAVAILABLE", diagnostic="LUYAO_FLOW_SAMPLE_UNAVAILABLE")


def evidence(archive_path=None):
    """Project independently archived 30m structure events and 1m research observations."""
    from app.backtest_center.luyao_research_evidence import recent_evidence
    from app.backtest_center.store import RunStore
    from app.backtest_center.worker import default_store_path

    try:
        studies = recent_evidence(RunStore.open_reader(archive_path or default_store_path()))
        archive = {"status": "AVAILABLE", "studies": studies}
    except (OSError, sqlite3.Error, BacktestError, KeyError, ValueError):
        archive = {"status": "UNAVAILABLE", "studies": []}
    return {**_pattern_samples(), "intraday_research": _flow_sample(), "blind_archive": archive}

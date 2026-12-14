"""Read-only directory projection of the Luyao research profile."""

from collections import Counter
from importlib.resources import files
import json
import sqlite3

from app.backtest_center.errors import BacktestError

from app.backtest_center import luyao_mechanical as mechanical
from app.backtest_center.luyao_intraday import FLOW_PROFILE_ID
from app.backtest_center.luyao_strategy import (
    CASH_RISK, FORMULA_VERSION, LECTURE_PROFILE_ID, MARGIN_BUDGET, PATTERN_VERSION, PIVOT_SPACE_CANDIDATE, PROFILE_ID, RISK_VERSION,
    STRATEGY_ID,
)

from .reads import projection, version

SOURCE = "路遥形态策略 · 研究规则"
SAMPLE_SOURCE = "MarketDataService · 历史 Canonical 主力分段回放"


MECHANICAL_SOURCE = "回测中心 · 路遥机械策略"


def mechanical_overview():
    return {
        "source": MECHANICAL_SOURCE,
        "capability": {"30m": ["jm"]},
        "input_requirements": [f"同一物理合约的已完成 30m 行情，预热 {mechanical.WARMUP_BARS} 根",
                               "主力映射、持仓量、合约乘数、保证金、费用与执行行情"],
        "allowed_uses": ["historical_research"],
        "result_owner": "回测中心",
        "references": [
            version("formula", mechanical.FORMULA_VERSION, MECHANICAL_SOURCE),
            version("profile", mechanical.PROFILE_ID, MECHANICAL_SOURCE),
            version("pattern_engine", PATTERN_VERSION, "Quant Core · 经典形态"),
            version("risk_policy", RISK_VERSION, SOURCE),
        ],
        "research_notes": [
            "研究方向来自已确认的锚点触及、突破或回踩。最近已确认对侧拐点须提供至少 2R 空间。",
            f"每品种保证金预算 {MARGIN_BUDGET:,.0f} 元，初始风险 {CASH_RISK:,.0f} 元，"
            "以合约最小变动价位取整，持仓期间固定 1R 止损和 2R 止盈。",
        ],
    }


def mechanical_evidence(path):
    from app.backtest_center.store import RunStore

    try:
        store = RunStore.open_reader(path)
    except FileNotFoundError:
        return projection(MECHANICAL_SOURCE, "NOT_PUBLISHED")
    run = store.list(strategy_id=mechanical.STRATEGY_ID, limit=1, offset=0)["latest_success"]
    if run is None:
        return projection(MECHANICAL_SOURCE, "NOT_PUBLISHED")
    return projection(MECHANICAL_SOURCE, "HISTORICAL_RESULT", run_id=run["run_id"],
                      source_as_of=run["updated_at"])


def overview():
    return {
        "source": SOURCE,
        "capability": {"30m": None},
        "input_requirements": ["同一物理合约及分段内已完成的 30 分钟 K 线", "带确认时间的形态事件"],
        "allowed_uses": ["historical_research"],
        "result_owner": "路遥形态研究",
        "references": [
            version("formula", FORMULA_VERSION, SOURCE), version("profile", PROFILE_ID, SOURCE),
            version("lecture_profile", LECTURE_PROFILE_ID, SOURCE),
            version("flow_profile", FLOW_PROFILE_ID, "归一分时反转研究探针"),
            version("pattern_engine", PATTERN_VERSION, "Quant Core · 经典形态"),
            version("risk_policy", RISK_VERSION, SOURCE),
            version("research_candidate", PIVOT_SPACE_CANDIDATE, "回测中心 · 双评盲标"),
        ],
        "research_notes": [
            "课程分为依据已知支撑压力线入场和无锚线的分时反转两条路线。形态回放只覆盖前者的 30 分钟已确认形态。",
            "观察 W 底、M 顶、头肩顶底、矩形盘整与收敛三角的边界突破或回踩，另记趋势线事件。矩形是研究中对盘整的近似。",
            f"商品期货研究配置每品种使用 {MARGIN_BUDGET:,.0f} 元保证金预算，初始风险 {CASH_RISK:,.0f} 元。"
            "浮盈达一倍初始风险时进入保本保护，达两倍时复核止盈。",
            "讲师在录像中说，单笔止损由 2.2 万元调整至 2.4 万元后，仍沿用 4.4 万元作为主动止盈参考。"
            "本研究固定采用 2.4 万元初始风险，按 2R 计算，止盈复核起点为 4.8 万元。",
            "盲标研究候选：以已确认的最近对侧拐点复核剩余空间。小于 2R 时提示放弃，达到 2R 后仍须独立判断入场。"
            "2024 年两组分别有 4/4 和 6/6 个适用窗口与双评放弃一致。12 例全为放弃，开仓识别及该提示的增量价值待验。",
            "新增入场复验覆盖 6 个自然窗口及 9 个机会窗口，双评共同开仓为零。持仓管理、净收益、回撤与滚动收益验证均缺少真实研究样本。",
            "研究入场须另有当时可知的方向、形态失效位、最近阻挡与合约资料。",
            "无锚线的分时反转需综合绝对价格区位、分时反转、放量、持仓量变化与情绪，课程未给出统一量化阈值。",
            "左侧预判、盘口强弱和人工择优止盈含主观判断，须结合原始案例复核。",
        ],
    }


def research_only():
    return projection(SOURCE, "RESEARCH_ONLY")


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

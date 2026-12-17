"""Read-only projection of the fused strategy and the separate, versioned ablation study."""

import json
from hashlib import sha256
from pathlib import Path

from .catalog import BD_LUYAO
from .reads import projection, version

SOURCE = "回测中心 · BD 路遥趋势研究"
ARCHIVE = Path(__file__).with_name("bd_luyao_results.json")
ARCHIVE_SHA256 = "419008f7bd3356bb7227c71536c8e2a4f62abeb4fe55f0474e90de364b489641"


def overview():
    from app.backtest_center.native_strategy import FUSION_PRODUCTS, strategy_for
    from guiyi_quant import bd_luyao
    from guiyi_quant.luyao_strategy import PATTERN_VERSION

    return {
        "source": SOURCE, "capability": {"30m": FUSION_PRODUCTS},
        "allowed_uses": ["historical_research"], "result_owner": "回测中心",
        "input_requirements": [f"每个实月预热至少 {bd_luyao.WARMUP_BARS} 根 30 分钟完成线",
                               "实月 1 分钟执行", "逐日主力、手续费、保证金与委托限制"],
        "references": [
            version("formula", bd_luyao.FORMULA_VERSION, SOURCE),
            version("decision_policy", strategy_for(BD_LUYAO).decision_policy, SOURCE),
            version("profile", bd_luyao.PROFILE_ID, SOURCE),
            version("risk_policy", bd_luyao.RISK_VERSION, SOURCE),
            version("position_policy", bd_luyao.POSITION_VERSION, SOURCE),
            version("pattern_engine", PATTERN_VERSION, "Quant Core · 经典形态"),
        ],
        "research_notes": [
            "30 分钟 BD 穿带或突破时，要求最近仍有效的同向路遥锚线。记录前方阻挡，不强制 2R 空间。",
            "初始止损设在锚线外一跳。每品种独立 100 万元，双仓合计风险预算为开仓前权益的 1%，保证金上限为当前权益的 20%。",
            "核心仓扣费后盈利且 BD 顺向翻色才加机动仓，机动仓最多为核心仓的一半。",
            "按核心仓实际开仓均价到初始止损的距离固定 1R。达到 1R 将保护价移至开仓均价，手续费和滑点仍可能导致亏损。",
            "2R 前机动仓按 BD 过热或背离减仓，可按原规则回补。达到 2R 退出机动仓且不再加仓，核心仓继续跟踪 BD。",
            "完成的分钟线触发风控，后继合规分钟执行。换月先平旧仓，再等新信号。每边 1 跳为主，2 跳为压力测试。",
        ],
    }


def research_only():
    return projection(SOURCE, "RESEARCH_ONLY", authorization={"auto_order": False})


def _linked(row, study, run):
    from app.backtest_center.native_strategy import FUSION_STUDIES
    from guiyi_quant.bd_luyao import FORMULA_VERSION

    if (row["status"] != "COMPLETE" or not run or run["status"] != "SUCCEEDED"
            or not row.get("result_digest") or run["result_digest"] != row["result_digest"]):
        return False
    config, snapshot = run["config"], run["snapshot"] or {}
    return (
        config["strategy_id"] == BD_LUYAO and config["sample_type"] == "experiment"
        and config["formula_version"] == FORMULA_VERSION
        and FUSION_STUDIES.get(config["profile_id"]) == (row["stage"], row["direction"])
        and snapshot.get("fusion_stage") == row["stage"] and snapshot.get("direction") == row["direction"]
        and config["product"] == row["product"] and config["slippage_ticks"] == row["slippage_ticks"]
        and config["start"] == study["start"] and config["end"] == study["end"]
    )


def evidence(path):
    from app.backtest_center.store import RunStore

    try:
        store = RunStore.open_reader(path)
    except FileNotFoundError:
        store = None
    latest = (store.list(strategy_id=BD_LUYAO, sample_type="historical", limit=1, offset=0)["latest_success"]
              if store else None)
    try:
        raw = ARCHIVE.read_bytes()
        if sha256(raw).hexdigest() != ARCHIVE_SHA256:
            return projection(SOURCE, "UNAVAILABLE", diagnostic="BD_LUYAO_ARCHIVE_CHANGED")
        study = json.loads(raw)
    except FileNotFoundError:
        study = None
    if study is not None:
        if study["study"] != "bd_luyao_v1":
            return projection(SOURCE, "UNAVAILABLE", diagnostic="BD_LUYAO_STUDY_MISMATCH")
        for row in study["items"]:
            run = store.get(row["run_id"]) if store and row.get("run_id") else None
            row["linked"] = _linked(row, study, run)
    return projection(SOURCE, "HISTORICAL_RESULT" if latest or study else "NOT_PUBLISHED",
                      run_id=latest["run_id"] if latest else None, study=study,
                      source_as_of=latest["updated_at"] if latest else None)

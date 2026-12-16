"""Read-only projection of audited, independent V5 Backtest Center accounts."""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from .reads import projection, version

SOURCE = "回测中心 · 苏冰 V5 历史研究"
STUDY = "subing-v5-universe-v1"
POLICY = "subing15_V5"
ARCHIVE = Path(__file__).with_name("subing_v5_results.json")
ARCHIVE_SHA256 = "b0ff8a4b8f860ad1ebf29c4eb9108471740f1fbe1dcac391ff02e4ff00401877"


def overview():
    return {
        "source": SOURCE, "capability": {"15m": None},
        "allowed_uses": ["historical_research"], "result_owner": "回测中心",
        "input_requirements": ["15 分钟完成线", "30 和 60 分钟背景", "实月 1 分钟执行"],
        "research_notes": [
            "多空沿用苏冰 V2。此前已确认的 30 和 60 分钟趋势至少一个同向，另一个不得反向。",
            "多头不加条件。空头要求同一实月在决策前已确认的最近一根牛哇 60 分钟趋势为蓝色。不等待后续恢复。",
            "沿用原版保护、减仓、连亏暂停和退出。每次开仓为当日最小开仓量的 4 倍。",
            "信号完成 2 秒后，在首个符合条件的分钟回调提交，下一分钟开盘撮合。换月用旧实月平旧仓。",
        ],
        "backtest": {"primary_slippage_ticks": 1, "stress_slippage_ticks": 2, "per_side": True,
                     "initial_capital": "1000000", "commission": "dated", "execution_frequency": "1m",
                     "shared_capital": False},
        "references": [version("decision_policy", POLICY, SOURCE), version("study", STUDY, SOURCE)],
    }


def runtime():
    return projection(SOURCE, "RESEARCH_ONLY", authorization={"auto_order": False})


def bindings():
    return projection(SOURCE, "RESEARCH_ONLY")


def evidence():
    # Exported by subing_v5_report --revision --strategy-export after Run and settlement checks.
    try:
        raw = ARCHIVE.read_bytes()
    except OSError:
        return projection(SOURCE, "UNAVAILABLE", diagnostic="V5_ARCHIVE_UNAVAILABLE")
    if sha256(raw).hexdigest() != ARCHIVE_SHA256:
        return projection(SOURCE, "UNAVAILABLE", diagnostic="V5_ARCHIVE_CHANGED")
    archive = json.loads(raw)
    if (archive["study"], archive["decision_policy"]) != (STUDY, POLICY):
        return projection(SOURCE, "UNAVAILABLE", diagnostic="V5_STUDY_MISMATCH")
    archive["items"].sort(key=lambda row: (
        row["status"] != "COMPLETE", row["start"], row["end"],
        -Decimal(row["primary"]["net_pnl"]) if row["status"] == "COMPLETE" else Decimal(0), row["product"],
    ))
    return projection(SOURCE, "HISTORICAL_RESULT", archive_sha256=ARCHIVE_SHA256, **archive)

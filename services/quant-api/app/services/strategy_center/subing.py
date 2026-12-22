"""Read-only directory view of the shared SuBing Paper account."""
import re

from guiyi_quant.subing_one_lot import EXPANDED_PORTFOLIO_PRODUCTS, portfolio_policy

from app.research_center.subing_jm_atr import research_focus

from .reads import projection, version

SOURCE = "模拟交易中心 · 苏冰共享 Paper"
_STATUS = {
    "RUNNING": "AVAILABLE",
    "SESSION_BREAK": "WAITING_SESSION",
    "SESSION_COMPLETE": "WAITING_SESSION",
    "SESSION_CLOSED": "WAITING_SESSION",
    "NOT_STARTED": "NOT_REGISTERED",
    "STALE_OR_STOPPED": "STALE",
    "SCOPE_HANDOFF_PENDING": "BLOCKED",
    "BLOCKED": "BLOCKED",
    "INTERRUPTED": "BLOCKED",
    "WARMING_UP": "WAITING",
    "WAITING_MARKET_METADATA": "WAITING",
    "WAITING_OBSERVATIONS": "WAITING",
    "WAITING_EXECUTION_FACTS": "WAITING",
}


def overview():
    policy = portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS)
    return {
        "source": SOURCE,
        "research_focus": research_focus(),
        "capability": {period: policy["products"] for period in ("1m", "30m", "60m")},
        "allowed_uses": ["paper"], "result_owner": "模拟交易中心", "policy": policy,
        "input_requirements": ["30 和 60 分钟完成线", "实月 1 分钟完成线", "当日执行事实"],
        "research_notes": [
            "同一时刻先更新 60 分钟和 30 分钟背景，再处理 1 分钟观察。启动前行情只用于预热。",
            "100 万元共享初始资金。先处理退出，再按固定品种顺序分配开仓风险，每品种最多一手。",
            "单笔风险预算 5000 元，组合日亏预算 20000 元，保证金上限 70%。",
            "意图和执行条件都已知后，按下一根合规实月分钟线的收盘价加不利 1 跳模拟成交。",
        ],
        "references": [version("account_policy", policy["version"], SOURCE)],
    }


def project(snapshot, resource):
    """Use one committed account snapshot for identity, heartbeat and displayed facts."""
    raw = snapshot["status"]
    status = _STATUS.get(raw, "UNVERIFIED")
    facts = dict(
        source_as_of=snapshot.get("worker_at"), domain_status=raw,
        heartbeat_status=snapshot.get("worker_status"), heartbeat_at=snapshot.get("worker_at"),
        diagnostics={"missing_observations": snapshot.get("missing_observations", [])},
    )
    if snapshot.get("auto_order") is not False:
        return projection(SOURCE, "UNVERIFIED", diagnostic="PORTFOLIO_AUTHORIZATION_UNVERIFIED", **facts)
    facts["authorization"] = {"auto_order": False}
    code = snapshot.get("worker_code")
    diagnostic = code if isinstance(code, str) and re.fullmatch(r"PORTFOLIO_[A-Z0-9_]{1,128}", code) else None
    run_id = snapshot.get("run_id")
    if raw in ("SCOPE_HANDOFF_PENDING", "NOT_STARTED") or run_id is None:
        if status == "AVAILABLE":
            return projection(SOURCE, "UNVERIFIED", diagnostic="PORTFOLIO_IDENTITY_MISMATCH", **facts)
        return projection(SOURCE, status, diagnostic=diagnostic, **facts)

    account = snapshot["account"]
    policy = portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS)
    sequence = snapshot.get("sequence")
    if (account.get("policy") != policy or not isinstance(run_id, str) or not run_id.strip()
            or type(sequence) is not int or sequence < 0):
        return projection(SOURCE, "UNVERIFIED", diagnostic="PORTFOLIO_IDENTITY_MISMATCH", **facts)
    facts.update(run_id=run_id, sequence=sequence,
                 trading_day=snapshot.get("trading_day"), watermark=snapshot.get("observed_at"),
                 account_policy=policy["version"])
    if resource == "bindings":
        facts["products"] = policy["products"]
    elif status in ("AVAILABLE", "WAITING_SESSION"):
        simulation = snapshot["simulation"]
        facts["paper"] = {
            "equity": account.get("equity"), "day_net": snapshot.get("day_net"),
            "position_count": len(simulation["positions"]), "pending_count": len(simulation["intents"]),
            "last_fill": next(iter(simulation["fills"]), None),
        }
    return projection(SOURCE, status, diagnostic=diagnostic, **facts)

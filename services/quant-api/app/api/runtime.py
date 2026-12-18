"""Runtime 运维只读 API。

暴露分层健康检查端点，聚合 DB/Redis 真实探测与 Market Runtime 公开状态。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.strategy_center import router as strategy_center_router
from app.db.session import get_db
from app.schemas.runtime import RuntimeHealthOut
from app.services.runtime_health import build_runtime_health

router = APIRouter()


@router.get("/api/runtime/health", response_model=RuntimeHealthOut, tags=["runtime"])
def runtime_health(session: Session = Depends(get_db)) -> dict:
    """返回 Runtime 分层健康快照（只读，不触发写操作或通知）。"""
    return build_runtime_health(session)


router.include_router(strategy_center_router)


@router.get("/api/runtime/contract-preparation", tags=["runtime"])
def contract_preparation(session: Session = Depends(get_db)) -> dict:
    """Only the current bounded Live snapshot; no planner, provider or ledger scans."""
    health = build_runtime_health(session, preparation_details=True)
    live = health["components"]["live_market"]
    preparation = live.get("contract_preparation") or {}
    return {"readonly": True, "as_of": live.get("last_heartbeat_at"),
            "operational_count": live.get("operational_count", 0), "current": preparation.get("current"),
            "rows": preparation.get("rows", []), "waiting": preparation.get("authority_waiting", []),
            "waiting_truncated": preparation.get("authority_waiting_truncated", False),
            "error": live.get("error_type") or preparation.get("error")}

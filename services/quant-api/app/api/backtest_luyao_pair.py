"""Paired trigger-bar and daily-close judgments in the Backtest Center."""

from fastapi import APIRouter

from app.api.backtest_luyao_blind import Store, StudyId, _call
from app.backtest_center.luyao_pair import listing, read

router = APIRouter(prefix="/api/v1/backtests/luyao-pair", tags=["backtest-center"])


@router.get("")
def studies(store: Store):
    return _call(listing, store)


@router.get("/{study_id}")
def study(study_id: StudyId, store: Store):
    return _call(read, store, study_id)

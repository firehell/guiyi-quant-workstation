"""Prefix, sealed reviews and reveal in the Backtest Center."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request

from app.api.backtest_center import get_read_store
from app.backtest_center.errors import BacktestError
from app.backtest_center.luyao_blind import (
    Reviewer, list_studies, read_study,
)
from app.backtest_center.luyao_management import reviewer_history
from app.backtest_center.store import RunStore
from app.backtest_center.worker import default_store_path

router = APIRouter(prefix="/api/v1/backtests/luyao-blind", tags=["backtest-center"])
StudyId = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]


def get_blind_store(request: Request):
    if request.method in ("GET", "HEAD"):
        if getattr(request.app.state, "develop_readonly", False):
            # Sealed annotations live in the local Backtest Center, including for the develop viewer.
            return _call(RunStore.open_reader, default_store_path())
        return get_read_store(request)
    raise HTTPException(405, detail={"code": "STRATEGY_RETIRED"})


Store = Annotated[RunStore, Depends(get_blind_store)]


def _call(function, *args):
    try:
        return function(*args)
    except BacktestError as exc:
        status = 404 if exc.code == "BLIND_STUDY_NOT_FOUND" else 409
        raise HTTPException(status, detail={"code": exc.code}) from None
    except (sqlite3.Error, OSError):
        raise HTTPException(503, detail={"code": "BLIND_STORE_OR_SOURCE_UNAVAILABLE"}) from None


@router.get("")
def studies(store: Store, offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 50):
    return _call(list_studies, store, offset, limit)


@router.get("/{study_id}")
def study(study_id: StudyId, store: Store):
    return _call(read_study, store, study_id)


@router.get("/{study_id}/management/{case_id}/{reviewer}")
def resume(study_id: StudyId, case_id: Annotated[str, Path(pattern=r"^W[0-9]{2}$")], reviewer: Reviewer, store: Store):
    return _call(reviewer_history, store, study_id, case_id, reviewer)

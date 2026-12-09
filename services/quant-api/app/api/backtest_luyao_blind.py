"""Prefix, sealed reviews and reveal in the Backtest Center."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request

from app.api.backtest_center import Writes, get_read_store
from app.backtest_center.errors import BacktestError
from app.backtest_center.luyao_blind import (
    CreateStudy, ReviewSheet, Reviewer, create_study, list_studies, lock_review, read_study, reveal_study,
)
from app.backtest_center.luyao_management import ManagementDecision, lock_management, reviewer_history
from app.backtest_center.store import RunStore
from app.backtest_center.worker import Settings, default_store_path

router = APIRouter(prefix="/api/v1/backtests/luyao-blind", tags=["backtest-center"])
StudyId = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]


def get_blind_store(request: Request):
    if request.method in ("GET", "HEAD"):
        if getattr(request.app.state, "develop_readonly", False):
            # Sealed annotations live in the local Backtest Center, including for the develop viewer.
            return _call(RunStore.open_reader, default_store_path())
        return get_read_store(request)
    if getattr(request.app.state, "develop_readonly", False):
        raise HTTPException(405, detail={"code": "DEVELOP_READ_ONLY"})
    attached = getattr(request.app.state, "backtest_store", None)
    if attached is not None:
        return attached
    # Blind annotations share the official database but do not claim account backtest jobs.
    return RunStore(Settings.local().path)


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


@router.post("", status_code=201, dependencies=Writes)
def create(body: CreateStudy, store: Store):
    return _call(create_study, store, body)


@router.post("/sampling/entry-v1", status_code=201, dependencies=Writes)
def sample_entries(store: Store):
    from app.backtest_center.luyao_enrollment import create_sampled_study
    return _call(create_sampled_study, store)


@router.get("/{study_id}")
def study(study_id: StudyId, store: Store):
    return _call(read_study, store, study_id)


@router.post("/{study_id}/labels/{reviewer}", dependencies=Writes)
def submit(study_id: StudyId, reviewer: Reviewer, body: ReviewSheet, store: Store):
    return _call(lock_review, store, study_id, reviewer, body)


@router.post("/{study_id}/reveal", dependencies=Writes)
def reveal(study_id: StudyId, store: Store):
    return _call(reveal_study, store, study_id)


@router.post("/{study_id}/management/{case_id}/{reviewer}", dependencies=Writes)
def manage(study_id: StudyId, case_id: Annotated[str, Path(pattern=r"^W[0-9]{2}$")], reviewer: Reviewer,
           body: ManagementDecision, store: Store):
    return _call(lock_management, store, study_id, case_id, reviewer, body)


@router.get("/{study_id}/management/{case_id}/{reviewer}")
def resume(study_id: StudyId, case_id: Annotated[str, Path(pattern=r"^W[0-9]{2}$")], reviewer: Reviewer, store: Store):
    return _call(reviewer_history, store, study_id, case_id, reviewer)

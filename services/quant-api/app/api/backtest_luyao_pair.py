"""Paired trigger-bar and daily-close judgments in the Backtest Center."""

from typing import Literal

from fastapi import APIRouter

from app.api.backtest_center import Writes
from app.api.backtest_luyao_blind import Store, StudyId, _call
from app.backtest_center.luyao_blind import Reviewer
from app.backtest_center.luyao_pair import (
    PairSheet,
    Stage,
    create,
    listing,
    lock,
    open_close,
    read,
)

router = APIRouter(prefix="/api/v1/backtests/luyao-pair", tags=["backtest-center"])


@router.get("")
def studies(store: Store):
    return _call(listing, store)


@router.post("", status_code=201, dependencies=Writes)
def sample(store: Store, design: Literal["paired", "anchor_pressure"] = "paired"):
    return _call(create, store, design)


@router.get("/{study_id}")
def study(study_id: StudyId, store: Store):
    return _call(read, store, study_id)


@router.post("/{study_id}/close", dependencies=Writes)
def resume_close(study_id: StudyId, store: Store):
    return _call(open_close, store, study_id)


@router.post("/{study_id}/labels/{stage}/{reviewer}", dependencies=Writes)
def submit(
    study_id: StudyId, stage: Stage, reviewer: Reviewer, body: PairSheet, store: Store
):
    return _call(lock, store, study_id, stage, reviewer, body)

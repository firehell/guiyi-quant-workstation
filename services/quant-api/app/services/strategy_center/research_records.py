"""Read registered Shadow evidence and human review records."""

from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, model_validator

from app.private_settings import read_private_settings_content
from app.runtime_handover import runtime_directory

Key = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")]
Experiment = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_id: Key
    strategy_id: Key
    experiment_id: Experiment
    member_id: Key
    reviewed_at: AwareDatetime
    reviewer: Label
    decision: Literal["CONTINUE_RESEARCH", "REJECTED", "APPROVAL_RECORDED"]
    reason: Reason


class ShadowEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy_id: Key
    evidence_id: Key
    run_id: Key
    formula_version: Key
    profile_id: Key
    source: Label
    source_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    since: date
    through: date
    recorded_at: AwareDatetime
    outcome: Literal["OBSERVED", "INSUFFICIENT", "INTERRUPTED"]
    note: Reason

    @model_validator(mode="after")
    def validate_window(self):
        if self.since > self.through:
            raise ValueError("INVALID_SHADOW_WINDOW")
        return self


class ResearchRecords(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviews: list[Review]
    shadow: list[ShadowEvidence]


def read_records(strategy_id: str) -> dict:
    path = runtime_directory() / "strategy-research-records.json"
    if not path.exists() and not path.is_symlink():
        return {"reviews": [], "shadow": []}
    try:
        records = ResearchRecords.model_validate_json(read_private_settings_content(path))
        if len({record.review_id for record in records.reviews}) != len(records.reviews):
            raise ValueError("REVIEW_ID_CONFLICT")
        if len({record.evidence_id for record in records.shadow}) != len(records.shadow):
            raise ValueError("EVIDENCE_ID_CONFLICT")
        if any(not record.member_id.startswith(record.experiment_id + ":") for record in records.reviews):
            raise ValueError("REVIEW_MEMBER_CONFLICT")
    except (OSError, ValueError):
        raise ValueError("STRATEGY_RESEARCH_RECORDS_UNAVAILABLE") from None
    return {
        "reviews": sorted((row for row in records.reviews if row.strategy_id == strategy_id),
                          key=lambda row: (row.reviewed_at, row.review_id), reverse=True),
        "shadow": sorted((row for row in records.shadow if row.strategy_id == strategy_id),
                         key=lambda row: (row.recorded_at, row.evidence_id), reverse=True),
    }

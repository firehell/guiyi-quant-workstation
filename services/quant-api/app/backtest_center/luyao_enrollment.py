"""Current entry-sampling enrollment over the archived interpretation protocol."""

import json

from .codec import digest, encode
from .errors import BacktestError
from .luyao_sampling import COHORTS, select_windows, selection_audit, read_sampling_audit
from .native_products import backtest_product_retired

DESIGN = "luyao_entry_2024h2_2025h1_v3"
PREVIOUS_DESIGN = "luyao_entry_2024h2_2025h1_v2"


def store_enrollment_audit(db, study, audit, *, expected_prefix):
    windows = [
        {key: value for key, value in window.items() if key != "_visible_since"}
        for window in json.loads(study["windows"])
    ]
    if (
        study["request_key"] != DESIGN or audit["design"] != DESIGN
        or study["prefix_digest"] != expected_prefix or audit["windows_digest"] != digest(windows)
    ):
        raise BacktestError("BLIND_SAMPLING_AUDIT_WINDOW_MISMATCH")
    record = {**audit, "prefix_digest": expected_prefix}
    existing = read_sampling_audit(db, study["study_id"])
    if existing is not None:
        if existing != record:
            raise BacktestError("BLIND_SAMPLING_AUDIT_CONFLICT")
        return
    db.execute("""CREATE TABLE IF NOT EXISTS bt_luyao_sampling_audit (
        study_id TEXT PRIMARY KEY REFERENCES bt_luyao_blind(study_id),
        payload TEXT NOT NULL, payload_digest TEXT NOT NULL)""")
    db.execute(
        "INSERT INTO bt_luyao_sampling_audit VALUES (?,?,?)",
        (study["study_id"], encode(record), digest(record)),
    )


def create_sampled_study(store):
    from .luyao_blind import CreateStudy, _exists, _study, _view, create_study

    with store.connection() as db:
        row = (
            db.execute("SELECT study_id FROM bt_luyao_blind WHERE request_key=?", (DESIGN,)).fetchone()
            if _exists(db) else None
        )
        if row:
            return _view(db, _study(db, row[0]))
    windows, counts = select_windows(store)
    if any(sum(count["selected"] for count in counts if count["cohort"] == group) < 3 for group in COHORTS):
        raise BacktestError("BLIND_SAMPLING_GROUP_COVERAGE_INSUFFICIENT")
    audit = selection_audit(windows, counts, provenance="AT_ENROLLMENT")
    audit["design"] = DESIGN
    for screen in audit["screens"]:
        screen["products"] = [product for product in screen["products"] if not backtest_product_retired(product)]
    return create_study(
        store, CreateStudy(request_key=DESIGN, windows=windows, review_mode="ENTRY_MANAGEMENT"),
        sampling_audit=audit,
    )

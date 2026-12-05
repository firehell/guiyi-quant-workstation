"""Commit management observations at the cutoff reference before revealing the next bar."""

from datetime import UTC, datetime
import json
from typing import Literal

from pydantic import Field

from .codec import digest, encode
from .errors import BacktestError
from .luyao_blind import BlindInput, _checked_json, _study, _view


class ManagementDecision(BlindInput):
    step: int = Field(ge=0, strict=True)
    action: Literal["HOLD", "PROTECT", "EXIT"]
    reason: str = Field(min_length=1, max_length=500)


def _snapshot(db, study_id):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='bt_luyao_management'").fetchone():
        return None
    return db.execute("SELECT * FROM bt_luyao_management WHERE study_id=?", (study_id,)).fetchone()


def start_management(db, study_id, result, labels):
    by_case = {r: {l["case_id"]: l for l in rows} for r, rows in labels.items()}
    eligible = []
    for case in result["cases"]:
        key = case["case_id"]
        a, b = by_case["A"][key], by_case["B"][key]
        if a["take"] and b["take"] and a["direction"] == b["direction"] and case["status"] == "SCORED" and case["future_bars"]:
            eligible.append(key)
    if not eligible:
        return False
    db.execute("""CREATE TABLE IF NOT EXISTS bt_luyao_management (
        study_id TEXT PRIMARY KEY REFERENCES bt_luyao_blind(study_id),
        result TEXT NOT NULL, result_digest TEXT NOT NULL, cases TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS bt_luyao_management_steps (
        study_id TEXT NOT NULL REFERENCES bt_luyao_management(study_id), case_id TEXT NOT NULL,
        step INTEGER NOT NULL, reviewer TEXT NOT NULL, action TEXT NOT NULL, reason TEXT NOT NULL,
        locked_at TEXT NOT NULL, PRIMARY KEY(study_id,case_id,step,reviewer))""")
    existing = _snapshot(db, study_id)
    if existing and existing["result_digest"] != digest(result):
        raise BacktestError("BLIND_REVEAL_CONFLICT")
    if not existing:
        db.execute("INSERT INTO bt_luyao_management VALUES (?,?,?,?)",
                   (study_id, encode(result), digest(result), encode(eligible)))
    return True


def _progress(bars, decisions, history):
    active = {"A", "B"}
    step = 0
    for step in range(len(bars)):
        at_step = {r["reviewer"]: r for r in decisions if r["step"] == step}
        if not active.issubset(at_step):
            break
        active -= {r for r in active if at_step[r]["action"] == "EXIT"}
        if not active:
            break
    else:
        step = len(bars)
    # Even a completed first case cannot disclose clocks or the sealed outcome of another case.
    return dict(step=step, active=sorted(active), complete=not active or step == len(bars),
                visible_bars=[{k:v for k,v in bar.items() if k != "at"} for bar in bars[:step]],
                locked=sorted(r["reviewer"] for r in decisions if r["step"] == step),
                decisions=decisions if history else None)


def management_view(db, study_id, *, history, detail=True):
    row = _snapshot(db, study_id)
    if not row:
        return None
    if not detail:
        return {}
    result = _checked_json(row["result"], row["result_digest"])
    eligible = set(json.loads(row["cases"]))
    rows = [dict(r) for r in db.execute("""SELECT case_id,step,reviewer,action,reason,locked_at
        FROM bt_luyao_management_steps WHERE study_id=? ORDER BY case_id,step,reviewer""", (study_id,))]
    study = _study(db, study_id)
    prefixes = {p["case_id"]: p for p in _checked_json(study["prefixes"], study["prefix_digest"])}
    sheet = db.execute("SELECT labels,label_digest FROM bt_luyao_blind_reviews WHERE study_id=? AND reviewer='A'",
                       (study_id,)).fetchone()
    sides = {l["case_id"]: l["direction"] for l in _checked_json(sheet["labels"], sheet["label_digest"])}
    states = {}
    for case in result["cases"]:
        key = case["case_id"]
        if key in eligible:
            progress = _progress(case["future_bars"], [r for r in rows if r["case_id"] == key], history)
            states[key] = {**progress, "direction": sides[key], "reference_price": prefixes[key]["current"]}
    return states


def reviewer_history(store, study_id, case_id, reviewer):
    with store.connection() as db:
        state = management_view(db, study_id, history=False)
        if not state or case_id not in state:
            raise BacktestError("BLIND_MANAGEMENT_CASE_UNAVAILABLE")
        case = state[case_id]
        # An irrevocable vote at the current step remains opaque until the joint step closes.
        released = case["step"] + int(case["complete"])
        rows = [dict(r) for r in db.execute("""SELECT step,reviewer,action,reason,locked_at
            FROM bt_luyao_management_steps WHERE study_id=? AND case_id=? AND reviewer=? AND step<? ORDER BY step""",
            (study_id, case_id, reviewer, released))]
        return {"reviewer": reviewer, "decisions": rows, "protected": any(r["action"] == "PROTECT" for r in rows)}


def lock_management(store, study_id, case_id, reviewer, body):
    with store.connection(write=True) as db:
        study = _study(db, study_id)
        state = management_view(db, study_id, history=False)
        if not state or case_id not in state:
            raise BacktestError("BLIND_MANAGEMENT_CASE_UNAVAILABLE")
        prior = db.execute("""SELECT action,reason FROM bt_luyao_management_steps
            WHERE study_id=? AND case_id=? AND step=? AND reviewer=?""", (study_id, case_id, body.step, reviewer)).fetchone()
        if prior:
            if (prior["action"], prior["reason"]) != (body.action, body.reason):
                raise BacktestError("BLIND_MANAGEMENT_LOCKED")
            return _view(db, study)
        case = state[case_id]
        if study["result"] or case["complete"] or case["step"] != body.step or reviewer not in case["active"]:
            raise BacktestError("BLIND_MANAGEMENT_STEP_MISMATCH")
        db.execute("INSERT INTO bt_luyao_management_steps VALUES (?,?,?,?,?,?,?)",
                   (study_id, case_id, body.step, reviewer, body.action, body.reason, datetime.now(UTC).isoformat()))
        if all(c["complete"] for c in management_view(db, study_id, history=False).values()):
            frozen = _snapshot(db, study_id)
            db.execute("""UPDATE bt_luyao_blind SET result=?,result_digest=?,revealed_at=? WHERE study_id=?""",
                       (frozen["result"], frozen["result_digest"], datetime.now(UTC).isoformat(), study_id))
        return _view(db, _study(db, study_id))

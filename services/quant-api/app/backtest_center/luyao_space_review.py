"""Publish counterfactual first-touch evidence alongside an immutable native Run."""

import json
import os
from pathlib import Path
import re
import subprocess

from .codec import digest, encode
from .errors import BacktestError
from .plus_bundle_access import bundle_access
from .worker import Settings

_TABLE = """CREATE TABLE IF NOT EXISTS bt_luyao_space_review (
    run_id TEXT PRIMARY KEY REFERENCES bt_runs(run_id), source_digest TEXT NOT NULL,
    review_digest TEXT NOT NULL, payload TEXT NOT NULL)"""
_ENTRY = Path(__file__).with_name("luyao_veto_replay.py")


def read_review(store, run_id):
    with store.connection() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bt_luyao_space_review'").fetchone():
            row = db.execute(
                """SELECT v.*, r.result_digest FROM bt_luyao_space_review v
                   JOIN bt_runs r ON r.run_id=v.run_id WHERE v.run_id=? AND r.status='SUCCEEDED'""",
                (run_id,),
            ).fetchone()
            if row:
                result = json.loads(row["payload"])
                if (row["source_digest"] != row["result_digest"] or
                        result.get("source_result_digest") != row["result_digest"] or
                        digest(result) != row["review_digest"]):
                    raise BacktestError("LUYAO_SPACE_REVIEW_DIGEST_MISMATCH")
                return {**result, "review_digest": row["review_digest"]}
    raise BacktestError("LUYAO_SPACE_REVIEW_NOT_FOUND")


def run_review(store, run_id):
    try:
        return read_review(store, run_id)
    except BacktestError as exc:
        if exc.code != "LUYAO_SPACE_REVIEW_NOT_FOUND":
            raise
    source = store.research_publication(run_id)
    if source["config"]["strategy_id"] != "luyao_mechanical":
        raise BacktestError("LUYAO_MECHANICAL_RUN_REQUIRED")
    rejected = [a for a in source["report"]["attempts"] if a["role"] == "STRATEGY_OPEN"
                and a.get("reason") == "INSUFFICIENT_REWARD_SPACE"]
    settings = Settings.local()
    bundle = settings.bundle_path()
    if not settings.python or not settings.python.is_absolute() or not settings.python.is_file():
        raise BacktestError("PLUS_PYTHON_UNAVAILABLE")
    if not bundle or not bundle.is_absolute() or not bundle.is_dir():
        raise BacktestError("PLUS_NATIVE_BUNDLE_UNAVAILABLE")
    cost_path = settings.costs_for(source["config"]["contract"], "luyao_mechanical")
    request = {"run_id": run_id, "store": str(store.path), "bundle": str(bundle),
               "cost_profile": str(cost_path) if cost_path else None}
    with bundle_access(bundle):
        try:
            response = subprocess.run([str(settings.python), "-I", "-B", str(_ENTRY)], input=encode(request),
                                      env={"PATH": os.defpath}, capture_output=True, text=True, timeout=300)
            value = json.loads(response.stdout)
        except subprocess.TimeoutExpired:
            raise BacktestError("LUYAO_SPACE_REVIEW_TIMEOUT") from None
        except (OSError, ValueError):
            raise BacktestError("LUYAO_SPACE_REVIEW_FAILED") from None
    if isinstance(value, dict) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,95}", str(value.get("error", ""))):
        raise BacktestError(value["error"])
    if (response.returncode or not isinstance(value, dict) or value.get("source_run_id") != run_id
            or value.get("source_result_digest") != source["result_digest"]):
        raise BacktestError("LUYAO_SPACE_REVIEW_SOURCE_MISMATCH")
    ids = [a["signal_id"] for a in rejected]
    cases = value.get("cases")
    if (not isinstance(cases, list) or len(ids) != len(set(ids))
            or sorted(row["signal_id"] for row in cases) != sorted(ids)):
        raise BacktestError("LUYAO_SPACE_REVIEW_CASE_MISMATCH")
    fingerprint = digest(value)
    with store.connection(write=True) as db:
        db.execute(_TABLE)
        db.execute("""INSERT OR IGNORE INTO bt_luyao_space_review(run_id,source_digest,review_digest,payload)
                      VALUES (?,?,?,?)""", (run_id, source["result_digest"], fingerprint, encode(value)))
        saved = db.execute("SELECT review_digest FROM bt_luyao_space_review WHERE run_id=?", (run_id,)).fetchone()
        if saved[0] != fingerprint:
            raise BacktestError("LUYAO_SPACE_REVIEW_ALREADY_LOCKED")
    return read_review(store, run_id)

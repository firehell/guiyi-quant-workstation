"""HTDY observation identity and read-only SimNow binding evidence."""

from hashlib import sha256
import json
import os
from pathlib import Path

from app.simulation_center.store import read_workstation
from guiyi_quant.htdy_execution import FORMULA_VERSION, POLICY_VERSION

from .reads import projection, version

SOURCE = "SimNow VeighNa account evidence"
_STRATEGY_ID = "htdy_60m"


def overview():
    return {
        "source": "HTDY observation and offline execution validation",
        "capability": {"60m": None},
        "input_requirements": ["60m completed signal", "1m execution eligibility"],
        "allowed_uses": ["retrospective_repainting_observation", "offline_simnow_validation"],
        "result_owner": "HTDY observation / Simulation Center",
        "references": [
            version("formula", FORMULA_VERSION, "HTDY original"),
            version("fixed_one_lot_policy", POLICY_VERSION, "HTDY offline execution"),
        ],
    }


def _account_evidence():
    dsn = os.getenv("GUIYI_SIMULATION_READER_DSN")
    if not dsn:
        return projection(SOURCE, "NOT_CONFIGURED")
    view = read_workstation(dsn, None, None)
    accounts = [
        row for row in view["accounts"]
        if (row["deployment"] or {}).get("strategy_id") == _STRATEGY_ID
        or _STRATEGY_ID in row.get("pilot", {}).get("strategies", [])
    ]
    if not accounts:
        return projection(SOURCE, "NOT_OBSERVED", diagnostic="HTDY_SIMNOW_BINDING_MISSING",
                          observers=[{"alias": a["alias"], "status": a["status"]} for a in view["accounts"]])
    if all(row["status"] == "WAITING_SESSION" and row.get("pilot", {}).get("current")
           and row["observed_at"] is not None for row in accounts):
        return projection(SOURCE, "WAITING_SESSION", source_as_of=max(row["observed_at"] for row in accounts),
                          accounts=accounts)
    observed = [row["observed_at"] for row in accounts
                if row["status"] == "OBSERVING" and row["observed_at"] is not None
                and (not row.get("pilot") or row["pilot"]["status"] == "RUNNING")]
    status = "AVAILABLE" if observed else "STALE" if all(row["status"] == "STALE" for row in accounts) else "UNVERIFIED"
    return projection(SOURCE, status, source_as_of=max(observed, default=None), accounts=accounts)


def runtime():
    return _account_evidence()


def bindings():
    return _account_evidence()


def evidence():
    return _account_evidence()


# Verified 60m endpoint study. Never substitute a repainting chart or a shared account.
ARCHIVE = Path(__file__).with_name("htdy_60m_results.json")
ARCHIVE_SHA256 = "efb6ccbf384db0e08f3defb5dca85f4697690518ade8fe6e3d4b86d741346a79"


def historical_study():
    source = "火天大有 · 60 分钟末端信号独立账户研究"
    try:
        raw = ARCHIVE.read_bytes()
    except OSError:
        return projection(source, "UNAVAILABLE", diagnostic="HTDY_STUDY_UNAVAILABLE")
    if sha256(raw).hexdigest() != ARCHIVE_SHA256:
        return projection(source, "UNAVAILABLE", diagnostic="HTDY_STUDY_CHANGED")
    return projection(source, "HISTORICAL_RESULT", archive_sha256=ARCHIVE_SHA256, **json.loads(raw))

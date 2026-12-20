"""HTDY observation identity and local Paper heartbeat."""

from hashlib import sha256
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.runtime_handover import runtime_directory
from app.simulation_center.htdy_forward_store import identity, safe_file
from guiyi_quant.htdy_execution import FORMULA_VERSION, POLICY_VERSION

from .reads import projection, version

SOURCE = "HTDY local Paper"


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
    root = runtime_directory() / "htdy-forward/accounts"
    if not root.exists():
        return projection(SOURCE, "NOT_CONFIGURED")
    profile = identity(root)
    hb = json.loads(safe_file(root / "heartbeat.json").read_bytes())
    at = datetime.fromisoformat(hb["at"])
    if (hb["id"] != profile["id"] or hb["activated_revision"] != profile["revision"]
            or set(hb["execution_policies"]) != {"A", "B"} or profile["policy"]["auto_order"] is not False):
        return projection(SOURCE, "UNVERIFIED", diagnostic="HTDY_PAPER_IDENTITY_MISMATCH")
    status = {"RUNNING": "AVAILABLE", "RUNNING_WAITING_DAY_SESSION": "WAITING_SESSION",
              "SETTLED": "WAITING_SESSION"}.get(hb["status"], "UNVERIFIED")
    if not timedelta(0) <= datetime.now(UTC) - at < timedelta(seconds=90):
        status = "STALE"
    return projection(SOURCE, status, source_as_of=at, paper_groups=["A", "B"],
                      diagnostic=hb["status"] if status == "UNVERIFIED" else None)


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

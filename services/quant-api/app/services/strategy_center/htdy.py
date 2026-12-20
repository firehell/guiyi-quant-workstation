"""HTDY observation identity and local Paper heartbeat."""

from hashlib import sha256
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.runtime_handover import runtime_directory
from guiyi_quant.htdy_paper import FOUR
from guiyi_quant.htdy_paper.execution import INDEPENDENT
from app.simulation_center.htdy_forward_store import identity, safe_file
from app.simulation_center.htdy_paper import read_paper
from guiyi_quant.htdy_execution import FORMULA_VERSION, POLICY_VERSION

from .reads import projection, version

SOURCE = "HTDY local Paper"
_SOURCE_STATUS = re.compile(
    r"RUNNING(?:_WAITING_DAY_SESSION|_PARTIAL|_ROLL_PENDING)?|SETTLED|STOPPED|"
    r"WAITING_SETTLEMENT|OBSERVING_TERMS_BLOCKED|BLOCKED:(?:[A-Z][A-Z0-9_]{2,100}|UNVERIFIED_[a-zA-Z0-9_]{1,80})"
)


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


def running_owner_matches(directory, heartbeat):
    from app.runtime_bindings import _git
    from app.runtime_market_cohort_host import _pid_has_lock
    from app.runtime_retention import (
        FOUR_FORWARD_LABEL, _read_standalone_launchd, _simulation_paths, _standalone_loaded_definition,
    )

    output = _read_standalone_launchd(FOUR_FORWARD_LABEL, root=directory)
    if not output:
        return False
    args, env, paths = _standalone_loaded_definition(FOUR_FORWARD_LABEL, output)
    working = paths.get("working directory")
    pids = re.findall(r"^\tpid = (\d+)$", output, re.M)
    if not working or not Path(working).is_absolute() or len(pids) != 1 or len(args) != 5:
        return False
    _simulation_paths(FOUR_FORWARD_LABEL, args, working, env, Path.home())
    pid = int(pids[0])
    return (type(heartbeat.get("pid")) is int and heartbeat["pid"] == pid > 0
            and heartbeat["revision"] == _git(Path(working), "rev-parse", "HEAD")
            and _pid_has_lock(pid, directory / "htdy-four-forward/owner.lock"))


def _account_evidence(*, include_ledger=False):
    directory = runtime_directory()
    root = directory / "htdy-four-forward/accounts"
    if not root.exists():
        return projection(SOURCE, "NOT_CONFIGURED")
    profile = identity(root, four=True)
    hb = json.loads(safe_file(root / "heartbeat.json").read_bytes())
    at = datetime.fromisoformat(hb["at"])
    raw = hb.get("status")
    if not isinstance(raw, str) or not _SOURCE_STATUS.fullmatch(raw):
        raw = "UNKNOWN"
    facts = dict(source_as_of=at, source_status=raw)
    if (hb.get("id") != profile["id"] or hb.get("activated_revision") != profile["revision"]
            or hb.get("revision") != profile["revision"] or hb.get("execution_policies") != {FOUR: INDEPENDENT} or profile["policy"]["auto_order"] is not False):
        return projection(SOURCE, "UNVERIFIED", diagnostic="HTDY_PAPER_IDENTITY_MISMATCH", **facts)
    facts.update(paper_groups=[FOUR], run_id=profile["id"])
    status = {"RUNNING": "AVAILABLE", "RUNNING_WAITING_DAY_SESSION": "WAITING_SESSION",
              "SETTLED": "WAITING_SESSION"}.get(raw)
    if at.utcoffset() is None or not timedelta(0) <= datetime.now(UTC) - at < timedelta(seconds=90):
        return projection(SOURCE, "STALE", **facts)
    if not status:
        return projection(SOURCE, "UNVERIFIED", diagnostic=raw, **facts)
    try:
        verified = running_owner_matches(directory, hb)
    except (OSError, ValueError):
        return projection(SOURCE, "UNAVAILABLE", diagnostic="HTDY_PAPER_OWNER_UNAVAILABLE", **facts)
    if not verified:
        return projection(SOURCE, "UNVERIFIED", diagnostic="HTDY_PAPER_OWNER_MISMATCH", **facts)
    facts.update(runtime_revision=hb["revision"], execution_policies=hb["execution_policies"])
    if include_ledger:
        view = read_paper(FOUR)
        if (view["run_id"] != profile["id"] or view["account"] != FOUR
                or view["execution_policy"] != INDEPENDENT):
            return projection(SOURCE, "UNVERIFIED", diagnostic="HTDY_PAPER_LEDGER_MISMATCH", **facts)
        facts["ledger_fill_counts"] = {FOUR: view["fill_count"]}
    return projection(SOURCE, status, **facts)


def runtime():
    return _account_evidence()


def bindings():
    return _account_evidence()


def evidence():
    return _account_evidence(include_ledger=True)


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

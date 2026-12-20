"""Move only existing local Paper owners during a proven quiet window."""

from dataclasses import replace
from datetime import datetime, timedelta
import fcntl
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import subprocess
from time import monotonic, sleep

from app.runtime_bindings import _git, verify_release
from app.runtime_cohort import require
from app.runtime_cohort_errors import CohortError
from app.runtime_handover import _read, _write
from app.runtime_identity import SUBING_PAPER_LABEL, file_snapshot, read_launchd_service
from app.runtime_market_cohort_host import _pid_has_lock
from app.runtime_repository import repository_common_dir
from app.runtime_retention import (
    HTDY_FORWARD_LABEL, _read_standalone_launchd,
    _simulation_paths, _standalone_loaded_definition,
)
from app.runtime_workstation_forward import running_paper_peer

from guiyi_quant.htdy_paper.execution import INDEPENDENT

PAPERS = (SUBING_PAPER_LABEL, HTDY_FORWARD_LABEL)
_DRIFT = "PAPER_HANDOVER_IDENTITY_DRIFT"
_BOOK = "PAPER_HANDOVER_LEDGER_DRIFT"


def _bytes(path):
    return file_snapshot(path, private=True)[0]


def _hash(path):
    return sha256(_bytes(path)).hexdigest()


def _subing_snapshot(proof):
    from app import subing_portfolio_worker as worker
    from app.private_settings import read_private_settings_content
    from app.subing_portfolio_journal import PortfolioJournal
    from app.subing_portfolio_paths import ACTIVE_PORTFOLIO, DB_PATH
    from app.subing_portfolio_restart import validate_predecessor

    store = worker.ModelStore(read_private_settings_content(DB_PATH).decode())
    store.engine.update_execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True)
    try:
        head = worker.recover_registration(store)
        active = worker.read_registration(ACTIVE_PORTFOLIO)
        require(head and (active == head or (not active and proof)), _BOOK)
        if proof:
            pr = worker.read_registration(proof)
            require(pr is not None, _BOOK)
            validate_predecessor(store, pr, pr["run_id"])
            if not active:
                require(head["run_id"] == pr["run_id"], _BOOK)
        if active:
            PortfolioJournal.restore(store, head["run_id"], active=True)
        row, events = store.load(head["run_id"])
        require(len(events) == row["sequence"], _BOOK)
        return [head, active, row["sequence"], row["tail_hash"], _hash(proof) if proof else None]
    finally:
        store.engine.dispose()


def _htdy_snapshot(directory):
    from app.simulation_center.htdy_forward_store import identity, safe_file
    from app.simulation_center.htdy_paper import read_paper

    profile = identity(directory)
    require(profile["policy"]["auto_order"] is False, _BOOK)
    for group in ("A", "B"):
        view = read_paper(group)
        require(view["run_id"] == profile["id"] and view["execution_policy"] == INDEPENDENT, _BOOK)
    result = {}
    for name in ("A.sqlite", "B.sqlite", "signals.sqlite", "profile.json"):
        path = safe_file(directory / name)
        require(not list(directory.glob(name + "-*")), _BOOK)
        with path.open("rb") as stream:
            result[name] = file_digest(stream, "sha256").hexdigest()
    return result


def _target(raw, label, target, commit, home):
    """Validate the entire source launcher before changing its root and runtime revision."""
    p = plistlib.loads(raw)
    args = p["ProgramArguments"]
    require(p["Label"] == label and p["KeepAlive"] is True and p["RunAtLoad"] is True, _DRIFT)
    if label == SUBING_PAPER_LABEL:
        root = Path(args[2])
        proof = Path(args[3]) if len(args) == 4 else None
        render = runpy.run_path(str(target / "scripts/ops/macos/install-subing-paper.py"))["render"]
        require(p == render(root, home, proof), _DRIFT)
        return root, plistlib.dumps(render(target, home, proof)), proof
    root = Path(p["WorkingDirectory"])
    env = p["EnvironmentVariables"]
    _simulation_paths(label, args, str(root), env, home)
    require(len(args) == 8 and Path(args[0]) == root / "services/quant-api/.venv/bin/python"
            and args[7] == _git(root, "rev-parse", "HEAD")
            and set(p) == {"Label", "KeepAlive", "RunAtLoad", "WorkingDirectory", "StandardOutPath",
                           "StandardErrorPath", "ThrottleInterval", "ProcessType",
                           "EnvironmentVariables", "ProgramArguments"}, _DRIFT)
    args[0] = str(target / "services/quant-api/.venv/bin/python")
    args[3] = str(target / "scripts/research/htdy_forward.py")
    args[7] = commit
    p["WorkingDirectory"] = str(target)
    env["PYTHONPATH"] = os.pathsep.join(str(target / Path(x).relative_to(root))
                                       for x in env["PYTHONPATH"].split(os.pathsep))
    _simulation_paths(label, args, str(target), env, home)
    return root, plistlib.dumps(p), None


def _loaded(label, target):
    if label == SUBING_PAPER_LABEL:
        return read_launchd_service(label, root=target)
    return _read_standalone_launchd(label, root=target)


def _healthy(label, hb):
    if label == SUBING_PAPER_LABEL:
        if hb["status"] == "WAITING_EXECUTION_FACTS":
            return hb["run_id"] is None and bool(hb.get("next_open"))
        return hb["status"] in {"SESSION_BREAK", "SESSION_CLOSED", "SESSION_COMPLETE"} and bool(hb["run_id"])
    return (hb["status"] in {"RUNNING", "RUNNING_WAITING_DAY_SESSION", "SETTLED"}
            and hb["execution_policies"] == {"A": INDEPENDENT, "B": INDEPENDENT})


def _peer(host, label, raw, target, old, revision):
    output = _loaded(label, target)
    require(output, _DRIFT)
    if label == SUBING_PAPER_LABEL:
        owner = running_paper_peer(host.home, target, raw, output)
        require(owner["commit"] == revision, _DRIFT)
        pid = owner["pid"]
        heartbeat = host.directory / "subing-paper/subing-portfolio-heartbeat.json"
    else:
        p = plistlib.loads(raw)
        args, env, _ = _standalone_loaded_definition(label, output)
        require(tuple(p["ProgramArguments"]) == tuple(args) and p["EnvironmentVariables"] == env
                and re.findall(r"^\tworking directory = (.+)$", output, re.M) == [str(old)], _DRIFT)
        pid = int(re.findall(r"^\tpid = (\d+)$", output, re.M)[0])
        require(_pid_has_lock(pid, host.directory / "htdy-forward/owner.lock"), _DRIFT)
        heartbeat = host.directory / "htdy-forward/accounts/heartbeat.json"
    hb = json.loads(_bytes(heartbeat))
    stamp = datetime.fromisoformat(hb["at"])
    require(timedelta() <= host.now() - stamp < timedelta(seconds=45)
            and _healthy(label, hb), _DRIFT)
    if label == HTDY_FORWARD_LABEL:
        require(hb["revision"] == revision and hb["pid"] == pid
                and [hb["id"], hb["activated_revision"]] == list(args[5:7])
                and set(hb["execution_policies"]) == {"A", "B"}, _DRIFT)
    require(subprocess.run(["/usr/bin/pgrep", "-P", str(pid)], capture_output=True).returncode == 1, _DRIFT)
    return pid, stamp, hb.get("run_id")


def _path(host, label):
    return host.home / "Library/LaunchAgents" / (label + ".plist")


def _snapshot(host, label, proof):
    return (_subing_snapshot(proof) if label == SUBING_PAPER_LABEL
            else _htdy_snapshot(host.directory / "htdy-forward/accounts"))


def inventory(host, candidate):
    target = Path(candidate.root)
    rows = {}
    for label in PAPERS:
        path = _path(host, label)
        if not os.path.lexists(path):
            require(_loaded(label, target) is None, _DRIFT)
            continue
        require(path.resolve(strict=True) == path, _DRIFT)
        raw = _bytes(path)
        old, new, proof = _target(raw, label, target, candidate.commit, host.home)
        require(old.is_absolute() and old == old.resolve(strict=True) and old.name == target.name
                and old.parent.parent == target.parent.parent
                and repository_common_dir(old) == repository_common_dir(target), _DRIFT)
        revision = _git(old, "rev-parse", "HEAD")
        verify_release(old, old.parent.name.removeprefix("release-"), revision)
        pid, _, run = _peer(host, label, raw, target, old, revision)
        ledger = _snapshot(host, label, proof)
        if label == SUBING_PAPER_LABEL:
            require(run == (ledger[1] or {}).get("run_id"), _BOOK)
        rows[label] = dict(root=str(old), commit=revision, pid=pid, prior=sha256(raw).hexdigest(),
                           desired=sha256(new).hexdigest(), ledger=ledger)
    return rows


def _gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def _launch(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, timeout=45).returncode


def _await_peer(host, label, raw, candidate, started):
    until = monotonic() + 65
    first = None
    while monotonic() < until:
        try:
            pid, stamp, _ = _peer(host, label, raw, Path(candidate.root), Path(candidate.root), candidate.commit)
        except (ValueError, OSError, IndexError, KeyError):
            sleep(.5)
            continue
        if stamp > started:
            if first and first[0] == pid and first[1] < stamp:
                return pid
            first = pid, stamp
        sleep(.5)
    raise CohortError("PAPER_HANDOVER_HEARTBEAT_UNPROVEN")


def restored_owner(attempt, label, row):
    restored = _read(attempt / (label + ".restored.json"))
    if restored is None:
        return row
    require(restored["prior"] == row["prior"] and restored["commit"] == row["commit"]
            and restored["ledger"] == row["ledger"] and type(restored["pid"]) is int
            and restored["pid"] > 1, _DRIFT)
    return dict(row, pid=restored["pid"])


def resume_parked(host, candidate, attempt, label, row):
    """Only resume this exact handoff, never an unrelated unloaded Paper."""
    original = attempt / (label + ".plist.original")
    target = Path(candidate.root)
    if not original.exists() or _loaded(label, target) is not None:
        return
    before = _bytes(original)
    require(_gone(row["pid"]) and sha256(before).hexdigest() == row["prior"], _DRIFT)
    old, new, proof = _target(before, label, target, candidate.commit, host.home)
    require(str(old) == row["root"] and old != target and sha256(new).hexdigest() == row["desired"], _DRIFT)
    return _start_parked(host, candidate, attempt, label, row, before, new, proof)


def move(host, candidate, attempt, label, row):
    path = _path(host, label)
    target = Path(candidate.root)
    before = _bytes(path)
    old, new, proof = _target(before, label, target, candidate.commit, host.home)
    require(sha256(before).hexdigest() == row["prior"] and str(old) == row["root"]
            and sha256(new).hexdigest() == row["desired"] and old != target, _DRIFT)
    require(_snapshot(host, label, proof) == row["ledger"], _BOOK)
    job = f"gui/{os.getuid()}"
    pid = row["pid"]
    original = attempt / (label + ".plist.original")
    if not original.exists():
        host._private_original(original, before)
    host._sync_directory(attempt)
    require(_bytes(original) == before and _bytes(path) == before, _DRIFT)
    require(_peer(host, label, before, target, old, _git(old, "rev-parse", "HEAD"))[0] == pid, _DRIFT)
    require(_launch("bootout", job + "/" + label) == 0, "PAPER_HANDOVER_STOP_UNKNOWN")
    for _ in range(120):
        if _gone(pid) and _loaded(label, target) is None:
            break
        sleep(.25)
    else:
        raise CohortError("PAPER_HANDOVER_STOP_UNKNOWN")
    return _start_parked(host, candidate, attempt, label, row, before, new, proof)


def _start_parked(host, candidate, attempt, label, row, before, new, proof):
    path = _path(host, label)
    job = f"gui/{os.getuid()}"
    since = host.now()
    require(_loaded(label, Path(candidate.root)) is None and path.resolve(strict=True) == path, _DRIFT)
    lock = "subing-paper/owner.lock" if label == SUBING_PAPER_LABEL else "htdy-forward/owner.lock"
    with (host.directory / lock).open("rb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(_snapshot(host, label, proof) == row["ledger"], _BOOK)
        current = _bytes(path)
        require(current in (before, new), _DRIFT)
        if current == before:
            host._replace_plist(path, new)
    if _launch("bootstrap", job, str(path)):
        if _loaded(label, Path(candidate.root)) is None and _bytes(path) == new and _snapshot(host, label, proof) == row["ledger"]:
            host._replace_plist(path, before)
            require(_launch("bootstrap", job, str(path)) == 0, "PAPER_HANDOVER_RESTORE_UNKNOWN")
            previous = replace(candidate, root=row["root"], commit=row["commit"])
            pid = _await_peer(host, label, before, previous, since)
            require(_snapshot(host, label, proof) == row["ledger"], _BOOK)
            _write(attempt / (label + ".restored.json"), dict(row, pid=pid))
        raise CohortError("PAPER_HANDOVER_START_UNPROVEN")
    pid = _await_peer(host, label, new, candidate, since)
    require(_bytes(path) == new and _snapshot(host, label, proof) == row["ledger"], _BOOK)
    return pid

def verify_successor(host, candidate, label, row):
    path = _path(host, label)
    raw = _bytes(path)
    require(sha256(raw).hexdigest() == row["desired"], _DRIFT)
    return _await_peer(host, label, raw, candidate, host.now())

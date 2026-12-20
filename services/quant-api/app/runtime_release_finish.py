"""Close an approved joint workstation upgrade, keeping pinned trees on any uncertainty."""

from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace
import subprocess
from urllib.request import ProxyHandler, build_opener

from app.runtime_bindings import _git, verify_release
from app.runtime_cohort import _resolution_source, registry, require
from app.runtime_deployment import assert_no_unknown_deployment
from app.runtime_handover import deployment_lock
from app.runtime_identity import file_snapshot
from app.runtime_market_direct_start import (
    MINUTE_SAME_SCOPE_RELEASE, _attempt_path, _candidate, _validate_plan, read_market_direct_start,
)
from app.runtime_market_environment import verify_market_environments
from app.runtime_market_recovery import RecoveryHost
from app.runtime_paper_handover import PAPERS, inventory, move, restored_owner, resume_parked, verify_successor
from app.runtime_retention import build_cleanup_plan

_DRIFT = "WORKSTATION_FINISH_IDENTITY_DRIFT"
_RETAIN = "WORKSTATION_OLD_RELEASE_RETAINED"
_BUILD = {"apps/quant-web/node_modules/", "apps/quant-web/dist/", "services/quant-api/.venv/",
          "services/market-foundation/.venv/"}


def _eligible_path(root, target):
    return (root != target and root.name == target.name == "guiyi-quant-workstation"
            and root.parent.parent == target.parent.parent
            and re.fullmatch(r"release-(?:market-foundation-)?v\d+\.\d+\.\d+", root.parent.name)
            and root.resolve(strict=True) == root and (root / ".git").is_file())


def _preserved(root, candidate):
    """Only disposable build products and proven transferred operational state may disappear."""
    ignored = _git(root, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory")
    for entry in ignored.splitlines():
        require(entry in _BUILD or entry == ".run/" or entry.endswith("/__pycache__/"), _RETAIN)
    old = root / ".run"
    if not os.path.lexists(old):
        return
    new = Path(candidate.root) / ".run"
    require(old.resolve(strict=True) == old and new.resolve(strict=True) == new, _RETAIN)
    from app.runtime_scheduled import ScheduledBackend

    prior = SimpleNamespace(root=str(root), commit=_git(root, "rev-parse", "HEAD"))
    after = {"after-market-status.json", "after-market-history.json", "late-provider-recovery-status.json"}
    if any(os.path.lexists(old / name) for name in after):
        ScheduledBackend().preserve_after_market(prior, candidate, check_only=True)
        require(not (old / "after-market-status.json").exists() or (new / "after-market-history.json").exists(), _RETAIN)
    for path in old.iterdir():
        raw = file_snapshot(path, limit=16 * 1024 * 1024)[0]
        if path.name == "weekly-audit-status.json.lock" and not raw:
            continue
        if path.name in after:
            require(path.name == "after-market-status.json" or (new / path.name).is_file(), _RETAIN)
            continue
        if path.name == "weekly-audit-status.json":
            history = json.loads(file_snapshot(new / "weekly-audit-history.json")[0])
            require(history["original"].encode() == raw and history["sha256"] == sha256(raw).hexdigest()
                    and history["target"] == {"runtime_root": candidate.root, "runtime_commit": candidate.commit}, _RETAIN)
            continue
        require(path.name in {"market-runtime-enabled", "weekly-audit-enabled", "weekly-audit-history.json"}, _RETAIN)
        moved = file_snapshot(new / path.name, limit=16 * 1024 * 1024)[0]
        if path.name == "weekly-audit-history.json" and raw != moved:
            history = json.loads(raw)
            require(history["target"]["runtime_root"] == str(root), _RETAIN)
            history["target"].update(runtime_root=candidate.root, runtime_commit=candidate.commit)
            require(history == json.loads(moved), _RETAIN)
        else:
            require(raw == moved, _RETAIN)


def cleanup(roots, candidate, verify, *, dry_run):
    """Run under deployment_lock. Use only exact predecessor paths from the archived attempt."""
    target = Path(candidate.root)
    plans = {}
    for root in sorted(set(roots) - {target}):
        if not os.path.lexists(root):
            continue
        require(_eligible_path(root, target), _RETAIN)
        frozen = build_cleanup_plan((root,))
        require(frozen["eligible_roots"] == [str(root)], _RETAIN)
        identity = frozen["targets"][0]["identity"]
        require(identity["commit"] == roots[root] and root.parent.name == "release-" + identity["tag"].replace("/", "-")
                and _git(target, "merge-base", identity["commit"], candidate.commit) == identity["commit"], _RETAIN)
        _preserved(root, candidate)
        plans[root] = frozen
    if not dry_run:
        for root, frozen in plans.items():
            verify()
            _preserved(root, candidate)
            require(build_cleanup_plan((root,)) == frozen, _RETAIN)
            subprocess.run(["/usr/bin/git", "-c", "core.fsmonitor=false", "worktree", "remove", str(root)],
                           cwd=target, capture_output=True, check=True, timeout=180)
            require(not os.path.lexists(root), _RETAIN)
            if root.parent.is_dir() and not any(root.parent.iterdir()):
                root.parent.rmdir()
        verify()
    return {root.parent.name: plan["plan_sha256"] for root, plan in plans.items()}


def _services(host, expected, candidate):
    require(host.bindings() == expected and all(row.root == candidate.root and row.commit == candidate.commit
            for row in expected.services.values()), _DRIFT)
    host.verify_installed(expected)
    verify_market_environments(expected.services.values())
    verifier = RecoveryHost()
    for row in expected.services.values():
        if row.enabled:
            verifier.prove_running(row)
    http = build_opener(ProxyHandler({}))
    with http.open("http://127.0.0.1:8000/api/health", timeout=10) as response:
        require(json.load(response)["version"] == candidate.tag[1:], _DRIFT)
    with http.open("http://127.0.0.1:8000/api/runtime/health", timeout=20) as response:
        identity = json.load(response)["runtime_identity"]
        require(identity["status"] == "matched" and len(identity["services"]) == len(expected.services)
                and all(v["status"] == "matched" and v["runtime_commit"] == candidate.commit
                        and v["runtime_generation"] == candidate.generation for v in identity["services"].values()),
                _DRIFT)
    with http.open("http://127.0.0.1:5173/", timeout=10) as response:
        require(response.read() == (Path(candidate.root) / "apps/quant-web/dist/index.html").read_bytes(), _DRIFT)


def _compare(rows, prior, candidate, *, complete):
    require(rows.keys() == prior.keys(), _DRIFT)
    for name, row in rows.items():
        old = prior[name]
        require(row["ledger"] == old["ledger"] and row["desired"] == old["desired"], _DRIFT)
        if row["root"] == candidate.root:
            require(row["commit"] == candidate.commit and row["prior"] == old["desired"] and
                    (old["root"] == candidate.root or row["pid"] != old["pid"]), _DRIFT)
        else:
            require(not complete and row == old, _DRIFT)


def finish(host, plan):
    _validate_plan(plan)
    candidate = _candidate(plan)
    expected = registry(plan["new"])
    target = Path(candidate.root)
    require(target == Path(__file__).resolve().parents[3]
            and plan["authority"]["scope_change"] == MINUTE_SAME_SCOPE_RELEASE, _DRIFT)
    with deployment_lock(runtime_dir=host.directory):
        assert_no_unknown_deployment()
        attempt = _attempt_path(host, plan)
        require(_resolution_source(attempt / "plan.json")[1] == plan, _DRIFT)
        raw = file_snapshot(attempt / "previous-registry.json", private=True)[0]
        require(sha256(raw).hexdigest() == plan["registry_sha256"], _DRIFT)
        require(set(plan["papers"]) <= set(PAPERS), _DRIFT)
        prior = {label: restored_owner(attempt, label, row) for label, row in plan["papers"].items()}
        roots = {}
        for row in [*json.loads(raw)["services"].values(), *prior.values()]:
            require(roots.setdefault(Path(row["root"]), row["commit"]) == row["commit"], _DRIFT)
        proven = {}

        def verify():
            require(host.bindings() == expected, _DRIFT)
            rows = inventory(host, candidate)
            _compare(rows, prior, candidate, complete=True)
            require({name: row["pid"] for name, row in rows.items()} == proven, _DRIFT)

        verify_release(target, candidate.tag, candidate.commit)
        require(read_market_direct_start(host, plan) == dict(
            status="readback", phase="switched", registry="new", redis="bound"), _DRIFT)
        _services(host, expected, candidate)
        for label in PAPERS:
            if label in prior and prior[label]["root"] != candidate.root and (attempt / (label + ".plist.original")).exists():
                require(host.now() + timedelta(seconds=180) < datetime.fromisoformat(
                    plan["authority"]["first_session"]), "PAPER_HANDOVER_WINDOW_CLOSED")
                proven[label] = resume_parked(host, candidate, attempt, label, prior[label])
        for label in PAPERS:
            rows = inventory(host, candidate)
            _compare(rows, prior, candidate, complete=False)
            if label in rows and rows[label]["root"] != candidate.root:
                require(host.now() + timedelta(seconds=180) < datetime.fromisoformat(
                    plan["authority"]["first_session"]), "PAPER_HANDOVER_WINDOW_CLOSED")
                proven[label] = move(host, candidate, attempt, label, rows[label])
            elif label in rows and not proven.get(label):
                proven[label] = verify_successor(host, candidate, label, rows[label])
        verify()
        _services(host, expected, candidate)
        removed = cleanup(roots, candidate, verify, dry_run=False)
        _services(host, expected, candidate)
        return {"papers": sorted(prior), "removed": sorted(removed), "verified": True}

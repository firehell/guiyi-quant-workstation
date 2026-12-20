from hashlib import sha256
from types import SimpleNamespace

import pytest

from app import runtime_paper_handover as paper
from app import runtime_release_finish as finish
from app.runtime_cohort_errors import CohortError


@pytest.mark.parametrize("status", ["BLOCKED:PROFILE", "STOPPED", "RUNNING_PARTIAL", "UNKNOWN"])
def test_fresh_error_heartbeat_cannot_authorize_cleanup(status):
    hb = dict(status=status, execution_policies=dict.fromkeys("AB", paper.INDEPENDENT))
    assert not paper._healthy(paper.HTDY_FORWARD_LABEL, hb)
    hb["status"] = "RUNNING_WAITING_DAY_SESSION"
    assert paper._healthy(paper.HTDY_FORWARD_LABEL, hb)
    hb["execution_policies"]["A"] = "other"
    assert not paper._healthy(paper.HTDY_FORWARD_LABEL, hb)


def test_registered_paper_must_keep_its_run():
    assert not paper._healthy(paper.SUBING_PAPER_LABEL, dict(status="SESSION_CLOSED", run_id=None))
    assert not paper._healthy(paper.SUBING_PAPER_LABEL, dict(status="WAITING_EXECUTION_FACTS", run_id="live"))


@pytest.mark.parametrize("damage", ["pid", "ledger", "commit", "prior", "missing"])
def test_cutover_checks_every_registered_owner_and_ledger(damage):
    target = SimpleNamespace(root="target", commit="new")
    prior = dict(pid=10, root="old", commit="old", ledger=["original"], prior="a", desired="b")
    row = dict(prior, pid=20, root="target", commit="new", prior="b")
    finish._compare({"p": row}, {"p": prior}, target, complete=True)
    if damage != "missing":
        row[damage] = prior[damage] if damage != "ledger" else []
    with pytest.raises(CohortError):
        finish._compare({} if damage == "missing" else {"p": row}, {"p": prior}, target, complete=True)


def test_only_parked_peer_with_matching_original_can_resume(tmp_path, monkeypatch):
    label = paper.HTDY_FORWARD_LABEL
    candidate = SimpleNamespace(root=str(tmp_path), commit="sha")
    row = dict(root="before", pid=1, prior=sha256(b"a").hexdigest(), desired=sha256(b"b").hexdigest())
    original = tmp_path / (label + ".plist.original")
    original.write_bytes(b"a")
    original.chmod(0o600)
    monkeypatch.setattr(paper, "_loaded", lambda *_: None)
    monkeypatch.setattr(paper, "_gone", lambda *_: True)
    monkeypatch.setattr(paper, "_target", lambda *_: ("before", b"b", None))
    monkeypatch.setattr(paper, "_start_parked", lambda *_: 45)
    assert paper.resume_parked(SimpleNamespace(home=tmp_path), candidate, tmp_path, label, row) == 45
    original.write_bytes(b"changed")
    with pytest.raises(CohortError):
        paper.resume_parked(None, candidate, tmp_path, label, row)


@pytest.mark.parametrize("defect", ["pin", "reused", "drift", "data", "peer", None])
def test_cleanup_uses_frozen_root_after_readback_and_never_forces(tmp_path, monkeypatch, defect):
    root = tmp_path / "release-v1.0.0/guiyi-quant-workstation"
    root.mkdir(parents=True)
    (root / ".git").touch()
    target = SimpleNamespace(root=str(tmp_path / "release-v1.0.1/guiyi-quant-workstation"), commit="new")
    roots = {root: "old"}
    calls = []
    def plan(items):
        calls.append("plan")
        return dict(eligible_roots=[] if defect == "pin" else [str(root)],
                    targets=[dict(identity=dict(tag="v1.0.0", commit="other" if defect == "reused" else "old"))],
                    plan_sha256=str(len(calls)) if defect == "drift" else "verified")

    def verify():
        if defect == "peer":
            raise CohortError("lost peer")

    def remove(args, **kwargs):
        assert args[-3:] == ["worktree", "remove", str(root)] and "--force" not in args
        (root / ".git").unlink()
        root.rmdir()

    monkeypatch.setattr(finish, "build_cleanup_plan", plan)
    monkeypatch.setattr(finish, "_git", lambda _, *args: "old" if args[0] == "merge-base"
                        else "output/" if defect == "data" else "")
    monkeypatch.setattr(finish.subprocess, "run", remove)
    if defect:
        with pytest.raises(CohortError):
            finish.cleanup(roots, target, verify, dry_run=False)
        assert root.exists()
    else:
        assert finish.cleanup(roots, target, verify, dry_run=True) and root.exists()
        assert finish.cleanup(roots, target, verify, dry_run=False) and not root.exists()
        assert finish.cleanup(roots, target, verify, dry_run=False) == {}


def test_only_a_proven_restore_can_rebind_the_prior_pid(tmp_path):
    row = dict(pid=10, prior="source", commit="revision", ledger=["original"])
    assert paper.restored_owner(tmp_path, "paper", row) == row
    paper._write(tmp_path / "paper.restored.json", dict(row, pid=20))
    assert paper.restored_owner(tmp_path, "paper", row) == dict(row, pid=20)
    with pytest.raises(CohortError):
        paper.restored_owner(tmp_path, "paper", dict(row, ledger=["changed"]))

"""Retained audit control never represents acceptance of the new runtime."""

from datetime import datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import runtime_market_direct_start as direct
from app.market_data.operational_universe import load_operational_products
from app.market_data.weekly_audit import (
    _new_payload, run_scheduled_weekly_audit, weekly_audit_health,
)
from app.runtime_cohort_errors import CohortError


NOW = datetime.fromisoformat("2026-12-19T11:05:00+08:00")
SLOT = NOW.replace(hour=9, minute=0)
PRODUCTS = load_operational_products()
AUTHORITY = {"scope_change": direct.MINUTE_SAME_SCOPE_RELEASE}


def _binding(root, name):
    service = SimpleNamespace(root=str(root / name), commit=name * 40)
    return SimpleNamespace(services={"weekly-audit": service})


def _identity(registry):
    row = registry.services["weekly-audit"]
    return dict(runtime_root=row.root, runtime_commit=row.commit)


def _path(registry):
    return Path(_identity(registry)["runtime_root"]) / ".run/weekly-audit-status.json"


@pytest.fixture
def previous(tmp_path):
    old, new = (_binding(tmp_path.resolve(), name) for name in ("a", "b"))
    source = _path(old)
    source.parent.mkdir(mode=0o700, parents=True)
    payload = _new_payload(products=PRODUCTS, identity=_identity(old), started=SLOT,
                           trigger="scheduled", scheduled_for=SLOT)
    payload.update(status="passed", completed=len(PRODUCTS), through="2026-12-18", findings_complete=True,
                   finished_at=NOW.isoformat(), updated_at=NOW.isoformat())
    source.write_text(json.dumps(payload))
    return old, new


def test_retain_once_through_two_upgrades_no_phantom_success_or_duplicate(previous, tmp_path):
    old, new = previous
    original = _path(old).read_bytes()
    nxt = _binding(tmp_path.resolve(), "c")
    for predecessor, successor in [(old, new), (new, nxt)]:
        direct._preserve_weekly(predecessor, successor, AUTHORITY, NOW, check_only=True)
        target = _path(successor)
        assert not target.parent.exists()
        direct._preserve_weekly(predecessor, successor, AUTHORITY, NOW, check_only=False)
        history = target.with_name("weekly-audit-history.json")
        data = history.read_bytes()
        assert json.loads(data)["original"].encode() == original
        direct._preserve_weekly(predecessor, successor, AUTHORITY, NOW, check_only=False)
        assert history.read_bytes() == data
        result = run_scheduled_weekly_audit(None, status_path=target, products=PRODUCTS,
                                            identity=_identity(successor), now=lambda: NOW + timedelta(hours=1))
        assert result["status"] == "already_attempted"
        assert not target.exists()
        summary = weekly_audit_health(target, products=PRODUCTS, identity=_identity(successor), now=NOW)
        assert summary["status"] == "not_run" and summary["completed"] is None
        assert summary["error_type"] == "WEEKLY_AUDIT_PREDECESSOR_ATTEMPT"
        assert _path(old).read_bytes() == original
        monday = weekly_audit_health(target, products=PRODUCTS, identity=_identity(successor),
                                     now=NOW + timedelta(days=2))
        assert monday["status"] == "not_run" and "error_type" not in monday
    # The following Saturday must enter the lease path.
    manager = SimpleNamespace(catalog=SimpleNamespace(acquire_maintenance_lock=lambda: None))
    result = run_scheduled_weekly_audit(manager, status_path=_path(nxt), products=PRODUCTS,
                                        identity=_identity(nxt), now=lambda: NOW + timedelta(days=7))
    assert result["status"] == "skipped_busy"
    assert result["runtime_commit"] == "c" * 40


@pytest.mark.parametrize("change", [
    {"runtime_commit": "f" * 40}, {"runtime_root": "/unexpected"}, {"products": ["ag"]},
    {"status": "running", "finished_at": None, "findings_complete": False},
    {"finished_at": None}, {"provider_requests": 1}, {"completed": 0},
])
def test_invalid_or_unfinished_predecessor_blocks_before_drain(previous, change):
    old, new = previous
    source = _path(old)
    source.write_text(json.dumps(json.loads(source.read_bytes()) | change))
    with pytest.raises(CohortError, match="MINUTE_WEEKLY_ATTEMPT_UNPROVEN"):
        direct._preserve_weekly(old, new, AUTHORITY, NOW, check_only=True)
    assert not _path(new).parent.exists()


def test_tamper_does_not_rearm_scheduled_attempt(previous):
    old, new = previous
    direct._preserve_weekly(old, new, AUTHORITY, NOW, check_only=False)
    target = _path(new)
    history = target.with_name("weekly-audit-history.json")
    data = json.loads(history.read_bytes())
    data["original"] += " "
    history.write_text(json.dumps(data))
    with pytest.raises(CohortError, match="MINUTE_WEEKLY_ATTEMPT_UNPROVEN"):
        direct._preserve_weekly(old, new, AUTHORITY, NOW, check_only=False)
    with pytest.raises(RuntimeError, match="WEEKLY_AUDIT_FAILED"):
        run_scheduled_weekly_audit(None, status_path=target, products=PRODUCTS, identity=_identity(new), now=lambda: NOW)
    assert not target.exists()


@pytest.mark.parametrize("status", ["skipped_busy", "failed", "findings"])
def test_terminal_unsuccessful_attempt_also_consumes_slot(previous, status):
    old, new = previous
    source = _path(old)
    value = json.loads(source.read_bytes())
    value.update(status=status, completed=0, findings_complete=False, through=None)
    if status == "failed":
        value.update(error_type="AUDIT_ERROR", error_stage="audit", error_code="WEEKLY_AUDIT_FAILED")
    elif status == "findings":
        finding = {"code": "MAIN_CONTRACT_MAP_MISSING", "category": "main_contract_map",
                   "dataset": ["metadata", PRODUCTS[0], "rank1", "1d"]}
        value.update(findings=[finding], completed=len(PRODUCTS), findings_complete=True,
                     finding_count=1, partial_finding_count=1)
    source.write_text(json.dumps(value))
    direct._preserve_weekly(old, new, AUTHORITY, NOW, check_only=False)
    result = run_scheduled_weekly_audit(None, status_path=_path(new), products=PRODUCTS,
                                        identity=_identity(new), now=lambda: NOW)
    assert result["status"] == "already_attempted"
    assert not _path(new).exists()


@pytest.mark.parametrize("dirty", ["source_link", "target_link", "target_status", "mismatched_history"])
def test_untrusted_paths_and_conflicting_target_rejected(previous, dirty):
    old, new = previous
    source, target = _path(old), _path(new)
    if dirty == "source_link":
        original = source.rename(source.with_name("original"))
        source.symlink_to(original)
    elif dirty == "target_link":
        target.parent.parent.mkdir()
        target.parent.symlink_to(source.parent)
    elif dirty == "target_status":
        target.parent.mkdir(parents=True)
        target.write_text("{}")
    else:
        direct._preserve_weekly(old, new, AUTHORITY, NOW, check_only=False)
        history = target.with_name("weekly-audit-history.json")
        data = json.loads(history.read_bytes())
        data["target"]["runtime_commit"] = "c" * 40
        history.write_text(json.dumps(data))
    with pytest.raises(CohortError, match="MINUTE_WEEKLY_ATTEMPT_UNPROVEN"):
        direct._preserve_weekly(old, new, AUTHORITY, NOW, check_only=True)

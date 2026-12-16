from contextlib import nullcontext
from dataclasses import asdict, replace
from datetime import date
import json
from types import SimpleNamespace

import pytest

from app import runtime_formal_reference_upgrade as reference
from app.market_data import after_market
from app.reference_trading.recovery_campaign import digest
from app.runtime_archive_upgrade import apply_activation, plan_activation, rollback_activation
from app.runtime_formal_reference_upgrade import FormalReferenceUpgradeHost
from app.runtime_optional_service import OptionalServiceError
from test_runtime_cohort import Host


class LocalReferenceHost(FormalReferenceUpgradeHost):
    def __init__(self, tmp_path):
        fixture = Host(tmp_path)
        self.directory = fixture.directory
        self.home = tmp_path / "home"
        self.target_config = self.directory / "market-tick.env"
        self.target_config.write_bytes(b"# guiyi-market-source: rqdata_tick\n")
        self.initial = fixture.old
        self.registry = self.initial
        self.old = self.initial.services[self.service]
        self.target = replace(self.old, root=str(fixture.root), tag="v2.0.59",
                              commit="b" * 40, generation=29)
        self.owner = self.old
        self.old_pid = 1234
        self.path(self.old).parent.mkdir(parents=True)
        self.path(self.old).write_bytes(self.plist(self.old))
        self.exclusive(self.marker(self.old), b"enabled\n")
        self.receipt = "0" * 64
        self.events = []
        self.failure = None

    def bindings(self):
        return self.registry

    def binding_hash(self):
        return digest(asdict(self.registry))

    def candidate(self, *_args, **_kwargs):
        return self.target

    def config_proof(self):
        return "f" * 64

    def handover_proof(self):
        return {"receipt": self.receipt, "reference_cursor": None}

    def running_owner(self, binding):
        assert binding == self.owner == self.old
        return self.old_pid

    def request_previous_drain(self, binding, request):
        assert binding == self.old
        self.events.append("drain")

    def wait_previous_parked(self, binding, pid):
        assert binding == self.old and pid == self.old_pid
        self.events.append("parked")

    def cancel_previous_drain(self, binding, request):
        assert binding == self.old
        self.events.append("cancel")

    def stop_previous(self, binding, pid):
        assert binding == self.old and pid == self.old_pid and self.events[-1] == "parked"
        self.owner = None
        self.events.append("old_pid_exited")
        if self.failure == "receipt_changes_during_stop":
            self.receipt = "1" * 64

    def prove_previous_stopped(self, binding, pid):
        assert binding == self.old and pid == self.old_pid and self.owner is None

    def commit(self, registry, expected):
        assert expected == self.binding_hash() and self.owner is None
        assert {k: v for k, v in registry.services.items() if k != self.service} == {
            k: v for k, v in self.initial.services.items() if k != self.service
        }
        self.events.append("cas")
        self.registry = registry

    def start(self, binding):
        assert self.owner is None and self.registry.services[self.service] == binding
        self.owner = binding
        self.events.append(("start", binding))

    def ready(self, binding):
        return self.owner == binding and self.failure != "not_ready"

    def halt(self, binding):
        self.events.append(("halt", binding))


def _plan(host):
    return plan_activation(host, root=host.target.root, tag=host.target.tag,
                           commit=host.target.commit, upgrade=True)


def test_reference_upgrade_rebinds_only_reference_after_old_pid_exits(tmp_path):
    host = LocalReferenceHost(tmp_path)
    plan = _plan(host)
    assert plan["handover_proof"] == {"receipt": "0" * 64, "reference_cursor": None}
    assert not host.events
    assert apply_activation(host, plan)["status"] == "switched"
    assert host.events == ["drain", "parked", "old_pid_exited", "cas", ("start", host.target)]
    assert host.owner == host.target
    assert apply_activation(host, plan)["status"] == "already_applied"
    assert host.events.count(("start", host.target)) == 1


def test_reference_upgrade_restores_previous_binding_when_receipt_moves(tmp_path):
    host = LocalReferenceHost(tmp_path)
    plan = _plan(host)
    host.failure = "receipt_changes_during_stop"
    with pytest.raises(OptionalServiceError, match="ROLLED_BACK"):
        apply_activation(host, plan)
    assert host.registry == host.initial
    assert host.events == ["drain", "parked", "old_pid_exited", "cancel", ("start", host.old)]


def test_reference_upgrade_does_not_retry_unknown_new_owner(tmp_path):
    host = LocalReferenceHost(tmp_path)
    plan = _plan(host)
    host.failure = "not_ready"
    with pytest.raises(OptionalServiceError, match="OUTCOME_UNKNOWN"):
        apply_activation(host, plan)
    assert host.registry.services[host.service] == host.target
    assert host.events[-1] == ("halt", host.target)
    for action in (apply_activation, rollback_activation):
        with pytest.raises(OptionalServiceError, match="OUTCOME_UNKNOWN"):
            action(host, plan)
    assert host.events.count(("start", host.target)) == 1


@pytest.mark.parametrize(("current", "cursor", "expected"), [
    (None, None, None),
    ({"stage": "retry_wait"}, None, "FORMAL_REFERENCE_MARKET_ARCHIVE_BUSY"),
    (None, "2026-12-08", "FORMAL_REFERENCE_LEGACY_CURSOR_REGISTERED"),
])
def test_reference_native_proof_requires_idle_archive_and_retired_cursor(monkeypatch, current, cursor, expected):
    host = FormalReferenceUpgradeHost()
    monkeypatch.setattr(after_market, "public_after_market_status", lambda doc: doc)
    monkeypatch.setattr(reference, "formal_after_market_status_path", lambda: object())
    monkeypatch.setattr(reference, "_bytes", lambda _: json.dumps({"current_run": current}).encode())
    monkeypatch.setattr(reference, "formal_archive_root", lambda: object())
    monkeypatch.setattr(reference, "current_retained_receipt", lambda *_a, **_k: SimpleNamespace(
        identity="0" * 64, trading_day=date(2026, 12, 8), revisions={"rb": "r"},
    ))
    monkeypatch.setattr(reference, "load_operational_products", lambda: ("rb",))
    monkeypatch.setattr(reference, "_private_configuration", lambda _: (None, {
        "REDIS_URL": "redis://127.0.0.1:16379", "DATABASE_URL": "postgresql://127.0.0.1/guiyi_quant",
        "GUIYI_CANONICAL_DATA_ROOT": "/canonical",
    }))

    def read(key):
        assert key == "live:observations:registered:completed:reference"
        return cursor

    monkeypatch.setattr(reference, "_redis", lambda _: nullcontext(SimpleNamespace(get=read)))
    monkeypatch.setattr(reference, "require_formal_minute_binding", lambda *_: "2" * 64)
    if expected is None:
        assert host.handover_proof() == {"receipt": "0" * 64, "trading_day": "2026-12-08",
                                         "market_binding": "2" * 64, "reference_cursor": None}
    else:
        with pytest.raises(OptionalServiceError, match=expected):
            host.handover_proof()


@pytest.mark.parametrize("mode", ["current", "wrong_receipt", "legacy_owner", "stale_heartbeat"])
def test_reference_native_readback_checks_receipt_and_fresh_owner(monkeypatch, mode):
    from datetime import timedelta

    host = FormalReferenceUpgradeHost()
    now = host.now()
    state = {"pid": 1234, "generation": 7, "phase": "active", "ready": True, "at": now.isoformat(),
             "proof": {"indicator_archive": "calculating", "indicator_archive_receipt": "0" * 64,
                       "market_archive_receipt": "0" * 64, "reference_receipts": "calculation_paused",
                       "reference_retired": True}}
    if mode == "wrong_receipt":
        state["proof"]["indicator_archive_receipt"] = "1" * 64
    elif mode == "legacy_owner":
        state["proof"]["reference_retired"] = False
    elif mode == "stale_heartbeat":
        state["at"] = (now - timedelta(minutes=5)).isoformat()
    monkeypatch.setattr(reference, "read_service_state", lambda *_a, **_k: state)
    monkeypatch.setattr(host, "handover_proof", lambda: {"receipt": "0" * 64})
    assert host._archive_owner(SimpleNamespace(generation=7), 1234) is (mode == "current")


@pytest.mark.parametrize("disabled", [True, False, None])
def test_old_archive_must_exit_and_be_disabled_before_install(monkeypatch, disabled):
    host = object.__new__(FormalReferenceUpgradeHost)
    binding = object()
    checked = []
    monkeypatch.setattr("app.runtime_archive_upgrade.CohortHost._await_old_absent",
                        lambda self, old, pid, **kw: checked.append((old, pid)))
    monkeypatch.setattr(host, "assert_stopped", lambda old: checked.append(old))
    monkeypatch.setattr(host, "_launchd_disabled", lambda old: disabled)
    if disabled is True:
        host.prove_previous_stopped(binding, 137)
    else:
        with pytest.raises(OptionalServiceError, match="FORMAL_REFERENCE_LAUNCHD_NOT_DISABLED"):
            host.prove_previous_stopped(binding, 137)
    assert checked == [(binding, 137), binding]

"""A formal Tick home update cannot restart or rebind another service."""
from dataclasses import replace

import pytest

from app.runtime_bindings import BindingRegistry
from app.runtime_formal_home_activation import apply_activation, plan_activation, rollback_activation
from app.runtime_handover import _read
from app.runtime_optional_service import OptionalServiceError
from test_runtime_formal_home_activation import LocalHomeHost


class LocalUpgradeHost(LocalHomeHost):
    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.old = replace(self.registry.services["home-projection"], enabled=True)
        self.registry = BindingRegistry(1, {**self.registry.services, "home-projection": self.old})
        self.actual = self.registry
        self.install(self.old, {"plist_hex": self.path(self.old).read_bytes().hex()})
        self.owner = self.old
        self.owner_pid = 1234
        self.events = []
        self.drain = None
        self.disabled = False

    def install(self, binding, preimage):
        if binding == getattr(self, "old", None):
            self.exclusive(self.marker(binding), b"enabled\n")
        else:
            super().install(binding, preimage)

    def running_owner(self, binding):
        assert binding == self.owner and not self.disabled and self.drain is None
        return self.owner_pid

    def request_previous_drain(self, binding, request_id):
        assert self.owner == binding
        self.events.append("drain")
        self.drain = request_id

    def wait_previous_parked(self, binding, pid):
        assert self.owner == binding and self.owner_pid == pid and self.drain
        if self.fail == "park":
            raise OSError
        self.events.append("parked")

    def cancel_previous_drain(self, binding, request_id):
        assert self.drain in (None, request_id)
        self.drain = None

    def stop_previous(self, binding, pid):
        assert self.owner == binding and self.owner_pid == pid and self.events[-1] == "parked"
        self.events.append("stop")
        if self.fail == "stop":
            raise OSError
        self.owner = None
        self.disabled = True
        self.prove_previous_stopped(binding, pid)

    def prove_previous_stopped(self, binding, pid):
        assert self.owner is None and self.disabled and pid == self.owner_pid

    def start(self, binding):
        assert self.owner is None and self.disabled
        self.events.append(("start", binding))
        self.owner = binding
        self.disabled = False
        super().start(binding)

    def ready(self, binding):
        return self.owner == binding


def upgrade(host):
    return plan_activation(host, root=host.target.root, tag=host.target.tag, commit=host.target.commit, upgrade=True)


def test_upgrade_drains_only_old_home_and_installs_new_owner(tmp_path):
    host = LocalUpgradeHost(tmp_path)
    plan = upgrade(host)
    assert not host.events
    assert apply_activation(host, plan)["status"] == "switched"
    assert host.events == ["drain", "parked", "stop", ("start", host.target)]
    assert host.owner == host.target
    assert host.actual.services == {**host.registry.services, "home-projection": host.target}
    assert host.marker(host.old).read_bytes() == host.marker(host.target).read_bytes() == b"enabled\n"
    assert apply_activation(host, plan)["status"] == "already_applied"
    assert host.started == 1


@pytest.mark.parametrize("failure", ["park", "during_cas"])
def test_upgrade_restores_proven_old_owner_before_new_start(tmp_path, failure):
    host = LocalUpgradeHost(tmp_path)
    plan = upgrade(host)
    source_plist = host.path(host.old).read_bytes()
    host.fail = failure
    with pytest.raises(OptionalServiceError, match="FORMAL_HOME_ACTIVATION_ROLLED_BACK"):
        apply_activation(host, plan)
    assert host.actual == host.registry
    assert host.owner == host.old and not host.disabled and host.drain is None
    assert host.path(host.old).read_bytes() == source_plist
    assert not host.marker(host.target).exists()
    assert host.started == (failure == "during_cas")
    assert _read(host.directory / "optional-service-operation.json")["phase"] == "rolled_back"


def test_upgrade_never_retries_if_stop_or_new_start_is_unknown(tmp_path):
    (tmp_path / "stopping").mkdir()
    (tmp_path / "starting").mkdir()
    stopping = LocalUpgradeHost(tmp_path / "stopping")
    starting = LocalUpgradeHost(tmp_path / "starting")
    for host, failure in ((stopping, "stop"), (starting, "before_ready")):
        plan = upgrade(host)
        host.fail = failure
        with pytest.raises(OptionalServiceError, match="FORMAL_HOME_ACTIVATION_OUTCOME_UNKNOWN"):
            apply_activation(host, plan)
        with pytest.raises(OptionalServiceError, match="FORMAL_HOME_ACTIVATION_OUTCOME_UNKNOWN"):
            apply_activation(host, plan)
        with pytest.raises(OptionalServiceError, match="FORMAL_HOME_ACTIVATION_OUTCOME_UNKNOWN"):
            rollback_activation(host, plan)
        assert host.events.count("stop") == 1
        assert host.started == (failure == "before_ready")


def test_upgrade_rejects_old_owner_restart_after_plan(tmp_path):
    host = LocalUpgradeHost(tmp_path)
    plan = upgrade(host)
    host.owner_pid += 1
    with pytest.raises(OptionalServiceError, match="FORMAL_HOME_PLAN_DRIFT"):
        apply_activation(host, plan)
    assert not host.events

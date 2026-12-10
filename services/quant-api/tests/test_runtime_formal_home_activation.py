"""Formal Tick activation changes only the disabled home projection owner."""
from dataclasses import asdict, replace
from hashlib import sha256
import plistlib

import pytest

from app.reference_trading.recovery_campaign import digest
from app.runtime_bindings import BindingRegistry
from app.runtime_formal_home_activation import (
    FormalHomeActivationHost,
    apply_activation,
    plan_activation,
    rollback_activation,
)
from app.runtime_handover import _read, _write
from app.runtime_optional_service import OptionalServiceError
from test_runtime_cohort import Host


class LocalHomeHost(FormalHomeActivationHost):
    def __init__(self, tmp_path):
        fixture = Host(tmp_path)
        self.directory = fixture.directory
        self.home = tmp_path / "home"
        self.target_config = self.directory / "market-minute.env"
        self.target_config.write_bytes(b"# guiyi-market-source: rqdata_minute\n")
        api = fixture.old.services["api"]
        self.registry = BindingRegistry(1, {
            **fixture.old.services,
            "home-projection": replace(api, service="home-projection", enabled=False),
        })
        self.target = replace(api, root=str(fixture.root), service="home-projection",
                              tag="v2.0.47", commit="b" * 40, generation=29, enabled=True)
        self.actual = self.registry
        self.started = 0
        self.halted = 0
        self.fail = None
        old = self.registry.services["home-projection"]
        self.path(old).parent.mkdir(parents=True)
        old_plist = plistlib.loads(self.plist(old))
        old_plist["ThrottleInterval"] = 25
        self.path(old).write_bytes(plistlib.dumps(old_plist))

    def bindings(self):
        return self.actual

    def binding_hash(self):
        return digest(asdict(self.actual))

    def candidate(self, registry, **_):
        return self.target

    def config_proof(self):
        return sha256(self.target_config.read_bytes()).hexdigest()

    def assert_disabled(self, binding):
        assert binding.service == "home-projection"
        assert self.started == 0

    def start(self, binding):
        self.started += 1
        if self.fail == "before_ready":
            raise OSError

    def ready(self, binding):
        return True

    def halt(self, binding):
        self.halted += 1

    def commit(self, registry, expected):
        assert expected == self.binding_hash()
        self.actual = registry
        if self.fail == "during_cas":
            self.fail = None
            raise OSError


def plan(host):
    return plan_activation(host, root=host.target.root, tag=host.target.tag, commit=host.target.commit)


def test_activation_changes_only_home_and_preserves_tick_environment(tmp_path):
    host = LocalHomeHost(tmp_path)
    original = host.bindings()
    reviewed = plan(host)
    assert host.bindings() == original and not host.started
    assert "plist_hex" not in reviewed
    assert apply_activation(host, reviewed)["status"] == "switched"
    assert host.started == 1
    assert host.bindings().services == {**original.services, "home-projection": host.target}
    installed = plistlib.loads(host.path(host.target).read_bytes())
    assert installed["EnvironmentVariables"]["GUIYI_RUNTIME_ENV"] == str(host.target_config)
    assert host.marker(host.target).read_bytes() == b"enabled\n"
    assert apply_activation(host, reviewed)["status"] == "already_applied"
    assert host.started == 1


def test_activation_rejects_preimage_drift_and_private_plist_keys(tmp_path):
    host = LocalHomeHost(tmp_path)
    reviewed = plan(host)
    target_plist = host.path(host.target)
    payload = plistlib.loads(target_plist.read_bytes())
    payload["ThrottleInterval"] = 26
    target_plist.write_bytes(plistlib.dumps(payload))
    with pytest.raises(OptionalServiceError, match="FORMAL_HOME_PLAN_DRIFT"):
        apply_activation(host, reviewed)
    payload["EnvironmentVariables"]["TEST_SECRET_EXAMPLE"] = "must not be exported"
    target_plist.write_bytes(plistlib.dumps(payload))
    with pytest.raises(OptionalServiceError, match="FORMAL_HOME_DISABLED_PLIST_UNPROVEN") as error:
        plan(host)
    assert "must not be exported" not in str(error.value)
    assert host.started == 0


def test_prestart_failure_restores_registry_and_plist(tmp_path):
    host = LocalHomeHost(tmp_path)
    original = host.bindings()
    old_plist = host.path(host.target).read_bytes()
    host.fail = "during_cas"
    with pytest.raises(OptionalServiceError, match="FORMAL_HOME_ACTIVATION_ROLLED_BACK"):
        apply_activation(host, plan(host))
    assert host.bindings() == original
    assert host.path(host.target).read_bytes() == old_plist
    assert not host.marker(host.target).exists()
    assert host.started == 0


def test_indeterminate_start_never_retries_or_rolls_back(tmp_path):
    host = LocalHomeHost(tmp_path)
    reviewed = plan(host)
    host.fail = "before_ready"
    with pytest.raises(OptionalServiceError, match="FORMAL_HOME_ACTIVATION_OUTCOME_UNKNOWN"):
        apply_activation(host, reviewed)
    assert host.started == host.halted == 1
    assert host.bindings().services["home-projection"] == host.target
    with pytest.raises(OptionalServiceError, match="FORMAL_HOME_ACTIVATION_OUTCOME_UNKNOWN"):
        apply_activation(host, reviewed)
    with pytest.raises(OptionalServiceError, match="FORMAL_HOME_ACTIVATION_OUTCOME_UNKNOWN"):
        rollback_activation(host, reviewed)
    assert host.started == 1


def test_durable_prepared_record_can_be_rolled_back(tmp_path):
    host = LocalHomeHost(tmp_path)
    reviewed = plan(host)
    previous = host.path(host.target).read_bytes()
    journal = host.directory / "optional-service-operation.json"
    _write(journal, {"schema_version": 1, "phase": "prepared", "plan_sha256": reviewed["plan_sha256"],
                     "plan": reviewed, "previous_plist_hex": previous.hex()})
    host.install_transition(host.target, previous)
    host.actual = BindingRegistry(1, {**host.registry.services, "home-projection": host.target})
    assert rollback_activation(host, reviewed)["status"] == "rolled_back"
    assert host.bindings() == host.registry
    assert host.path(host.target).read_bytes() == previous
    assert not host.marker(host.target).exists()
    assert _read(journal)["phase"] == "rolled_back"


def test_formal_minute_config_drift_is_rejected_before_install(tmp_path):
    host = LocalHomeHost(tmp_path)
    reviewed = plan(host)
    before = host.path(host.target).read_bytes()
    host.target_config.write_bytes(b"changed formal config")
    with pytest.raises(OptionalServiceError, match="FORMAL_HOME_PLAN_DRIFT"):
        apply_activation(host, reviewed)
    assert host.path(host.target).read_bytes() == before
    assert host.bindings() == host.registry
    assert not host.started

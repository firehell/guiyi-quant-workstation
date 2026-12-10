"""Activate or upgrade only the homepage owner at a compatible formal Tick release."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import re
import sys
from time import monotonic, sleep
from uuid import uuid4

from app.core.env import PROJECT_ROOT
from app.reference_trading.recovery_campaign import digest
from app.runtime_bindings import BindingRegistry, ServiceBinding, verify_release
from app.runtime_bootstrap import parse_disabled_states
from app.runtime_cohort import _require_forward_application_release
from app.runtime_cohort_host import CohortHost
from app.runtime_deployment import _launchctl, assert_no_unknown_deployment
from app.runtime_fault_recovery import FaultRecoveryError
from app.runtime_fault_recovery_host import FaultRecoveryHost
from app.runtime_handover import (
    _read, _write, cancel_drain, deployment_lock, owner_lock_available, read_service_state, request_drain,
)
from app.runtime_identity import (
    file_snapshot, launchd_environments, read_command, read_launchd_service, verify_loaded_service,
)
from app.runtime_market_cohort_host import _MINUTE_MARKER, _private_configuration
from app.runtime_optional_service import OptionalServiceError, OptionalServiceHost, require
from app.version import APP_VERSION


SERVICE = "home-projection"
KIND = "formal_minute_home_activation_v1"
UPGRADE_KIND = "formal_minute_home_upgrade_v1"
TTL = timedelta(minutes=15)
UNKNOWN = "FORMAL_HOME_ACTIVATION_OUTCOME_UNKNOWN"


class FormalHomeActivationHost(OptionalServiceHost):
    service = SERVICE
    activation_kind = KIND
    upgrade_kind = UPGRADE_KIND

    def handover_proof(self):
        return None

    def switch_guard(self):
        return nullcontext()

    def __init__(self):
        super().__init__()
        self.target_config = self.directory / "market-minute.env"

    def verify_forward_version(self, tag, registry):
        _require_forward_application_release(tag, registry)

    def candidate(self, registry, *, root, tag, commit):
        from app.compute_runtime.artifact import require_locked_core

        root = Path(root)
        require(tag == f"v{APP_VERSION}", "FORMAL_HOME_RELEASE_VERSION_UNPROVEN")
        require(root == PROJECT_ROOT and not os.path.lexists(root / ".env")
                and Path(sys.prefix).resolve() == (root / "services/quant-api/.venv").resolve(),
                "FORMAL_HOME_RELEASE_ROOT_UNPROVEN")
        verify_release(root, tag, commit)
        self.verify_forward_version(tag, registry)
        previous = registry.services[self.service]
        verify_release(Path(previous.root), previous.tag, previous.commit)
        api = registry.services["api"]
        require(api.enabled and all(item.contracts == api.contracts for item in registry.services.values() if item.enabled),
                "FORMAL_HOME_PEER_CONTRACTS_UNPROVEN")
        require_locked_core()
        for name in ("api", "web"):
            peer = registry.services[name]
            peer_root = Path(peer.root)
            verify_release(peer_root, peer.tag, peer.commit)
            loaded = read_launchd_service(peer.label, root=peer_root)
            require(peer.enabled and loaded is not None, "FORMAL_HOME_PEER_IDENTITY_UNPROVEN")
            verify_loaded_service(loaded, root=peer_root, commit=peer.commit, working_directory=self.home)
            require(self._declares_minute(peer, loaded), "FORMAL_HOME_PEER_IDENTITY_UNPROVEN")
        candidate = replace(api, service=self.service, root=str(root), tag=tag, commit=commit,
                            generation=max(item.generation for item in registry.services.values()) + 1,
                            launchd_label=None)
        self.verify(candidate)
        return candidate

    def _declares_minute(self, binding, loaded):
        return any(env.get("GUIYI_RUNTIME_ENV") == str(self.target_config)
                   and env.get("GUIYI_RUNTIME_TAG") == binding.tag
                   and env.get("GUIYI_RUNTIME_GENERATION") == str(binding.generation)
                   for env in launchd_environments(loaded))

    def ready(self, binding):
        if not super().ready(binding):
            return False
        loaded = read_launchd_service(binding.label, root=Path(binding.root))
        return loaded is not None and self._declares_minute(binding, loaded)

    def config_proof(self):
        content, _ = _private_configuration(self.target_config)
        require(content.splitlines().count(_MINUTE_MARKER) == 1, "FORMAL_HOME_TICK_CONFIG_UNPROVEN")
        return sha256(content).hexdigest()

    def _launchd_disabled(self, binding):
        output = read_command(["/bin/launchctl", "print-disabled", f"gui/{os.getuid()}"],
                              root=Path(binding.root))
        return parse_disabled_states(output.encode()).get(binding.label)

    def assert_disabled(self, binding):
        self.assert_stopped(binding)
        require(self._launchd_disabled(binding) is True, "FORMAL_HOME_LAUNCHD_NOT_DISABLED")

    def _current_drain(self, binding):
        control = _read(self.directory / f"{self.service}.handover.json")
        if control is None:
            return None
        require(control.get("schema_version") == 1 and control.get("service") == self.service
                and control.get("phase") in {"drain", "cancelled"} and type(control.get("generation")) is int
                and re.fullmatch(r"[0-9a-f]{32}", str(control.get("request_id"))) is not None,
                "FORMAL_HOME_PREVIOUS_DRAIN_UNPROVEN")
        if control["generation"] == binding.generation and control["phase"] == "drain":
            return control["request_id"]
        return None

    def _owner_pid(self, binding, phase):
        state = read_service_state(self.service, runtime_dir=self.directory)
        if not state or state.get("generation") != binding.generation or state.get("phase") != phase:
            return None
        loaded = read_launchd_service(binding.label, root=Path(binding.root))
        if loaded is None:
            return None
        fields = verify_loaded_service(loaded, root=Path(binding.root), commit=binding.commit)
        pid = state.get("pid")
        require(type(pid) is int and pid > 1 and str(pid) == fields.get("pid") and self._declares_minute(binding, loaded),
                "FORMAL_HOME_PREVIOUS_OWNER_UNPROVEN")
        return pid

    def running_owner(self, binding):
        pid = self._owner_pid(binding, "active")
        require(pid is not None and self._launchd_disabled(binding) is False and self._current_drain(binding) is None
                and not owner_lock_available(self.service, runtime_dir=self.directory),
                "FORMAL_HOME_PREVIOUS_OWNER_UNPROVEN")
        return pid

    def request_previous_drain(self, binding, request_id):
        require(self._current_drain(binding) is None, "FORMAL_HOME_PREVIOUS_DRAIN_UNPROVEN")
        request_drain(self.service, generation=binding.generation, runtime_dir=self.directory, request_id=request_id)

    def _previous_parked(self, binding, pid):
        return (self._owner_pid(binding, "parked") == pid
                and owner_lock_available(self.service, runtime_dir=self.directory))

    def wait_previous_parked(self, binding, pid):
        deadline = monotonic() + 30
        while monotonic() < deadline:
            if self._previous_parked(binding, pid):
                return
            sleep(0.1)
        raise OptionalServiceError("FORMAL_HOME_PREVIOUS_DRAIN_TIMEOUT")

    def cancel_previous_drain(self, binding, request_id):
        current = self._current_drain(binding)
        if current is not None:
            require(current == request_id, "FORMAL_HOME_PREVIOUS_DRAIN_UNPROVEN")
            cancel_drain(self.service, runtime_dir=self.directory, request_id=request_id)

    def definition_absent(self, binding):
        return read_launchd_service(binding.label, root=Path(binding.root)) is None

    def prove_previous_stopped(self, binding, pid):
        CohortHost._await_old_absent(self, binding, pid, deadline=monotonic() + 15)
        self.assert_disabled(binding)

    def stop_previous(self, binding, pid):
        require(self._previous_parked(binding, pid), "FORMAL_HOME_PREVIOUS_OWNER_UNPROVEN")
        label = f"gui/{os.getuid()}/{binding.label}"
        _launchctl("disable", label)
        require(self._previous_parked(binding, pid), "FORMAL_HOME_PREVIOUS_OWNER_UNPROVEN")
        _launchctl("bootout", label)
        self.prove_previous_stopped(binding, pid)

    def previous_plist(self, binding):
        raw, _ = file_snapshot(self.path(binding), limit=8192)
        payload = plistlib.loads(raw)
        try:
            FaultRecoveryHost.verify_plist(self, binding, payload)
        except FaultRecoveryError:
            raise OptionalServiceError("FORMAL_HOME_DISABLED_PLIST_UNPROVEN") from None
        require(payload.get("Disabled") is True and payload.get("Program", "/bin/bash") == "/bin/bash"
                and payload["EnvironmentVariables"].get("GUIYI_RUNTIME_ENV") == str(self.target_config),
                "FORMAL_HOME_DISABLED_PLIST_UNPROVEN")
        return raw

    def plist(self, binding):
        payload = plistlib.loads(super().plist(binding))
        payload["EnvironmentVariables"]["GUIYI_RUNTIME_ENV"] = str(self.target_config)
        return plistlib.dumps(payload)

    def install_transition(self, binding, previous_plist):
        path = self.path(binding)
        require(self.contents(path) == previous_plist and self.contents(self.marker(binding)) is None,
                "FORMAL_HOME_PLAN_DRIFT")
        CohortHost._replace_plist(path, self.plist(binding))
        self.install(binding, {"plist_hex": self.plist(binding).hex(), "marker_hex": None, "loaded": False})

    def restore_transition(self, binding, previous_plist):
        marker = self.marker(binding)
        path = self.path(binding)
        current_marker, current_plist = self.contents(marker), self.contents(path)
        require(current_marker in (None, b"enabled\n") and current_plist in (previous_plist, self.plist(binding)),
                "FORMAL_HOME_ROLLBACK_DRIFT")
        if current_marker is not None:
            marker.unlink()
            fd = os.open(marker.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        if current_plist != previous_plist:
            CohortHost._replace_plist(path, previous_plist)


def _peer_identity(registry, service):
    return digest({name: asdict(item) for name, item in registry.services.items() if name != service})


def _journal(host):
    return host.directory / "optional-service-operation.json"


def plan_activation(host, *, root, tag, commit, upgrade=False):
    registry = host.bindings()
    expected = host.binding_hash()
    require(registry is not None, "FORMAL_HOME_BINDING_MISSING")
    require(upgrade or host.activation_kind is not None, "FORMAL_HOME_PLAN_INVALID")
    previous = registry.services.get(host.service)
    require(previous is not None and previous.enabled is upgrade and previous.launchd_label is None,
            "FORMAL_HOME_ENABLED_BINDING_REQUIRED" if upgrade else "FORMAL_HOME_DISABLED_BINDING_REQUIRED")
    binding = host.candidate(registry, root=root, tag=tag, commit=commit)
    if upgrade:
        old_pid = host.running_owner(previous)
    else:
        host.assert_disabled(previous)
    old_marker = b"enabled\n" if upgrade else None
    require(host.contents(host.marker(previous)) == old_marker and host.contents(host.marker(binding)) is None,
            "FORMAL_HOME_UNEXPECTED_ENABLE_MARKER")
    plist_sha256 = sha256(host.previous_plist(previous)).hexdigest()
    config_sha256 = host.config_proof()
    require(host.bindings() == registry and host.binding_hash() == expected, "FORMAL_HOME_PLAN_DRIFT")
    now = host.now()
    plan = {
        "kind": host.upgrade_kind if upgrade else host.activation_kind, "schema_version": 1,
        "previous_binding": asdict(previous), "new_binding": asdict(binding),
        "registry_sha256": expected, "peer_sha256": _peer_identity(registry, host.service), "plist_sha256": plist_sha256,
        "config_sha256": config_sha256, "created_at": now.isoformat(), "expires_at": (now + TTL).isoformat(),
    }
    proof = host.handover_proof()
    if proof is not None:
        plan["handover_proof"] = proof
    if upgrade:
        require(host.running_owner(previous) == old_pid, "FORMAL_HOME_PLAN_DRIFT")
        plan["old_pid"] = old_pid
    return {**plan, "plan_sha256": digest(plan)}


def _validated_bindings(host, plan):
    require(plan.get("kind") in {kind for kind in (host.activation_kind, host.upgrade_kind) if kind} and plan.get("schema_version") == 1
            and plan.get("plan_sha256") == digest({k: v for k, v in plan.items() if k != "plan_sha256"}),
            "FORMAL_HOME_PLAN_INVALID")
    previous = ServiceBinding(**plan["previous_binding"])
    target = ServiceBinding(**plan["new_binding"])
    upgrade = plan["kind"] == host.upgrade_kind
    require(previous.service == target.service == host.service and previous.enabled is upgrade and target.enabled
            and previous.launchd_label is None and target.launchd_label is None, "FORMAL_HOME_PLAN_INVALID")
    require(not upgrade or (type(plan.get("old_pid")) is int and plan["old_pid"] > 1),
            "FORMAL_HOME_PLAN_INVALID")
    return previous, target


def _rollback_upgrade(host, plan, record, previous, target, before):
    path = _journal(host)
    require(host.config_proof() == plan["config_sha256"] and host.contents(host.marker(previous)) == b"enabled\n",
            "FORMAL_HOME_ROLLBACK_DRIFT")
    current = host.bindings()
    require(current is not None and _peer_identity(current, host.service) == plan["peer_sha256"]
            and current.services.get(host.service) in (previous, target), "FORMAL_HOME_ROLLBACK_DRIFT")
    request = record["drain_request"]
    if record["phase"] == "draining":
        require(current.services.get(host.service) == previous and host.contents(host.path(previous)) == before
                and host.contents(host.marker(target)) is None, "FORMAL_HOME_ROLLBACK_DRIFT")
        host.cancel_previous_drain(previous, request)
        require(host.ready(previous) and host.running_owner(previous) == plan["old_pid"], UNKNOWN)
    else:
        try:
            host.prove_previous_stopped(previous, plan["old_pid"])
        except Exception:
            raise OptionalServiceError(UNKNOWN) from None
        host.restore_transition(target, before)
        restored = BindingRegistry(1, {**current.services, host.service: previous})
        if current != restored:
            host.commit(restored, host.binding_hash())
        require(host.bindings() == restored, "FORMAL_HOME_ROLLBACK_DRIFT")
        host.cancel_previous_drain(previous, request)
        _write(path, {**record, "phase": "rollback_starting"})
        try:
            host.start(previous)
            require(host.ready(previous) and host.bindings() == restored
                    and host.contents(host.path(previous)) == before, UNKNOWN)
        except Exception:
            _halt_unknown(host, path, record, previous)
            raise OptionalServiceError(UNKNOWN) from None
    _write(path, {**record, "phase": "rolled_back"})
    return {"status": "rolled_back", "service": host.service}


def rollback_activation(host, plan):
    previous, target = _validated_bindings(host, plan)
    path = _journal(host)
    record = _read(path)
    phases = {"draining", "stopping", "prepared"} if previous.enabled else {"prepared"}
    require(record is not None and record.get("phase") in phases and record.get("plan") == plan, UNKNOWN)
    before = bytes.fromhex(record["previous_plist_hex"])
    require(sha256(before).hexdigest() == plan["plist_sha256"], "FORMAL_HOME_ROLLBACK_DRIFT")
    if previous.enabled:
        return _rollback_upgrade(host, plan, record, previous, target, before)
    host.assert_disabled(target)
    current = host.bindings()
    require(_peer_identity(current, host.service) == plan["peer_sha256"] and current.services.get(host.service) in (previous, target),
            "FORMAL_HOME_ROLLBACK_DRIFT")
    host.restore_transition(target, before)
    restored = BindingRegistry(1, {**current.services, host.service: previous})
    if current != restored:
        host.commit(restored, host.binding_hash())
    require(host.bindings() == restored, "FORMAL_HOME_ROLLBACK_DRIFT")
    _write(path, {**record, "phase": "rolled_back"})
    return {"status": "rolled_back", "service": host.service}


def _readback(host, plan, target):
    current = host.bindings()
    require(current is not None and _peer_identity(current, host.service) == plan["peer_sha256"]
            and current.services.get(host.service) == target and host.contents(host.path(target)) == host.plist(target)
            and host.contents(host.marker(target)) == b"enabled\n"
            and host.config_proof() == plan["config_sha256"], "FORMAL_HOME_ACTIVATION_READBACK_DRIFT")


def _verify_handover_proof(host, plan):
    require(host.handover_proof() == plan.get("handover_proof"), "FORMAL_HOME_HANDOVER_PROOF_CHANGED")


def _halt_unknown(host, path, record, binding):
    try:
        _write(path, {**record, "phase": "outcome_unknown"})
    finally:
        try:
            host.halt(binding)
        except Exception:
            pass


def _drain_and_stop(host, plan, record, previous):
    path = _journal(host)
    request_id = uuid4().hex
    record = {**record, "phase": "draining", "drain_request": request_id}
    _write(path, record)
    try:
        require(host.running_owner(previous) == plan["old_pid"], "FORMAL_HOME_PLAN_DRIFT")
        host.request_previous_drain(previous, request_id)
        host.wait_previous_parked(previous, plan["old_pid"])
    except Exception:
        try:
            rollback_activation(host, plan)
        except Exception:
            raise OptionalServiceError(UNKNOWN) from None
        raise OptionalServiceError("FORMAL_HOME_ACTIVATION_ROLLED_BACK") from None
    _write(path, {**record, "phase": "stopping"})
    try:
        host.stop_previous(previous, plan["old_pid"])
    except Exception:
        # The stop attempt may still be taking effect. Rollback requires proof of exit.
        raise OptionalServiceError(UNKNOWN) from None
    return {**record, "phase": "prepared"}


def apply_activation(host, plan):
    previous, target = _validated_bindings(host, plan)
    path = _journal(host)
    record = _read(path)
    if record and record.get("plan") == plan and record.get("phase") == "switched":
        _readback(host, plan, target)
        require(host.ready(target), "FORMAL_HOME_OWNER_NOT_READY")
        return {"status": "already_applied", "service": host.service, "tag": target.tag, "generation": target.generation}
    require(record is None or record.get("phase") in {"switched", "rolled_back"}, UNKNOWN)
    created, expires = (datetime.fromisoformat(plan[key]) for key in ("created_at", "expires_at"))
    require(expires - created == TTL and created <= host.now() < expires, "FORMAL_HOME_PLAN_EXPIRED")
    fresh = plan_activation(host, root=target.root, tag=target.tag, commit=target.commit, upgrade=previous.enabled)
    time_fields = {"created_at", "expires_at", "plan_sha256"}
    require({key: value for key, value in plan.items() if key not in time_fields}
            == {key: value for key, value in fresh.items() if key not in time_fields}, "FORMAL_HOME_PLAN_DRIFT")
    old_plist = host.previous_plist(previous)
    require(sha256(old_plist).hexdigest() == plan["plist_sha256"], "FORMAL_HOME_PLAN_DRIFT")
    old = host.bindings()
    require(host.binding_hash() == plan["registry_sha256"], "FORMAL_HOME_PLAN_DRIFT")
    new = BindingRegistry(1, {**old.services, host.service: target})
    record = {"schema_version": 1, "phase": "prepared", "plan_sha256": plan["plan_sha256"],
              "plan": plan, "previous_plist_hex": old_plist.hex()}
    if previous.enabled:
        record = _drain_and_stop(host, plan, record, previous)
    _write(path, record)
    try:
        _verify_handover_proof(host, plan)
        host.install_transition(target, old_plist)
        _verify_handover_proof(host, plan)
        host.commit(new, plan["registry_sha256"])
        _readback(host, plan, target)
        _write(path, {**record, "phase": "starting"})
    except Exception:
        # No launchd command was issued. A durable starting intent is held for explicit readback.
        if (_read(path) or {}).get("phase") != "prepared":
            raise OptionalServiceError(UNKNOWN) from None
        try:
            rollback_activation(host, plan)
        except Exception:
            raise OptionalServiceError(UNKNOWN) from None
        raise OptionalServiceError("FORMAL_HOME_ACTIVATION_ROLLED_BACK") from None
    try:
        host.start(target)
        require(host.ready(target), "FORMAL_HOME_OWNER_NOT_READY")
        _readback(host, plan, target)
        _verify_handover_proof(host, plan)
        _write(path, {**record, "phase": "switched"})
    except Exception:
        _halt_unknown(host, path, record, target)
        raise OptionalServiceError(UNKNOWN) from None
    return {"status": "switched", "service": host.service, "tag": target.tag, "generation": target.generation}


def main(argv=None, *, host_class=FormalHomeActivationHost, description=__doc__):
    parser = argparse.ArgumentParser(description=description)
    commands = parser.add_subparsers(dest="mode", required=True)
    plan_args = commands.add_parser("plan")
    plan_args.add_argument("--tag", required=True)
    if host_class.activation_kind is not None:
        plan_args.add_argument("--upgrade", action="store_true", help="replace the running formal home owner")
    plan_args.add_argument("--commit", required=True)
    for mode in ("apply", "rollback"):
        commands.add_parser(mode).add_argument("--plan", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        host = host_class()
        if args.mode == "plan":
            assert_no_unknown_deployment()
            result = plan_activation(host, root=PROJECT_ROOT, tag=args.tag, commit=args.commit,
                                     upgrade=getattr(args, "upgrade", True))
        else:
            with deployment_lock():
                assert_no_unknown_deployment(allow_optional=True)
                plan = _read(args.plan)
                require(plan is not None, "FORMAL_HOME_PLAN_MISSING")
                require(Path(plan["new_binding"]["root"]) == PROJECT_ROOT, "FORMAL_HOME_RELEASE_ROOT_UNPROVEN")
                action = apply_activation if args.mode == "apply" else rollback_activation
                with host.switch_guard():
                    result = action(host, plan)
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception as exc:
        code = str(exc)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,90}", code):
            code = "FORMAL_HOME_ACTIVATION_BLOCKED"
        if host_class.service != SERVICE and code.startswith("FORMAL_HOME_"):
            code = "FORMAL_REFERENCE_" + code.removeprefix("FORMAL_HOME_")
        print(json.dumps({"status": "blocked", "code": code}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

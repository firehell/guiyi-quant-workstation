"""Activate the disabled homepage owner at a compatible formal Tick release."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import re
import sys

from app.core.env import PROJECT_ROOT
from app.reference_trading.recovery_campaign import digest
from app.runtime_bindings import BindingRegistry, ServiceBinding, verify_release
from app.runtime_bootstrap import parse_disabled_states
from app.runtime_cohort import _require_forward_application_release
from app.runtime_cohort_host import CohortHost
from app.runtime_deployment import assert_no_unknown_deployment
from app.runtime_fault_recovery import FaultRecoveryError
from app.runtime_fault_recovery_host import FaultRecoveryHost
from app.runtime_handover import _read, _write, deployment_lock
from app.runtime_identity import (
    file_snapshot, launchd_environments, read_command, read_launchd_service, verify_loaded_service,
)
from app.runtime_market_cohort_host import _TICK_MARKER, _private_configuration
from app.runtime_optional_service import OptionalServiceError, OptionalServiceHost, require
from app.version import APP_VERSION


SERVICE = "home-projection"
KIND = "formal_tick_home_activation_v1"
TTL = timedelta(minutes=15)
UNKNOWN = "FORMAL_HOME_ACTIVATION_OUTCOME_UNKNOWN"


class FormalHomeActivationHost(OptionalServiceHost):
    def __init__(self):
        super().__init__()
        self.target_config = self.directory / "market-tick.env"

    def candidate(self, registry, *, root, tag, commit):
        from app.compute_runtime.artifact import require_locked_core

        root = Path(root)
        require(tag == f"v{APP_VERSION}", "FORMAL_HOME_RELEASE_VERSION_UNPROVEN")
        require(root == PROJECT_ROOT and not os.path.lexists(root / ".env")
                and Path(sys.prefix).resolve() == (root / "services/quant-api/.venv").resolve(),
                "FORMAL_HOME_RELEASE_ROOT_UNPROVEN")
        verify_release(root, tag, commit)
        _require_forward_application_release(tag, registry)
        previous = registry.services[SERVICE]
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
            require(self._declares_tick(peer, loaded), "FORMAL_HOME_PEER_IDENTITY_UNPROVEN")
        candidate = replace(api, service=SERVICE, root=str(root), tag=tag, commit=commit,
                            generation=max(item.generation for item in registry.services.values()) + 1,
                            launchd_label=None)
        self.verify(candidate)
        return candidate

    def _declares_tick(self, binding, loaded):
        return any(env.get("GUIYI_RUNTIME_ENV") == str(self.target_config)
                   and env.get("GUIYI_RUNTIME_TAG") == binding.tag
                   and env.get("GUIYI_RUNTIME_GENERATION") == str(binding.generation)
                   for env in launchd_environments(loaded))

    def ready(self, binding):
        if not super().ready(binding):
            return False
        loaded = read_launchd_service(binding.label, root=Path(binding.root))
        return loaded is not None and self._declares_tick(binding, loaded)

    def config_proof(self):
        content, _ = _private_configuration(self.target_config)
        require(content.splitlines().count(_TICK_MARKER) == 1, "FORMAL_HOME_TICK_CONFIG_UNPROVEN")
        return sha256(content).hexdigest()

    def assert_disabled(self, binding):
        self.assert_stopped(binding)
        output = read_command(["/bin/launchctl", "print-disabled", f"gui/{os.getuid()}"],
                              root=Path(binding.root))
        require(parse_disabled_states(output.encode()).get(binding.label) is True, "FORMAL_HOME_LAUNCHD_NOT_DISABLED")

    def previous_plist(self, binding):
        raw, _ = file_snapshot(self.path(binding), limit=8192)
        payload = plistlib.loads(raw)
        environment = dict(payload.get("EnvironmentVariables", {}))
        require(payload.get("Disabled") is True and payload.get("Program", "/bin/bash") == "/bin/bash"
                and environment.pop("GUIYI_RUNTIME_ENV", None) == str(self.target_config),
                "FORMAL_HOME_DISABLED_PLIST_UNPROVEN")
        try:
            FaultRecoveryHost.verify_plist(self, binding, {**payload, "EnvironmentVariables": environment})
        except FaultRecoveryError:
            raise OptionalServiceError("FORMAL_HOME_DISABLED_PLIST_UNPROVEN") from None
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


def _peer_identity(registry):
    return digest({name: asdict(item) for name, item in registry.services.items() if name != SERVICE})


def _journal(host):
    return host.directory / "optional-service-operation.json"


def plan_activation(host, *, root, tag, commit):
    registry = host.bindings()
    expected = host.binding_hash()
    require(registry is not None, "FORMAL_HOME_BINDING_MISSING")
    previous = registry.services.get(SERVICE)
    require(previous is not None and not previous.enabled and previous.launchd_label is None,
            "FORMAL_HOME_DISABLED_BINDING_REQUIRED")
    binding = host.candidate(registry, root=root, tag=tag, commit=commit)
    host.assert_disabled(previous)
    for item in (previous, binding):
        require(host.contents(host.marker(item)) is None, "FORMAL_HOME_UNEXPECTED_ENABLE_MARKER")
    plist_sha256 = sha256(host.previous_plist(previous)).hexdigest()
    config_sha256 = host.config_proof()
    require(host.bindings() == registry and host.binding_hash() == expected, "FORMAL_HOME_PLAN_DRIFT")
    now = host.now()
    plan = {
        "kind": KIND, "schema_version": 1, "previous_binding": asdict(previous), "new_binding": asdict(binding),
        "registry_sha256": expected, "peer_sha256": _peer_identity(registry), "plist_sha256": plist_sha256,
        "config_sha256": config_sha256, "created_at": now.isoformat(), "expires_at": (now + TTL).isoformat(),
    }
    return {**plan, "plan_sha256": digest(plan)}


def _validated_bindings(plan):
    require(plan.get("kind") == KIND and plan.get("schema_version") == 1
            and plan.get("plan_sha256") == digest({k: v for k, v in plan.items() if k != "plan_sha256"}),
            "FORMAL_HOME_PLAN_INVALID")
    previous = ServiceBinding(**plan["previous_binding"])
    target = ServiceBinding(**plan["new_binding"])
    require(previous.service == target.service == SERVICE and not previous.enabled and target.enabled
            and previous.launchd_label is None and target.launchd_label is None, "FORMAL_HOME_PLAN_INVALID")
    return previous, target


def rollback_activation(host, plan):
    previous, target = _validated_bindings(plan)
    path = _journal(host)
    record = _read(path)
    require(record is not None and record.get("phase") == "prepared" and record.get("plan") == plan, UNKNOWN)
    before = bytes.fromhex(record["previous_plist_hex"])
    require(sha256(before).hexdigest() == plan["plist_sha256"], "FORMAL_HOME_ROLLBACK_DRIFT")
    host.assert_disabled(target)
    current = host.bindings()
    require(_peer_identity(current) == plan["peer_sha256"] and current.services.get(SERVICE) in (previous, target),
            "FORMAL_HOME_ROLLBACK_DRIFT")
    host.restore_transition(target, before)
    restored = BindingRegistry(1, {**current.services, SERVICE: previous})
    if current != restored:
        host.commit(restored, host.binding_hash())
    require(host.bindings() == restored, "FORMAL_HOME_ROLLBACK_DRIFT")
    _write(path, {**record, "phase": "rolled_back"})
    return {"status": "rolled_back", "service": SERVICE}


def _readback(host, plan, target):
    current = host.bindings()
    require(current is not None and _peer_identity(current) == plan["peer_sha256"]
            and current.services.get(SERVICE) == target and host.contents(host.path(target)) == host.plist(target)
            and host.contents(host.marker(target)) == b"enabled\n"
            and host.config_proof() == plan["config_sha256"], "FORMAL_HOME_ACTIVATION_READBACK_DRIFT")


def apply_activation(host, plan):
    previous, target = _validated_bindings(plan)
    path = _journal(host)
    record = _read(path)
    if record and record.get("plan") == plan and record.get("phase") == "switched":
        _readback(host, plan, target)
        require(host.ready(target), "FORMAL_HOME_OWNER_NOT_READY")
        return {"status": "already_applied", "service": SERVICE, "tag": target.tag, "generation": target.generation}
    require(record is None or record.get("phase") in {"switched", "rolled_back"}, UNKNOWN)
    created, expires = (datetime.fromisoformat(plan[key]) for key in ("created_at", "expires_at"))
    require(expires - created == TTL and created <= host.now() < expires, "FORMAL_HOME_PLAN_EXPIRED")
    fresh = plan_activation(host, root=target.root, tag=target.tag, commit=target.commit)
    time_fields = {"created_at", "expires_at", "plan_sha256"}
    require({key: value for key, value in plan.items() if key not in time_fields}
            == {key: value for key, value in fresh.items() if key not in time_fields}, "FORMAL_HOME_PLAN_DRIFT")
    old_plist = host.previous_plist(previous)
    require(sha256(old_plist).hexdigest() == plan["plist_sha256"], "FORMAL_HOME_PLAN_DRIFT")
    old = host.bindings()
    require(host.binding_hash() == plan["registry_sha256"], "FORMAL_HOME_PLAN_DRIFT")
    new = BindingRegistry(1, {**old.services, SERVICE: target})
    record = {"schema_version": 1, "phase": "prepared", "plan_sha256": plan["plan_sha256"],
              "plan": plan, "previous_plist_hex": old_plist.hex()}
    _write(path, record)
    try:
        host.install_transition(target, old_plist)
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
        _write(path, {**record, "phase": "switched"})
    except Exception:
        try:
            _write(path, {**record, "phase": "outcome_unknown"})
        finally:
            try:
                host.halt(target)
            except Exception:
                pass
        raise OptionalServiceError(UNKNOWN) from None
    return {"status": "switched", "service": SERVICE, "tag": target.tag, "generation": target.generation}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    plan_args = commands.add_parser("plan")
    plan_args.add_argument("--tag", required=True)
    plan_args.add_argument("--commit", required=True)
    for mode in ("apply", "rollback"):
        commands.add_parser(mode).add_argument("--plan", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        host = FormalHomeActivationHost()
        if args.mode == "plan":
            assert_no_unknown_deployment()
            result = plan_activation(host, root=PROJECT_ROOT, tag=args.tag, commit=args.commit)
        else:
            with deployment_lock():
                assert_no_unknown_deployment(allow_optional=True)
                plan = _read(args.plan)
                require(plan is not None, "FORMAL_HOME_PLAN_MISSING")
                require(Path(plan["new_binding"]["root"]) == PROJECT_ROOT, "FORMAL_HOME_RELEASE_ROOT_UNPROVEN")
                action = apply_activation if args.mode == "apply" else rollback_activation
                result = action(host, plan)
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception as exc:
        code = str(exc)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,90}", code):
            code = "FORMAL_HOME_ACTIVATION_BLOCKED"
        print(json.dumps({"status": "blocked", "code": code}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

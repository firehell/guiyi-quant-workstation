from datetime import UTC, datetime
from hashlib import sha256
import plistlib

import pytest

from app.runtime_bindings import (
    BindingRegistry,
    ServiceBinding,
    CONTRACTS,
    authorized_program_arguments,
)
from app.runtime_contracts import REQUIRED_SERVICES as SERVICES
from app.runtime_fault_recovery import CALENDARS, FaultRecoveryError
from app.runtime_fault_recovery_host import FaultRecoveryHost


def setup(tmp_path):
    from dataclasses import replace
    from types import SimpleNamespace

    old_root, new_root = tmp_path / "old", tmp_path / "new"
    old_root.mkdir()
    new_root.mkdir()
    contracts = {name: "a" * 64 for name in CONTRACTS}
    old = BindingRegistry(1, {
        name: ServiceBinding(name, str(old_root), "v2.0.106", "a" * 40, 16, True, contracts)
        for name in SERVICES
    })
    new = BindingRegistry(1, {
        name: replace(item, root=str(new_root), tag="v2.0.107", commit="b" * 40, generation=17)
        for name, item in old.services.items()
    })
    return SimpleNamespace(old=old, new=new, old_root=old_root, new_root=new_root)


def test_real_plist_replacement_calendars_idle_and_no_new_natural_status(tmp_path):
    backend = setup(tmp_path)
    plan = {}
    host = FaultRecoveryHost()
    host.home = tmp_path / "home"
    host.directory = host.home / "Library/Application Support/GuiyiQuant"
    agents = host.home / "Library/LaunchAgents"
    agents.mkdir(parents=True, mode=0o700)
    old, new = backend.old, backend.new
    (backend.old_root / ".run").mkdir(mode=0o700)
    (backend.new_root / ".run").mkdir(mode=0o700)
    for marker in (
        "weekly-audit-enabled",
        "market-runtime-enabled",
    ):
        (backend.old_root / ".run" / marker).write_bytes(b"enabled\n")
    installed = {}
    for name, item in old.services.items():
        env = dict(
            GUIYI_PROJECT_ROOT=item.root,
            GUIYI_RUNTIME_TAG=item.tag,
            GUIYI_RUNTIME_COMMIT=item.commit,
            GUIYI_RUNTIME_GENERATION="16",
            GUIYI_RUNTIME_HANDOVER_ENABLED="1",
            GUIYI_OBSERVATION_STREAM_ENABLED="1",
        )
        payload = dict(
            Label=item.label,
            WorkingDirectory=str(host.home) if name in ("api", "web") else item.root,
            EnvironmentVariables=env,
            ProgramArguments=list(authorized_program_arguments(item, host.home)),
        )
        if name in CALENDARS:
            payload.update(
                RunAtLoad=False,
                KeepAlive=False,
                StartCalendarInterval={"Hour": 18, "Minute": 5},
            )
        raw = plistlib.dumps(payload)
        host.path(item).write_bytes(raw)
        installed[name] = {"plist_hex": raw.hex(), "sha256": sha256(raw).hexdigest()}
    plan["installed"] = installed
    for name in SERVICES:
        host.install(old.services[name], new.services[name], plan)
    for item in new.services.values():
        payload = plistlib.loads(host.bytes(host.path(item)))
        assert payload["EnvironmentVariables"]["GUIYI_RUNTIME_GENERATION"] == "17"
        if item.service in CALENDARS:
            assert not payload["RunAtLoad"] and not payload["KeepAlive"]
        if item.service in {"market-feed", "live", *CALENDARS}:
            log = str(host.home / "Library/Logs" / f"guiyi-{item.service}.launchd.log")
            assert payload["StandardOutPath"] == payload["StandardErrorPath"] == log
    assert not (backend.new_root / ".run/after-market-status.json").exists()


def test_feed_close_proof_must_be_real_old_identity_zero_buffers_and_channels(tmp_path):
    backend = setup(tmp_path)
    host = FaultRecoveryHost()
    item = backend.old.services["market-feed"]
    value = dict(
        generated_at=datetime.now(UTC).isoformat(),
        runtime_generation=16,
        runtime_commit=item.commit,
        runtime_root=item.root,
        runtime_tag=item.tag,
        input_pending_count=0,
        subscribed_count=0,
        input_failure=None,
    )
    host.verify_feed_closed(item, {"feed_close": value})
    for key, wrong in [
        ("input_pending_count", 1),
        ("subscribed_count", 1),
        ("runtime_generation", 15),
        ("input_failure", "LIVE_PROVIDER_CLOSE_UNKNOWN"),
    ]:
        with pytest.raises(FaultRecoveryError, match="FEED_CLOSE_UNPROVEN"):
            host.verify_feed_closed(item, {"feed_close": {**value, key: wrong}})

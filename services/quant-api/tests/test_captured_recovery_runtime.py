from __future__ import annotations

from datetime import UTC, datetime, timedelta
from contextlib import nullcontext
import os
from pathlib import Path
import plistlib
import subprocess
from types import SimpleNamespace

import pytest

from app.market_data import captured_recovery_runtime as module


NOW = datetime(2026, 9, 8, 2, 0, tzinfo=UTC)
COMMIT = "a" * 40


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    marker_dir = root / ".run"
    marker_dir.mkdir(mode=0o700)
    marker = marker_dir / "market-runtime-enabled"
    marker.write_text("enabled\n")
    marker.chmod(0o600)
    outputs = {
        "live": f"gui/501/com.guiyi.quant-live = {{\nstate = running\npid = 123\n"
        f"working directory = {root}\nenvironment = {{\n"
        f"GUIYI_PROJECT_ROOT => {root}\nGUIYI_RUNTIME_COMMIT => {COMMIT}\n}}\n"
        "resource coalition = {\nstate = active\n}\n}\n",
    }
    outputs["after_market"] = outputs["live"].replace(
        "state = running\npid = 123\n", "state = not running\n",
    )
    home = root / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    plist = home / "Library" / "LaunchAgents" / "com.guiyi.quant-after-market.plist"
    plist.parent.mkdir(parents=True)
    plist.write_bytes(plistlib.dumps({
        "Label": "com.guiyi.quant-after-market", "WorkingDirectory": str(root),
        "EnvironmentVariables": {"GUIYI_PROJECT_ROOT": str(root), "GUIYI_RUNTIME_COMMIT": COMMIT},
    }))
    heartbeat = {
        "generated_at": NOW.isoformat(), "runtime_root": str(root),
        "runtime_commit": COMMIT, "recovery_guard_enabled": True,
    }
    return SimpleNamespace(module=module, root=root, outputs=outputs,
                           heartbeat=heartbeat, plist=plist)


@pytest.mark.parametrize("replace", [
    ("state = running", "state = waiting"), ("pid = 123", "pid = 0"),
    (COMMIT, "b" * 40), ("GUIYI_PROJECT_ROOT", "UNKNOWN_ROOT"),
    ("working directory", "UNKNOWN_DIRECTORY"),
])
def test_loaded_service_must_be_running_and_match(runtime, replace):
    runtime.outputs["live"] = runtime.outputs["live"].replace(*replace)
    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError):
        runtime.module._verify_loaded_service(runtime.outputs["live"], root=runtime.root, commit=COMMIT)


def test_duplicate_identity_fields_fail_closed(runtime):
    runtime.outputs["live"] = runtime.outputs["live"].replace(
        f"GUIYI_RUNTIME_COMMIT => {COMMIT}",
        f"GUIYI_RUNTIME_COMMIT => {COMMIT}\nGUIYI_RUNTIME_COMMIT => {COMMIT}",
    )
    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError):
        runtime.module._verify_loaded_service(runtime.outputs["live"], root=runtime.root, commit=COMMIT)


@pytest.mark.parametrize("change", [
    None, {}, {"recovery_guard_enabled": False}, {"recovery_guard_enabled": 1},
    {"runtime_root": "/other"}, {"runtime_commit": "b" * 40},
    {"generated_at": (NOW - timedelta(seconds=31)).isoformat()},
    {"generated_at": (NOW + timedelta(microseconds=1)).isoformat()},
    {"generated_at": NOW.replace(tzinfo=None).isoformat()},
])
def test_old_stale_mismatched_or_disabled_heartbeat_is_rejected(runtime, change):
    heartbeat = None if change is None else ({**runtime.heartbeat, **change} if change else {})
    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError):
        runtime.module._verify_heartbeat(heartbeat, now=NOW, root=runtime.root, commit=COMMIT)


def test_freshness_boundary_is_inclusive(runtime):
    runtime.heartbeat["generated_at"] = (NOW - timedelta(seconds=30)).isoformat()
    runtime.module._verify_heartbeat(runtime.heartbeat, now=NOW, root=runtime.root, commit=COMMIT)


@pytest.mark.parametrize("mode", ["missing", "unsafe", "symlink", "contents"])
def test_marker_must_be_safe_enabled_regular_file(runtime, mode):
    marker = runtime.root / ".run" / "market-runtime-enabled"
    if mode in {"missing", "symlink"}:
        marker.unlink()
        if mode == "symlink":
            marker.symlink_to("retained-marker")
    elif mode == "unsafe":
        marker.chmod(0o644)
    else:
        marker.write_text("disabled\n")
    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError):
        runtime.module._verify_markers(runtime.root)


@pytest.mark.parametrize("error", [OSError("secret"), subprocess.TimeoutExpired("secret", 5)])
def test_subprocess_failures_are_sanitized(runtime, monkeypatch, error):
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr("app.runtime_identity.subprocess.run", fail)
    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError) as caught:
        runtime.module._read_command(["/usr/bin/git", "rev-parse", "HEAD"], root=runtime.root)
    assert "secret" not in str(caught.value)


def test_launchd_reader_accepts_only_explicit_label_absence(runtime, monkeypatch):
    monkeypatch.setattr(runtime.module.runtime_identity, "read_command", lambda *args, **kwargs: "domain")
    monkeypatch.setattr(
        runtime.module.runtime_identity,
        "command_result",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=113,
            stdout="",
            stderr=(
                'Could not find service "com.guiyi.quant-after-market" '
                f"in domain for user gui: {os.getuid()}"
            ),
        ),
    )

    assert (
        runtime.module._read_launchd_service(
            "com.guiyi.quant-after-market", root=runtime.root
        )
        is None
    )


def test_launchd_reader_accepts_benign_bad_request_before_exact_label_absence(
    runtime, monkeypatch
):
    monkeypatch.setattr(runtime.module.runtime_identity, "read_command", lambda *args, **kwargs: "domain")
    monkeypatch.setattr(
        runtime.module.runtime_identity,
        "command_result",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=113,
            stdout="",
            stderr=(
                "Bad request.\n"
                f'Could not find service "com.guiyi.quant-after-market" '
                f"in domain for user gui: {os.getuid()}"
            ),
        ),
    )

    assert (
        runtime.module._read_launchd_service(
            "com.guiyi.quant-after-market", root=runtime.root
        )
        is None
    )


@pytest.mark.parametrize(
    "stderr",
    [
        (
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}\n"
        ),
        (
            "Bad request.\n"
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}\n"
        ),
    ],
)
def test_launchd_reader_accepts_one_normal_trailing_newline(
    runtime, monkeypatch, stderr
):
    monkeypatch.setattr(runtime.module.runtime_identity, "read_command", lambda *args, **kwargs: "domain")
    monkeypatch.setattr(
        runtime.module.runtime_identity,
        "command_result",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=113, stdout="", stderr=stderr
        ),
    )

    assert (
        runtime.module._read_launchd_service(
            "com.guiyi.quant-after-market", root=runtime.root
        )
        is None
    )


@pytest.mark.parametrize(
    "stderr",
    [
        (
            "\n"
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}"
        ),
        (
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}\n\n"
        ),
        (
            ' Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}"
        ),
        (
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()} "
        ),
        (
            "Bad request.\nBad request.\n"
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}"
        ),
        (
            "Bad request.\n"
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}\npermission denied"
        ),
        (
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}\r\n"
        ),
    ],
)
def test_launchd_reader_rejects_inexact_exit_113_absence_shape(
    runtime, monkeypatch, stderr
):
    monkeypatch.setattr(runtime.module.runtime_identity, "read_command", lambda *args, **kwargs: "domain")
    monkeypatch.setattr(
        runtime.module.runtime_identity,
        "command_result",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=113, stdout="", stderr=stderr
        ),
    )

    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError) as caught:
        runtime.module._read_launchd_service(
            "com.guiyi.quant-after-market", root=runtime.root
        )

    assert caught.value.code == "CAPTURED_RECOVERY_RUNTIME_IDENTITY_UNAVAILABLE"


def test_launchd_reader_stops_before_label_query_when_domain_is_unreadable(
    runtime, monkeypatch
):
    calls = []

    def unreadable(arguments, **kwargs):
        calls.append((arguments, kwargs))
        return SimpleNamespace(returncode=77, stdout="", stderr="domain unavailable")

    monkeypatch.setattr(runtime.module.runtime_identity, "command_result", unreadable)

    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError) as caught:
        runtime.module._read_launchd_service(
            "com.guiyi.quant-after-market", root=runtime.root
        )

    assert caught.value.code == "CAPTURED_RECOVERY_RUNTIME_IDENTITY_UNAVAILABLE"
    assert calls == [
        (["/bin/launchctl", "print", f"gui/{os.getuid()}"], {"root": runtime.root})
    ]


def test_launchd_reader_rejects_exact_absence_with_unexpected_exit(runtime, monkeypatch):
    monkeypatch.setattr(runtime.module.runtime_identity, "read_command", lambda *args, **kwargs: "domain")
    monkeypatch.setattr(
        runtime.module.runtime_identity,
        "command_result",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=77,
            stdout="",
            stderr=(
                'Could not find service "com.guiyi.quant-after-market" '
                f"in domain for user gui: {os.getuid()}"
            ),
        ),
    )

    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError) as caught:
        runtime.module._read_launchd_service(
            "com.guiyi.quant-after-market", root=runtime.root
        )

    assert caught.value.code == "CAPTURED_RECOVERY_RUNTIME_IDENTITY_UNAVAILABLE"


@pytest.mark.parametrize(
    "absence",
    [
        f'Could not find service "com.guiyi.quant-live" in domain for user gui: {os.getuid()}',
        (
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid() + 1}"
        ),
    ],
)
def test_launchd_reader_rejects_prefixed_absence_for_a_different_identity(
    runtime, monkeypatch, absence
):
    monkeypatch.setattr(runtime.module.runtime_identity, "read_command", lambda *args, **kwargs: "domain")
    monkeypatch.setattr(
        runtime.module.runtime_identity,
        "command_result",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=113,
            stdout="",
            stderr=f"Bad request.\n{absence}",
        ),
    )

    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError) as caught:
        runtime.module._read_launchd_service(
            "com.guiyi.quant-after-market", root=runtime.root
        )

    assert caught.value.code == "CAPTURED_RECOVERY_RUNTIME_IDENTITY_UNAVAILABLE"


@pytest.mark.parametrize(
    "stderr",
    [
        "permission denied",
        "Could not find service",
        "Could not find service\npermission denied",
        (
            "Bad request.\nBad request.\n"
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}"
        ),
        (
            "Bad request.\n"
            'Could not find service "com.guiyi.quant-after-market" '
            f"in domain for user gui: {os.getuid()}\npermission denied"
        ),
        "Bad request.\nDomain does not support specified action",
        "Command failed",
        "",
    ],
)
def test_launchd_reader_never_treats_errors_as_absence(runtime, monkeypatch, stderr):
    monkeypatch.setattr(runtime.module.runtime_identity, "read_command", lambda *args, **kwargs: "domain")
    monkeypatch.setattr(
        runtime.module.runtime_identity,
        "command_result",
        lambda *args, **kwargs: SimpleNamespace(returncode=77, stdout="", stderr=stderr),
    )

    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError) as caught:
        runtime.module._read_launchd_service(
            "com.guiyi.quant-after-market", root=runtime.root
        )
    assert caught.value.code == "CAPTURED_RECOVERY_RUNTIME_IDENTITY_UNAVAILABLE"


@pytest.mark.parametrize("worker,guard", [(False, False), (True, False), (True, True)])
def test_live_heartbeat_proves_actual_worker_and_guard(monkeypatch, worker, guard):
    from app.core.env import PROJECT_ROOT
    from app.market_data.live_market import LiveMarketService

    monkeypatch.setenv("GUIYI_RUNTIME_COMMIT", COMMIT)
    monkeypatch.setenv("GUIYI_LIVE_RECOVERY_ENABLED", "1")
    captured = []
    service = LiveMarketService(
        provider_factory=lambda: None, dominant_source=None, phase_resolver=None,
        store=SimpleNamespace(set_heartbeat=captured.append), operational_products=(),
        recovery_fetch_factory=(lambda: None) if worker else None,
        recovery_sessions=(lambda symbol, day: ()) if worker else None,
        recovery_guard_factory=(lambda symbol: nullcontext()) if guard else None,
    )
    service._publish_heartbeat(NOW, {})
    assert captured[0]["recovery_guard_enabled"] is (worker and guard)
    assert captured[0]["runtime_root"] == str(PROJECT_ROOT)
    assert captured[0]["runtime_commit"] == COMMIT


def test_heartbeat_does_not_publish_unvalidated_commit(monkeypatch):
    monkeypatch.setenv("GUIYI_RUNTIME_COMMIT", "secret\ninvalid")
    assert module.runtime_identity.runtime_heartbeat_identity()["runtime_commit"] is None


@pytest.mark.parametrize("state", ["not running", "waiting", "running"])
def test_after_market_loaded_same_version_may_be_idle(runtime, state):
    runtime.outputs["after_market"] = runtime.outputs["live"].replace("state = running", f"state = {state}")
    runtime.module._verify_loaded_service(runtime.outputs["after_market"], root=runtime.root, commit=COMMIT, allow_idle=True)


@pytest.mark.parametrize("alteration", ["missing", "commit", "root", "state", "running_no_pid"])
def test_after_market_loaded_identity_must_prove_shared_guard_code(runtime, alteration):
    output = runtime.outputs["after_market"]
    if alteration == "missing":
        output = ""
    elif alteration == "commit":
        output = output.replace(COMMIT, "b" * 40)
    elif alteration == "root":
        output = output.replace(str(runtime.root), "/another-root")
    elif alteration == "state":
        output = output.replace("state = not running", "state = unknown")
    else:
        output = output.replace("state = not running", "state = running")
    runtime.outputs["after_market"] = output
    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError):
        runtime.module._verify_loaded_service(output, root=runtime.root, commit=COMMIT, allow_idle=True)


@pytest.mark.parametrize("alteration", ["missing", "invalid", "symlink", "unsafe", "commit", "root", "label"])
def test_after_market_installed_plist_must_match_loaded_identity(runtime, alteration):
    if alteration in {"missing", "symlink"}:
        runtime.plist.unlink()
        if alteration == "symlink":
            target = runtime.plist.parent / "other.plist"
            target.write_bytes(b"not a plist")
            runtime.plist.symlink_to(target)
    elif alteration == "invalid":
        runtime.plist.write_bytes(b"not a plist")
    elif alteration == "unsafe":
        runtime.plist.chmod(0o666)
    else:
        payload = plistlib.loads(runtime.plist.read_bytes())
        if alteration == "commit":
            payload["EnvironmentVariables"]["GUIYI_RUNTIME_COMMIT"] = "b" * 40
        elif alteration == "root":
            payload["WorkingDirectory"] = "/another-root"
        else:
            payload["Label"] = "wrong"
        runtime.plist.write_bytes(plistlib.dumps(payload))
    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError):
        runtime.module._verify_after_market_plist(root=runtime.root, commit=COMMIT)


# Matches the observed launchctl nesting; labels and values are synthetic.
_CALENDAR_TRIGGER_BLOCK = """event triggers = {
    scheduled-event => {
        stream = com.apple.launchd.calendarinterval
        descriptor = {
            Hour => 18
            Minute => 5
        }
    }
}
event channels = {
    com.apple.launchd.calendarinterval = {
        active = 1
    }
}
"""


def _with_calendar_trigger(output):
    return output.replace("resource coalition = {", _CALENDAR_TRIGGER_BLOCK + "resource coalition = {")


@pytest.mark.parametrize("state", ["not running", "waiting", "running"])
def test_scheduled_service_accepts_mixed_arrow_and_equals_blocks(runtime, state):
    runtime.outputs["after_market"] = _with_calendar_trigger(
        runtime.outputs["live"].replace("state = running", f"state = {state}")
    )
    identity = runtime.module._verify_loaded_service(
        runtime.outputs["after_market"], root=runtime.root, commit=COMMIT, allow_idle=True,
    )
    assert identity["state"] == state


def test_arrow_trigger_cannot_override_service_or_environment_fields(runtime):
    output = _with_calendar_trigger(runtime.outputs["after_market"])
    output = output.replace("stream = com.apple.launchd.calendarinterval", """state = failed
pid = 0
working directory = /untrusted
GUIYI_PROJECT_ROOT => /untrusted
GUIYI_RUNTIME_COMMIT => invalid
environment = {
    GUIYI_PROJECT_ROOT => /untrusted
    GUIYI_RUNTIME_COMMIT => invalid
}""")
    runtime.outputs["after_market"] = output
    identity = runtime.module._verify_loaded_service(output, root=runtime.root, commit=COMMIT, allow_idle=True)
    assert identity["state"] == "not running"


@pytest.mark.parametrize("alteration", [
    "missing_commit", "wrong_root", "duplicate_commit", "unclosed_block", "extra_close",
    "unknown_operator", "arrow_environment", "arrow_service",
])
def test_scheduled_service_keeps_identity_and_structure_checks(runtime, alteration):
    output = _with_calendar_trigger(runtime.outputs["after_market"])
    commit_line = f"GUIYI_RUNTIME_COMMIT => {COMMIT}"
    if alteration == "missing_commit":
        output = output.replace(commit_line, "UNKNOWN_COMMIT => invalid")
    elif alteration == "wrong_root":
        output = output.replace(f"GUIYI_PROJECT_ROOT => {runtime.root}", "GUIYI_PROJECT_ROOT => /other")
    elif alteration == "duplicate_commit":
        output = output.replace(commit_line, f"{commit_line}\n{commit_line}")
    elif alteration == "unclosed_block":
        output = output.removesuffix("}\n")
    elif alteration == "extra_close":
        output += "}\n"
    elif alteration == "unknown_operator":
        output = output.replace("scheduled-event => {", "scheduled-event -> {")
    elif alteration == "arrow_environment":
        output = output.replace("environment = {", "environment => {")
    else:
        output = output.replace("gui/501/com.guiyi.quant-live = {", "gui/501/com.guiyi.quant-live => {")
    runtime.outputs["after_market"] = output
    with pytest.raises(runtime.module.CapturedRecoveryRuntimeError) as caught:
        runtime.module._verify_loaded_service(output, root=runtime.root, commit=COMMIT, allow_idle=True)
    assert caught.value.code == "CAPTURED_RECOVERY_RUNTIME_SERVICE_IDENTITY_INVALID"

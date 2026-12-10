from __future__ import annotations

import hashlib
from pathlib import Path
import plistlib

import pytest


@pytest.fixture(autouse=True)
def _use_test_account_home(monkeypatch):
    import app.market_data.runtime_status_authority as module

    monkeypatch.setattr(module, "_account_home", lambda: Path.home())


def _installed_writer(home: Path, root: Path, commit: str) -> Path:
    agent_dir = home / "Library/LaunchAgents"
    agent_dir.mkdir(parents=True)
    path = agent_dir / "com.guiyi.quant-after-market.plist"
    path.write_bytes(
        plistlib.dumps(
            {
                "Label": "com.guiyi.quant-after-market",
                "WorkingDirectory": str(root),
                "ProgramArguments": [
                    "/bin/bash",
                    str(
                        home
                        / "Library/Application Support/GuiyiQuant/run-local-service.sh"
                    ),
                    "after-market",
                ],
                "EnvironmentVariables": {
                    "GUIYI_PROJECT_ROOT": str(root),
                    "GUIYI_RUNTIME_COMMIT": commit,
                },
            }
        )
    )
    return path


def _loaded_service_output(
    *, home: Path, root: Path, commit: str, service: str = "live"
) -> str:
    launcher = home / "Library/Application Support/GuiyiQuant/run-local-service.sh"
    return (
        f"service = {{\nstate = running\npid = 123\nworking directory = {root}\n"
        "arguments = {\n"
        f"/bin/bash\n{launcher}\n{service}\n}}\n"
        "environment = {\n"
        "PATH => /usr/bin:/bin\n"
        f"GUIYI_PROJECT_ROOT => {root}\n"
        f"GUIYI_RUNTIME_COMMIT => {commit}\n"
        "}\n}\n"
    )


def _installed_market_service(
    home: Path, root: Path, commit: str, service: str = "live"
) -> Path:
    label = f"com.guiyi.quant-{service}"
    path = home / "Library/LaunchAgents" / f"{label}.plist"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        plistlib.dumps(
            {
                "Label": label,
                "WorkingDirectory": str(root),
                "ProgramArguments": [
                    "/bin/bash",
                    str(
                        home
                        / "Library/Application Support/GuiyiQuant/run-local-service.sh"
                    ),
                    service,
                ],
                "EnvironmentVariables": {
                    "PATH": "/usr/bin:/bin",
                    "GUIYI_PROJECT_ROOT": str(root),
                    "GUIYI_RUNTIME_COMMIT": commit,
                },
            }
        )
    )
    return path


@pytest.mark.parametrize("label", ["com.guiyi.quant-after-market", "com.guiyi.quant-reference-worker"])
def test_cli_classifies_market_service_through_shared_launchd_reader(
    monkeypatch, capsys, label
) -> None:
    import app.market_data.runtime_status_authority as module

    observed: list[tuple[str, Path]] = []

    def read_service(label: str, *, root: Path) -> None:
        observed.append((label, root))
        return None

    monkeypatch.setattr(module, "_read_launchd_service", read_service)

    result = module.main(
        ["launchd-service-state", label]
    )

    assert result == 0
    assert capsys.readouterr().out == "absent\n"
    assert observed == [
        (label, module.PROJECT_ROOT)
    ]


def test_cli_launchd_state_fails_closed_without_disclosing_reader_error(
    monkeypatch, capsys
) -> None:
    import app.market_data.runtime_status_authority as module

    def unavailable(*args, **kwargs):
        raise ValueError("untrusted launchctl output")

    monkeypatch.setattr(module, "_read_launchd_service", unavailable)

    result = module.main(["launchd-service-state", "com.guiyi.quant-live"])

    assert result == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


@pytest.mark.parametrize(
    ("needle", "replacement"),
    [
        ("GUIYI_PROJECT_ROOT", "GUIYI_WRONG_ROOT"),
        ("a" * 40, "b" * 40),
        ("\nlive\n", "\nafter-market\n"),
        ("PATH => /usr/bin:/bin", "PATH => /unreviewed/bin"),
    ],
)
def test_restored_loaded_service_requires_exact_process_identity(
    tmp_path: Path, monkeypatch, needle: str, replacement: str
) -> None:
    import app.market_data.runtime_status_authority as module

    home = tmp_path / "home"
    root = tmp_path / "runtime"
    root.mkdir()
    commit = "a" * 40
    _installed_market_service(home, root, commit)
    output = _loaded_service_output(home=home, root=root, commit=commit)

    module.verify_restored_loaded_market_service(
        "com.guiyi.quant-live",
        home=home,
        service_reader=lambda *args, **kwargs: output,
    )

    with pytest.raises(ValueError):
        module.verify_restored_loaded_market_service(
            "com.guiyi.quant-live",
            home=home,
            service_reader=lambda *args, **kwargs: output.replace(
                needle, replacement
            ),
        )


def test_status_authority_pins_installed_stopped_terminal_and_rechecks(
    tmp_path: Path, monkeypatch
) -> None:
    from app.market_data.runtime_status_authority import (
        resolve_market_runtime_status_authority,
    )

    home = tmp_path / "home"
    root = tmp_path / "runtime"
    run = root / ".run"
    run.mkdir(parents=True)
    status = run / "after-market-status.json"
    status.write_bytes(b'{"schema_version":5,"current_run":null}\n')
    commit = "a" * 40
    _installed_writer(home, root, commit)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    checks: list[str] = []

    class Binding:
        after_market_state = "stopped"

        def __init__(
            self,
            observed_root: Path,
            observed_commit: str,
            status_sha: str,
            *,
            home: Path,
        ):
            assert observed_root == root
            assert observed_commit == commit
            assert status_sha == hashlib.sha256(status.read_bytes()).hexdigest()
            assert home == Path.home()

        def check_runtime_heartbeats(self) -> None:
            checks.append("checked")

    authority = resolve_market_runtime_status_authority(
        candidate_root=tmp_path / "candidate",
        expected_stopped_status_sha256=hashlib.sha256(status.read_bytes()).hexdigest(),
        service_reader=lambda label, **kwargs: None,
        binding_factory=Binding,
    )

    assert authority.path == status
    assert authority.mode == "stopped_terminal"
    assert checks == ["checked"]
    authority.recheck()
    assert checks == ["checked", "checked"]


def test_status_authority_uses_account_home_not_runtime_environment_home(
    tmp_path: Path, monkeypatch
) -> None:
    import app.market_data.runtime_status_authority as module

    trusted_home = tmp_path / "trusted-home"
    attacker_home = tmp_path / "runtime-env-home"
    root = tmp_path / "runtime"
    status = root / ".run/after-market-status.json"
    status.parent.mkdir(parents=True)
    status.write_bytes(b'{"schema_version":5,"current_run":null}\n')
    expected = hashlib.sha256(status.read_bytes()).hexdigest()
    _installed_writer(trusted_home, root, "a" * 40)
    monkeypatch.setenv("HOME", str(attacker_home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: attacker_home))
    monkeypatch.setattr(module, "_account_home", lambda: trusted_home, raising=False)
    observed: list[Path] = []

    class Binding:
        after_market_state = "stopped"

        def __init__(self, *args, home: Path):
            observed.append(home)

        def check_runtime_heartbeats(self) -> None:
            pass

    authority = module.resolve_market_runtime_status_authority(
        candidate_root=tmp_path / "candidate",
        expected_stopped_status_sha256=expected,
        service_reader=lambda label, **kwargs: None,
        binding_factory=Binding,
    )

    assert authority.mode == "stopped_terminal"
    assert observed == [trusted_home]


def test_status_authority_requires_independent_expected_terminal_sha(
    tmp_path: Path, monkeypatch
) -> None:
    import app.market_data.runtime_status_authority as module

    home = tmp_path / "home"
    root = tmp_path / "runtime"
    status = root / ".run/after-market-status.json"
    status.parent.mkdir(parents=True)
    status.write_bytes(b'{"schema_version":5,"current_run":null}\n')
    _installed_writer(home, root, "a" * 40)
    monkeypatch.setattr(module, "_account_home", lambda: home, raising=False)
    called: list[object] = []

    with pytest.raises(ValueError):
        module.resolve_market_runtime_status_authority(
            candidate_root=tmp_path / "candidate",
            service_reader=lambda label, **kwargs: None,
            binding_factory=lambda *args, **kwargs: called.append((args, kwargs)),
        )

    assert called == []


def test_status_authority_rejects_terminal_replaced_before_binding_creation(
    tmp_path: Path, monkeypatch
) -> None:
    import app.market_data.runtime_status_authority as module

    home = tmp_path / "home"
    root = tmp_path / "runtime"
    status = root / ".run/after-market-status.json"
    status.parent.mkdir(parents=True)
    original = b'{"schema_version":5,"current_run":null}\n'
    status.write_bytes(original)
    expected = hashlib.sha256(original).hexdigest()
    _installed_writer(home, root, "a" * 40)
    monkeypatch.setattr(module, "_account_home", lambda: home, raising=False)
    status.write_bytes(b'{"schema_version":5,"current_run":null,"replacement":true}\n')
    called: list[object] = []

    with pytest.raises(ValueError):
        module.resolve_market_runtime_status_authority(
            candidate_root=tmp_path / "candidate",
            expected_stopped_status_sha256=expected,
            service_reader=lambda label, **kwargs: None,
            binding_factory=lambda *args, **kwargs: called.append((args, kwargs)),
        )

    assert called == []


def test_status_authority_rejects_installed_stopped_candidate_without_terminal(
    tmp_path: Path, monkeypatch
) -> None:
    from app.market_data.runtime_status_authority import (
        resolve_market_runtime_status_authority,
    )

    home = tmp_path / "home"
    root = tmp_path / "runtime"
    (root / ".run").mkdir(parents=True)
    _installed_writer(home, root, "a" * 40)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    called = []
    try:
        resolve_market_runtime_status_authority(
            candidate_root=tmp_path / "candidate",
            expected_stopped_status_sha256="b" * 64,
            service_reader=lambda label, **kwargs: None,
            binding_factory=lambda *args, **kwargs: called.append((args, kwargs)),
        )
    except ValueError:
        pass
    else:
        raise AssertionError("missing stopped-terminal status must fail closed")

    assert called == []


@pytest.mark.parametrize("installed_root", ["", "relative/runtime"])
def test_status_authority_rejects_invalid_installed_root(
    tmp_path: Path, monkeypatch, installed_root: str
) -> None:
    from app.market_data.runtime_status_authority import (
        resolve_market_runtime_status_authority,
    )

    home = tmp_path / "home"
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    path = _installed_writer(home, candidate, "a" * 40)
    payload = plistlib.loads(path.read_bytes())
    payload["EnvironmentVariables"]["GUIYI_PROJECT_ROOT"] = installed_root
    payload["WorkingDirectory"] = installed_root
    path.write_bytes(plistlib.dumps(payload))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    with pytest.raises(ValueError):
        resolve_market_runtime_status_authority(
            candidate_root=candidate,
            service_reader=lambda label, **kwargs: "loaded",
        )


def test_status_authority_rejects_non_mapping_installed_plist(
    tmp_path: Path, monkeypatch
) -> None:
    from app.market_data.runtime_status_authority import (
        resolve_market_runtime_status_authority,
    )

    home = tmp_path / "home"
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    path = _installed_writer(home, candidate, "a" * 40)
    path.write_bytes(plistlib.dumps(["not", "a", "mapping"]))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    with pytest.raises(ValueError):
        resolve_market_runtime_status_authority(
            candidate_root=candidate,
            service_reader=lambda label, **kwargs: "loaded",
        )


def test_status_authority_rejects_loaded_and_installed_root_disagreement(
    tmp_path: Path, monkeypatch
) -> None:
    import app.market_data.runtime_status_authority as module

    monkeypatch.setattr(module, "_account_home", lambda: tmp_path / "home")
    installed_root = tmp_path / "installed"
    loaded_root = tmp_path / "loaded"
    installed_root.mkdir()
    loaded_root.mkdir()
    commit = "a" * 40
    monkeypatch.setattr(
        module, "_installed_identity", lambda *args: (installed_root, commit)
    )
    monkeypatch.setattr(module, "verify_runtime_release_identity", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "_verify_after_market_plist", lambda **kwargs: None)
    output = (
        "gui/501/com.guiyi.quant-after-market = {\n"
        "state = not running\n"
        f"working directory = {loaded_root}\n"
        "environment = {\n"
        f"GUIYI_PROJECT_ROOT => {loaded_root}\n"
        f"GUIYI_RUNTIME_COMMIT => {commit}\n"
        "}\n}\n"
    )

    with pytest.raises(ValueError):
        module.resolve_market_runtime_status_authority(
            candidate_root=tmp_path,
            service_reader=lambda label, **kwargs: output,
        )


def test_status_authority_preserves_loaded_owner_and_rechecks(tmp_path: Path, monkeypatch) -> None:
    import app.market_data.runtime_status_authority as module

    monkeypatch.setattr(module, "_account_home", lambda: tmp_path / "home")
    root = tmp_path / "runtime"
    root.mkdir()
    commit = "a" * 40
    installed = (root, commit)
    monkeypatch.setattr(module, "_installed_identity", lambda *args: installed)
    release_checks: list[tuple[Path, str]] = []
    monkeypatch.setattr(
        module,
        "verify_runtime_release_identity",
        lambda observed_root, observed_commit: release_checks.append(
            (observed_root, observed_commit)
        ),
    )
    monkeypatch.setattr(module, "_verify_after_market_plist", lambda **kwargs: None)
    output = (
        "gui/501/com.guiyi.quant-after-market = {\n"
        "state = not running\n"
        f"working directory = {root}\n"
        "environment = {\n"
        f"GUIYI_PROJECT_ROOT => {root}\n"
        f"GUIYI_RUNTIME_COMMIT => {commit}\n"
        "}\n}\n"
    )

    authority = module.resolve_market_runtime_status_authority(
        candidate_root=tmp_path,
        service_reader=lambda label, **kwargs: output,
    )

    assert authority.path == root / ".run/after-market-status.json"
    assert authority.mode == "loaded"
    authority.recheck()
    assert release_checks == [installed, installed]


def test_status_authority_preserves_genuine_first_install_and_rejects_reappearance(
    tmp_path: Path, monkeypatch
) -> None:
    import app.market_data.runtime_status_authority as module

    monkeypatch.setattr(module, "_account_home", lambda: tmp_path)

    candidate = tmp_path / "candidate"
    candidate.mkdir()
    installed: list[tuple[Path, str]] = []
    loaded: list[str] = []
    monkeypatch.setattr(
        module, "_installed_identity", lambda *args: installed[0] if installed else None
    )

    authority = module.resolve_market_runtime_status_authority(
        candidate_root=candidate,
        service_reader=lambda label, **kwargs: loaded[0] if loaded else None,
    )

    assert authority.path == candidate / ".run/after-market-status.json"
    assert authority.mode == "first_install"
    loaded.append("writer reappeared")
    with pytest.raises(ValueError):
        authority.recheck()


@pytest.mark.parametrize(
    "contents",
    [
        b'{"schema_version":2,"current_run":null,"last_run":{"status":"passed"}}\n',
        b'{"schema_version":5,"current_run":null,"last_run":{"status":"interrupted"}}\n',
    ],
)
def test_genuine_first_install_rejects_any_candidate_status_residue(
    tmp_path: Path, monkeypatch, contents: bytes
) -> None:
    import app.market_data.runtime_status_authority as module

    candidate = tmp_path / "candidate"
    status = candidate / ".run/after-market-status.json"
    status.parent.mkdir(parents=True)
    status.write_bytes(contents)
    monkeypatch.setattr(module, "_installed_identity", lambda *args, **kwargs: None)

    with pytest.raises(ValueError):
        module.resolve_market_runtime_status_authority(
            candidate_root=candidate,
            service_reader=lambda label, **kwargs: None,
        )


def test_reference_worker_cli_uses_actual_shared_reader(monkeypatch, capsys):
    import subprocess
    import app.market_data.runtime_status_authority as module
    import app.runtime_identity as reader
    label = "com.guiyi.quant-reference-worker"
    monkeypatch.setattr(reader, "read_command", lambda *args, **kwargs: "domain-readable")
    monkeypatch.setattr(reader, "command_result", lambda args, **kwargs: subprocess.CompletedProcess(
        args, 113, "", f'Could not find service "{label}" in domain for user gui: {reader.os.getuid()}\n'))
    assert module.main(["launchd-service-state", label]) == 0
    assert capsys.readouterr().out == "absent\n"


def test_registered_after_market_authority_uses_candidate_label_and_exact_args(tmp_path, monkeypatch):
    import plistlib
    from app.runtime_bindings import BindingRegistry, ServiceBinding, authorized_program_arguments, write_bindings
    from app.market_data import runtime_status_authority as module
    root = tmp_path / "release"
    root.mkdir()
    label = "com.guiyi.quant-after-market-candidate-" + "d" * 32
    binding = ServiceBinding("after-market", str(root), "v1.2.3", "a" * 40, 2, True,
        {key: "c" * 64 for key in ("db", "live", "input", "formula", "reference", "launcher")}, label)
    write_bindings(BindingRegistry(1, {"after-market": binding}), home=tmp_path, expected_sha256=None)
    monkeypatch.setattr(module, "verify_release", lambda *args: None)
    directory = tmp_path / "Library/LaunchAgents"
    directory.mkdir(parents=True)
    path = directory / f"{label}.plist"
    payload = {"Label": label, "WorkingDirectory": str(root),
        "ProgramArguments": list(authorized_program_arguments(binding, tmp_path)),
        "EnvironmentVariables": {"GUIYI_PROJECT_ROOT": str(root), "GUIYI_RUNTIME_COMMIT": "a" * 40,
            "GUIYI_RUNTIME_GENERATION": "2", "GUIYI_RUNTIME_TAG": "v1.2.3"}}
    path.write_bytes(plistlib.dumps(payload))
    assert module._installed_identity(tmp_path) == (root, "a" * 40)
    payload["ProgramArguments"][-1] = "1"
    path.write_bytes(plistlib.dumps(payload))
    with pytest.raises(ValueError):
        module._installed_identity(tmp_path)


def test_loaded_market_authority_uses_bound_tag_on_multi_release_commit(
    tmp_path, monkeypatch
):
    import os
    import subprocess

    from app.market_data import runtime_status_authority as module
    from app.market_release_identity import MARKET_VERSION_PATH
    from app.runtime_bindings import BindingRegistry, ServiceBinding, write_bindings

    home = tmp_path / "home"
    root = tmp_path / "release"
    root.mkdir()
    monkeypatch.setattr(module, "_account_home", lambda: home)

    def git(*args):
        return subprocess.run(
            ["/usr/bin/git", "-c", "user.name=Fixture", "-c",
             "user.email=fixture@example.invalid", *args],
            cwd=root, check=True, capture_output=True, text=True,
        ).stdout.strip()

    git("init")
    version = root / MARKET_VERSION_PATH
    version.parent.mkdir(parents=True)
    version.write_text('"""Release version for the Market Foundation component."""\n\n'
                       'MARKET_RELEASE_VERSION = "0.2.20"\n')
    (root / ".gitignore").write_text(".run/\n")
    git("add", ".")
    git("commit", "-m", "fixture")
    commit = git("rev-parse", "HEAD")
    git("checkout", "--detach", commit)
    tag = "market-foundation/v0.2.20"
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-12-10T11:00:00Z")
    git("tag", "-a", "v2.0.72", "-m", "fixture")
    git("tag", "-a", tag, "-m", "fixture")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-12-10T12:00:00Z")
    git("tag", "-a", "market-center/v0.1.19", "-m", "fixture")
    assert git("describe", "--exact-match", "--tags", "HEAD") == "market-center/v0.1.19"
    run = root / ".run"
    run.mkdir()
    marker = run / "market-runtime-enabled"
    marker.write_text("enabled\n")
    os.chmod(marker, 0o600)
    # Legacy status owners still use the unique annotated application tag.
    module.verify_runtime_release_identity(root, commit)
    git("tag", "-a", "v2.0.73", "-m", "fixture")
    with pytest.raises(ValueError):
        module.verify_runtime_release_identity(root, commit)

    binding = ServiceBinding(
        "after-market", str(root), tag, commit, 151, True,
        {name: "c" * 64 for name in ("db", "live", "input", "formula", "reference", "launcher")},
    )
    write_bindings(
        BindingRegistry(1, {"after-market": binding}), home=home, expected_sha256=None,
    )
    plist = _installed_writer(home, root, commit)
    payload = plistlib.loads(plist.read_bytes())
    payload["EnvironmentVariables"].update(
        GUIYI_RUNTIME_TAG=tag, GUIYI_RUNTIME_GENERATION="151",
    )
    plist.write_bytes(plistlib.dumps(payload))

    output = _loaded_service_output(home=home, root=root, commit=commit, service="after-market")
    output = output.replace("state = running\npid = 123", "state = not running")
    output = output.replace(
        f"GUIYI_RUNTIME_COMMIT => {commit}\n",
        f"GUIYI_RUNTIME_COMMIT => {commit}\nGUIYI_RUNTIME_TAG => {tag}\n"
        "GUIYI_RUNTIME_GENERATION => 151\n",
    )
    loaded = [output]
    authority = module.resolve_market_runtime_status_authority(
        candidate_root=root, service_reader=lambda *args, **kwargs: loaded[0],
    )
    assert authority.path == run / "after-market-status.json"
    assert authority.mode == "loaded"
    authority.recheck()

    for field, replacement in (
        (f"GUIYI_RUNTIME_TAG => {tag}", "GUIYI_RUNTIME_TAG => v2.0.72"),
        ("GUIYI_RUNTIME_GENERATION => 151", "GUIYI_RUNTIME_GENERATION => 152"),
        ("\nafter-market\n", "\nlive\n"),
    ):
        loaded[0] = output.replace(field, replacement)
        with pytest.raises(ValueError):
            authority.recheck()

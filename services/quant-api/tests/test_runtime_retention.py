from pathlib import Path

import pytest

from app.runtime_retention import _SimNowReferences, build_cleanup_plan


class Backend:
    def __init__(self):
        self.references = {}
        self.unknown = False
    def candidate_identity(self, root):
        return {"root": str(root), "commit": "a" * 40, "tag": "v1.2.3"}
    def references_by_root(self, roots):
        if self.unknown:
            raise ValueError("private environment must not escape")
        return {str(root): self.references.get(str(root), []) for root in roots}


def test_exact_cleanup_candidates_with_any_reference_are_retained(tmp_path):
    backend = Backend()
    one, two, three = (tmp_path / name for name in ("binding", "process", "unused"))
    for root in (one, two, three):
        root.mkdir()
    backend.references = {str(one): ["binding:live"], str(two): ["loaded:com.guiyi.quant-alert"]}
    plan = build_cleanup_plan((one, two, three), backend=backend)
    assert plan["dry_run"] is True
    assert [item["status"] for item in plan["targets"]] == ["retained", "retained", "eligible"]
    assert len(plan["plan_sha256"]) == 64


def test_unknown_probe_blocks_cleanup_without_leaking_output(tmp_path):
    backend = Backend()
    backend.unknown = True
    plan = build_cleanup_plan((tmp_path,), backend=backend)
    assert plan["targets"][0]["status"] == "blocked"
    assert "environment must not escape" not in str(plan)


def test_invalid_or_duplicate_target_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        build_cleanup_plan((Path("relative"),), backend=Backend())
    with pytest.raises(ValueError):
        build_cleanup_plan((tmp_path, tmp_path), backend=Backend())


@pytest.mark.parametrize("service", ["live", "subing-development-model", "subing-paper"])
def test_host_reader_keeps_registry_plist_and_loaded_references(tmp_path, monkeypatch, service):
    import plistlib
    from app.runtime_bindings import BindingRegistry, ServiceBinding, write_bindings
    from app.runtime_retention import RetentionBackend
    monkeypatch.setattr("app.core.env.PROJECT_ROOT", tmp_path)
    root = tmp_path / "release"
    root.mkdir()
    binding = ServiceBinding("live", str(root), "v1.2.3", "a" * 40, 1, False,
        {key: "c" * 64 for key in ("db", "live", "input", "formula", "reference", "launcher")})
    write_bindings(BindingRegistry(1, {"live": binding}), home=tmp_path, expected_sha256=None)
    directory = tmp_path / "Library/LaunchAgents"
    directory.mkdir(parents=True)
    label = f"com.guiyi.quant-{service}"
    (directory / f"{label}.plist").write_bytes(plistlib.dumps({"Label": label,
        "WorkingDirectory": str(root), "ProgramArguments": ["/bin/bash", "/stable/launcher", "live"],
        "EnvironmentVariables": {"GUIYI_PROJECT_ROOT": str(root), "IGNORED_SECRET": "not-for-output"}}))
    backend = RetentionBackend(home=tmp_path)
    def command(args):
        if args[0] == "/bin/launchctl":
            return "PID\tStatus\tLabel\n42\t0\t" + label
        if args[0] == "/usr/sbin/lsof":
            return "p999\nfcwd\nn/unrelated"
        return "999 /usr/bin/python unrelated"
    monkeypatch.setattr(backend, "_command", command)
    observed = (f"{label} = {{\n working directory = {root}\n arguments = {{\n/bin/bash\n/stable/launcher\nlive\n}}\n"
                f"environment = {{\nGUIYI_PROJECT_ROOT => {root}\nIGNORED_SECRET => not-for-output\n}}\n}}")
    monkeypatch.setattr("app.runtime_identity.read_launchd_service", lambda *a, **k: observed)
    references = backend.references_by_root((root,))
    assert references[str(root)] == ["binding:live", f"plist:{label}", f"loaded:{label}"]
    assert "not-for-output" not in str(references)


def test_foreign_repository_worktree_is_never_eligible(tmp_path, monkeypatch):
    from app.runtime_retention import RetentionBackend, RetentionError
    root = tmp_path / "foreign-release"
    root.mkdir()
    (root / ".git").write_text("gitdir: fixture")
    foreign = tmp_path / "foreign-common"
    project = tmp_path / "project-common"
    foreign.mkdir()
    project.mkdir()
    monkeypatch.setattr("app.runtime_retention._git", lambda cwd, *args: str(foreign if cwd == root else project))
    monkeypatch.setattr("app.runtime_repository._git", lambda cwd, *args: str(foreign if cwd == root else project))
    with pytest.raises(RetentionError, match="REPOSITORY_IDENTITY_INVALID"):
        RetentionBackend().candidate_identity(root)


def test_inventory_accepts_only_proven_missing_retired_workstation_roots(tmp_path, monkeypatch):
    import json
    from dataclasses import asdict, replace
    from app.runtime_bindings import CONTRACTS, RuntimeBindingError, ServiceBinding, registry_path
    from app.runtime_retention import RetentionBackend
    from app.runtime_workstation_forward import WorkstationHost

    root = tmp_path.resolve()
    healthy = ServiceBinding("api", str(root), "v1.2.3", "a" * 40, 2, True, dict.fromkeys(CONTRACTS, "c" * 64))
    retired = replace(healthy, service="weekly-audit")
    values = {"api": asdict(healthy), "weekly-audit": asdict(retired) | {"root": str(root / "removed")}}
    path = registry_path(root)
    path.parent.mkdir(parents=True, mode=0o700)
    def write():
        path.write_text(json.dumps({"schema_version": 1, "services": values}))
        path.chmod(0o600)
    write()

    def prove(host, registry, _, *, peers_only, skip_names):
        assert host.home == root and peers_only and skip_names == {"api"}
        assert registry.services["weekly-audit"].root == str(root / "removed")
        return {"weekly-audit": {"loaded": False}}

    monkeypatch.setattr(WorkstationHost, "__init__", lambda self: setattr(self, "home", root))
    monkeypatch.setattr(WorkstationHost, "evidence", prove)
    backend = RetentionBackend(home=root)
    registry, evidence = backend._binding_inventory()
    assert registry.services["api"] == healthy
    assert evidence[1] == {"weekly-audit": {"loaded": False}}
    values["api"]["root"] = str(root / "unresolved-live")
    write()
    with pytest.raises(RuntimeBindingError, match="INVALID_BINDING_REGISTRY"):
        backend._binding_inventory()


@pytest.mark.parametrize("redis_kind", ["target", "minute"])
def test_market_redis_definition_requires_stable_private_configuration(tmp_path, monkeypatch, redis_kind):
    import plistlib
    from app.runtime_retention import RetentionBackend

    label = f"com.guiyi.quant-market-{redis_kind}-redis"
    root = tmp_path.resolve()
    anchor = root / "Library/Application Support/GuiyiQuant/market-tick-redis"
    anchor.mkdir(parents=True, mode=0o700)
    release = root / "Library/Application Support/GuiyiQuant/market-minute-redis" if redis_kind == "minute" else anchor
    release.mkdir(mode=0o700, exist_ok=True)
    data = release if redis_kind == "minute" else release / "data"
    data.mkdir(exist_ok=True)
    binary, config = anchor / "redis-server", release / "redis.conf"
    binary.touch()
    config.write_text(f'dir "{data}"\nrequirepass fixture\n')
    config.chmod(0o600)
    agents = root / "Library/LaunchAgents"
    agents.mkdir()
    (agents / (label + ".plist")).write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": [str(binary), str(config)]}))
    backend = RetentionBackend(home=root)
    monkeypatch.setattr(backend, "_command", lambda args: "PID\tStatus\tLabel\n2\t0\t" + label
                        if args[0] == "/bin/launchctl" else "p3\nfcwd\nn/unrelated"
                        if args[0] == "/usr/sbin/lsof" else "3 fixture")
    monkeypatch.setattr("app.runtime_retention._read_standalone_launchd", lambda *a, **k:
                        f"{label} = {{\n\tprogram = {binary}\narguments = {{\n{binary}\n{config}\n}}\nenvironment = {{\n}}\n}}")
    monkeypatch.setattr("app.core.env.PROJECT_ROOT", root)
    assert backend.references_by_root((data,))[str(data)] == [f"plist:{label}", f"loaded:{label}"]
    config.write_text(config.read_text() + "include /unverified.conf\n")
    with pytest.raises(ValueError, match="CLEANUP_MARKET_REDIS_CONFIG_UNPROVEN"):
        backend.references_by_root((data,))
    definition = {"Label": label, "ProgramArguments": [str(binary), str(config)], "Program": str(root / "wrapper")}
    (agents / (label + ".plist")).write_bytes(plistlib.dumps(definition))
    with pytest.raises(ValueError, match="CLEANUP_MARKET_REDIS_DEFINITION_UNPROVEN"):
        backend.references_by_root((data,))


def _observer_fixture(tmp_path, monkeypatch, *, installed=True, loaded=True, damage=None, shared=False):
    import plistlib
    from app.runtime_retention import RetentionBackend, SIMULATION_OBSERVER_LABEL as label

    home = tmp_path.resolve()
    source = home / "observer-release"
    alias_target = home / "package-release"
    alias_target.mkdir()
    (source / "services/newow-vnpy").mkdir(parents=True)
    (source / "services/newow-vnpy/simulation_observer.py").touch()
    (source / "services/quant-api").symlink_to(alias_target, target_is_directory=True)
    (source / "packages/quant-core").mkdir(parents=True)
    runtime = home / "Library/Application Support/GuiyiQuant"
    python = runtime / "simulation-center-sdk/v0.1.0-ctp-6.7.7.2/bin/python"
    python.parent.mkdir(parents=True)
    python.touch()
    workdir = runtime / "simulation-center-local"
    workdir.mkdir(mode=0o700)
    for name in ("observer.json", "observer-writer.dsn"):
        (workdir / name).touch(mode=0o600)
    args = [str(python), "-B", str(source / "services/newow-vnpy/simulation_observer.py"), "--observe",
            "--account-config", str(workdir / "observer.json"), "--workdir", str(workdir), "--writer-dsn-file",
            str(workdir / "observer-writer.dsn")]
    environment = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHON_DOTENV_DISABLED": "1",
                   "PYTHONPATH": f"{source}/services/quant-api:{source}/packages/quant-core"}
    if shared:
        label = "com.guiyi.quant-simnow-jm-shared"
        host = source / "services/newow-vnpy"
        (host / "simnow_continuous.py").touch()
        (host / "subing_simnow_host.py").touch()
        args = [str(python), "-B", "-u", str(host / "simnow_continuous.py"), "--previous-code", "a" * 64]
        environment["PYTHONPATH"] = (f"{host}:{environment['PYTHONPATH']}:{source}:"
                                     f"{source}/services/quant-api/.venv/lib/python3.13/site-packages")
        if damage == "digest":
            args[-1] = "invalid"
        if damage == "pythonpath":
            environment["PYTHONPATH"] += ":/unknown"
    payload = {"Label": label, "ProgramArguments": args, "WorkingDirectory": str(source),
               "EnvironmentVariables": environment, "ProcessType": "Background"}
    if damage == "installed_program":
        payload["Program"] = str(home / "wrapper")
    if installed:
        agents = home / "Library/LaunchAgents"
        agents.mkdir()
        (agents / (label + ".plist")).write_bytes(plistlib.dumps(payload))
    launchd_program = str(home / "wrapper") if damage == "loaded_program" else str(python)
    loaded_args = args + ["--unverified"] if damage == "loaded_argument" else args
    loaded_env = environment | {"PYTHONHOME": str(alias_target)} if damage == "loaded_environment" else environment
    observed = (f"{label} = {{\n\tprogram = {launchd_program}\n\tstate = not running\n"
                f"\tworking directory = {source}\n\targuments = {{\n" + "\n".join(loaded_args)
                + "\n}\n\tenvironment = {\n" + "\n".join(f"{key} => {value}" for key, value in loaded_env.items())
                + "\n}\n}")
    backend = RetentionBackend(home=home)
    monkeypatch.setattr("app.core.env.PROJECT_ROOT", home)
    observations = 0

    def read_job(*args, **kwargs):
        nonlocal observations
        observations += 1
        if not loaded:
            return None
        if damage == "loaded_drift" and observations > 1:
            return observed.replace("\tworking directory", f"\tstdout path = {workdir / 'changed.log'}\n\tworking directory")
        return observed

    monkeypatch.setattr("app.runtime_retention._read_standalone_launchd", read_job)
    monkeypatch.setattr(backend, "_command", lambda args: (
        "PID\tStatus\tLabel\n" + (f"-\t1\t{label}" if loaded else "") if args[0] == "/bin/launchctl"
        else "p3\nfcwd\nn/unrelated" if args[0] == "/usr/sbin/lsof" else "3 fixture"))
    return source, alias_target, backend


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("installed, loaded", [(True, True), (True, False), (False, True)])
def test_observer_pins_script_and_pythonpath_alias_even_while_idle(tmp_path, monkeypatch, installed, loaded, shared):
    label = "com.guiyi.quant-simnow-jm-shared" if shared else "com.guiyi.quant-simulation-observer"
    source, alias_target, backend = _observer_fixture(tmp_path, monkeypatch, installed=installed, loaded=loaded, shared=shared)
    expected = [reason for applies, reason in ((installed, f"plist:{label}"), (loaded, f"loaded:{label}")) if applies]
    assert backend.references_by_root((source, alias_target)) == {
        str(source): expected, str(alias_target): expected,
    }


@pytest.mark.parametrize("damage", ["installed_program", "loaded_program", "loaded_argument", "loaded_environment"])
def test_observer_unknown_definition_blocks_cleanup(tmp_path, monkeypatch, damage):
    source, _, backend = _observer_fixture(tmp_path, monkeypatch, damage=damage)
    with pytest.raises(ValueError, match="CLEANUP_SIMULATION_OBSERVER_DEFINITION_UNPROVEN"):
        backend.references_by_root((source,))


@pytest.mark.parametrize("damage", ["digest", "pythonpath", "installed_program", "loaded_program",
                                     "loaded_argument", "loaded_environment"])
def test_shared_simnow_unknown_definition_blocks_cleanup(tmp_path, monkeypatch, damage):
    source, _, backend = _observer_fixture(tmp_path, monkeypatch, shared=True, damage=damage)
    with pytest.raises(ValueError, match="CLEANUP_SIMULATION_OBSERVER_DEFINITION_UNPROVEN"):
        backend.references_by_root((source,))


@pytest.mark.parametrize("shared", [False, True])
def test_observer_rejects_loaded_definition_drift(tmp_path, monkeypatch, shared):
    source, _, backend = _observer_fixture(tmp_path, monkeypatch, damage="loaded_drift", shared=shared)
    with pytest.raises(ValueError, match="CLEANUP_STANDALONE_DEFINITION_DRIFT"):
        backend.references_by_root((source,))


@pytest.mark.parametrize("parent", ["release-v2.0.72", "release-market-foundation-v0.2.20", "unknown"])
def test_standard_nested_release_directory_disambiguates_tag(tmp_path, monkeypatch, parent):
    from app.runtime_retention import RetentionBackend

    project = tmp_path / "guiyi-quant-workstation"
    root = tmp_path / parent / project.name
    root.mkdir(parents=True)
    (root / ".git").touch()
    commit = "a" * 40
    tags = "v2.0.72\nmarket-foundation/v0.2.20"
    outputs = {("rev-parse", "HEAD"): commit, ("tag", "--points-at", "HEAD"): tags,
               ("worktree", "list", "--porcelain"): f"worktree {root}\nHEAD {commit}\ndetached"}
    monkeypatch.setattr("app.core.env.PROJECT_ROOT", project)
    monkeypatch.setattr("app.runtime_repository.repository_common_dir", lambda path: tmp_path)
    monkeypatch.setattr("app.runtime_retention._git", lambda path, *args: outputs[args])
    checked = []
    monkeypatch.setattr("app.runtime_retention.verify_release", lambda *args: checked.append(args))
    backend = RetentionBackend()
    if parent == "unknown":
        with pytest.raises(ValueError, match="CLEANUP_RELEASE_TAG_AMBIGUOUS"):
            backend.candidate_identity(root)
        assert not checked
    else:
        tag = parent.removeprefix("release-").replace("market-foundation-v", "market-foundation/v")
        assert backend.candidate_identity(root)["tag"] == tag
        assert checked == [(root, tag, commit)]


def test_simnow_arguments_are_checked_as_references_without_ignoring_its_label(tmp_path, monkeypatch):
    from app.runtime_retention import RetentionBackend
    monkeypatch.setattr("app.core.env.PROJECT_ROOT", tmp_path)
    root = tmp_path / "release"
    root.mkdir()
    backend = RetentionBackend(home=tmp_path)
    label = "com.guiyi.quant-simnow"
    def command(args):
        if args[0] == "/bin/launchctl":
            return "PID\tStatus\tLabel\n42\t0\t" + label
        if args[0] == "/usr/sbin/lsof":
            return "p99\nfcwd\nn/unrelated"
        return "99 /usr/bin/python unrelated"
    monkeypatch.setattr(backend, "_command", command)
    observed = f"{label} = {{\narguments = {{\n{root}/.sdk/bin/python\n-I\n{root}/scripts/broker/simnow_supervisor.py\n}}\nenvironment = {{\n}}\n}}"
    monkeypatch.setattr("app.runtime_identity.read_launchd_service", lambda *args, **kwargs: observed)
    with pytest.raises(ValueError, match="SIMNOW_CONFIG_UNPROVEN"):
        backend.references_by_root((root,))


@pytest.mark.parametrize("service", ["simnow", "subing-development-model", "subing-paper"])
def test_native_reader_allows_known_standalone_label_and_still_rejects_unknown(tmp_path, monkeypatch, service):
    import subprocess
    from app import runtime_identity as identity
    calls = []
    def command(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "com.guiyi.quant-simnow = {}", "")
    monkeypatch.setattr(identity, "command_result", command)
    label = f"com.guiyi.quant-{service}"
    assert identity.read_launchd_service(label, root=tmp_path)
    assert calls[-1][-1].endswith("/" + label)
    before = len(calls)
    with pytest.raises(identity.RuntimeIdentityError):
        identity.read_launchd_service("com.guiyi.quant-unrecognized", root=tmp_path)
    assert len(calls) == before


def _simnow_fixture(tmp_path, monkeypatch, *, installed=True, loaded=True):
    import json
    import plistlib
    from app.runtime_retention import RetentionBackend
    old = tmp_path / 'old'
    old.mkdir()
    current = tmp_path / 'current'
    current.mkdir()
    config = tmp_path / 'trade.private.json'
    config.write_text(json.dumps({'schema': 2, 'account_id': 'a' * 64, 'enabled': True, 'mode': 'trade',
        'project_root': str(current), 'api_env': str(old / '.venv'),
        'sdk_python': str(current / 'python'), 'state_root': str(current / 'state'),
        'state_project_root': str(current)}))
    config.chmod(0o600)
    label = 'com.guiyi.quant-simnow'
    args = ['/usr/bin/python3', '-I', str(current / 'supervisor.py'), '--config', str(config), '--trade']
    if installed:
        directory = tmp_path / 'Library/LaunchAgents'
        directory.mkdir(parents=True)
        (directory / (label + '.plist')).write_bytes(plistlib.dumps({'Label': label, 'ProgramArguments': args}))
    monitor = tmp_path / 'Library/Application Support/GuiyiQuant/simnow-monitor.private.json'
    monitor.parent.mkdir(parents=True)
    monitor_value = json.loads(config.read_text())
    monitor_value['api_env'] = str(current / '.venv')
    monitor.write_text(json.dumps(monitor_value))
    monitor.chmod(0o600)
    backend = RetentionBackend(home=tmp_path)
    monkeypatch.setattr('app.runtime_retention.read_bindings', lambda **kw: None)
    monkeypatch.setattr('app.core.env.PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(backend, 'candidate_identity', lambda root: {'root': str(root)})
    monkeypatch.setattr(backend, '_command', lambda argv: (
        'PID\tStatus\tLabel\n' + ('42\t0\t' + label if loaded else '') if argv[0] == '/bin/launchctl'
        else 'p99\nfcwd\nn/unrelated' if argv[0] == '/usr/sbin/lsof' else '99 python unrelated'))
    monkeypatch.setattr('app.runtime_identity.read_launchd_service', lambda *a, **k:
        label + ' = {\narguments = {\n' + '\n'.join(args) + '\n}\nenvironment = {\n}\n}' if loaded else None)
    return old, config, monitor, backend


@pytest.mark.parametrize('installed,loaded', [(True, False), (False, True), (True, True)])
def test_simnow_private_config_indirect_reference(tmp_path, monkeypatch, installed, loaded):
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=installed, loaded=loaded)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'retained'


def test_simnow_stable_monitor_indirect_reference(tmp_path, monkeypatch):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=False, loaded=False)
    value = json.loads(monitor.read_text())
    value['api_env'] = str(old / '.venv')
    monitor.write_text(json.dumps(value))
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'retained'


@pytest.mark.parametrize('damage', ['missing', 'symlink', 'hardlink', 'public', 'duplicate', 'parent_symlink'])
def test_simnow_config_unproven_blocks_cleanup(tmp_path, monkeypatch, damage):
    import os
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    if damage == 'missing':
        config.unlink()
    elif damage == 'symlink':
        config.unlink()
        config.symlink_to(monitor)
    elif damage == 'hardlink':
        os.link(config, tmp_path / 'link')
    elif damage == 'public':
        config.chmod(0o644)
    elif damage == 'duplicate':
        config.write_text('{"api_env":"/first","api_env":"/second"}')
    else:
        target = tmp_path / 'real'
        target.mkdir()
        config.rename(target / config.name)
        config.symlink_to(target / config.name)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


@pytest.mark.parametrize('switches', [[], ['--config'], ['--config=/somewhere'], ['--config-extra', '/path'], ['--config', '/path', '--config', '/path']])
def test_simnow_unknown_or_duplicate_config_arguments_block(tmp_path, monkeypatch, switches):
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=False)
    observed = 'com.guiyi.quant-simnow = {\narguments = {\n/python\n' + '\n'.join(switches) + '\n}\nenvironment = {\n}\n}'
    monkeypatch.setattr('app.runtime_identity.read_launchd_service', lambda *a, **k: observed)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


def test_simnow_config_read_drift_blocks_cleanup(tmp_path, monkeypatch):
    from app import runtime_identity
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    original = runtime_identity.file_snapshot
    reads = 0
    def changing(path, **kwargs):
        nonlocal reads
        if path == config:
            reads += 1
            if reads == 2:
                config.write_text('{"project_root":"/unrelated"}')
        return original(path, **kwargs)
    monkeypatch.setattr(runtime_identity, 'file_snapshot', changing)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


@pytest.mark.parametrize('damage', ['missing', 'symlink', 'unreadable'])
def test_simnow_monitor_missing_or_unproven_blocks(tmp_path, monkeypatch, damage):
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    monitor.unlink()
    if damage == 'symlink':
        monitor.symlink_to(config)
    elif damage == 'unreadable':
        monitor.write_text('{}')
        monitor.chmod(0o000)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


@pytest.mark.parametrize('stage', ['START_REQUESTED', 'COMPLETE', 'RECOVERED'])
def test_unproved_simnow_intents_never_release_dependencies(tmp_path, monkeypatch, stage):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=False, loaded=False)
    intent = tmp_path / 'output/simnow-switch/switch-intent.private.json'
    intent.parent.mkdir(parents=True)
    intent.write_text(json.dumps({'stage': stage, 'snapshot': {'old_root': str(old)}}))
    intent.chmod(0o600)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] != 'eligible'


def _closed_simnow_intent(tmp_path, old, *, late=False):
    import hashlib
    import json
    from app.runtime_retention import _hash
    folder = tmp_path / 'output/simnow-switch'
    folder.mkdir(parents=True)
    def write(name, value):
        path = folder / name
        path.write_text(json.dumps(value))
        path.chmod(0o600)
        return path
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    candidate = dict(tag='v1.2.3', commit='a' * 40,
        annotated_exact=True, clean=True, sdk_check=True, preflight_valid=True,
        identities={key: 'a' * 64 for key in ('code', 'sdk', 'config', 'plist', 'old_config', 'old_plist', 'monitor')})
    candidate['identities']['code'] = 'a' * 40
    snapshot = {'candidate': candidate,
                'host': {'pid': 10, 'run_id': 'old'}, 'preimage': {
                    'old_root': str(old),
                    'release': {'root': str(tmp_path / 'current'), 'tag': 'v1.2.3', 'commit': 'a' * 40}}}
    candidate['identities']['release'] = dict(snapshot['preimage']['release'])
    plan = {'schema': 'simnow_trade_switch_plan_v7', 'snapshot': snapshot,
            'created_at': 0, 'expires_at': 60, 'execution_permitted': False, 'broker_io': False}
    plan['plan_hash'] = _hash(plan)
    plan_path = write('switch-plan.private.json', plan)
    value = {'schema': plan['schema'], 'plan_hash': plan['plan_hash'], 'snapshot': snapshot,
             'stage': 'COMPLETE', 'result': 'HOST_SWITCH_VERIFIED',
             'pid': 20, 'run_id': 'new', 'native_recovery_complete': False}
    if late:
        value['result'] = 'HOST_SWITCH_LATE_VERIFIED'
        value['error'] = 'READBACK_UNPROVEN'
        before = dict(value, stage='VERIFYING', result='UNKNOWN')
        before_path = write('late-started-beforeimage.private.json', before)
        proof = dict(pid=20, run_id='new', mode='trade', opening_enabled=False,
                     **{key: True for key in ('verified', 'dual_locks_held_by_pid',
                        'config_bound', 'monitor_bound', 'account_takeover_pending')})
        receipt = {'schema': 'simnow_late_started_reconciliation_v1',
            'original_intent_sha256': digest(before_path), 'original_plan_sha256': digest(plan_path),
            'plan_hash': plan['plan_hash'], 'target': snapshot['candidate'],
            'proofs': [proof, proof], 'runtime_restart': False}
        receipt_path = write('late-started-receipt.private.json', receipt)
        write('late-started-reconciliation-claim.private.json',
              {'source_sha256': digest(before_path), 'receipt_hash': _hash(receipt)})
        value['initial_failure'] = {'path': str(before_path), 'sha256': digest(before_path)}
        value['reconciliation_receipt'] = {'path': str(receipt_path), 'sha256': digest(receipt_path)}
    return write('switch-intent.private.json', value)


@pytest.mark.parametrize('late', [False, True])
def test_proven_completed_simnow_intent_is_history_not_permanent_pin(tmp_path, monkeypatch, late):
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=False, loaded=False)
    _closed_simnow_intent(tmp_path, old, late=late)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'eligible'


@pytest.mark.parametrize('field', ['missing_release', 'relative_root', 'tag', 'commit', 'code', 'legacy_root'])
def test_completed_simnow_release_identity_mismatch_blocks_even_with_matching_hashes(tmp_path, monkeypatch, field):
    import json
    from app.runtime_retention import _hash
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=False, loaded=False)
    intent = _closed_simnow_intent(tmp_path, old)
    value = json.loads(intent.read_text())
    plan_path = intent.parent / 'switch-plan.private.json'
    plan = json.loads(plan_path.read_text())
    snapshot = plan['snapshot']
    if field == 'missing_release':
        snapshot['preimage'].pop('release')
    elif field == 'relative_root':
        snapshot['preimage']['release']['root'] = 'relative/root'
    elif field in {'tag', 'commit'}:
        snapshot['preimage']['release'][field] = 'v9.9.9' if field == 'tag' else 'b' * 40
    elif field == 'code':
        snapshot['candidate']['identities']['code'] = 'b' * 40
    else:
        snapshot['candidate']['root'] = str(tmp_path / 'different')
    plan['plan_hash'] = _hash({k: v for k, v in plan.items() if k != 'plan_hash'})
    value.update(snapshot=snapshot, plan_hash=plan['plan_hash'])
    plan_path.write_text(json.dumps(plan))
    intent.write_text(json.dumps(value))
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


@pytest.mark.parametrize('damage', ['intent_only_root', 'missing_plan_release', 'identity_release'])
def test_completed_simnow_release_is_bound_to_original_plan_and_code_identity(tmp_path, monkeypatch, damage):
    import json
    from app.runtime_retention import _hash
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=False, loaded=False)
    intent = _closed_simnow_intent(tmp_path, old)
    value = json.loads(intent.read_text())
    plan_path = intent.parent / 'switch-plan.private.json'
    plan = json.loads(plan_path.read_text())
    if damage == 'intent_only_root':
        value['snapshot']['preimage']['release']['root'] = str(tmp_path / 'different')
    elif damage == 'missing_plan_release':
        plan['snapshot']['preimage'].pop('release')
        plan['plan_hash'] = _hash({k: v for k, v in plan.items() if k != 'plan_hash'})
        value['plan_hash'] = plan['plan_hash']
    else:
        plan['snapshot']['candidate']['identities']['release']['root'] = str(tmp_path / 'different')
        plan['plan_hash'] = _hash({k: v for k, v in plan.items() if k != 'plan_hash'})
        value.update(plan_hash=plan['plan_hash'], snapshot=plan['snapshot'])
    plan_path.write_text(json.dumps(plan))
    intent.write_text(json.dumps(value))
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


@pytest.mark.parametrize('artifact', ['switch-plan.private.json', 'late-started-receipt.private.json',
    'late-started-beforeimage.private.json', 'late-started-reconciliation-claim.private.json'])
def test_tampered_completed_simnow_chain_blocks(tmp_path, monkeypatch, artifact):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=False, loaded=False)
    intent = _closed_simnow_intent(tmp_path, old, late=True)
    path = intent.parent / artifact
    value = json.loads(path.read_bytes())
    value['changed'] = True
    path.write_text(json.dumps(value))
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


@pytest.mark.parametrize('field', ['project_root', 'api_env', 'sdk_python', 'state_root',
    'state_project_root', 'ordinary_takeover_permit', 'deployment_connection_permit',
    'infrastructure_recovery_permit'])
def test_all_simnow_path_fields_pin_old_tree(tmp_path, monkeypatch, field):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    value = json.loads(config.read_text())
    value['api_env'] = str(tmp_path / 'current/.venv')
    value[field] = str(old / 'dependency')
    config.write_text(json.dumps(value))
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'retained'


def test_simnow_monitor_drift_during_probe_blocks(tmp_path, monkeypatch):
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    original = backend._command
    def changing(argv):
        if argv[0] == '/bin/ps':
            monitor.write_text('{"project_root":"/changed"}')
        return original(argv)
    monkeypatch.setattr(backend, '_command', changing)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


@pytest.mark.parametrize('damage', ['empty', 'schema', 'unknown', 'missing_path'])
def test_unknown_or_incomplete_simnow_structure_blocks(tmp_path, monkeypatch, damage):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    value = json.loads(config.read_text())
    if damage == 'empty':
        value = {}
    elif damage == 'schema':
        value['schema'] = 99
    elif damage == 'unknown':
        value['alternate_api_env'] = str(old)
    else:
        value.pop('sdk_python')
    config.write_text(json.dumps(value))
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


def test_tampered_normal_terminal_cannot_close_simnow_intent(tmp_path, monkeypatch):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=False, loaded=False)
    intent = _closed_simnow_intent(tmp_path, old)
    value = json.loads(intent.read_text())
    value['native_recovery_complete'] = True
    intent.write_text(json.dumps(value))
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


def test_pending_simnow_intent_preserves_non_ascii_root(tmp_path, monkeypatch):
    import json
    home = tmp_path / '扩展盘'
    home.mkdir()
    old, config, monitor, backend = _simnow_fixture(home, monkeypatch, installed=False, loaded=False)
    intent = home / 'output/simnow-switch/switch-intent.private.json'
    intent.parent.mkdir(parents=True)
    intent.write_text(json.dumps({'stage': 'START_REQUESTED', 'snapshot': {'old_root': str(old)}}))
    intent.chmod(0o600)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'retained'


@pytest.mark.parametrize('intermediate', [False, True])
def test_simnow_api_env_alias_preserves_real_target(tmp_path, monkeypatch, intermediate):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    (old / '.venv').mkdir()
    alias = tmp_path / 'api-alias'
    alias.symlink_to(old if intermediate else old / '.venv', target_is_directory=True)
    value = json.loads(config.read_text())
    value['api_env'] = str(alias / '.venv' if intermediate else alias)
    config.write_text(json.dumps(value))
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'retained'


@pytest.mark.parametrize('intermediate', [False, True])
def test_simnow_api_env_alias_target_drift_blocks(tmp_path, monkeypatch, intermediate):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    (old / '.venv').mkdir()
    destination = tmp_path / 'current'
    (destination / '.venv').mkdir()
    alias = tmp_path / 'api-alias'
    alias.symlink_to(old if intermediate else old / '.venv', target_is_directory=True)
    value = json.loads(config.read_text())
    value['api_env'] = str(alias / '.venv' if intermediate else alias)
    config.write_text(json.dumps(value))
    original = backend._command
    def changing(argv):
        if argv[0] == '/bin/ps':
            alias.unlink()
            alias.symlink_to(destination if intermediate else destination / '.venv', target_is_directory=True)
        return original(argv)
    monkeypatch.setattr(backend, '_command', changing)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


def test_simnow_state_directory_content_updates_are_not_path_drift(tmp_path, monkeypatch):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    state = tmp_path / 'current/state'
    state.mkdir()
    value = json.loads(config.read_text())
    value['state_root'] = str(state)
    config.write_text(json.dumps(value))
    original = backend._command
    def changing(argv):
        if argv[0] == '/bin/ps':
            (state / 'new-journal').write_text('new natural state')
        return original(argv)
    monkeypatch.setattr(backend, '_command', changing)
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'retained'


def test_simnow_alias_chain_keeps_intermediate_release_dependency(tmp_path, monkeypatch):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch)
    destination = tmp_path / 'current/.venv'
    destination.mkdir()
    (old / '.venv').symlink_to(destination, target_is_directory=True)
    alias = tmp_path / 'api-alias'
    alias.symlink_to(old / '.venv', target_is_directory=True)
    value = json.loads(config.read_text())
    value['api_env'] = str(alias)
    config.write_text(json.dumps(value))
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'retained'


@pytest.mark.parametrize("field,value", [("account_recovery_hold",True),
    ("preparation_recovery_permit","path")])
def test_held_and_preparation_config_paths_are_known_conservative_references(tmp_path,monkeypatch,field,value):
    import json
    old,config,monitor,backend=_simnow_fixture(tmp_path,monkeypatch)
    current=json.loads(config.read_text())
    current[field]=str(tmp_path/"unissued/preparation-recovery-permit.private.json") if value=="path" else value
    config.write_text(json.dumps(current))
    result=build_cleanup_plan((old,),backend=backend)
    assert result["targets"][0]["status"]=="retained"


def _private_recovery(tmp_path,old,*,child=False,candidate=False):
    import json
    base=tmp_path/"Library/Application Support/GuiyiQuant"
    name="simnow-stable-migration-candidate-v69" if candidate else "simnow-preparation-recovery-20261103"
    folder=base/name
    folder.mkdir(mode=0o700)
    if child:
        folder=folder/"pre-native-resume"
        folder.mkdir(mode=0o700)
    path=folder/("candidate.private.json" if candidate else "state.private.json")
    path.write_text(json.dumps(dict(stage="VERIFYING",result="UNKNOWN",dependency=str(old))))
    path.chmod(0o600)
    return path


@pytest.mark.parametrize("child",[False,True])
def test_stable_unknown_recovery_pins_both_original_and_resume_layer(tmp_path,monkeypatch,child):
    old,config,monitor,backend=_simnow_fixture(tmp_path,monkeypatch,installed=False,loaded=False)
    _private_recovery(tmp_path,old,child=child)
    result=build_cleanup_plan((old,),backend=backend)
    assert result["targets"][0]["status"]=="retained"
    assert any("simnow-private" in reason for reason in result["targets"][0]["references"])


def test_uninstalled_stable_candidate_still_pins_its_release_dependency(tmp_path,monkeypatch):
    old,config,monitor,backend=_simnow_fixture(tmp_path,monkeypatch,installed=False,loaded=False)
    path=_private_recovery(tmp_path,old,candidate=True)
    path.write_bytes(config.read_bytes())
    result=build_cleanup_plan((old,),backend=backend)
    assert result["targets"][0]["status"]=="retained"


@pytest.mark.parametrize("drift",["content","new_file","symlink"])
def test_stable_private_recovery_drift_or_alias_blocks_scan(tmp_path,monkeypatch,drift):
    import json
    old,config,monitor,backend=_simnow_fixture(tmp_path,monkeypatch,installed=False,loaded=False)
    path=_private_recovery(tmp_path,old)
    verify = _SimNowReferences.verify

    def changed(self):
        if drift=="content":
            path.write_text(json.dumps(dict(dependency="changed")))
        elif drift=="new_file":
            extra=path.parent/"new.private.json"
            extra.write_text('{}');extra.chmod(0o600)
        else:
            path.unlink();path.symlink_to(config)
        verify(self)
    monkeypatch.setattr('app.runtime_retention._SimNowReferences.verify',changed)
    assert build_cleanup_plan((old,),backend=backend)["targets"][0]["status"]=="blocked"


def test_nonboolean_hold_is_not_a_valid_known_config(tmp_path,monkeypatch):
    import json
    old,config,monitor,backend=_simnow_fixture(tmp_path,monkeypatch)
    value=json.loads(config.read_text());value["account_recovery_hold"]="yes"
    config.write_text(json.dumps(value))
    assert build_cleanup_plan((old,),backend=backend)["targets"][0]["status"]=="blocked"


@pytest.mark.parametrize("missing_config",[True,False])
def test_uninstalled_plist_pins_its_code_and_requires_its_config(tmp_path,monkeypatch,missing_config):
    import json,plistlib
    old,config,monitor,backend=_simnow_fixture(tmp_path,monkeypatch,installed=False,loaded=False)
    path=_private_recovery(tmp_path,old,candidate=True)
    value=json.loads(config.read_bytes());value['api_env']=str(tmp_path/'current/.venv')
    path.write_text(json.dumps(value))
    plist=path.parent/'candidate.private.plist'
    plist.write_bytes(plistlib.dumps(dict(Label='com.guiyi.quant-simnow',
        WorkingDirectory=str(old),ProgramArguments=['/usr/bin/python3','-I',str(old/'runner.py'),'--config',str(path),'--trade'])))
    plist.chmod(0o600)
    if missing_config:path.unlink()
    result=build_cleanup_plan((old,),backend=backend)
    assert result['targets'][0]['status']==('blocked' if missing_config else 'retained')


def test_private_recovery_unknown_nested_directory_blocks_instead_of_hiding_refs(tmp_path,monkeypatch):
    old,config,monitor,backend=_simnow_fixture(tmp_path,monkeypatch,installed=False,loaded=False)
    path=_private_recovery(tmp_path,old)
    (path.parent/'unexpected').mkdir(mode=0o700)
    assert build_cleanup_plan((old,),backend=backend)['targets'][0]['status']=='blocked'


@pytest.mark.parametrize('word',['UNKNOWN','COMPLETE','future-result'])
def test_stable_recovery_labels_alone_never_close_dependency(tmp_path,monkeypatch,word):
    import json
    old,config,monitor,backend=_simnow_fixture(tmp_path,monkeypatch,installed=False,loaded=False)
    path=_private_recovery(tmp_path,old)
    path.write_text(json.dumps(dict(schema='future-recovery',stage=word,root=str(old))))
    assert build_cleanup_plan((old,),backend=backend)['targets'][0]['status']=='retained'


@pytest.mark.parametrize('name', [
    'simnow-stable-migration-v75-20261103',
    'simnow-infrastructure-recovery-v79-20261104',
    'simnow-infrastructure-recovery-v79-start-continuation-20261104',
])
def test_current_private_recovery_directories_keep_unknown_dependencies(tmp_path, monkeypatch, name):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch, installed=False, loaded=False)
    # Remove the unrelated fixture pin so this specifically proves directory discovery.
    value = json.loads(config.read_text())
    value['api_env'] = str(tmp_path / 'current/.venv')
    config.write_text(json.dumps(value))
    folder = tmp_path / 'Library/Application Support/GuiyiQuant' / name
    folder.mkdir(mode=0o700)
    evidence = folder / 'state.private.json'
    evidence.write_text(json.dumps(dict(result='UNKNOWN', old_root=str(old))))
    evidence.chmod(0o600)
    plan = build_cleanup_plan((old,), backend=backend)
    assert plan['targets'][0]['status'] == 'retained'
    assert any(name in reason for reason in plan['targets'][0]['references'])


@pytest.mark.parametrize('uninstalled', [False, True])
def test_existing_infrastructure_permit_outside_inventory_blocks_cleanup(tmp_path, monkeypatch, uninstalled):
    import json
    old, config, monitor, backend = _simnow_fixture(tmp_path, monkeypatch,
        installed=not uninstalled, loaded=not uninstalled)
    folder = tmp_path / 'operator-exact-recovery'
    folder.mkdir(mode=0o700)
    permit = folder / 'infrastructure-recovery-permit.private.json'
    permit.write_text(json.dumps(dict(source=dict(old_root=str(old)))))
    permit.chmod(0o600)
    value = json.loads(config.read_text())
    value.update(api_env=str(tmp_path / 'current/.venv'), infrastructure_recovery_permit=str(permit))
    config.write_text(json.dumps(value))
    if uninstalled:
        candidate = _private_recovery(tmp_path, old, candidate=True)
        candidate.write_bytes(config.read_bytes())
    assert build_cleanup_plan((old,), backend=backend)['targets'][0]['status'] == 'blocked'


@pytest.mark.parametrize('extra',['Program','EnvironmentVariables'])
def test_private_candidate_rejects_unrecognized_executable_overrides(tmp_path,monkeypatch,extra):
    import json,plistlib
    old,config,monitor,backend=_simnow_fixture(tmp_path,monkeypatch,installed=False,loaded=False)
    path=_private_recovery(tmp_path,old,candidate=True)
    value=json.loads(config.read_bytes());value['api_env']=str(tmp_path/'current/.venv')
    path.write_text(json.dumps(value))
    plist=path.parent/'candidate.private.plist'
    payload=dict(Label='com.guiyi.quant-simnow',WorkingDirectory=str(tmp_path/'current'),
        ProgramArguments=['/usr/bin/python3','-I',str(tmp_path/'current/runner.py'),'--config',str(path),'--trade'])
    payload[extra]=str(old/'runner') if extra=='Program' else dict(PYTHONPATH=str(old))
    plist.write_bytes(plistlib.dumps(payload));plist.chmod(0o600)
    assert build_cleanup_plan((old,),backend=backend)['targets'][0]['status']=='blocked'


def test_tqkq_config_pins_source_even_when_worker_stopped(tmp_path, monkeypatch):
    from app.runtime_retention import RetentionBackend, RetentionError
    from guiyi_quant.tq_simulation.runtime import write_private
    root = tmp_path / "release"
    root.mkdir()
    folder = tmp_path / "Library/Application Support/GuiyiQuant/tqkq-simulation"
    folder.mkdir(parents=True, mode=0o700)
    path = folder / "config.json"
    config = dict(schema=1, provider="TQKQ", account_id="a"*64, root=str(root), commit="b"*40, tag="v1.16.82")
    write_private(path, config)
    backend = RetentionBackend(home=tmp_path)
    def command(args):
        if args[0] == "/bin/launchctl": return "PID\tStatus\tLabel\n"
        if args[0] == "/usr/sbin/lsof": return "p99\nfcwd\nn/unrelated"
        return "99 /usr/bin/python unrelated"
    monkeypatch.setattr(backend, "_command", command)
    assert backend.references_by_root((root,))[str(root)] == ["tqkq-private:configured-source"]
    write_private(path, {**config, "provider": "UNPROVEN"})
    with pytest.raises(RetentionError, match="TQKQ_CONFIGURATION_UNPROVEN"):
        backend.references_by_root((root,))


@pytest.mark.parametrize(("result_code", "status"), [(0, "loaded"), (113, "absent"), (1, "unknown")])
@pytest.mark.parametrize("service", ["market-target-redis", "market-minute-redis", "simulation-observer"])
def test_standalone_service_read_requires_explicit_absence(tmp_path, monkeypatch, result_code, status, service):
    import os
    import subprocess
    from app.runtime_retention import RetentionError, _read_standalone_launchd

    uid = os.getuid()
    domain = f"gui/{uid}"
    label = f"com.guiyi.quant-{service}"
    monkeypatch.setattr("app.runtime_identity.read_command", lambda args, **_: args[-1] == domain)

    def command(args, **kwargs):
        assert args == ["/bin/launchctl", "print", f"{domain}/{label}"]
        absence = f'Could not find service "{label}" in domain for user gui: {uid}'
        return subprocess.CompletedProcess(args, result_code, "definition" if result_code == 0 else "",
                                           "" if result_code == 0 else absence)

    monkeypatch.setattr("app.runtime_identity.command_result", command)
    if status == "unknown":
        with pytest.raises(RetentionError, match="CLEANUP_STANDALONE_DEFINITION_UNPROVEN"):
            _read_standalone_launchd(label, root=tmp_path)
    else:
        assert _read_standalone_launchd(label, root=tmp_path) == ("definition" if status == "loaded" else None)


@pytest.mark.parametrize("damage", [None, "extra_arg", "bad_pin", "extra_path", "unknown_env", "changed_path"])
@pytest.mark.parametrize("shared", [False, True])
def test_htdy_forward_pins_installed_and_loaded_dependencies(tmp_path, monkeypatch, damage, shared):
    import plistlib
    from app.runtime_retention import HTDY_FORWARD_LABEL, SHARED_FORWARD_LABEL, RetentionBackend
    label = SHARED_FORWARD_LABEL if shared else HTDY_FORWARD_LABEL

    home = tmp_path.resolve()
    monkeypatch.setattr("app.core.env.PROJECT_ROOT", home)
    source, python_root, alias = (home / n for n in ("forward", "dev", "package"))
    for path in (source, python_root, alias):
        path.mkdir()
    (source / "packages").mkdir()
    (source / "packages/quant-core").symlink_to(alias, target_is_directory=True)
    args = [str(python_root / "services/quant-api/.venv/bin/python"), "-B", "-u",
            str(source / "scripts/research/htdy_forward.py"), "shared-run" if shared else "run", "a" * 32, "b" * 40, "c" * 40]
    default_path = "/usr/bin:/bin:/usr/sbin:/sbin"
    env = {"LANG": "en_US.UTF-8", "OPENBLAS_NUM_THREADS": "1", "PATH": default_path + ":/opt/homebrew/bin",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
           "PYTHONPATH": f"{source}:{source}/services/quant-api:{source}/packages/quant-core:{source}/scripts/research"}
    if damage == "bad_pin":
        args[-1] = "invalid"
    if damage == "extra_path":
        env["PYTHONPATH"] += ":/unverified"
    agents = home / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    (agents / (label + ".plist")).write_bytes(plistlib.dumps(dict(
        Label=label, ProgramArguments=args, WorkingDirectory=str(source), EnvironmentVariables=env,
        ProcessType="Background", ThrottleInterval=20)))
    if damage == "extra_arg":
        args.append("--unknown")
    if damage == "unknown_env":
        env["PYTHONHOME"] = "/unknown"
    if damage == "changed_path":
        default_path = "/unknown"
    observed = (f"{label} = {{\n\tprogram = {args[0]}\n\tworking directory = {source}\n"
                "\targuments = {\n" + "\n".join(args) + "\n}\n"
                f"default environment = {{\nPATH => {default_path}\n}}\nenvironment = {{\n"
                + "\n".join(f"{k} => {v}" for k, v in env.items()) + "\n}\n}")
    backend = RetentionBackend(home=home)
    monkeypatch.setattr("app.runtime_retention._read_standalone_launchd", lambda *a, **kw: observed)
    monkeypatch.setattr(backend, "_command", lambda cmd: (
        f"PID\tStatus\tLabel\n-\t0\t{label}" if cmd[0] == "/bin/launchctl"
        else "p3\nfcwd\nn/unrelated" if cmd[0] == "/usr/sbin/lsof" else "3 fixture"))
    roots = (source, python_root, alias)
    if damage:
        with pytest.raises(ValueError, match="DEFINITION_UNPROVEN"):
            backend.references_by_root(roots)
    else:
        assert backend.references_by_root(roots) == {
            str(root): [f"plist:{label}", f"loaded:{label}"] for root in roots}

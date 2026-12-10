from dataclasses import asdict, replace
from datetime import datetime
import json
import os
import sqlite3

import pytest

from app import workstation_port_release as ports
from app.api import workstation_settings as config
from app.backtest_center.store import RunStore
from app.runtime_bindings import CONTRACTS, BindingRegistry, ServiceBinding, market_start_preimage, registry_path
from app.workstation_port_release import WorkstationPortBackend, commit_port, quiet_backtest


def write(path, value):
    path.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    return path


def plus():
    return {**{k: "/configured/" + k for k in config.PLUS_PATHS}, "RQSDK_LICENSE": "private-placeholder"}


def test_api_profile_only_composes_for_exact_supervised_owner(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    home = tmp_path / "private"
    source = write(home / "plus", plus())
    key = config.install(source, home)
    assert config.install(source, home) == key
    monkeypatch.setattr(config, "runtime_directory", lambda: home)
    monkeypatch.delenv("GUIYI_RUNTIME_HANDOVER_ENABLED", raising=False)
    assert config.configured_environment() == {}
    binding = service("api", tmp_path)
    monkeypatch.setattr(config, "resolve_service_binding", lambda _: binding)
    monkeypatch.setenv("GUIYI_RUNTIME_HANDOVER_ENABLED", "1")
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    for k, v in {"GUIYI_PROJECT_ROOT": str(tmp_path), "GUIYI_RUNTIME_GENERATION": "1",
                 "GUIYI_RUNTIME_TAG": binding.tag, "GUIYI_RUNTIME_COMMIT": binding.commit}.items():
        monkeypatch.setenv(k, v)
    for k in config.PLUS:
        monkeypatch.delenv(k, raising=False)
    assert config.configured_environment() == plus()
    monkeypatch.setenv("RQSDK_LICENSE", "conflict")
    with pytest.raises(ValueError, match="ENV_CONFLICT"):
        config.configured_environment()
    monkeypatch.setenv("GUIYI_RUNTIME_GENERATION", "2")
    with pytest.raises(ValueError, match="OWNER_MISMATCH"):
        config.configured_environment()
    reader = {config.READER: "reader-placeholder"}
    assert config.install(write(home / "reader", reader), home) != key
    assert config.profile(home / config.PROFILE)[0] == plus() | reader
    with pytest.raises(ValueError, match="PROFILE_CONFLICT"):
        config.install(write(home / "reader", {config.READER: "changed"}), home)
    assert config.profile(home / config.PROFILE)[0] == plus() | reader


def test_profile_rejects_untrusted_or_extra_settings(tmp_path):
    tmp_path = tmp_path.resolve()
    p = write(tmp_path / "input", {"PATH": "/tmp"})
    for value in ({"PATH": "/tmp"}, {"RQSDK_LICENSE": "a"}, plus() | {"GUIYI_BACKTEST_PLUS_PYTHON": "relative"}):
        write(p, value)
        with pytest.raises(ValueError, match="PROFILE_INVALID"):
            config.profile(p)
    write(p, plus()).chmod(0o644)
    with pytest.raises(ValueError, match="PROFILE_INVALID"):
        config.profile(p)
    link = p.with_name("link")
    link.symlink_to(p)
    p.chmod(0o600)
    with pytest.raises(ValueError, match="PROFILE_INVALID"):
        config.profile(link)
    link.unlink()
    os.link(p, link)
    with pytest.raises(ValueError, match="PROFILE_INVALID"):
        config.profile(p)


def test_archive_profile_is_private_and_leaves_the_rollback_profile_unchanged(tmp_path):
    home = tmp_path.resolve() / "private"
    shared = plus() | {config.READER: "simulation-reader"}
    config.install(write(home / "base-input", shared), home)
    base_file = home / config.PROFILE
    original = base_file.read_bytes()
    archive = {config.ARCHIVE_READER: "archive-reader"}
    config.install(write(home / "archive-input", archive), home)
    assert base_file.read_bytes() == original
    assert config.api_profile(home)[0] == shared | archive
    assert config.api_profile(home, include_archive=False)[0] == shared
    with pytest.raises(ValueError, match="PROFILE_CONFLICT"):
        config.install(write(home / "replacement", {config.ARCHIVE_READER: "shifted-reader"}), home)
    with pytest.raises(ValueError, match="PROFILE_INVALID"):
        config.install(write(home / "mixed-input", shared | archive), home)
    (home / config.ARCHIVE_PROFILE).chmod(0o644)
    with pytest.raises(ValueError, match="PROFILE_INVALID"):
        config.api_profile(home)
    assert config.api_profile(home, include_archive=False)[0] == shared


def service(name, root):
    return ServiceBinding(name, str(root), "v1.0.0", "a" * 40, 1, True, dict.fromkeys(CONTRACTS, "0" * 64))


def test_cas_preserves_live_and_absent_peers_and_checks_old_registry(tmp_path):
    home = tmp_path.resolve()
    old = {k: service(k, home) for k in ("api", "web", "live", "weekly-audit")}
    content = {k: asdict(v) for k,v in old.items()}
    content["weekly-audit"]["root"] = str(home / "retired")
    write(registry_path(home), {"schema_version": 1, "services": content})
    previous, before, _ = market_start_preimage(home=home)
    target = home / "release"
    target.mkdir()
    def candidate(name):
        return replace(old[name], root=str(target), generation=2, tag="v1.0.1", commit="b" * 40,
                       launchd_label=f"com.guiyi.quant-{name}-candidate-" + "1" * 32)
    with pytest.raises(ValueError, match="SCOPE"):
        commit_port(previous, before, candidate("live"), home=home)
    api = candidate("api")
    def drift():
        raise ValueError("WORKSTATION_PEER_DRIFT")

    with pytest.raises(ValueError, match="WORKSTATION_PEER_DRIFT"):
        commit_port(previous, before, api, home=home, recheck_peer=drift)
    assert market_start_preimage(home=home)[:2] == (previous, before)
    commit_port(previous, before, api, home=home)
    current, digest, _ = market_start_preimage(home=home)
    assert current.services == {**previous.services, "api": api}
    with pytest.raises(ValueError, match="DRIFT"):
        commit_port(previous, before, candidate("web"), home=home)
    web = candidate("web")
    commit_port(current, digest, web, home=home)
    assert market_start_preimage(home=home)[0] == BindingRegistry(1, {**current.services, "web": web})


def test_quiet_checks_runs_and_first_experiment_writer(tmp_path):
    path = tmp_path.resolve() / "runs.db"
    RunStore(path)
    with quiet_backtest(path, reserve=True):
        with sqlite3.connect(path, timeout=0) as other, pytest.raises(sqlite3.OperationalError, match="locked"):
            other.execute("BEGIN IMMEDIATE")
    experiments = path.with_name(path.name + ".experiments.sqlite3")
    with pytest.raises(ValueError, match="STORE_DRIFT"), quiet_backtest(path, reserve=True):
        with sqlite3.connect(experiments) as db:
            db.execute("CREATE TABLE experiments (status text)")
            db.execute("INSERT INTO experiments VALUES ('RUNNING')")
    with pytest.raises(ValueError, match="BUSY"), quiet_backtest(path, reserve=False):
        pass
    with sqlite3.connect(experiments) as db:
        db.execute("UPDATE experiments SET status='SUCCEEDED'")
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE bt_runs RENAME TO old")
        db.execute("CREATE TABLE bt_runs(status text)")
        db.execute("INSERT INTO bt_runs VALUES ('CANCELING')")
    with pytest.raises(ValueError, match="BUSY"), quiet_backtest(path, reserve=True):
        pass


def test_failed_preflight_never_drains_old_owner(tmp_path, monkeypatch):
    from app.runtime_deployment import LaunchdBackend
    seen = []
    def fail(_):
        raise ValueError("PEER_DRIFT")
    backend = WorkstationPortBackend(tmp_path, fail, lambda _: None)
    backend.candidates["web"] = object()
    monkeypatch.setattr(LaunchdBackend, "_drain_bound_owner", lambda *args: seen.append(args))
    with pytest.raises(ValueError, match="PEER_DRIFT"):
        backend.drain_owner("web", object(), "request")
    assert seen == []


@pytest.mark.parametrize("store_proved", [True, False])
def test_formal_minute_port_drains_under_one_reservation(tmp_path, monkeypatch, store_proved):
    root = tmp_path.resolve()
    path = root / "runs.db"
    RunStore(path)
    (root / "previous").mkdir()
    (root / "candidate").mkdir()
    binding = service("api", root / "previous")
    candidate = replace(binding, root=str(root / "candidate"), generation=2)
    verified = []
    proved_ports = []
    drained = []
    backend = WorkstationPortBackend(path, verified.append, lambda _: None)
    backend.candidates["api"] = candidate

    def formal_path(port, *, for_bundle_update=False):
        assert for_bundle_update is True
        proved_ports.append(port)
        return path

    def drain(name, port):
        assert (name, port) == ("api", binding)
        with sqlite3.connect(path, timeout=0) as other, pytest.raises(sqlite3.OperationalError, match="locked"):
            other.execute("BEGIN IMMEDIATE")
        drained.append(port)
        return True

    state = {
        "phase": "active", "ready": True, "generation": 1,
        "proof": {"formal_minute": True, "backtest_store_path_sha256":
                  ports._backtest_path_fingerprint(path) if store_proved else "incorrect"},
    }
    monkeypatch.setattr(ports, "_formal_backtest_path", formal_path)
    monkeypatch.setattr(ports, "read_service_state", lambda _: state)
    monkeypatch.setattr(ports, "owner_process_matches", lambda *_: True)
    monkeypatch.setattr(ports, "owner_lock_available", lambda _: False)
    monkeypatch.setattr(backend, "_drain_bound_owner", drain)
    if store_proved:
        assert backend.drain_owner("api", binding, "request") is True
        assert drained == [binding]
        assert proved_ports == [binding, candidate, binding, candidate]
    else:
        with pytest.raises(ValueError, match="OWNER_STORE_UNPROVEN"):
            backend.drain_owner("api", binding, "request")
        assert drained == []
        assert proved_ports == [binding, candidate]
    assert verified == [candidate]


def test_candidate_definition_comes_from_canonical_service_template(tmp_path):
    import plistlib
    from app.workstation_port_release import expected_definition

    class Host:
        home = tmp_path
        def _plist(self, item):
            assert item.label == "com.guiyi.quant-api"
            return plistlib.dumps({"Label": item.label, "ProgramArguments": [], "EnvironmentVariables": {"PATH": "/bin"}})

    item = replace(service("api", tmp_path.resolve()), launchd_label="com.guiyi.quant-api-candidate-" + "a"*32)
    value = expected_definition(Host(), item)
    assert value["Label"] == item.label
    assert value["ProgramArguments"][2:] == ["handover-candidate", "api", "a"*32, "1"]
    assert value["EnvironmentVariables"] == {"PATH": "/bin"}


def test_next_release_validates_promoted_port_labels(tmp_path, monkeypatch):
    import plistlib

    from app import runtime_workstation_schema
    from app import workstation_port_release as release

    root = tmp_path.resolve()
    old_ports = {
        name: replace(service(name, root), generation=2, launchd_label=f"com.guiyi.quant-{name}-candidate-" + "a" * 32)
        for name in release.PAIR
    }
    peer = service("live", root)
    bindings = BindingRegistry(1, {"live": peer, **old_ports})
    path = root / ".local/state/guiyi/backtest-center/research.sqlite3"
    path.parent.mkdir(parents=True)
    RunStore(path)
    definitions = {}
    inspected = []

    class Host:
        home = root
        directory = root

        def inventory(self):
            return bindings, "registry", None

        def verify_application_release(self, *_):
            return old_ports["api"].contracts

        def verify_release(self, *_):
            pass

        def contracts(self, _):
            return old_ports["api"].contracts

        def settings(self):
            return {"DATABASE_URL": "fixture"}, "market"

        def path(self, item):
            return root / item.label

        def bytes(self, filename):
            return definitions.get(filename, b"dispatcher")

        def _plist(self, item):
            return plistlib.dumps({"Label": item.label, "ProgramArguments": []})

        def ready(self, items):
            inspected.extend(items.values())

    monkeypatch.setattr(release, "_formal_backtest_path", lambda *_args, **_kwargs: None)
    host = Host()
    for item in old_ports.values():
        definitions[host.path(item)] = plistlib.dumps(release.expected_definition(host, item))
    monkeypatch.setattr(release, "MARKET_RECOVERY_SERVICES", set(old_ports))
    monkeypatch.setattr(release, "protected", lambda *_, **__: {})
    monkeypatch.setattr(release, "assert_no_unknown_deployment", lambda: None)
    monkeypatch.setattr(release, "isolated_port", lambda _, item, __: inspected.append(item))
    monkeypatch.setattr(runtime_workstation_schema, "verify_installed_schema", lambda *_: None)
    monkeypatch.setattr(release, "api_profile", lambda *_, **__: ({
        "GUIYI_BACKTEST_PLUS_PYTHON": "/bin/sh",
        "GUIYI_BACKTEST_PLUS_BUNDLE": str(root),
        "GUIYI_BACKTEST_PLUS_COST_PROFILE": str(path),
        "RQSDK_LICENSE": "fixture",
    }, "profile"))
    tag = "v" + release.APP_VERSION
    _, completed, generation, *_ = release.validate(host, root, tag, "b" * 40)
    assert completed == set()
    assert generation == 3
    assert all(inspected.count(item) == 2 for item in old_ports.values())

    definitions[host.path(old_ports["api"])] = plistlib.dumps({"Label": old_ports["web"].label})
    with pytest.raises(ValueError, match="WORKSTATION_PORT_PLIST_DRIFT"):
        release.validate(host, root, tag, "b" * 40)

    active_ports = {
        name: replace(item, generation=3, tag=tag, commit="b" * 40)
        for name, item in old_ports.items()
    }
    for item in active_ports.values():
        definitions[host.path(item)] = plistlib.dumps(release.expected_definition(host, item))
    bindings = BindingRegistry(1, {"live": peer, **active_ports})
    _, completed, generation, *_ = release.validate(host, root, tag, "b" * 40)
    assert completed == set(release.PAIR)
    assert generation == 3

    active_ports["web"] = replace(active_ports["web"], generation=4)
    definitions[host.path(active_ports["web"])] = plistlib.dumps(release.expected_definition(host, active_ports["web"]))
    bindings = BindingRegistry(1, {"live": peer, **active_ports})
    with pytest.raises(ValueError, match="WORKSTATION_PORT_GENERATION_DRIFT"):
        release.validate(host, root, tag, "b" * 40)

    active_ports["web"] = replace(active_ports["web"], generation=5)
    definitions[host.path(active_ports["web"])] = plistlib.dumps(release.expected_definition(host, active_ports["web"]))
    bindings = BindingRegistry(1, {"live": peer, **active_ports})
    monkeypatch.setattr(release, "verify_rollback_target", lambda *_: peer.contracts)
    _, completed, generation, *_ = release.validate(host, root, tag, "b" * 40, rollback=True)
    assert completed == {"web"}
    assert generation == 5


def test_peer_inventory_allows_only_the_exact_prepared_port(tmp_path, monkeypatch):
    from app import runtime_workstation_forward as forward

    root = tmp_path.resolve()
    old = replace(service("api", root), launchd_label="com.guiyi.quant-api-candidate-" + "1" * 32)
    candidate = replace(old, generation=2, launchd_label="com.guiyi.quant-api-candidate-" + "2" * 32)
    inventory = BindingRegistry(1, {"api": old})
    agents = root / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    for label in (old.label, candidate.label):
        (agents / f"{label}.plist").touch()
    loaded = {old.label, candidate.label}

    class Host:
        home = root

        def authorities(self, _):
            return {}, loaded

    monkeypatch.setattr(forward, "REQUIRED_SERVICES", {"api"})
    monkeypatch.setattr(forward, "read_launchd_service", lambda *_, **__: None)
    with pytest.raises(ValueError, match="WORKSTATION_UNOWNED_JOB"):
        forward.WorkstationHost.evidence(Host(), inventory, root, peers_only=True)
    forward.WorkstationHost.evidence(Host(), inventory, root, peers_only=True, prepared_port=candidate)
    loaded.add("com.guiyi.quant-api-candidate-" + "3" * 32)
    with pytest.raises(ValueError, match="WORKSTATION_UNOWNED_JOB"):
        forward.WorkstationHost.evidence(Host(), inventory, root, peers_only=True, prepared_port=candidate)


def test_completed_api_can_finish_web_without_restarting_api(tmp_path, monkeypatch):
    from app import workstation_port_release as release

    home = tmp_path.resolve()
    target = home / "release"
    target.mkdir()
    web = replace(service("web", home), launchd_label="com.guiyi.quant-web-candidate-" + "3" * 32)
    api = replace(service("api", target), generation=2, tag="v1.0.1", commit="b" * 40,
                  launchd_label="com.guiyi.quant-api-candidate-" + "1"*32)
    current = BindingRegistry(1, {"api": api, "web": web, "live": service("live", home)})
    write(registry_path(home), asdict(current))
    calls = []

    class Host:
        def __init__(self):
            self.home = home
        def inventory(self):
            return market_start_preimage(home=home)
        def ready(self, items):
            calls.extend(items)
        def settings(self):
            return {}, "market"
        def path(self, item):
            return home / item.label
        def bytes(self, path):
            return path.read_bytes()
        directory = home

    host = Host()
    def validate(*args, **kwargs):
        registry, _, _ = host.inventory()
        done = {n for n in release.PAIR if registry.services[n].root == str(target)}
        return registry, done, 2, "market", "profile", {"running": {}}, home / "unused", api.contracts, "exact"

    def handover(name, previous, new, *, backend, commit_binding):
        import plistlib

        assert name == "web" and previous == web
        assert new.launchd_label is None
        backend.candidates[name] = replace(new, launchd_label="com.guiyi.quant-web-candidate-" + "2"*32)
        prepared = backend.candidates[name]
        host.path(prepared).write_bytes(plistlib.dumps({"Label": prepared.label}))
        backend.check_candidate(prepared)
        commit_binding()
        return "switched"

    monkeypatch.setattr(release, "validate", validate)
    def protected(_, registry, __, *, prepared_port=None, reference_drain=None):
        assert reference_drain is None
        if prepared_port is not None:
            assert registry.services["web"] == web
            assert prepared_port.generation == 2 and prepared_port.label != web.label
        return {"running": {}}

    monkeypatch.setattr(release, "protected", protected)
    monkeypatch.setattr(release, "api_profile", lambda *_, **__: ({}, "profile"))
    monkeypatch.setattr(release, "isolated_port", lambda *_: None)
    monkeypatch.setattr(release, "expected_definition", lambda _, item: {"Label": item.label})
    monkeypatch.setattr(host, "verify_release", lambda *_: None, raising=False)
    monkeypatch.setattr(host, "contracts", lambda _: api.contracts, raising=False)
    monkeypatch.setattr(release, "verify_contracts", lambda *_, **__: "exact")
    monkeypatch.setattr(release, "execute_handover", handover)
    assert release.run(host, "apply", target, api.tag, api.commit)["status"] == "switched"
    assert host.inventory()[0].services["api"] == api
    assert release.run(host, "apply", target, api.tag, api.commit)["status"] == "switched"
    assert calls == ["web"]


@pytest.mark.parametrize("failure", [
    None, "changed_request", "busy", "different_pid", "newer_process", "drift", "missing", "bool_schema",
])
def test_parked_reference_proves_original_drain_and_unowned_lock(tmp_path, monkeypatch, failure):
    from app import workstation_port_release as release

    directory = tmp_path.resolve() / "runtime"
    item = service("reference-worker", tmp_path.resolve())
    request = "a" * 32
    control = {"schema_version": 1, "service": item.service, "generation": item.generation,
               "phase": "drain", "request_id": request}
    owner = {"schema_version": 1, "service": item.service, "generation": item.generation, "pid": 123,
             "phase": "parked", "ready": False, "at": datetime(2026, 12, 2, 19, 30).astimezone().isoformat()}
    control_path = write(directory / "reference-worker.handover.json", control)
    write(directory / "reference-worker.owner.json", owner)

    class Host:
        now = staticmethod(lambda: datetime(2026, 12, 2, 20).astimezone())

        def verify_loaded(self, binding, output):
            assert binding == item and output == "loaded"

    host = Host()
    host.directory = directory
    monkeypatch.setattr(release, "read_launchd_service", lambda *_, **__: "loaded")
    monkeypatch.setattr(release, "verify_loaded_service", lambda *_, **__: {
        "pid": "124" if failure == "different_pid" else "123",
    })
    monkeypatch.setattr(release, "read_command", lambda *_, **__: (
        "Wed Dec  2 19:45:00 2026" if failure == "newer_process" else "Wed Dec  2 19:15:00 2026"
    ))

    def free(name, *, runtime_dir):
        assert name == item.service and runtime_dir == directory
        if failure == "drift":
            write(control_path, {**control, "phase": "cancelled"})
        return failure != "busy"

    monkeypatch.setattr(release, "owner_lock_available", free)
    if failure == "changed_request":
        write(control_path, {**control, "request_id": "b" * 32})
    if failure == "missing":
        control_path.unlink()
    if failure == "bool_schema":
        write(control_path, {**control, "schema_version": True})
    if failure:
        with pytest.raises(ValueError, match="WORKSTATION_REFERENCE_PARK_UNPROVEN"):
            release.parked_reference(host, item, request)
    else:
        proof = release.parked_reference(host, item, request)
        assert proof["pid"] == 123 and proof["phase"] == "parked"
        assert proof == release.parked_reference(host, item, request)


def test_v2_retirement_accepts_only_verified_consumers_and_exact_contracts(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app import workstation_port_release as release

    root = tmp_path.resolve()
    baseline, market, candidate = (root / name for name in ("baseline", "market", "candidate"))
    for directory in (baseline, market, candidate):
        directory.mkdir()
    old = service("api", baseline).contracts
    new = old | release.V2_RETIREMENT_CONTRACTS
    tag, commit = "v1.16.168", "c" * 40
    services = {
        name: replace(service(name, market), tag=release.V2_MARKET[0], commit=release.V2_MARKET[1])
        for name in release.LIVE_PEERS
    } | {
        name: replace(service(name, baseline), tag=release.V2_ROLLBACK[0], commit=release.V2_ROLLBACK[1])
        for name in release.PAIR
    }
    disk = {baseline: old, market: old, candidate: new}
    host = SimpleNamespace(verify_release=lambda *_: None, contracts=disk.__getitem__)
    monkeypatch.setattr(release, "v2_source_fingerprint", lambda _: release.V2_RETIREMENT_SOURCE)
    monkeypatch.setattr(release, "PROJECT_ROOT", candidate)
    monkeypatch.setattr(release, "APP_VERSION", tag[1:])

    registry = BindingRegistry(1, services)
    assert release.verify_contracts(host, registry, candidate, tag, commit, new, rollback=False) == "v2_retirement"
    for field in CONTRACTS:
        with pytest.raises(ValueError, match="SHARED_CONTRACT_DRIFT"):
            release.verify_contracts(host, registry, candidate, tag, commit, new | {field: "f"*64}, rollback=False)

    switched_api = replace(services["api"], root=str(candidate), tag=tag, commit=commit, contracts=new)
    partial = BindingRegistry(1, services | {"api": switched_api})
    assert release.verify_contracts(host, partial, baseline, *release.V2_ROLLBACK, old, rollback=True) == "v2_retirement"
    stale = replace(switched_api, contracts=old)
    with pytest.raises(ValueError, match="SHARED_CONTRACT_DRIFT"):
        release.verify_contracts(host, BindingRegistry(1, services | {"api": stale}), baseline,
                                 *release.V2_ROLLBACK, old, rollback=True)

    monkeypatch.setattr(release, "v2_source_fingerprint", lambda _: "f" * 64)
    with pytest.raises(ValueError, match="V2_READER_DRIFT"):
        release.verify_contracts(host, registry, candidate, tag, commit, new, rollback=False)


def test_rollback_generation_continues_after_first_port_even_if_other_was_already_on_target(tmp_path):
    home = tmp_path.resolve()
    baseline, candidate = (home / name for name in ("baseline", "candidate"))
    baseline.mkdir()
    candidate.mkdir()
    api = replace(service("api", candidate), generation=108, tag="v1.16.168", commit="c" * 40)
    web = replace(service("web", baseline), generation=107, tag="v1.16.167", commit="b" * 40)
    original = BindingRegistry(1, {"api": api, "web": web, "live": replace(service("live", home), generation=101)})
    write(registry_path(home), asdict(original))

    def rollback(item):
        return replace(item, root=str(baseline), tag=web.tag, commit=web.commit, generation=109,
                       launchd_label=f"com.guiyi.quant-{item.service}-candidate-" + "b" * 32)

    before, digest, _ = market_start_preimage(home=home)
    commit_port(before, digest, rollback(api), home=home)
    partial, digest, _ = market_start_preimage(home=home)
    with pytest.raises(ValueError, match="GENERATION_DRIFT"):
        commit_port(partial, digest, replace(rollback(web), generation=108), home=home)
    commit_port(partial, digest, rollback(web), home=home)
    current = market_start_preimage(home=home)[0]
    assert current.services == {**original.services, "api": rollback(api), "web": rollback(web)}


def test_rollback_refuses_an_interpreter_in_a_writable_directory(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app import workstation_port_release as release

    root = tmp_path.resolve()
    bin_dir = root / "services/quant-api/.venv/bin"
    bin_dir.mkdir(parents=True)
    bin_dir.chmod(0o777)
    (bin_dir / "python").symlink_to("/bin/sh")
    host = SimpleNamespace(verify_release=lambda *_: None)
    monkeypatch.setattr(release, "read_command", lambda *_, **__: pytest.fail("untrusted interpreter was invoked"))
    with pytest.raises(ValueError, match="WORKSTATION_ROLLBACK_BUILD_UNPROVEN"):
        release.verify_rollback_target(host, root, *release.V2_ROLLBACK)


@pytest.mark.parametrize(("failure", "outcome"), [
    (None, "verified"), ("non_formal", "legacy"), ("disabled", "legacy"),
    ("contract", "rejected"), ("marker", "rejected"), ("unready", "rejected"),
    ("owner_replaced", "rejected"), ("config_changed", "rejected"), ("arguments", "rejected"),
])
def test_port_handover_preserves_an_exact_formal_home_owner(tmp_path, monkeypatch, failure, outcome):
    from types import SimpleNamespace
    from app import workstation_port_release as release

    root = tmp_path.resolve()
    home = replace(service("home-projection", root), enabled=failure != "disabled")
    raw = b"exact plist"
    path = root / "home.plist"
    marker = root / "home.enabled"
    pid = iter((42, 43 if failure == "owner_replaced" else 42))
    config = iter(("config", "other" if failure == "config_changed" else "config"))
    formal = SimpleNamespace(
        directory=root, target_config=root / "market-tick.env", path=lambda _: path, marker=lambda _: marker,
        plist=lambda _: raw, ready=lambda _: failure != "unready",
        running_owner=lambda _: next(pid), config_proof=lambda: next(config),
        contents=lambda p: ((None if failure == "marker" else b"enabled\n") if p == marker
                            else b"legacy" if failure == "non_formal" else raw),
    )
    monkeypatch.setattr(release, "FormalHomeActivationHost", lambda: formal)
    monkeypatch.setattr(release, "read_launchd_service", lambda *_, **__: "loaded")
    def loaded_owner(_, *, root, commit, working_directory):
        assert root == working_directory == tmp_path.resolve()
        assert commit == home.commit
        return {"pid": "42"}

    monkeypatch.setattr(release, "verify_loaded_service", loaded_owner)
    monkeypatch.setattr(release, "launchd_arguments", lambda _: ("old",) if failure == "arguments" else ("current",))
    monkeypatch.setattr(release, "authorized_program_arguments", lambda *_: ("current",))
    monkeypatch.setattr(release, "launchd_environments", lambda _: ({
        "GUIYI_PROJECT_ROOT": home.root, "GUIYI_RUNTIME_COMMIT": home.commit, "GUIYI_RUNTIME_TAG": home.tag,
        "GUIYI_RUNTIME_GENERATION": str(home.generation), "GUIYI_RUNTIME_ENV": str(formal.target_config),
    },))
    checked = []
    host = SimpleNamespace(
        directory=root, home=root / "login-home", verify_release=lambda *args: checked.append(args),
        contracts=lambda _: {} if failure == "contract" else home.contracts, settings=lambda: ({}, "config"),
    )
    if outcome == "rejected":
        with pytest.raises(ValueError, match="WORKSTATION_HOME_PEER_"):
            release.formal_home_peer(host, home, root)
    elif outcome == "legacy":
        assert release.formal_home_peer(host, home, root) is None
        assert not checked
    else:
        proof = release.formal_home_peer(host, home, root)
        assert proof["pid"] == 42 and proof["config_sha256"] == "config"
        assert checked == [(root, home.tag, home.commit)]

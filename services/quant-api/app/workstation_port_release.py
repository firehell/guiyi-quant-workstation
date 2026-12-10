"""Hand over the two workstation ports without activating retired or Market peers."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import re
import sqlite3
import stat

from app.api.workstation_settings import ARCHIVE_READER, PLUS, READERS, api_profile
from app.backtest_center.experiments import _path as experiment_path
from app.backtest_center.store import RunStore
from app.core.env import PROJECT_ROOT
from app.runtime_bindings import (
    BindingRegistry, MARKET_RECOVERY_SERVICES, _digest, _pairs, _tracked, _write_bindings,
    authorized_program_arguments, market_start_preimage,
)
from app.runtime_cohort import require
from app.runtime_cohort_errors import CohortError
from app.runtime_deployment import (
    LaunchdBackend, _backtest_path_fingerprint, _formal_backtest_path, _quiet_backtest_port,
    assert_no_unknown_deployment, execute_handover, owner_process_matches,
)
from app.runtime_formal_home_activation import FormalHomeActivationHost
from app.runtime_handover import deployment_lock, owner_lock_available, read_service_state
from app.runtime_identity import (
    file_snapshot, launchd_arguments, launchd_environments, read_command, read_launchd_service, verify_loaded_service,
)
from app.runtime_market_recovery import RecoveryHost
from app.runtime_workstation_forward import PAIR
from app.version import APP_VERSION

LIVE_PEERS = MARKET_RECOVERY_SERVICES - set(PAIR)
RETIRED = {"log-rotate", "weekly-audit", "home-projection"}
V2_MARKET = ("v1.16.159", "209a32b679014d511c8b182680c495fce4f4e5e0")
V2_ROLLBACK = ("v1.16.167", "625623d9c1eb8ee759656200b4b368b549700454")
V2_RETIREMENT_CONTRACTS = {
    "formula": "9ab35481e6c71ab1d5048599b0b90fd65b14daa61f3ce0f34a94be6906321b75",
    "launcher": "13c3e2cf50e65a2a9ab88b34d6cf2eb48066a4e98e80c43eb97b55cc12e24df9",
}
# The retirement tree was read against the retained v159 writers and v167 API/Web.
# Pin application readers too, since some live outside the six shared fingerprint buckets.
V2_RETIREMENT_SOURCE = "7e56e0801a0b69a654b8231926028f590393094640d0d2561d8832125cfdb333"


def v2_source_fingerprint(root):
    prefixes = ("services/quant-api/app/", "apps/quant-web/src/", "scripts/ops/macos/", "data/universe/")
    dependencies = {
        "services/quant-api/uv.lock", "services/quant-api/quant-core-release.toml", "apps/quant-web/package.json",
        "apps/quant-web/pnpm-lock.yaml", "apps/quant-web/vite.config.ts",
        "packages/quant-chart/artifacts/guiyi-quant-chart-0.1.9.tgz",
    }
    release_only = {
        "services/quant-api/app/workstation_port_release.py", "services/quant-api/app/api/workstation_settings.py",
        "services/quant-api/app/services/newow_backtest_results.py", "services/quant-api/app/version.py",
    }
    return _digest({path: blob for path, blob in _tracked(root).items()
                    if (path.startswith(prefixes) or path in dependencies) and path not in release_only})


def verify_contracts(host, registry, root, tag, commit, contracts, *, rollback):
    actual = {}
    for name in sorted(MARKET_RECOVERY_SERVICES):
        item = registry.services[name]
        key = (Path(item.root), item.tag, item.commit)
        if key not in actual:
            host.verify_release(*key)
            actual[key] = host.contracts(key[0])
        require(item.contracts == actual[key], "WORKSTATION_SHARED_CONTRACT_DRIFT")
    if all(item == contracts for item in actual.values()):
        return "exact"

    market = registry.services["market-feed"].contracts
    require(all((registry.services[name].tag, registry.services[name].commit) == V2_MARKET
                for name in LIVE_PEERS), "WORKSTATION_SHARED_CONTRACT_DRIFT")
    retirement = market | V2_RETIREMENT_CONTRACTS
    require(contracts == (market if rollback else retirement), "WORKSTATION_SHARED_CONTRACT_DRIFT")
    retirement_root = PROJECT_ROOT if rollback else root
    require(v2_source_fingerprint(retirement_root) == V2_RETIREMENT_SOURCE, "WORKSTATION_V2_READER_DRIFT")
    for name in PAIR:
        item = registry.services[name]
        if (item.tag, item.commit) == V2_ROLLBACK and item.contracts == market:
            continue
        expected = ((str(PROJECT_ROOT), "v" + APP_VERSION) if rollback else (str(root), tag))
        require((item.root, item.tag) == expected and item.contracts == retirement
                and (rollback or item.commit == commit), "WORKSTATION_SHARED_CONTRACT_DRIFT")
    return "v2_retirement"


def verify_rollback_target(host, root, tag, commit):
    require((tag, commit) == V2_ROLLBACK, "WORKSTATION_ROLLBACK_TARGET_INVALID")
    host.verify_release(root, tag, commit)
    code = "WORKSTATION_ROLLBACK_BUILD_UNPROVEN"
    python = root / "services/quant-api/.venv/bin/python"
    try:
        for directory in (python.parent, *python.parent.parents):
            info = directory.lstat()
            require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022, code)
            if directory == root:
                break
        require(python.is_file() and os.access(python, os.X_OK), code)
    except OSError:
        raise CohortError(code) from None
    # Run the retained tag's own build verifier with its interpreter and no deployment action.
    command = (
        "import sys; from pathlib import Path; "
        "from app.runtime_market_direct_start import MarketDirectStartHost; "
        "MarketDirectStartHost().verify_application_release(Path(sys.argv[1]), sys.argv[2], sys.argv[3], None); "
        "print('verified')"
    )
    try:
        proof = read_command([str(python), "-I", "-B", "-c", command, str(root), tag, commit], root=root)
    except ValueError:
        raise CohortError(code) from None
    require(proof == "verified", code)
    return host.contracts(root)


def verify_archive_reader(values, *, required):
    dsn = values.get(ARCHIVE_READER)
    require(dsn or not required, "WORKSTATION_NEWOW_ARCHIVE_READER_REQUIRED")
    if not dsn:
        return
    from app.services.newow_backtest_results import ResultStore, ResultStoreError

    try:
        store = ResultStore(dsn)
        with closing(store):
            store.verify_release_reader()
    except ResultStoreError:
        raise CohortError("WORKSTATION_NEWOW_ARCHIVE_READER_UNPROVEN") from None


@contextmanager
def quiet_backtest(path, *, reserve):
    """Fence submissions/claims through API drain and check for a first experiment store race."""
    reader = RunStore.open_reader(path)
    require(reader.path == path, "WORKSTATION_BACKTEST_STORE_UNPROVEN")
    experiments = experiment_path(reader)
    tables = [(path, "SELECT 1 FROM bt_runs WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELED') LIMIT 1")]
    existed = os.path.lexists(experiments)
    if existed:
        tables.append((experiments, "SELECT 1 FROM experiments WHERE status NOT IN ('SUCCEEDED','INSUFFICIENT') LIMIT 1"))
    with ExitStack() as stack:
        for location, sql in tables:
            before = location.lstat()
            require(location.resolve(strict=True) == location and stat.S_ISREG(before.st_mode)
                    and before.st_uid == os.getuid() and before.st_nlink == 1 and not before.st_mode & 0o022,
                    "WORKSTATION_BACKTEST_STORE_UNPROVEN")
            db = stack.enter_context(closing(sqlite3.connect(
                location.as_uri() + ("?mode=rw" if reserve else "?mode=ro"),
                uri=True, isolation_level=None, timeout=3,
            )))
            db.execute("BEGIN IMMEDIATE" if reserve else "BEGIN")
            require(db.execute(sql).fetchone() is None, "WORKSTATION_BACKTEST_BUSY")
            after = location.lstat()
            require(os.path.samestat(before, after), "WORKSTATION_BACKTEST_STORE_DRIFT")
        yield
        require(existed == os.path.lexists(experiments), "WORKSTATION_BACKTEST_STORE_DRIFT")


def commit_port(previous, expected, candidate, *, home, recheck_peer=None):
    """CAS only one prepared and strictly live port; preserve every other inventory row."""
    name = candidate.service
    require(name in PAIR and candidate.enabled and candidate.launchd_label and previous.services[name].enabled,
            "WORKSTATION_PORT_SCOPE_INVALID")
    candidate.__post_init__()
    latest = max(item.generation for item in previous.services.values())
    other = previous.services.get(next(port for port in PAIR if port != name))
    continuing = (other is not None and other.enabled and other.launchd_label
                  and (other.root, other.commit, other.tag, other.contracts) ==
                  (candidate.root, candidate.commit, candidate.tag, candidate.contracts)
                  and candidate.generation == other.generation == latest > previous.services[name].generation)
    require(candidate.generation == latest + 1 or continuing,
            "WORKSTATION_PORT_GENERATION_DRIFT")
    target = BindingRegistry(1, {**previous.services, name: candidate})

    def recheck(*, home):
        actual, digest, _ = market_start_preimage(home=home)
        require(actual == previous and digest == expected, "WORKSTATION_PORT_INVENTORY_DRIFT")
        if recheck_peer is not None:
            recheck_peer()
        return digest

    return _write_bindings(target, home, expected, recheck, live_services={name: candidate})


class WorkstationPortBackend(LaunchdBackend):
    def __init__(self, path, check_candidate, ready):
        super().__init__()
        self.path = path
        self.check_candidate = check_candidate
        self.ready = ready

    def drain_owner(self, service, binding, request):
        candidate = self.candidates[service]
        self.check_candidate(candidate)
        if service != "api":
            return self._drain_bound_owner(service, binding)

        peers = (binding, candidate)
        require(not any(os.path.lexists(Path(peer.root) / ".env") for peer in peers),
                "WORKSTATION_PORT_ENV_CONFLICT")
        formal_path = _formal_backtest_path(binding, for_bundle_update=True)
        require(formal_path in (None, self.path)
                and _formal_backtest_path(candidate, for_bundle_update=True) == formal_path,
                "WORKSTATION_BACKTEST_STORE_UNPROVEN")
        state = read_service_state(service) or {}
        proof = state.get("proof") or {}
        if formal_path is None:
            require(proof.get("formal_minute") is not True, "WORKSTATION_BACKTEST_STORE_DRIFT")
            reservation = quiet_backtest(self.path, reserve=True)
        else:
            require(state.get("phase") == "active" and state.get("ready") is True
                    and state.get("generation") == binding.generation
                    and proof.get("formal_minute") is True
                    and proof.get("backtest_store_path_sha256") == _backtest_path_fingerprint(formal_path)
                    and owner_process_matches(state, binding) and not owner_lock_available(service),
                    "WORKSTATION_BACKTEST_OWNER_STORE_UNPROVEN")
            reservation = _quiet_backtest_port(formal_path)

        # This path holds one reservation across cooperative drain.
        with reservation:
            drained = self._drain_bound_owner(service, binding)
            if drained:
                require(all(_formal_backtest_path(peer, for_bundle_update=True) == formal_path for peer in peers),
                        "WORKSTATION_BACKTEST_STORE_DRIFT")
            return drained


    def verify(self, service, binding, request):
        if not super().verify(service, binding, request):
            return False
        self.ready({service: self.candidates[service]})
        return True


def parked_reference(host, item, request, *, owner_guard_held=False):
    code = "WORKSTATION_REFERENCE_PARK_UNPROVEN"
    control_path = host.directory / "reference-worker.handover.json"
    owner_path = host.directory / "reference-worker.owner.json"
    try:
        control = file_snapshot(control_path, private=True, limit=65536)
        owner = file_snapshot(owner_path, private=True, limit=65536)
        handover = json.loads(control[0], object_pairs_hook=_pairs)
        state = json.loads(owner[0], object_pairs_hook=_pairs)
        expected = {"schema_version": 1, "service": "reference-worker", "generation": item.generation}
        require(handover == {**expected, "phase": "drain", "request_id": request}
                and type(handover["schema_version"]) is int and type(handover["generation"]) is int, code)
        require(isinstance(state, dict) and all(state.get(k) == v for k, v in expected.items())
                and type(state["schema_version"]) is int and type(state["generation"]) is int
                and state.get("phase") == "parked" and state.get("ready") is False
                and type(state.get("pid")) is int and state["pid"] > 1
                and isinstance(state.get("at"), str), code)
        parked_at = datetime.fromisoformat(state["at"])
        require(parked_at.utcoffset() is not None and parked_at <= host.now(), code)
        root = Path(item.root)
        loaded = read_launchd_service(item.label, root=root)
        require(loaded is not None, code)
        host.verify_loaded(item, loaded)
        fields = verify_loaded_service(loaded, root=root, commit=item.commit)
        pid = str(state["pid"])
        require(fields.get("pid") == pid, code)
        started = read_command(["/bin/ps", "-o", "lstart=", "-p", pid], root=root)
        start_time = datetime.strptime(started, "%a %b %d %H:%M:%S %Y").astimezone()
        require(start_time <= parked_at
                and (owner_guard_held or owner_lock_available(item.service, runtime_dir=host.directory))
                and file_snapshot(control_path, private=True, limit=65536) == control
                and file_snapshot(owner_path, private=True, limit=65536) == owner, code)
    except (OSError, ValueError):
        raise CohortError(code) from None
    return {"pid": state["pid"], "phase": "parked", "process_started_at": start_time.isoformat(),
            "control_sha256": sha256(control[0]).hexdigest(),
            "owner_sha256": sha256(owner[0]).hexdigest(), "control_identity": control[1], "owner_identity": owner[1]}


def formal_home_peer(host, binding, root):
    if not binding.enabled:
        return None
    formal = FormalHomeActivationHost()
    require(formal.directory == host.directory, "WORKSTATION_HOME_PEER_DIRECTORY_DRIFT")
    raw = formal.contents(formal.path(binding))
    if raw is None or raw != formal.plist(binding):
        return None
    home_root = Path(binding.root)
    host.verify_release(home_root, binding.tag, binding.commit)
    require(binding.contracts == host.contracts(home_root) == host.contracts(root),
            "WORKSTATION_HOME_PEER_CONTRACT_DRIFT")
    require(binding.launchd_label is None and formal.contents(formal.marker(binding)) == b"enabled\n",
            "WORKSTATION_HOME_PEER_IDENTITY_UNPROVEN")
    pid = formal.running_owner(binding)
    config = formal.config_proof()
    loaded = read_launchd_service(binding.label, root=home_root)
    require(loaded is not None, "WORKSTATION_HOME_PEER_IDENTITY_UNPROVEN")
    fields = verify_loaded_service(loaded, root=home_root, commit=binding.commit, working_directory=home_root)
    declared = {
        "GUIYI_PROJECT_ROOT": binding.root, "GUIYI_RUNTIME_COMMIT": binding.commit, "GUIYI_RUNTIME_TAG": binding.tag,
        "GUIYI_RUNTIME_GENERATION": str(binding.generation), "GUIYI_RUNTIME_ENV": str(formal.target_config),
    }
    require(fields.get("pid") == str(pid)
            and launchd_arguments(loaded) == authorized_program_arguments(binding, host.home)
            and any(all(values.get(key) == expected for key, expected in declared.items())
                    for values in launchd_environments(loaded))
            and config == host.settings()[1], "WORKSTATION_HOME_PEER_IDENTITY_UNPROVEN")
    require(formal.ready(binding) and formal.running_owner(binding) == pid
            and formal.contents(formal.path(binding)) == raw
            and formal.contents(formal.marker(binding)) == b"enabled\n"
            and formal.config_proof() == config, "WORKSTATION_HOME_PEER_IDENTITY_UNPROVEN")
    return {"pid": pid, "plist": sha256(raw).hexdigest(), "config_sha256": config}


def protected(host, registry, root, *, prepared_port=None, reference_drain=None):
    require(registry.services.keys() == MARKET_RECOVERY_SERVICES | RETIRED, "WORKSTATION_PEER_SET_DRIFT")
    legacy = RETIRED
    current_peers = {}
    home = formal_home_peer(host, registry.services["home-projection"], root)
    if home is not None:
        current_peers["home-projection"] = home
        legacy = legacy - {"home-projection"}
    retained = {name for name in legacy if os.path.lexists(registry.services[name].root)}
    old_peers = host.evidence(
        registry, root, peers_only=True, skip_names=registry.services.keys() - legacy, prepared_port=prepared_port,
        retained_names=retained,
    )
    for name in sorted(LIVE_PEERS):
        item = registry.services[name]
        raw = host.bytes(host.path(item))
        require(item.enabled and plistlib.loads(raw) == expected_definition(host, item),
                "WORKSTATION_PEER_PLIST_DRIFT")
        if name == "reference-worker" and reference_drain is not None:
            current_peers[name] = parked_reference(host, item, reference_drain)
        else:
            proof = host.prove_running(item)
            current_peers[name] = {"pid": proof["pid"] if proof else None}
        current_peers[name]["plist"] = sha256(raw).hexdigest()
    return {"legacy": old_peers, "running": current_peers}


def expected_definition(host, item):
    original = replace(item, launchd_label=None)
    payload = plistlib.loads(host._plist(original))
    payload.update(Label=item.label, ProgramArguments=list(authorized_program_arguments(item, host.home)))
    return payload


def isolated_port(host, item, root):
    output = read_launchd_service(item.label, root=root)
    require(output, "WORKSTATION_PORT_NOT_LOADED")
    host.verify_loaded(item, output)
    environments = launchd_environments(output)
    isolated = PLUS | READERS | {"GUIYI_BACKTEST_STORE", "GUIYI_BACKTEST_CODE_REVISION"}
    require(not any(env.keys() & isolated for env in environments), "WORKSTATION_PORT_ENV_CONFLICT")
    declared = {env["GUIYI_RUNTIME_ENV"] for env in environments if "GUIYI_RUNTIME_ENV" in env}
    require(declared == {str(host.target_config)}, "WORKSTATION_PORT_ENV_CONFLICT")


def validate(host, root, tag, commit, *, rollback=False, reference_drain=None):
    assert_no_unknown_deployment()
    previous, _, _ = host.inventory()
    require(previous and (rollback or tag == "v" + APP_VERSION), "WORKSTATION_CANDIDATE_INVALID")
    require(MARKET_RECOVERY_SERVICES <= previous.services.keys(), "WORKSTATION_PORT_SCOPE_INVALID")
    completed = {name for name in PAIR if (previous.services[name].root, previous.services[name].tag,
                 previous.services[name].commit) == (str(root), tag, commit)}
    if rollback:
        # A partial forward switch can already have one port on the rollback tag, at an older epoch.
        # Only a port at the current pair epoch proves this rollback step already completed.
        epoch = max(previous.services[name].generation for name in PAIR)
        completed = {name for name in completed if previous.services[name].generation == epoch}
    prior = BindingRegistry(1, {k: v for k, v in previous.services.items() if k not in completed})
    contracts = (verify_rollback_target(host, root, tag, commit) if rollback
                 else host.verify_application_release(root, tag, commit, prior))
    contract_mode = verify_contracts(host, previous, root, tag, commit, contracts, rollback=rollback)
    require(reference_drain is None or (
        not rollback and contract_mode == "exact" and re.fullmatch(r"[0-9a-f]{32}", reference_drain)
    ), "WORKSTATION_REFERENCE_PARK_SCOPE_INVALID")
    settings, market_config = host.settings()
    from app.runtime_workstation_schema import verify_installed_schema

    verify_installed_schema(root, settings["DATABASE_URL"])
    require(host.bytes(host.directory / "run-local-service.sh")
            == host.bytes(root / "scripts/ops/macos/runtime-service-dispatch.sh"), "WORKSTATION_DISPATCHER_DRIFT")
    values, profile_hash = api_profile(host.directory, include_archive=not rollback)
    require(PLUS <= values.keys() and Path(values["GUIYI_BACKTEST_PLUS_PYTHON"]).is_file()
            and os.access(values["GUIYI_BACKTEST_PLUS_PYTHON"], os.X_OK)
            and Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"]).is_dir()
            and Path(values["GUIYI_BACKTEST_PLUS_COST_PROFILE"]).is_file(), "WORKSTATION_API_PROFILE_INCOMPLETE")
    if not rollback:
        verify_archive_reader(values, required=contract_mode == "v2_retirement")
    held = protected(host, previous, root, reference_drain=reference_drain)
    for name in PAIR:
        item = previous.services[name]
        require(item.enabled, "WORKSTATION_PORT_SCOPE_INVALID")
        actual = plistlib.loads(host.bytes(host.path(item)))
        expected_plist = expected_definition(host, item)
        require(actual == expected_plist, "WORKSTATION_PORT_PLIST_DRIFT")
        host.ready({name: item})
        isolated_port(host, item, root)
        require(not os.path.lexists(Path(item.root) / ".env"), "WORKSTATION_PORT_ENV_CONFLICT")
    path = host.home / ".local/state/guiyi/backtest-center/research.sqlite3"
    if "api" not in completed:
        require(_formal_backtest_path(previous.services["api"], for_bundle_update=True) in (None, path),
                "WORKSTATION_BACKTEST_STORE_UNPROVEN")
        with quiet_backtest(path, reserve=False):
            pass
    previous_max = max((item.generation for item in prior.services.values()), default=0)
    if completed == set(PAIR):
        generation = previous.services["api"].generation
    elif rollback and completed:
        # The first restored port may have superseded the highest prior generation.
        generation = epoch
        require(generation > previous_max, "WORKSTATION_PORT_GENERATION_DRIFT")
    else:
        generation = previous_max + 1
    require(all(previous.services[n].generation == generation for n in completed), "WORKSTATION_PORT_GENERATION_DRIFT")
    return previous, completed, generation, market_config, profile_hash, held, path, contracts, contract_mode


def run(host, operation, root, tag, commit, *, reference_drain=None):
    require(operation in {"check", "apply", "check-rollback", "rollback"}, "WORKSTATION_PORT_OPERATION_INVALID")
    rollback = operation in {"check-rollback", "rollback"}
    previous, completed, generation, market_config, profile_hash, peers, path, contracts, mode = validate(
        host, root, tag, commit, rollback=rollback, reference_drain=reference_drain,
    )
    pending = [name for name in PAIR if name not in completed]
    if operation in {"apply", "rollback"}:
        for name in pending:
            old = previous.services[name]
            require(market_start_preimage(home=host.home)[0] == previous, "WORKSTATION_PORT_INVENTORY_DRIFT")
            expected = host.inventory()[1]
            new = replace(old, root=str(root), commit=commit, tag=tag, generation=generation,
                          launchd_label=None, contracts=contracts)
            def check_candidate(candidate):
                require(
                    candidate.launchd_label is not None and replace(candidate, launchd_label=None) == new,
                    "WORKSTATION_PREPARED_PORT_IDENTITY_INVALID",
                )
                isolated_port(host, candidate, root)
                require(plistlib.loads(host.bytes(host.path(candidate))) == expected_definition(host, candidate),
                        "WORKSTATION_PORT_PLIST_DRIFT")
                require(protected(host, previous, root, prepared_port=candidate, reference_drain=reference_drain)
                        == peers, "WORKSTATION_PEER_DRIFT")
                require(host.settings()[1] == market_config
                        and api_profile(host.directory, include_archive=not rollback)[1] == profile_hash,
                        "WORKSTATION_CONFIGURATION_DRIFT")
                require(host.inventory()[:2] == (previous, expected), "WORKSTATION_PORT_INVENTORY_DRIFT")
                host.verify_release(root, tag, commit)
                require(host.contracts(root) == contracts, "WORKSTATION_SHARED_CONTRACT_DRIFT")
                verify_contracts(host, previous, root, tag, commit, contracts, rollback=rollback)

            backend = WorkstationPortBackend(path, check_candidate, host.ready)

            def recheck_active_peers():
                if reference_drain is not None:
                    item = previous.services["reference-worker"]
                    proof = parked_reference(host, item, reference_drain)
                    require({**proof, "plist": sha256(host.bytes(host.path(item))).hexdigest()}
                            == peers["running"][item.service], "WORKSTATION_PEER_DRIFT")
                if "home-projection" in peers["running"]:
                    item = previous.services["home-projection"]
                    require(formal_home_peer(host, item, root) == peers["running"][item.service],
                            "WORKSTATION_PEER_DRIFT")

            def commit_prepared():
                check_candidate(backend.candidates[name])
                commit_port(previous, expected, backend.candidates[name], home=host.home,
                            recheck_peer=recheck_active_peers)

            result = execute_handover(name, old, new, backend=backend, commit_binding=commit_prepared)
            require(result == "switched", "WORKSTATION_PORT_HANDOVER_INCOMPLETE")
            actual, _, _ = host.inventory()
            require(actual.services == {**previous.services, name: backend.candidates[name]},
                    "WORKSTATION_PORT_INVENTORY_DRIFT")
            host.ready({name: actual.services[name]})
            previous = actual
        require(protected(host, previous, root, reference_drain=reference_drain) == peers, "WORKSTATION_PEER_DRIFT")
        pending = []
    return {"status": "ready_to_switch" if pending else "switched", "pending": pending,
            "tag": tag, "commit": commit, "generation": generation, "market_config_sha256": market_config,
            "profile_sha256": profile_hash, "market_peers": peers["running"], "shared_contract": mode}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("check", "apply", "check-rollback", "rollback"))
    parser.add_argument("--tag", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--reference-drain", help="Preserve this already parked Reference drain during forward port handover")
    args = parser.parse_args(argv)
    if (args.root is not None) != (args.operation in {"check-rollback", "rollback"}):
        parser.error("--root is required for rollback operations only")
    try:
        with deployment_lock():
            result = run(RecoveryHost(), args.operation, args.root or PROJECT_ROOT, args.tag, args.commit,
                         reference_drain=args.reference_drain)
        print(json.dumps(result, sort_keys=True))
    except Exception as exc:
        code = str(exc) if isinstance(exc, (CohortError, RuntimeError, ValueError)) else ""
        if not re.fullmatch("[A-Z][A-Z0-9_]{2,95}", code):
            code = "WORKSTATION_PORT_EVIDENCE_UNAVAILABLE"
        print(json.dumps({"status": "blocked", "code": code}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

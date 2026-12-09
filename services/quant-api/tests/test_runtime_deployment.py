import pytest


class Backend:
    def __init__(self, ready=True, drain=True, verified=True):
        self.calls = []
        self.ready, self.drain, self.verified = ready, drain, verified
    def prepare(self, service, binding, request):
        self.calls.append(('prepare', service))
        return self.ready
    def drain_owner(self, service, binding, request):
        self.calls.append(('drain', service))
        return self.drain
    def activate(self, service, binding, request):
        self.calls.append(('activate', service))
    def verify(self, service, binding, request):
        self.calls.append(('verify', service))
        return self.verified
    def retire(self, service, binding, request):
        self.calls.append(('retire', service))
    def cancel(self, service, binding, request):
        self.calls.append(('cancel', service))


def test_failed_warmup_keeps_old_owner_and_bindings():
    from app.runtime_deployment import execute_handover
    backend = Backend(ready=False)
    writes = []
    result = execute_handover('reference-worker', {}, {}, backend=backend, commit_binding=lambda: writes.append(1))
    assert result == 'candidate_not_ready'
    assert not writes
    assert backend.calls == [('prepare', 'reference-worker'), ('cancel', 'reference-worker')]


def test_drain_timeout_cancels_before_binding_write():
    from app.runtime_deployment import execute_handover
    backend = Backend(drain=False)
    writes = []
    assert execute_handover('live', {}, {}, backend=backend, commit_binding=lambda: writes.append(1)) == 'drain_cancelled'
    assert not writes
    assert backend.calls[-1] == ('cancel', 'live')


def test_readback_unknown_never_restores_or_retries():
    from app.runtime_deployment import execute_handover, DeploymentError
    backend = Backend(verified=False)
    writes = []
    with pytest.raises(DeploymentError, match='RUNTIME_HANDOVER_OUTCOME_UNKNOWN'):
        execute_handover('reference-worker', {}, {}, backend=backend, commit_binding=lambda: writes.append(1))
    assert writes == [1]
    assert backend.calls == [('prepare', 'reference-worker'), ('drain', 'reference-worker'), ('activate', 'reference-worker'), ('verify', 'reference-worker')]


def test_success_only_retires_after_readback():
    from app.runtime_deployment import execute_handover
    backend = Backend()
    assert execute_handover('reference-worker', {}, {}, backend=backend, commit_binding=lambda: None) == 'switched'
    assert backend.calls[-2:] == [('verify', 'reference-worker'), ('retire', 'reference-worker')]


def test_continuity_requires_frozen_tail_and_old_committed_frontier():
    from app.runtime_deployment import progress_reached, merge_progress
    before = {'2026-10-09': {'cursor': '100-0', 'tail': '110-0'}}
    drained = {'2026-10-09': {'cursor': '105-0', 'tail': '120-0'}}
    boundary = merge_progress(before, drained)
    assert boundary == {'2026-10-09': {'cursor': '105-0', 'tail': '110-0'}}
    assert not progress_reached(drained, boundary)
    assert progress_reached({'2026-10-09': {'cursor': '111-0', 'tail': '120-0'}}, boundary)


def test_progress_regression_or_expiry_is_not_readiness():
    from app.runtime_deployment import DeploymentError, progress_reached, merge_progress
    old = {'2026-10-09': {'cursor': '105-0', 'tail': '110-0'}}
    with pytest.raises(DeploymentError, match='REGRESSED'):
        merge_progress(old, {'2026-10-09': {'cursor': '100-0', 'tail': '110-0'}})
    with pytest.raises(DeploymentError, match='EXPIRED'):
        progress_reached({}, old)


@pytest.mark.parametrize("closed, registered, keys_exist, cursor, accepted", [
    (True, "2026-10-12", False, None, True),
    (True, "2026-10-12", False, b"110-0", True),
    (True, "2026-10-12", False, b"109-0", False),
    (False, "2026-10-12", False, None, False),
    (True, "2026-10-09", False, None, False),
    (True, "2026-10-12", True, None, False),
])
def test_recovery_only_accepts_absent_closed_older_partitions(
    monkeypatch, closed, registered, keys_exist, cursor, accepted
):
    from app import redis_connections
    from app.runtime_deployment import DeploymentError, recovery_progress_reached

    class Redis:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, key):
            if key == "live:observations:registered:source:live":
                return registered
            assert key == "live:observations:cursor:source:live:2026-10-09"
            return cursor

        def exists(self, *keys):
            assert keys == (
                "live:observations:source:2026-10-09",
                "live:observations:source:2026-10-09:identities",
            )
            return int(keys_exist)

    monkeypatch.setattr(redis_connections, "get_redis_connection", Redis)
    current = {"2026-10-12": {"cursor": "120-0", "tail": "120-0"}}
    boundary = {
        "2026-10-09": {"cursor": "110-0" if closed else "109-0", "tail": "110-0"},
        **current,
    }
    if accepted:
        assert recovery_progress_reached(current, boundary, service="live")
    else:
        with pytest.raises(DeploymentError, match="OBSERVATION_DAY_EXPIRED"):
            recovery_progress_reached(current, boundary, service="live")


def test_api_shutdown_waits_for_child_before_releasing_owner(monkeypatch):
    from app import runtime_deployment as d, runtime_handover
    calls = []
    class Child:
        def poll(self): return None
        def terminate(self): calls.append('terminate')
        def wait(self): calls.append('wait')
    class Owner:
        def assert_owned(self): calls.append('owned')
        def should_drain(self): return True
    def supervise(service, run, **kwargs):
        run(Owner())
        calls.append('unlock')
    monkeypatch.setattr(d.subprocess, 'Popen', lambda *a, **kw: Child())
    monkeypatch.setattr(runtime_handover, 'run_supervised', supervise)
    d._run_port_service('api')
    assert calls == ['owned', 'terminate', 'wait', 'unlock']


def test_live_future_raw_frontier_is_read_without_premature_finalization():
    from app.runtime_deployment import progress_reached
    boundary = {'2026-10-09': {'cursor': '105-0', 'tail': '110-0'}}
    current = {'2026-10-09': {'cursor': '105-0', 'tail': '120-0'}}
    proof = {'trading_day': '2026-10-09', 'input_read_frontier': '111-0'}
    assert progress_reached(current, boundary, service='live', proof=proof)
    assert not progress_reached(current, boundary, service='reference-worker', proof=proof)
    assert not progress_reached(current, boundary, service='live', proof={**proof, 'input_read_frontier': '109-0'})
    assert not progress_reached(current, boundary, service='live', proof={**proof, 'trading_day': '2026-10-08'})
    assert not progress_reached({'2026-10-09': {'cursor': '100-0', 'tail': '120-0'}}, boundary, service='live', proof=proof)


@pytest.mark.parametrize('phase', ['prepared', 'binding_committed', 'outcome_unknown', 'invalid'])
def test_interrupted_handover_journal_cannot_be_overwritten(monkeypatch, phase):
    from app import runtime_deployment as d
    monkeypatch.setattr(d, '_read', lambda path: {'phase': phase})
    with pytest.raises(d.DeploymentError, match='RECOVERY_READBACK_REQUIRED'):
        d.assert_no_unknown_deployment()


def test_failed_unknown_journal_still_requests_exact_candidate_drain(monkeypatch):
    from types import SimpleNamespace
    from app import runtime_deployment as d
    candidate = SimpleNamespace(root='/candidate', commit='a'*40, generation=2)
    backend = d.LaunchdBackend()
    backend.candidates['reference-worker'] = candidate
    monkeypatch.setattr(d, 'resolve_service_binding', lambda service: candidate)
    def fail(*args): raise OSError('private control failure')
    monkeypatch.setattr(d, '_write', fail)
    drains = []
    monkeypatch.setattr(d, 'request_drain', lambda service, **kw: drains.append((service, kw['generation'])))
    with pytest.raises(OSError):
        backend.halt_unknown('reference-worker', candidate, 'request')
    assert drains == [('reference-worker', 2)]


def test_unknown_before_binding_commit_does_not_drain_legacy(monkeypatch):
    from app import runtime_deployment as d
    backend = d.LaunchdBackend()
    backend.candidates['reference-worker'] = object()
    monkeypatch.setattr(d, 'resolve_service_binding', lambda service: object())
    monkeypatch.setattr(d, 'request_drain', lambda *a, **kw: pytest.fail('legacy must remain untouched'))
    backend.halt_unknown('reference-worker', None, 'request')


def test_empty_interrupted_journal_is_not_absent(monkeypatch):
    from app import runtime_deployment as d
    monkeypatch.setattr(d, '_read', lambda path: {})
    with pytest.raises(d.DeploymentError, match='RECOVERY_READBACK_REQUIRED'):
        d.assert_no_unknown_deployment()


@pytest.mark.parametrize(("service", "listener", "parent", "body", "expected"), [
    ("api", "702", "701", b'{"service":"guiyi-quant-api","status":"ok","version":"1.2.3"}', True),
    ("api", "702", "999", b'{"service":"guiyi-quant-api","status":"ok","version":"1.2.3"}', False),
    ("api", "702\n703", "701", b'{"service":"guiyi-quant-api","status":"ok","version":"1.2.3"}', False),
    ("api", "702", "701", b'{"service":"guiyi-quant-api","status":"ok","version":"1.2.2"}', False),
    ("web", "702", "701", b'<html>expected artifact</html>', True),
    ("web", "702", "701", b'<html>old content</html>', False),
    ("web", "702/703", "701", b'<html>expected artifact</html>', False),
])
def test_default_port_response_belongs_to_exact_owner(
    tmp_path, monkeypatch, service, listener, parent, body, expected,
):
    from http import client
    from types import SimpleNamespace

    from app import runtime_deployment as deployment, runtime_identity

    index = tmp_path / 'apps/quant-web/dist/index.html'
    index.parent.mkdir(parents=True)
    index.write_bytes(b'<html>expected artifact</html>')
    binding = SimpleNamespace(service=service, root=str(tmp_path.resolve()), tag='v1.2.3')
    expected_port = 8000 if service == 'api' else 5173
    expected_path = '/api/health' if service == 'api' else '/'

    listeners = iter(listener.split('/')) if '/' in listener else None

    def command(arguments, *, root):
        assert root == tmp_path.resolve()
        if arguments[0] == '/usr/sbin/lsof':
            assert f'-iTCP:{expected_port}' in arguments
            return SimpleNamespace(returncode=0, stdout=next(listeners) if listeners else listener)
        assert arguments == ['/bin/ps', '-p', arguments[2], '-o', 'ppid=']
        assert arguments[2] in {'702', '703'}
        return SimpleNamespace(returncode=0, stdout=parent)

    class Probe:
        def __init__(self, host, port, timeout):
            assert (host, port, timeout) == ('127.0.0.1', expected_port, 2)

        def request(self, method, path):
            assert parent == '701' and listener.split('/')[0] == '702'
            assert (method, path) == ('GET', expected_path)

        def getresponse(self):
            return SimpleNamespace(status=200, read=lambda _limit: body)

        def close(self):
            pass

    monkeypatch.setattr(runtime_identity, 'command_result', command)
    monkeypatch.setattr(client, 'HTTPConnection', Probe)
    assert deployment.port_is_ready(binding, 701) is expected


@pytest.mark.parametrize(("readback", "identity", "error"), [
    (False, "matched", "WORKSTATION_COMPLETED_PORT_UNPROVEN"),
    (True, "drift", "PREVIOUS_SERVICE_IDENTITY_UNPROVEN"),
    (True, "matched", None),
])
def test_apply_rechecks_completed_port_before_preparing_the_remaining_owner(monkeypatch, readback, identity, error):
    from types import SimpleNamespace

    from app import runtime_deployment as deployment
    from app.services import deployment_identity

    api = SimpleNamespace(generation=9, root='/fixture', commit='a' * 40, enabled=True)
    registry = SimpleNamespace(services={'api': api})
    plan = {'candidate': {'root': '/fixture', 'tag': 'v1.2.3', 'commit': 'a' * 40},
            'status': 'ready', 'completed_ports': ['api'], 'affected_services': [], 'candidate_bindings': {}}
    monkeypatch.setattr(deployment, 'assert_no_unknown_deployment', lambda: None)
    monkeypatch.setattr(deployment, 'read_bindings', lambda: registry)
    monkeypatch.setattr(deployment, 'build_release_plan', lambda *_args, **_kwargs: plan)
    monkeypatch.setattr(deployment, 'bindings_sha256', lambda: 'preimage')
    monkeypatch.setattr(deployment, 'read_service_state', lambda _name: {
        'phase': 'active', 'ready': True, 'generation': 9, 'pid': 701,
    })
    monkeypatch.setattr(deployment, 'owner_process_matches', lambda _state, binding: binding is api)
    monkeypatch.setattr(deployment, 'owner_lock_available', lambda _name: False)
    monkeypatch.setattr(deployment, 'port_is_ready', lambda _binding, _pid: readback)
    monkeypatch.setattr(deployment_identity, 'deployment_identity_health', lambda **_kwargs: {
        'services': {'api': {'status': identity}},
    })
    monkeypatch.setattr(deployment, 'execute_handover', lambda *args, **kwargs: pytest.fail('no port requires a switch'))

    if error:
        with pytest.raises(deployment.DeploymentError, match=f'^{error}$'):
            deployment.apply_plan(plan)
    else:
        assert deployment.apply_plan(plan) == {'api': 'already_switched'}


def test_formal_api_waits_for_run_and_experiment_writers(tmp_path):
    import sqlite3

    from app.runtime_deployment import DeploymentError, _quiet_backtest_port

    path = tmp_path.resolve() / 'research.sqlite3'
    experiments = path.with_name(path.name + '.experiments.sqlite3')
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE bt_runs (status text)")
        conn.execute("INSERT INTO bt_runs VALUES ('RUNNING')")
    with pytest.raises(DeploymentError, match='WORKSTATION_BACKTEST_BUSY'):
        with _quiet_backtest_port(path):
            pytest.fail('active Run must block the drain')
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE bt_runs SET status='SUCCEEDED'")
    with pytest.raises(DeploymentError, match='WORKSTATION_BACKTEST_STORE_DRIFT'):
        with _quiet_backtest_port(path):
            with sqlite3.connect(experiments) as conn:
                conn.execute("CREATE TABLE experiments (status text)")
                conn.execute("INSERT INTO experiments VALUES ('QUEUED')")
    with pytest.raises(DeploymentError, match='WORKSTATION_BACKTEST_BUSY'):
        with _quiet_backtest_port(path):
            pytest.fail('active experiment must block the drain')
    with sqlite3.connect(experiments) as conn:
        conn.execute("UPDATE experiments SET status='SUCCEEDED'")
    with _quiet_backtest_port(path):
        for database, table in ((path, 'bt_runs'), (experiments, 'experiments')):
            with sqlite3.connect(database, timeout=0) as conn:
                with pytest.raises(sqlite3.OperationalError, match='locked'):
                    conn.execute(f"INSERT INTO {table} VALUES ('QUEUED')")
    with pytest.raises(DeploymentError, match='WORKSTATION_BACKTEST_STORE_DRIFT'):
        with _quiet_backtest_port(path):
            experiments.rename(experiments.with_suffix('.moved'))
            experiments.write_bytes(b'replacement')


def test_formal_backtest_scope_uses_only_the_authoritative_default_store(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app import runtime_deployment as deployment, runtime_identity

    home = tmp_path.resolve()
    monkeypatch.setenv('HOME', str(home))
    directory = home / 'settings'
    directory.mkdir(mode=0o700)
    project_env = directory / 'project.env'
    project_env.write_text('# guiyi-market-source: rqdata_minute\n')
    project_env.chmod(0o600)
    binding = SimpleNamespace(root=str(home), label='com.guiyi.quant-api', commit='a' * 40,
                              tag='v1.2.3', generation=7)
    parse_environments = runtime_identity.launchd_environments
    monkeypatch.setattr(deployment, 'runtime_directory', lambda: directory)
    monkeypatch.setattr(runtime_identity, 'read_launchd_service', lambda _label, *, root: 'loaded')
    monkeypatch.setattr(runtime_identity, 'launchd_environments', lambda _output: ({},))

    assert deployment._formal_backtest_path(binding) == home / '.local/state/guiyi/backtest-center/research.sqlite3'
    project_env.write_text('# guiyi-market-source: rqdata_minute\nGUIYI_BACKTEST_STORE=other.sqlite3\n')
    with pytest.raises(deployment.DeploymentError, match='WORKSTATION_BACKTEST_STORE_UNPROVEN'):
        deployment._formal_backtest_path(binding)
    project_env.write_text('# guiyi-market-source: rqdata_minute\nHOME=/different-home\n')
    with pytest.raises(deployment.DeploymentError, match='WORKSTATION_BACKTEST_STORE_UNPROVEN'):
        deployment._formal_backtest_path(binding)
    project_env.write_text('# guiyi-market-source: rqdata_minute\n')
    dotenv = home / '.env'
    dotenv.write_text('GUIYI_BACKTEST_STORE=other.sqlite3\n')
    dotenv.chmod(0o600)
    with pytest.raises(deployment.DeploymentError, match='WORKSTATION_BACKTEST_STORE_UNPROVEN'):
        deployment._formal_backtest_path(binding)
    environment = {
        'GUIYI_PROJECT_ROOT': binding.root, 'GUIYI_RUNTIME_COMMIT': binding.commit,
        'GUIYI_RUNTIME_TAG': binding.tag, 'GUIYI_RUNTIME_GENERATION': str(binding.generation),
    }

    def loaded_api():
        env_lines = '\n'.join(f'{key} => {value}' for key, value in environment.items())
        return (f'gui/fixture = {{\nstate = running\npid = 901\nworking directory = {home}\n'
                f'environment = {{\n{env_lines}\n}}\n}}')

    monkeypatch.setattr(runtime_identity, 'read_command', lambda *_args, **_kwargs: '')
    monkeypatch.setattr(runtime_identity, 'read_launchd_service', lambda _label, *, root: loaded_api())
    monkeypatch.setattr(runtime_identity, 'launchd_environments', parse_environments)
    with pytest.raises(deployment.DeploymentError, match='WORKSTATION_BACKTEST_STORE_UNPROVEN'):
        deployment._formal_backtest_path(binding, for_bundle_update=True)
    dotenv.write_text('# No store or HOME override\n')
    assert deployment._formal_backtest_path(binding, for_bundle_update=True) == (
        home / '.local/state/guiyi/backtest-center/research.sqlite3'
    )
    market_env = directory / 'market-minute.env'
    market_env.write_text('# guiyi-market-source: rqdata_minute\n')
    market_env.chmod(0o600)
    environment['GUIYI_RUNTIME_ENV'] = str(market_env)
    assert deployment._formal_backtest_path(binding, for_bundle_update=True) == (
        home / '.local/state/guiyi/backtest-center/research.sqlite3'
    )
    environment['GUIYI_RUNTIME_GENERATION'] = '6'
    with pytest.raises(deployment.DeploymentError, match='WORKSTATION_BACKTEST_STORE_UNPROVEN'):
        deployment._formal_backtest_path(binding, for_bundle_update=True)
    environment['GUIYI_RUNTIME_GENERATION'] = str(binding.generation)
    with monkeypatch.context() as contaminated:
        contaminated.setattr(runtime_identity, 'read_command', lambda *_args, **_kwargs: 'other.sqlite3')
        with pytest.raises(deployment.DeploymentError, match='WORKSTATION_BACKTEST_STORE_UNPROVEN'):
            deployment._formal_backtest_path(binding, for_bundle_update=True)
    market_env.write_text('# guiyi-market-source: rqdata_minute\nGUIYI_BACKTEST_STORE=other.sqlite3\n')
    with pytest.raises(deployment.DeploymentError, match='WORKSTATION_BACKTEST_STORE_UNPROVEN'):
        deployment._formal_backtest_path(binding, for_bundle_update=True)
    monkeypatch.setattr(runtime_identity, 'launchd_environments', lambda _output: ({},))
    dotenv.unlink()
    project_env.write_text('# legacy application configuration\n')
    assert deployment._formal_backtest_path(binding) is None


def test_formal_api_checks_candidate_store_before_requesting_old_drain(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app import runtime_deployment as deployment

    existing = SimpleNamespace(label='old', generation=9)
    candidate = SimpleNamespace(label='candidate')
    backend = deployment.LaunchdBackend()
    backend.candidates['api'] = candidate
    monkeypatch.setattr(deployment, '_formal_backtest_path',
                        lambda binding: tmp_path / binding.label)
    monkeypatch.setattr(backend, '_drain_bound_owner', lambda *_args: pytest.fail('store drift must block old drain'))
    monkeypatch.setattr(deployment, 'owner_process_matches', lambda _state, binding: binding is existing)
    monkeypatch.setattr(deployment, 'owner_lock_available', lambda _service: False)
    state = {'phase': 'active', 'ready': True, 'generation': 9, 'proof': {}}
    monkeypatch.setattr(deployment, 'read_service_state', lambda _service: state)
    with pytest.raises(deployment.DeploymentError, match='WORKSTATION_BACKTEST_OWNER_STORE_UNPROVEN'):
        backend.drain_owner('api', existing, 'request')
    state['proof']['backtest_store_path_sha256'] = deployment._backtest_path_fingerprint(tmp_path / 'old')
    with pytest.raises(deployment.DeploymentError, match='WORKSTATION_BACKTEST_STORE_UNPROVEN'):
        backend.drain_owner('api', existing, 'request')

"""Exact, local Runtime planning and cooperative launchd handover.

No download, notification, migration or historical replay is performed here.
Uncertain post-activation results are terminal and are never automatically retried.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import sqlite3
import stat
import subprocess
import sys
import signal
from time import monotonic, sleep
from uuid import uuid4

from app.runtime_optional_service import OptionalServiceError
from app.runtime_bindings import (BindingRegistry, ServiceBinding,
    bindings_sha256, build_release_plan, read_bindings, resolve_service_binding, write_bindings)
from app.runtime_market_environment import uses_market_environment, verify_market_environments
from app.runtime_handover import (_read, _write, runtime_directory,
    request_drain, cancel_drain, read_service_state, owner_lock_available, deployment_lock)

CONTINUOUS = frozenset({'api', 'web', 'market-feed', 'live', 'reference-worker'})


class DeploymentError(RuntimeError):
    pass


def execute_handover(service, previous, candidate, *, backend, commit_binding):
    """Never move the authority before readiness and cooperative drain are proven."""
    request = uuid4().hex
    try:
        if not backend.prepare(service, candidate, request):
            backend.cancel(service, previous, request)
            return 'candidate_not_ready'
        if not backend.drain_owner(service, previous, request):
            backend.cancel(service, previous, request)
            return 'drain_cancelled'
    except Exception:
        backend.cancel(service, previous, request)
        raise DeploymentError('RUNTIME_HANDOVER_PRECONDITION_BLOCKED') from None
    try:
        commit_binding()
        backend.activate(service, candidate, request)
        if not backend.verify(service, candidate, request):
            raise DeploymentError('RUNTIME_HANDOVER_OUTCOME_UNKNOWN')
        backend.retire(service, previous, request)
    except Exception:
        halt = getattr(backend, 'halt_unknown', None)
        if halt is not None:
            halt(service, candidate, request)
        # Commit or provider effects may have happened. Do not cancel/resume blindly.
        raise DeploymentError('RUNTIME_HANDOVER_OUTCOME_UNKNOWN') from None
    return 'switched'


def _launchctl(*args):
    try:
        if args[0] == 'bootstrap':
            from app.runtime_logging import ensure_runtime_log_directory

            ensure_runtime_log_directory(Path.home())
        subprocess.run(['/bin/launchctl', *args], check=True, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        raise DeploymentError('LAUNCHD_OPERATION_FAILED') from None


def _ready_path(service, request):
    if service not in CONTINUOUS or len(request) != 32 or any(c not in '0123456789abcdef' for c in request):
        raise DeploymentError('CANDIDATE_IDENTITY_INVALID')
    return runtime_directory() / f'{service}.candidate-{request}.json'


def _stream_id(identifier):
    try:
        parts = identifier.split('-')
        if len(parts) != 2 or any(not p.isdigit() for p in parts):
            raise ValueError
        return tuple(map(int, parts))
    except (AttributeError, ValueError):
        raise DeploymentError('OBSERVATION_CURSOR_INVALID') from None


def observation_progress(service):
    if service not in {'market-feed', 'live', 'reference-worker'}:
        return {}
    from app.redis_connections import get_redis_connection
    from app.market_data.observation_stream import ObservationStream
    kind = 'source' if service in {'market-feed', 'live'} else 'completed'
    consumer = {'market-feed': 'live', 'live': 'live', 'reference-worker': 'reference'}[service]
    stream = ObservationStream(get_redis_connection(), kind=kind)
    day = stream.registered_day(consumer)
    days = stream.days()
    if day not in days:
        raise DeploymentError('OBSERVATION_DAY_MISSING')
    return {d.isoformat(): {'cursor': stream.cursor(consumer, d), 'tail': stream.tail(d)} for d in days}


def merge_progress(before, drained):
    result = dict(before)
    for day, value in drained.items():
        old = result.get(day, {'cursor': '0-0', 'tail': '0-0'})
        if _stream_id(value['cursor']) < _stream_id(old['cursor']):
            raise DeploymentError('OBSERVATION_PROGRESS_REGRESSED')
        result[day] = {'cursor': value['cursor'], 'tail': old['tail']}
    return result


def progress_reached(current, boundary, *, service=None, proof=None):
    for day, value in boundary.items():
        if day not in current:
            raise DeploymentError('OBSERVATION_DAY_EXPIRED')
        cursor = _stream_id(current[day]['cursor'])
        if cursor < _stream_id(value['cursor']):
            return False
        if cursor < _stream_id(value['tail']):
            # Future input is read but remains unacknowledged until completed.
            if (service != 'live' or not proof or proof.get('trading_day') != day
                    or _stream_id(proof.get('input_read_frontier')) < _stream_id(value['tail'])):
                return False
    return True


def recovery_progress_reached(current, boundary, *, service, proof=None):
    """Accept absent historical partitions only after a pinned terminal drain."""
    from datetime import date
    from app.market_data.observation_stream import ObservationStream
    from app.redis_connections import get_redis_connection

    missing = boundary.keys() - current.keys()
    if not missing:
        return progress_reached(current, boundary, service=service, proof=proof)
    if service not in {"market-feed", "live"}:
        raise DeploymentError("OBSERVATION_DAY_EXPIRED")
    consumer = "live"
    with get_redis_connection() as redis:
        stream = ObservationStream(redis, kind="source")
        registered = stream.registered_day(consumer)
        if registered.isoformat() not in current:
            raise DeploymentError("OBSERVATION_DAY_EXPIRED")
        for key in missing:
            day = date.fromisoformat(key)
            row = boundary[key]
            if (day.isoformat() != key or day >= registered
                    or _stream_id(row["cursor"]) != _stream_id(row["tail"])
                    or redis.exists(stream.key(day), stream.identity_key(day))):
                raise DeploymentError("OBSERVATION_DAY_EXPIRED")
            surviving_cursor = redis.get(stream.cursor_key(consumer, day))
            if isinstance(surviving_cursor, bytes):
                surviving_cursor = surviving_cursor.decode("ascii")
            if surviving_cursor is not None and surviving_cursor != row["cursor"]:
                raise DeploymentError("OBSERVATION_DAY_EXPIRED")
        if stream.registered_day(consumer) != registered:
            raise DeploymentError("OBSERVATION_DAY_EXPIRED")
    retained = {key: row for key, row in boundary.items() if key in current}
    return progress_reached(current, retained, service=service, proof=proof)


def prove_feed_quiescent(binding):
    from datetime import UTC, datetime, timedelta
    from app.db.readonly import readonly_transaction
    from app.db.session import SessionLocal
    from app.market_data.composition import build_market_data_service
    from app.market_data.market_foundation_scope import (
        formal_minute_requested, require_bar_writer_namespace, require_formal_minute_binding,
    )
    from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
    from app.market_data.operational_universe import load_operational_products
    from app.redis_connections import get_redis_connection

    now = datetime.now(UTC)
    with SessionLocal() as session, readonly_transaction(session, timeout_seconds=10):
        market = build_market_data_service(session)
        resolver = MarketPhaseResolver(session)
        products = load_operational_products()
        if not products:
            raise DeploymentError('MARKET_FEED_SESSION_BREAK_REQUIRED')
        for product in products:
            phase = resolver.resolve(product, now)
            if (phase.phase not in {MarketPhase.BREAK, MarketPhase.CLOSED}
                    or phase.current_session is not None
                    or phase.next_session_start is not None and phase.next_session_start <= now):
                raise DeploymentError('MARKET_FEED_SESSION_BREAK_REQUIRED')
            if phase.trading_day is not None:
                windows = market.session_windows(symbol=product, trading_day=phase.trading_day)
                if not windows or any(window.end <= now < window.end + timedelta(seconds=60) for window in windows):
                    raise DeploymentError('MARKET_FEED_SESSION_BREAK_REQUIRED')
            elif phase.phase is not MarketPhase.CLOSED:
                raise DeploymentError('MARKET_FEED_SESSION_BREAK_REQUIRED')
        redis = get_redis_connection()
        try:
            if formal_minute_requested():
                require_formal_minute_binding(redis, session.get_bind().url, market.catalog.canonical_root)
            else:
                require_bar_writer_namespace(redis)
            raw = redis.get('live:feed:heartbeat')
        finally:
            redis.close()
    if raw is None:
        raise DeploymentError('MARKET_FEED_HEARTBEAT_MISSING')
    value = json.loads(raw)
    generated = datetime.fromisoformat(value['generated_at'])
    now = datetime.now(UTC)
    if (not 0 <= (now-generated).total_seconds() <= 30 or value.get('input_pending_count') != 0
            or value.get('runtime_generation') != binding.generation
            or value.get('runtime_commit') != binding.commit
            or value.get('runtime_tag') != binding.tag):
        raise DeploymentError('MARKET_FEED_DRAIN_UNPROVEN')
    progress = observation_progress('market-feed')
    if any(v['cursor'] != v['tail'] for v in progress.values()):
        raise DeploymentError('MARKET_FEED_SOURCE_DRAIN_UNPROVEN')


def owner_process_matches(state, binding):
    from app.runtime_identity import read_launchd_service as _read_launchd_service, verify_loaded_service as _verify_loaded_service
    output = _read_launchd_service(binding.label, root=Path(binding.root))
    if output is None:
        return False
    directory = Path.home() if binding.service in {'api', 'web'} else Path(binding.root)
    fields = _verify_loaded_service(output, root=Path(binding.root), commit=binding.commit,
                                    working_directory=directory)
    return str(state.get('pid')) == fields.get('pid')


def warmup_service(service):
    """Read-only candidate work; no runtime loop or sender is started."""
    if service == 'reference-worker':
        from app.reference_trading.worker_entry import warmup_reference_worker
        return warmup_reference_worker()
    if service in {'market-feed', 'live'}:
        from app.db.session import SessionLocal
        from app.market_data.composition import build_market_data_service
        from app.market_data.operational_universe import load_operational_products
        from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
        from datetime import UTC, datetime
        with SessionLocal() as session:
            market = build_market_data_service(session)
            resolver = MarketPhaseResolver(session)
            products = load_operational_products()
            progress = observation_progress(service)
            now = datetime.now(UTC)
            closed_idle = True
            for product in products:
                phase = resolver.resolve(product, now)
                if (phase.symbol != product or phase.phase not in {
                        MarketPhase.TRADING, MarketPhase.BREAK, MarketPhase.CLOSED}):
                    raise DeploymentError('CANDIDATE_SESSION_UNKNOWN')
                is_closed = (phase.phase is MarketPhase.CLOSED and phase.current_session is None
                             and (phase.next_session_start is None or phase.next_session_start > now))
                closed_idle = closed_idle and is_closed
                if phase.trading_day is None:
                    if not is_closed:
                        raise DeploymentError('CANDIDATE_SESSION_UNKNOWN')
                    continue
                market.dominant_segment_for_day(product, phase.trading_day)
            if not products:
                raise DeploymentError('CANDIDATE_SCOPE_EMPTY')
            return {'products': len(products), 'progress': progress,
                    'proven_closed_idle': closed_idle, 'natural_bar_verified': False}
    if service == 'home-projection':
        # Candidate readiness is import/contract validation only; never publish.
        from app.market_data.newow.home_recovery import run_home_recovery_forever
        return {'runner_available': callable(run_home_recovery_forever)}
    if service == 'api':
        from app.main import app
        return {'routes': len(app.routes)}
    if service == 'web':
        from app.core.env import PROJECT_ROOT
        path = PROJECT_ROOT / 'apps/quant-web/dist/index.html'
        if not path.is_file() or path.is_symlink():
            raise DeploymentError('WEB_BUILD_MISSING')
        return {'build_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    raise DeploymentError('SERVICE_HANDOVER_UNSUPPORTED')


def port_is_ready(binding: ServiceBinding | str, owner_pid: int | None = None) -> bool:
    """Bind the default port and its response to the active service's child."""
    from http.client import HTTPConnection, HTTPException

    from app.runtime_identity import command_result, file_snapshot

    if isinstance(binding, str):
        service = binding
        binding = resolve_service_binding(service)
        state = read_service_state(service)
        if (binding is None or not state or state.get('phase') != 'active'
                or not owner_process_matches(state, binding)):
            return False
        owner_pid = state.get('pid')
    if binding.service not in {'api', 'web'} or type(owner_pid) is not int or owner_pid <= 0:
        return False
    is_api = binding.service == 'api'
    root = Path(binding.root)
    port = 8000 if is_api else 5173
    limit = 1024 * 1024
    def owned_listener() -> str | None:
        listener = command_result(['/usr/sbin/lsof', '-nP', '-t', f'-iTCP:{port}', '-sTCP:LISTEN'], root=root)
        child = listener.stdout.strip()
        if listener.returncode or not re.fullmatch(r'[1-9][0-9]*', child):
            return None
        parent = command_result(['/bin/ps', '-p', child, '-o', 'ppid='], root=root)
        if parent.returncode or parent.stdout.strip() != str(owner_pid):
            return None
        return child

    client = HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        child = owned_listener()
        if child is None:
            return False
        client.request('GET', '/api/health' if is_api else '/')
        response = client.getresponse()
        if response.status != 200:
            return False
        body = response.read(limit + 1)
        if len(body) > limit:
            return False
        if is_api:
            data = json.loads(body)
            matched = (isinstance(data, dict) and data.get('status') == 'ok'
                       and data.get('service') == 'guiyi-quant-api' and data.get('version') == binding.tag[1:])
        else:
            matched = body == file_snapshot(root / 'apps/quant-web/dist/index.html', limit=limit)[0]
        return matched and owned_listener() == child
    except (OSError, ValueError, HTTPException):
        return False
    finally:
        client.close()


def _backtest_path_fingerprint(path: Path) -> str:
    return hashlib.sha256(os.fsencode(path)).hexdigest()


def _default_backtest_path(home: Path) -> Path:
    return home / '.local/state/guiyi/backtest-center/research.sqlite3'


def _run_port_service(service):
    from app.core.env import PROJECT_ROOT
    from app.runtime_handover import run_supervised
    stopped = False
    def stop(signum, frame):
        nonlocal stopped
        stopped = True
    handlers = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    if service == 'api':
        command = [str(PROJECT_ROOT / 'services/quant-api/.venv/bin/python'), '-m', 'uvicorn',
                   'app.main:app', '--app-dir', str(PROJECT_ROOT / 'services/quant-api'),
                   '--host', '127.0.0.1', '--port', '8000', '--workers', '1', '--no-access-log']
    else:
        command = ['/opt/homebrew/bin/node', str(PROJECT_ROOT / 'apps/quant-web/node_modules/vite/bin/vite.js'),
                   'preview', str(PROJECT_ROOT / 'apps/quant-web'), '--host', '127.0.0.1', '--port', '5173', '--strictPort']
    def run(owner):
        owner.assert_owned()
        proof = {'http_ready': True}
        if service == 'api':
            from app.market_data.market_foundation_scope import formal_minute_requested

            proof['formal_minute'] = formal_minute_requested()
            if not os.path.lexists(PROJECT_ROOT / '.env') and 'GUIYI_BACKTEST_STORE' not in os.environ:
                proof['backtest_store_path_sha256'] = _backtest_path_fingerprint(_default_backtest_path(Path.home()))
        child = subprocess.Popen(command, cwd=PROJECT_ROOT)
        binding = None
        next_probe = 0.0
        try:
            while child.poll() is None and not stopped and not owner.should_drain():
                owner.assert_owned()
                if monotonic() >= next_probe:
                    binding = binding or resolve_service_binding(service)
                    if binding is not None and port_is_ready(binding, os.getpid()):
                        owner.mark_ready(proof)
                    else:
                        owner.mark_not_ready({'http_ready': False})
                    next_probe = monotonic() + 3
                sleep(0.1)
            if child.poll() is not None and not stopped:
                raise DeploymentError('PORT_SERVICE_EXITED')
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait()  # Do not release the parent lock while its port child lives.
    try:
        run_supervised(service, run, stop_requested=lambda: stopped)
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def run_candidate(service, request, generation):
    from app.core.env import PROJECT_ROOT
    result = warmup_service(service)
    _write(_ready_path(service, request), {'schema_version': 1, 'service': service,
        'request_id': request, 'generation': generation, 'root': str(PROJECT_ROOT),
        'commit': os.environ['GUIYI_RUNTIME_COMMIT'], 'ready': True, 'proof': result})
    # Remain this same supervised process; launchd labels cannot be renamed without restarting.
    while True:
        binding = resolve_service_binding(service)
        if (binding is not None and binding.generation == generation
                and binding.root == str(PROJECT_ROOT)
                and binding.commit == os.environ['GUIYI_RUNTIME_COMMIT']):
            break
        sleep(0.1)
    if service in {'api', 'web'}:
        _run_port_service(service)
    elif service == 'reference-worker':
        from app.reference_trading.worker_entry import main
        main()
    else:
        from app.runtime_entry import entrypoint
        sys.argv = [sys.argv[0], service]
        entrypoint()


@contextmanager
def _quiet_backtest_port(path: Path):
    """Reserve the Run and experiment writers through cooperative API drain."""
    from app.backtest_center.experiments import _path as experiment_path
    from app.backtest_center.store import RunStore

    reader = RunStore.open_reader(path)
    if reader.path != path:
        raise DeploymentError('WORKSTATION_BACKTEST_STORE_UNPROVEN')
    experiments = experiment_path(reader)
    tables = [(path, "SELECT 1 FROM bt_runs WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELED') LIMIT 1")]
    had_experiments = os.path.lexists(experiments)
    if had_experiments:
        tables.append((experiments, "SELECT 1 FROM experiments WHERE status NOT IN ('SUCCEEDED','INSUFFICIENT') LIMIT 1"))
    with ExitStack() as handles:
        identities = {}
        for location, query in tables:
            before = location.lstat()
            if (location.resolve(strict=True) != location or not stat.S_ISREG(before.st_mode)
                    or before.st_uid != os.getuid() or before.st_nlink != 1 or before.st_mode & 0o022):
                raise DeploymentError('WORKSTATION_BACKTEST_STORE_UNPROVEN')
            db = handles.enter_context(closing(sqlite3.connect(
                location.as_uri() + '?mode=rw', uri=True, isolation_level=None, timeout=3,
            )))
            db.execute('BEGIN IMMEDIATE')
            if db.execute(query).fetchone() is not None:
                raise DeploymentError('WORKSTATION_BACKTEST_BUSY')
            if not os.path.samestat(before, location.lstat()):
                raise DeploymentError('WORKSTATION_BACKTEST_STORE_DRIFT')
            identities[location] = before
        yield
        if had_experiments != os.path.lexists(experiments) or any(
            not os.path.lexists(location) or not os.path.samestat(before, location.lstat())
            for location, before in identities.items()
        ):
            raise DeploymentError('WORKSTATION_BACKTEST_STORE_DRIFT')


def _formal_backtest_path(binding: ServiceBinding, *, for_bundle_update: bool = False) -> Path | None:
    from app.private_settings import literal_settings, read_private_settings_content
    from app.runtime_identity import launchd_environments, read_command, read_launchd_service, verify_loaded_service

    root, home, directory = Path(binding.root), Path.home(), runtime_directory()
    output = read_launchd_service(binding.label, root=root)
    if output is None:
        raise DeploymentError('PREVIOUS_SERVICE_IDENTITY_UNPROVEN')
    environments = launchd_environments(output)
    project_env = directory / 'project.env'
    if for_bundle_update:
        try:
            verify_loaded_service(output, root=root, commit=binding.commit, working_directory=home)
            loaded = [env for env in environments if env.get('GUIYI_PROJECT_ROOT') == binding.root
                      and env.get('GUIYI_RUNTIME_COMMIT') == binding.commit]
            if (len(loaded) != 1 or loaded[0].get('GUIYI_RUNTIME_TAG') != binding.tag
                    or loaded[0].get('GUIYI_RUNTIME_GENERATION') != str(binding.generation)
                    or read_command(['/bin/launchctl', 'getenv', 'GUIYI_BACKTEST_STORE'], root=root)):
                raise ValueError
        except (ValueError, OSError, RuntimeError):
            raise DeploymentError('WORKSTATION_BACKTEST_STORE_UNPROVEN') from None
        declared = {env['GUIYI_RUNTIME_ENV'] for env in environments if 'GUIYI_RUNTIME_ENV' in env}
        if len(declared) > 1 or not declared <= {str(project_env), str(directory / 'market-minute.env')}:
            raise DeploymentError('WORKSTATION_BACKTEST_STORE_UNPROVEN')
        if declared:
            project_env = Path(declared.pop())
    permitted = {'HOME': str(home), 'GUIYI_RUNTIME_DIR': str(directory),
                 'GUIYI_RUNTIME_ENV': str(project_env)}
    if any(env.get(key, expected) != expected for env in environments for key, expected in permitted.items()):
        raise DeploymentError('WORKSTATION_BACKTEST_STORE_UNPROVEN')
    dotenv = root / '.env'
    content = read_private_settings_content(project_env) if os.path.lexists(project_env) else b''
    fallback = read_private_settings_content(dotenv) if os.path.lexists(dotenv) else b''
    settings = literal_settings(content)
    fallback_settings = literal_settings(fallback)
    if for_bundle_update and any(
        values.get('GUIYI_RUNTIME_DIR', str(directory)) != str(directory)
        for values in (settings, fallback_settings)
    ):
        raise DeploymentError('WORKSTATION_BACKTEST_STORE_UNPROVEN')
    marked = b'# guiyi-market-source: rqdata_minute' in (content if content else fallback).splitlines()
    declared = any(env.get('GUIYI_MARKET_SOURCE') == 'rqdata_minute' for env in environments)
    if (not marked and not declared
            and settings.get('GUIYI_MARKET_SOURCE', fallback_settings.get('GUIYI_MARKET_SOURCE')) != 'rqdata_minute'):
        return None
    if ((os.path.lexists(dotenv) and not for_bundle_update)
            or any(values.get('HOME', str(home)) != str(home) or 'GUIYI_BACKTEST_STORE' in values
                   for values in (settings, fallback_settings, *environments))):
        raise DeploymentError('WORKSTATION_BACKTEST_STORE_UNPROVEN')
    return _default_backtest_path(home)


class LaunchdBackend:
    """Candidate label becomes the bound active label, then is retired next upgrade."""
    def __init__(self):
        self.candidates = {}
        self.drains = {}
        self.boundaries = {}

    def prepare(self, service, binding, request):
        from app.runtime_logging import bind_launchd_log_paths

        if service not in CONTINUOUS:
            raise DeploymentError('SERVICE_HANDOVER_UNSUPPORTED')
        old = resolve_service_binding(service)
        if old is None:
            raise DeploymentError('SERVICE_BINDING_REQUIRED')
        _write(runtime_directory() / 'deployment-outcome.json', {
            'schema_version': 1, 'phase': 'prepared', 'service': service,
            'request_id': request, 'previous_generation': old.generation,
            'generation': binding.generation, 'root': binding.root, 'commit': binding.commit})
        try:
            installed = Path.home() / 'Library/LaunchAgents' / f'{old.label}.plist'
            with installed.open('rb') as handle:
                payload = plistlib.load(handle)
            candidate = replace(binding, launchd_label=f'com.guiyi.quant-{service}-candidate-{request}')
            self.candidates[service] = candidate
            payload['Label'] = candidate.label
            payload['WorkingDirectory'] = str(Path.home()) if service in {'api', 'web'} else candidate.root
            payload['KeepAlive'] = True
            payload['RunAtLoad'] = True
            bind_launchd_log_paths(payload, service, Path.home())
            environment = dict(payload['EnvironmentVariables'])
            environment.update(GUIYI_PROJECT_ROOT=candidate.root, GUIYI_RUNTIME_COMMIT=candidate.commit,
                GUIYI_RUNTIME_TAG=candidate.tag, GUIYI_RUNTIME_GENERATION=str(candidate.generation),
                GUIYI_RUNTIME_HANDOVER_ENABLED='1', GUIYI_OBSERVATION_STREAM_ENABLED='1')
            payload['EnvironmentVariables'] = environment
            payload['ProgramArguments'] = ['/bin/bash', str(runtime_directory() / 'run-local-service.sh'),
                'handover-candidate', service, request, str(candidate.generation)]
            path = installed.parent / f'{candidate.label}.plist'
            if path.exists() or path.is_symlink():
                raise DeploymentError('CANDIDATE_LABEL_EXISTS')
            with path.open('xb') as handle:
                handle.write(plistlib.dumps(payload))
            path.chmod(0o600)
            _launchctl('bootstrap', f'gui/{os.getuid()}', str(path))
            deadline = monotonic() + 120
            while monotonic() < deadline:
                proof = _read(_ready_path(service, request))
                if proof is not None:
                    return (proof.get('ready') is True and proof.get('root') == candidate.root
                            and proof.get('commit') == candidate.commit
                            and proof.get('generation') == candidate.generation
                            and proof.get('request_id') == request)
                sleep(0.1)
            return False
        except (OSError, ValueError, DeploymentError):
            return False

    def drain_owner(self, service, binding, request):
        if service == 'api':
            path = _formal_backtest_path(binding)
            state = read_service_state(service)
            proof = (state or {}).get('proof') or {}
            if path is None and proof.get('formal_minute') is True:
                raise DeploymentError('WORKSTATION_BACKTEST_STORE_DRIFT')
            if path is not None:
                if not (state and state.get('phase') == 'active' and state.get('ready') is True
                        and state.get('generation') == binding.generation and owner_process_matches(state, binding)
                        and not owner_lock_available(service)
                        and proof.get('backtest_store_path_sha256') == _backtest_path_fingerprint(path)):
                    raise DeploymentError('WORKSTATION_BACKTEST_OWNER_STORE_UNPROVEN')
                candidate = self.candidates[service]
                if _formal_backtest_path(candidate) != path:
                    raise DeploymentError('WORKSTATION_BACKTEST_STORE_UNPROVEN')
                with _quiet_backtest_port(path):
                    drained = self._drain_bound_owner(service, binding)
                    if drained and any(_formal_backtest_path(port) != path for port in (binding, candidate)):
                        raise DeploymentError('WORKSTATION_BACKTEST_STORE_DRIFT')
                    return drained
        return self._drain_bound_owner(service, binding)

    def _drain_bound_owner(self, service, binding):
        self.boundaries[service] = observation_progress(service)
        self.drains[service] = request_drain(service, generation=binding.generation)
        deadline = monotonic() + 10
        while monotonic() < deadline:
            state = read_service_state(service)
            if (state is not None and state.get('phase') == 'parked'
                    and state.get('generation') == binding.generation):
                # State is a progress report; only the actual OS lock proves no in-flight effects.
                if owner_lock_available(service):
                    drained = observation_progress(service)
                    self.boundaries[service] = merge_progress(self.boundaries[service], drained)
                    if service == 'market-feed':
                        prove_feed_quiescent(binding)
                    return True
            sleep(0.05)
        return False

    def activate(self, service, binding, request):
        # The parked candidate observes the exact registry CAS; no second restart.
        pass

    def verify(self, service, binding, request):
        candidate = self.candidates[service]
        deadline = monotonic() + 10
        while monotonic() < deadline:
            state = read_service_state(service)
            operational_mode = None
            candidate_active = bool(state and state.get('phase') == 'active' and state.get('generation') == candidate.generation)
            ready = candidate_active and state.get('ready') is True
            if candidate_active and service == 'reference-worker' and 'receiving' in state.get('proof', {}):
                from app.reference_trading.operational_readiness import reference_waiting_history_mode
                operational_mode = reference_waiting_history_mode(state)
                ready = operational_mode is not None and monotonic() < deadline
            if ready:
                from app.services.deployment_identity import deployment_identity_health
                identity = deployment_identity_health(root=Path(candidate.root), commit=candidate.commit)
                rows = identity.get('services', {})
                mapping = {'live': 'live_market', 'reference-worker': 'reference_worker', 'market-feed': 'market-feed'}
                if (rows.get(mapping.get(service, service), {}).get('status') == 'matched'
                        and owner_process_matches(state, candidate)
                        and progress_reached(observation_progress(service), self.boundaries[service],
                                             service=service, proof=state.get('proof'))
                        and (service not in {'api', 'web'} or port_is_ready(candidate, state.get('pid')))):
                    if operational_mode is None or monotonic() < deadline:
                        return True
            sleep(0.1)
        return False

    def halt_unknown(self, service, binding, request):
        candidate = self.candidates[service]
        # A failed registry commit must not revoke a still-authoritative old process.
        if resolve_service_binding(service) != candidate:
            return
        try:
            _write(runtime_directory() / 'deployment-outcome.json', {
                'schema_version': 1, 'phase': 'outcome_unknown', 'service': service,
                'request_id': request, 'root': candidate.root, 'commit': candidate.commit,
                'generation': candidate.generation})
        finally:
            # Prepared journal remains nonterminal if writing fails. Still attempt
            # cooperative stop independently; never kill an in-flight transport.
            request_drain(service, generation=candidate.generation)

    def retire(self, service, binding, request):
        _launchctl('bootout', f'gui/{os.getuid()}/{binding.label}')
        # Only this exact previously bound label is eligible; no broad cleanup.
        path = Path.home() / 'Library/LaunchAgents' / f'{binding.label}.plist'
        path.unlink()
        _write(runtime_directory() / 'deployment-outcome.json', {
            'schema_version': 1, 'phase': 'switched', 'service': service, 'request_id': request})

    def cancel(self, service, binding, request):
        if service in self.drains:
            cancel_drain(service, request_id=self.drains[service])
        candidate = self.candidates.get(service)
        if candidate is not None:
            _launchctl('bootout', f'gui/{os.getuid()}/{candidate.label}')
            (Path.home() / 'Library/LaunchAgents' / f'{candidate.label}.plist').unlink()
        _write(runtime_directory() / 'deployment-outcome.json', {
            'schema_version': 1, 'phase': 'cancelled', 'service': service, 'request_id': request})


def assert_no_unknown_deployment(*, cohort_plan_sha256=None, allow_optional=False, workstation_plan_sha256=None, market_recovery_sha256=None):
    from app.runtime_cohort import terminal_cohort_state

    directory = runtime_directory()
    cohort = _read(directory / 'cohort-release.json')
    if (cohort is not None and not terminal_cohort_state(directory, cohort)
            and (cohort_plan_sha256 is None or cohort.get('plan_sha256') != cohort_plan_sha256)):
        raise DeploymentError('COHORT_RECOVERY_READBACK_REQUIRED')
    journal = _read(runtime_directory() / 'deployment-outcome.json')
    if journal is not None and journal.get('phase') not in {'switched', 'cancelled'}:
        raise DeploymentError('RUNTIME_HANDOVER_RECOVERY_READBACK_REQUIRED')
    optional = _read(runtime_directory() / 'optional-service-operation.json')
    if not allow_optional and optional is not None and optional.get('phase') not in {'switched', 'rolled_back'}:
        raise DeploymentError('OPTIONAL_SERVICE_OUTCOME_UNKNOWN')
    from app.runtime_scheduled import SCHEDULED
    for service in SCHEDULED:
        state = _read(runtime_directory() / f'{service}.scheduled-update.json')
        if state is not None and state.get('phase') not in {'switched', 'scheduled_busy', 'precondition_blocked'}:
            raise DeploymentError('SCHEDULED_RECOVERY_READBACK_REQUIRED')
    recovery = _read(directory / 'market-recovery.json')
    if (recovery is not None and recovery.get('phase') != 'switched'
            and (not market_recovery_sha256 or recovery.get('plan_sha256') != market_recovery_sha256)):
        raise DeploymentError('MARKET_RECOVERY_READBACK_REQUIRED')
    workstation = _read(directory / 'workstation-forward.json')
    if (workstation is not None and workstation.get('phase') not in {'switched', 'cancelled'}
            and (workstation_plan_sha256 is None or workstation.get('plan_sha256') != workstation_plan_sha256)):
        raise DeploymentError('WORKSTATION_CAS_READBACK_REQUIRED')


def apply_plan(payload):
    assert_no_unknown_deployment()
    registry = read_bindings()
    if registry is None:
        raise DeploymentError('TOPOLOGY_BOOTSTRAP_REQUIRED')
    identity = payload['candidate']
    fresh = build_release_plan(registry, candidate_root=Path(identity['root']), tag=identity['tag'],
                               commit=identity['commit'], registry_sha256=bindings_sha256())
    if fresh != payload or fresh['status'] != 'ready':
        raise DeploymentError('RELEASE_PLAN_DRIFT_OR_BLOCKED')
    try:
        verify_market_environments(ServiceBinding(**data) for data in fresh["candidate_bindings"].values())
    except ValueError as exc:
        raise DeploymentError(str(exc)) from None
    for service in fresh['completed_ports']:
        binding = registry.services[service]
        state = read_service_state(service)
        if not (state and state.get('phase') == 'active' and state.get('ready') is True
                and state.get('generation') == binding.generation
                and owner_process_matches(state, binding) and not owner_lock_available(service)
                and port_is_ready(binding, state.get('pid'))):
            raise DeploymentError('WORKSTATION_COMPLETED_PORT_UNPROVEN')
    backend = LaunchdBackend()
    results = {service: 'already_switched' for service in fresh['completed_ports']}
    # Preflight all services before changing any owner, including unimplemented job transitions.
    affected = [s for s in payload['affected_services']
                if registry.services[s].enabled or s in {'after-market', 'late-provider-recovery', 'weekly-audit', 'log-rotate'}]
    from app.runtime_scheduled import SCHEDULED
    if set(affected) - (CONTINUOUS | SCHEDULED):
        raise DeploymentError('SERVICE_HANDOVER_UNSUPPORTED')
    live_candidate = fresh["candidate_bindings"].get("live")
    check_preparation = live_candidate and live_candidate["enabled"] and uses_market_environment(
        Path(live_candidate["root"]), "live",
    )
    if check_preparation:
        from app.market_data.contract_preparation_runtime import (
            loaded_live_uses_formal_minute, verify_live_preparation_handoff,
        )
        try:
            formal_minute = loaded_live_uses_formal_minute(registry.services["live"])
            verify_live_preparation_handoff(Path(live_candidate["root"]), formal_minute=formal_minute)
        except ValueError as exc:
            raise DeploymentError(str(exc)) from None
    from app.services.deployment_identity import deployment_identity_health
    authority = registry.services.get('api') or next(iter(registry.services.values()))
    identity_rows = deployment_identity_health(root=Path(authority.root), commit=authority.commit).get('services', {})
    names = {'live': 'live_market', 'reference-worker': 'reference_worker', 'after-market': 'after_market',
             'late-provider-recovery': 'late_provider_recovery', 'weekly-audit': 'weekly_audit'}
    if any(registry.services[s].enabled and identity_rows.get(names.get(s, s), {}).get('status') != 'matched'
           for s in (*affected, *fresh['completed_ports'])):
        raise DeploymentError('PREVIOUS_SERVICE_IDENTITY_UNPROVEN')
    for service in affected:
        previous = registry.services[service]
        if service == 'market-feed':
            prove_feed_quiescent(previous)
        proposed = ServiceBinding(**payload['candidate_bindings'][service])
        def commit_binding(service=service):
            nonlocal registry
            current = bindings_sha256()
            expected = registry.services[service]
            latest = read_bindings()
            if latest is None or latest != registry or latest.services[service] != expected:
                raise DeploymentError('RELEASE_PLAN_DRIFT_OR_BLOCKED')
            if service == "live" and check_preparation:
                verify_live_preparation_handoff(Path(live_candidate["root"]), formal_minute=formal_minute)
            next_binding = backend.candidates[service] if service in CONTINUOUS else proposed
            registry = BindingRegistry(1, {**registry.services, service: next_binding})
            write_bindings(registry, expected_sha256=current)
        if service in SCHEDULED:
            from app.runtime_scheduled import execute_scheduled_update
            result = execute_scheduled_update(service, previous, proposed, commit_binding=commit_binding)
        else:
            result = execute_handover(service, previous, proposed, backend=backend, commit_binding=commit_binding)
        results[service] = result
        if result != 'switched':
            break
    return results


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='mode', required=True)
    plan = sub.add_parser('plan')
    plan.add_argument('--candidate-root', type=Path, required=True)
    plan.add_argument('--tag', required=True)
    plan.add_argument('--commit', required=True)
    apply = sub.add_parser('apply-plan')
    apply.add_argument('--plan', type=Path, required=True)
    candidate = sub.add_parser('candidate')
    candidate.add_argument('service', choices=sorted(CONTINUOUS))
    candidate.add_argument('request')
    candidate.add_argument('generation', type=int)
    port = sub.add_parser('port-service')
    port.add_argument('service', choices=['api', 'web'])
    optional = sub.add_parser('plan-optional-service')
    optional.add_argument('--service', choices=['home-projection'], required=True)
    optional.add_argument('--enable', action='store_true')
    for mode in ('apply-optional-service-plan', 'rollback-optional-service-plan'):
        optional_apply = sub.add_parser(mode)
        optional_apply.add_argument('--plan', type=Path, required=True)
    sub.add_parser('status')
    args = parser.parse_args(argv)
    try:
        if args.mode == 'plan':
            assert_no_unknown_deployment()
            registry = read_bindings()
            if registry is None:
                raise DeploymentError('TOPOLOGY_BOOTSTRAP_REQUIRED')
            result = build_release_plan(registry, candidate_root=args.candidate_root, tag=args.tag,
                                       commit=args.commit, registry_sha256=bindings_sha256())
        elif args.mode == 'plan-optional-service':
            from app.runtime_optional_service import OptionalServiceHost, plan_optional_service
            assert_no_unknown_deployment()
            result = plan_optional_service(OptionalServiceHost(), service=args.service, enable=args.enable)
        elif args.mode in {'apply-optional-service-plan', 'rollback-optional-service-plan'}:
            from app.runtime_optional_service import OptionalServiceHost, apply_optional_service, rollback_optional_service
            from app.runtime_bindings import _read as read_plan
            with deployment_lock():
                assert_no_unknown_deployment(allow_optional=True)
                raw = read_plan(args.plan)
                if raw is None:
                    raise DeploymentError('OPTIONAL_SERVICE_PLAN_MISSING')
                operation = apply_optional_service if args.mode == 'apply-optional-service-plan' else rollback_optional_service
                result = operation(OptionalServiceHost(), json.loads(raw))
        elif args.mode == 'status':
            registry = read_bindings()
            if registry is None or 'api' not in registry.services:
                raise DeploymentError('SERVICE_BINDING_REQUIRED')
            from app.services.deployment_identity import deployment_identity_health
            api = registry.services['api']
            result = deployment_identity_health(root=Path(api.root), commit=api.commit)
            from urllib.request import urlopen
            checks = {}
            for name, url in {'api': 'http://127.0.0.1:8000/api/health',
                              'web': 'http://127.0.0.1:5173/',
                              'runtime': 'http://127.0.0.1:8000/api/runtime/health'}.items():
                try:
                    with urlopen(url, timeout=5) as response:
                        valid = response.status == 200
                        if name == 'runtime':
                            health = json.load(response)
                            valid = valid and health.get('status') == 'ok' and health.get('readonly') is True
                        checks[name] = valid
                except Exception:
                    checks[name] = False
            result['http_checks'] = checks
            result['status'] = 'ok' if result['status'] == 'matched' and all(checks.values()) else 'blocked'
        elif args.mode == 'port-service':
            _run_port_service(args.service)
            return 0
        elif args.mode == 'apply-plan':
            with deployment_lock():
                from app.runtime_bindings import _read as read_plan
                raw = read_plan(args.plan)
                if raw is None:
                    raise DeploymentError('RELEASE_PLAN_MISSING')
                outcomes = apply_plan(json.loads(raw))
                result = {'status': 'switched' if all(v in {'switched', 'already_switched'} for v in outcomes.values()) else 'cancelled',
                          'services': outcomes}
        else:
            run_candidate(args.service, args.request, args.generation)
            return 0
        print(json.dumps(result, sort_keys=True))
        return 1 if result.get('status') in {'blocked', 'cancelled'} else 0
    except (DeploymentError, OptionalServiceError) as exc:
        code = str(exc) if re.fullmatch(r'[A-Z0-9_]+', str(exc)) else 'RUNTIME_DEPLOYMENT_BLOCKED'
        print(json.dumps({'status': 'blocked', 'code': code}))
        return 1
    except Exception:
        print(json.dumps({'status': 'blocked', 'code': 'RUNTIME_DEPLOYMENT_BLOCKED'}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

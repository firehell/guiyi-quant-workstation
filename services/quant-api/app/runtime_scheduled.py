"""Idle-only replacement of exact scheduled jobs; never kickstart a business run."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import asdict
import hashlib
import os
from pathlib import Path
import plistlib
import subprocess
from uuid import uuid4

from app.runtime_handover import _write, runtime_directory

SCHEDULED = frozenset({'after-market', 'late-provider-recovery', 'weekly-audit'})


class ScheduledUpdateError(RuntimeError):
    pass


def execute_scheduled_update(service, previous, candidate, *, backend=None, commit_binding):
    if service not in SCHEDULED or previous.service != service or candidate.service != service:
        raise ScheduledUpdateError('SCHEDULED_SERVICE_INVALID')
    backend = backend or ScheduledBackend()
    request = uuid4().hex
    preimage = backend.freeze(previous)
    journal = {'schema_version': 1, 'service': service, 'request_id': request,
               'previous': asdict(previous), 'candidate': asdict(candidate),
               'preimage': preimage, 'phase': 'prepared'}
    backend.journal(journal)
    mutated = False
    try:
        with backend.idle_guards(previous):
            if not backend.idle(previous):
                journal['phase'] = 'scheduled_busy'
                backend.journal(journal)
                return 'scheduled_busy'
            if service == "after-market" and previous.root != candidate.root:
                backend.preserve_after_market(previous, candidate)
            if service == "weekly-audit" and previous.root != candidate.root:
                backend.prove_weekly_window()
            mutated = True
            backend.disable(previous)
            if not backend.idle(previous):
                raise ScheduledUpdateError('SCHEDULED_START_RACE')
            backend.unload(previous)
            backend.install(previous, candidate, preimage)
            commit_binding()
            journal['phase'] = 'binding_committed'
            backend.journal(journal)
        backend.load(candidate)  # Calendar registration only; no kickstart/RunAtLoad.
        if not backend.verify(candidate):
            raise ScheduledUpdateError('SCHEDULED_READBACK_FAILED')
        journal['phase'] = 'switched'
        backend.journal(journal)
        return 'switched'
    except Exception:
        if mutated:
            journal['phase'] = 'outcome_unknown'
            try:
                backend.journal(journal)
            except Exception:
                pass
            try:
                backend.halt_unknown(candidate)
            except Exception:
                pass
            raise ScheduledUpdateError('SCHEDULED_OUTCOME_UNKNOWN_READBACK_REQUIRED') from None
        journal['phase'] = 'precondition_blocked'
        try:
            backend.journal(journal)
        except Exception:
            pass
        raise ScheduledUpdateError('SCHEDULED_PRECONDITION_BLOCKED') from None


class ScheduledBackend:
    def _path(self, binding):
        return Path.home() / 'Library/LaunchAgents' / f'{binding.label}.plist'

    def _launchctl(self, *args, allow_missing=False):
        if args[0] == 'bootstrap':
            from app.runtime_logging import ensure_runtime_log_directory

            ensure_runtime_log_directory(Path.home())
        result = subprocess.run(['/bin/launchctl', *args], capture_output=True, timeout=15)
        if result.returncode and not (allow_missing and result.returncode == 113):
            raise ScheduledUpdateError('SCHEDULED_LAUNCHD_OPERATION_FAILED')
        return result

    def freeze(self, binding):
        from app.runtime_handover import _read
        prior = _read(runtime_directory() / f"{binding.service}.scheduled-update.json")
        if prior is not None and prior.get("phase") not in ("switched", "scheduled_busy", "precondition_blocked"):
            raise ScheduledUpdateError("SCHEDULED_RECOVERY_READBACK_REQUIRED")
        from app.runtime_identity import file_snapshot as _snapshot
        from app.runtime_bindings import authorized_program_arguments
        path = self._path(binding)
        content, _stamp = _snapshot(path)
        payload = plistlib.loads(content)
        env = payload.get('EnvironmentVariables', {})
        if (payload.get('Label') != binding.label
                or payload.get('WorkingDirectory') != binding.root
                or env.get('GUIYI_PROJECT_ROOT') != binding.root
                or env.get('GUIYI_RUNTIME_COMMIT') != binding.commit
                or env.get('GUIYI_RUNTIME_TAG') != binding.tag
                or env.get('GUIYI_RUNTIME_GENERATION') != str(binding.generation)
                or tuple(payload.get('ProgramArguments', ())) != authorized_program_arguments(binding, Path.home())):
            raise ScheduledUpdateError('SCHEDULED_PLIST_IDENTITY_INVALID')
        return {'plist_sha256': hashlib.sha256(content).hexdigest()}

    def idle(self, binding):
        from app.runtime_identity import read_launchd_service as _read_launchd_service, verify_loaded_service as _verify_loaded_service
        from app.runtime_identity import launchd_arguments as _arguments, launchd_environments as _environments
        from app.runtime_bindings import authorized_program_arguments
        output = _read_launchd_service(binding.label, root=Path(binding.root))
        if output is None:  # Reader returns None only for an exact explicit absent label.
            return True
        fields = _verify_loaded_service(output, root=Path(binding.root), commit=binding.commit, allow_idle=True)
        environments = _environments(output)
        if (_arguments(output) != authorized_program_arguments(binding, Path.home())
                or not any(environment.get('GUIYI_RUNTIME_TAG') == binding.tag
                    and environment.get('GUIYI_RUNTIME_GENERATION') == str(binding.generation)
                    for environment in environments)):
            raise ScheduledUpdateError('SCHEDULED_LOADED_IDENTITY_INVALID')
        return fields.get('pid') is None and fields.get('state') in ('waiting', 'not running')

    @contextmanager
    def idle_guards(self, binding):
        with ExitStack() as stack:
            from app.market_data.live_recovery_guard import after_market_recovery_guard
            from app.db.session import SessionLocal
            from app.market_data.catalog import MarketCatalog
            from app.market_data.composition import canonical_root
            stack.enter_context(after_market_recovery_guard(wait=False))
            session = stack.enter_context(SessionLocal())
            lease = MarketCatalog(session, canonical_root()).acquire_maintenance_lock()
            if lease is None:
                raise ScheduledUpdateError('SCHEDULED_MAINTENANCE_BUSY')
            stack.callback(lease.release)
            yield

    def preserve_after_market(self, previous, candidate, *, check_only=False, unpublished_day=None):
        from datetime import UTC, datetime
        from app.market_data.after_market_history import NAME, publish_history, read_history, select_terminal_history
        from app.market_data.late_provider_recovery import _read as read_late_state, _write as write_late_state
        from app.market_data.operational_universe import load_operational_products

        old = Path(previous.root) / ".run"
        new = Path(candidate.root) / ".run"
        if new.resolve() != new or os.path.lexists(new / "after-market-status.json"):
            raise ScheduledUpdateError("SCHEDULED_ARCHIVE_TARGET_DIRTY")
        products = load_operational_products()
        now = datetime.now(UTC)
        history = select_terminal_history(old / "after-market-status.json", commit=previous.commit,
                                          products=products, now=now)
        if history is not None and history["status"]["last_run"].get("error_code") == "COMMIT_OUTCOME_UNKNOWN":
            raise ScheduledUpdateError("SCHEDULED_ARCHIVE_COMMIT_READBACK_REQUIRED")
        retained = read_history(new / NAME, products=products, now=now)
        late_name = "late-provider-recovery-status.json"
        late = read_late_state(old / late_name)
        if unpublished_day is not None:
            from app.market_data.late_provider_recovery import _unresolved_archive_commit

            if _unresolved_archive_commit(late):
                raise ScheduledUpdateError("SCHEDULED_ARCHIVE_COMMIT_READBACK_REQUIRED")
            if (history and history["status"]["last_run"]["trading_day"] >= unpublished_day
                    or any(day >= unpublished_day for day in late["runs"])):
                raise ScheduledUpdateError("SCHEDULED_ARCHIVE_ALREADY_ATTEMPTED")
        if (
            retained is not None and (history is None or any(
                retained.get(key) != value for key, value in history.items() if key != "retained_at"
            ))
            or os.path.lexists(new / late_name) and read_late_state(new / late_name) != late
        ):
            raise ScheduledUpdateError("SCHEDULED_ARCHIVE_TARGET_DRIFT")
        if check_only:
            return
        if history is not None and retained is None:
            publish_history(new / NAME, history)
            if read_history(new / NAME, products=products, now=now) != history:
                raise ScheduledUpdateError("SCHEDULED_ARCHIVE_HISTORY_UNPROVEN")
        if late["runs"] and not os.path.lexists(new / late_name):
            write_late_state(new / late_name, late)
        if read_late_state(new / late_name) != late:
            raise ScheduledUpdateError("SCHEDULED_ARCHIVE_LATE_STATE_UNPROVEN")

    def prove_weekly_window(self):
        from datetime import datetime
        from app.market_data.session_clock import SHANGHAI
        from app.market_data.weekly_audit import _current_week_schedule

        now = datetime.now(SHANGHAI)
        scheduled = _current_week_schedule(now)
        if scheduled.date() == now.date() and now >= scheduled:
            raise ScheduledUpdateError("SCHEDULED_WEEKLY_ATTEMPT_WINDOW")

    def disable(self, binding):
        self._launchctl('disable', f'gui/{os.getuid()}/{binding.label}')

    def unload(self, binding):
        if not self.idle(binding):
            raise ScheduledUpdateError('SCHEDULED_OWNER_BUSY')
        self._launchctl('bootout', f'gui/{os.getuid()}/{binding.label}', allow_missing=True)

    def install(self, previous, candidate, preimage):
        from app.runtime_bindings import authorized_program_arguments
        from app.runtime_logging import bind_launchd_log_paths
        path = self._path(previous)
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != preimage['plist_sha256']:
            raise ScheduledUpdateError('SCHEDULED_PLIST_DRIFT')
        backup = runtime_directory() / f'{previous.service}.scheduled-preimage-{previous.generation}.plist'
        if backup.exists() or backup.is_symlink():
            raise ScheduledUpdateError('SCHEDULED_PREIMAGE_EXISTS')
        backup.write_bytes(content)
        backup.chmod(0o600)
        payload = plistlib.loads(content)
        payload['Label'] = candidate.label
        payload['WorkingDirectory'] = candidate.root
        env = dict(payload.get('EnvironmentVariables', {}))
        env.update(GUIYI_PROJECT_ROOT=candidate.root, GUIYI_RUNTIME_TAG=candidate.tag,
                   GUIYI_RUNTIME_COMMIT=candidate.commit, GUIYI_RUNTIME_GENERATION=str(candidate.generation),
                   GUIYI_RUNTIME_HANDOVER_ENABLED='1', GUIYI_OBSERVATION_STREAM_ENABLED='1')
        payload['EnvironmentVariables'] = env
        payload['ProgramArguments'] = list(authorized_program_arguments(candidate, Path.home()))
        payload['RunAtLoad'] = False
        payload['KeepAlive'] = False
        payload['Disabled'] = not candidate.enabled
        bind_launchd_log_paths(payload, candidate.service, Path.home())
        target = self._path(candidate)
        if target.is_symlink():
            raise ScheduledUpdateError('SCHEDULED_PLIST_UNSAFE')
        target.write_bytes(plistlib.dumps(payload))
        target.chmod(0o600)

    def load(self, binding):
        if binding.enabled:
            self._launchctl('enable', f'gui/{os.getuid()}/{binding.label}')
            self._launchctl('bootstrap', f'gui/{os.getuid()}', str(self._path(binding)))

    def verify(self, binding):
        from app.runtime_bindings import resolve_service_binding
        if resolve_service_binding(binding.service) != binding:
            return False
        payload = plistlib.loads(self._path(binding).read_bytes())
        env = payload.get('EnvironmentVariables', {})
        if (payload.get('RunAtLoad') is not False or payload.get('WorkingDirectory') != binding.root
                or env.get('GUIYI_RUNTIME_COMMIT') != binding.commit
                or env.get('GUIYI_RUNTIME_GENERATION') != str(binding.generation)):
            return False
        if not binding.enabled:
            from app.runtime_identity import read_launchd_service as _read_launchd_service
            return payload.get('Disabled') is True and _read_launchd_service(binding.label, root=Path(binding.root)) is None
        from app.services.deployment_identity import deployment_identity_health
        result = deployment_identity_health(root=Path(binding.root), commit=binding.commit)
        mapping = {'after-market': 'after_market', 'late-provider-recovery': 'late_provider_recovery',
                   'weekly-audit': 'weekly_audit'}
        return result.get('services', {}).get(mapping[binding.service], {}).get('status') == 'matched'

    def halt_unknown(self, candidate):
        """Block future calendar triggers without killing any possibly running job."""
        from app.runtime_bindings import resolve_service_binding
        if resolve_service_binding(candidate.service) != candidate:
            return False
        self._launchctl('disable', f'gui/{os.getuid()}/{candidate.label}')
        return True

    def journal(self, value):
        _write(runtime_directory() / f"{value['service']}.scheduled-update.json", value)

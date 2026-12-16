"""Filesystem and launchd primitives for the indicator archive handover."""
from datetime import UTC, datetime
import os
from pathlib import Path
import plistlib
import stat
import time

from app.runtime_bindings import authorized_program_arguments, bindings_sha256, read_bindings, write_bindings
from app.runtime_handover import runtime_directory


class OptionalServiceError(ValueError):
    pass


def require(condition, code='OPTIONAL_SERVICE_PRECONDITION_BLOCKED'):
    if not condition:
        raise OptionalServiceError(code)


class OptionalServiceHost:
    """Native host; tests replace this entire adapter with isolated state."""
    def __init__(self):
        self.directory = runtime_directory()
        self.home = Path.home()

    def now(self):
        return datetime.now(UTC)

    def bindings(self):
        return read_bindings()

    def binding_hash(self):
        return bindings_sha256()

    def path(self, binding):
        return self.home / 'Library/LaunchAgents' / f'{binding.label}.plist'

    @staticmethod
    def contents(path):
        from app.runtime_identity import file_snapshot
        if not os.path.lexists(path):
            return None
        content, _ = file_snapshot(path)
        return content

    def assert_stopped(self, binding):
        from app.runtime_identity import read_launchd_service
        from app.runtime_handover import owner_lock_available, read_service_state
        require(self.directory.is_absolute() and self.directory == self.directory.resolve())
        if self.directory.exists():
            info = self.directory.lstat()
            require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                    and not info.st_mode & 0o077)
        require(read_launchd_service(binding.label, root=Path(binding.root)) is None)
        lock = self.directory / f'{binding.service}.owner.lock'
        try:
            info = lock.lstat()
        except FileNotFoundError:
            # Before the first RuntimeOwner, no lock exists. Absence is safe
            # only with no owner/control evidence and explicit launchd absence.
            require(read_service_state(binding.service, runtime_dir=self.directory) is None)
            require(not os.path.lexists(self.directory / f'{binding.service}.owner.json'))
            require(not os.path.lexists(self.directory / f'{binding.service}.handover.json'))
            return
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077)
        require(owner_lock_available(binding.service, runtime_dir=self.directory))

    @staticmethod
    def exclusive(path, content):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = path.parent.stat()
        require(path.parent == path.parent.resolve(strict=True) and stat.S_ISDIR(parent.st_mode)
                and parent.st_uid == os.getuid() and not parent.st_mode & 0o022)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def install(self, binding, preimage):
        path = self.path(binding)
        # A disabled registration created by this operation is already exact.
        if preimage['plist_hex'] is not None:
            require(bytes.fromhex(preimage['plist_hex']) == self.plist(binding))
        else:
            self.exclusive(path, self.plist(binding))
        if binding.enabled:
            self.exclusive(self.marker(binding), b'enabled\n')

    def plist(self, binding):
        return plistlib.dumps({
            'Label': binding.label, 'WorkingDirectory': binding.root,
            'ProgramArguments': list(authorized_program_arguments(binding, self.home)),
            # Explicit launchctl enable overrides this only for an approved activation.
            'Disabled': True, 'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 10,
            'EnvironmentVariables': {
                'PATH': '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
                'GUIYI_PROJECT_ROOT': binding.root, 'GUIYI_RUNTIME_COMMIT': binding.commit,
                'GUIYI_RUNTIME_TAG': binding.tag, 'GUIYI_RUNTIME_GENERATION': str(binding.generation),
                'GUIYI_RUNTIME_HANDOVER_ENABLED': '1', 'GUIYI_OBSERVATION_STREAM_ENABLED': '1',
            },
            'StandardOutPath': str(self.home / 'Library/Logs/GuiyiQuant/reference-worker.log'),
            'StandardErrorPath': str(self.home / 'Library/Logs/GuiyiQuant/reference-worker.log'),
        })

    def rollback(self, binding, preimage):
        # Only delete bytes this operation installed, after an exact comparison.
        for path, before, expected in (
            (self.marker(binding), preimage['marker_hex'], b'enabled\n'),
            (self.path(binding), preimage['plist_hex'], self.plist(binding)),
        ):
            current = self.contents(path)
            if before is not None:
                require(current == bytes.fromhex(before))
            elif current is not None:
                require(current == expected)
                path.unlink()

    def commit(self, registry, expected):
        return write_bindings(registry, expected_sha256=expected)

    def start(self, binding):
        from app.runtime_deployment import _launchctl
        (self.home / 'Library/Logs/GuiyiQuant').mkdir(parents=True, mode=0o700, exist_ok=True)
        _launchctl('enable', f'gui/{os.getuid()}/{binding.label}')
        _launchctl('bootstrap', f'gui/{os.getuid()}', str(self.path(binding)))

    def ready(self, binding):
        from app.runtime_deployment import owner_process_matches
        from app.runtime_handover import read_service_state
        end = time.monotonic() + 10
        while time.monotonic() < end:
            state = read_service_state(binding.service)
            if (state and state.get('phase') == 'active' and state.get('ready') is True
                    and state.get('generation') == binding.generation
                    and owner_process_matches(state, binding)):
                return True
            time.sleep(0.1)
        return False

    def halt(self, binding):
        from app.runtime_handover import request_drain
        request_drain(binding.service, generation=binding.generation)

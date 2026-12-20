"""Shared host adapter for coordinated service handovers."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import stat
import subprocess
from time import monotonic, sleep

from app.runtime_bindings import (
    read_bindings,
    bindings_sha256,
    verify_release,
    contract_fingerprints,
    authorized_program_arguments,
    write_bindings,
)
from app.runtime_handover import (
    runtime_directory,
    deployment_lock,
    read_service_state,
    request_drain,
    owner_lock_available,
    _read,
)
from app.runtime_fault_recovery import (
    CONTINUOUS,
    CALENDARS,
    FaultRecoveryError,
    require,
)
from app.reference_trading.recovery_campaign import digest


class FaultRecoveryHost:
    def __init__(self):
        self.directory = runtime_directory()
        self.home = Path.home()

    bindings = staticmethod(read_bindings)
    binding_hash = staticmethod(bindings_sha256)
    verify_release = staticmethod(verify_release)
    contracts = staticmethod(contract_fingerprints)
    deployment_guard = staticmethod(deployment_lock)

    def bytes(self, path, *, limit=None):
        from app.runtime_identity import file_snapshot as _snapshot

        path = Path(path)
        if limit is None:
            # Retain the historical after-market status limit at the policy caller.
            from app.market_data.after_market_limits import MAX_STATUS_BYTES

            archive_status_names = {"after-market-status.json", "late-provider-recovery-status.json"}
            size_limit = MAX_STATUS_BYTES if path.name in archive_status_names else 1024 * 1024
            return _snapshot(path, limit=size_limit)[0]
        require(
            path.is_absolute() and path.parent.resolve() == path.parent,
            "FAULT_RECOVERY_FILE_UNSAFE",
        )
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            before = os.fstat(fd)
            require(
                stat.S_ISREG(before.st_mode)
                and before.st_uid == os.getuid()
                and before.st_nlink == 1
                and not before.st_mode & 0o022
                and before.st_size <= limit,
                "FAULT_RECOVERY_FILE_UNSAFE",
            )
            raw = os.read(fd, limit + 1)

            def identity(item):
                return (
                    item.st_dev,
                    item.st_ino,
                    item.st_size,
                    item.st_mtime_ns,
                    item.st_ctime_ns,
                )

            require(
                len(raw) == before.st_size
                and identity(before) == identity(os.fstat(fd))
                and identity(before) == identity(path.lstat()),
                "FAULT_RECOVERY_FILE_DRIFT",
            )
            return raw
        finally:
            os.close(fd)

    def launch(self, *args, missing=False):
        if args[0] == "bootstrap":
            from app.runtime_logging import ensure_runtime_log_directory

            ensure_runtime_log_directory(self.home)
        result = subprocess.run(
            ["/bin/launchctl", *args], capture_output=True, timeout=15
        )
        require(
            result.returncode == 0 or missing and result.returncode == 113,
            "FAULT_RECOVERY_LAUNCHD_UNKNOWN",
        )
        return result

    def path(self, binding):
        return self.home / "Library/LaunchAgents" / f"{binding.label}.plist"

    def loaded(self, binding, *, idle=False, allow_idle=False):
        from app.runtime_identity import read_launchd_service as _read_launchd_service, verify_loaded_service as _verify_loaded_service
        from app.runtime_identity import launchd_arguments as _arguments, launchd_environments as _environments

        output = _read_launchd_service(binding.label, root=Path(binding.root))
        if output is None:
            return None
        working = self.home if binding.service in ("api", "web") else Path(binding.root)
        fields = _verify_loaded_service(
            output,
            root=Path(binding.root),
            commit=binding.commit,
            working_directory=working,
            allow_idle=idle or allow_idle,
            require_idle=idle,
        )
        require(
            _arguments(output) == authorized_program_arguments(binding, self.home)
            and any(
                env.get("GUIYI_RUNTIME_GENERATION") == str(binding.generation)
                and env.get("GUIYI_RUNTIME_TAG") == binding.tag
                for env in _environments(output)
            ),
            "FAULT_RECOVERY_LOADED_IDENTITY_INVALID",
        )
        return fields.get("pid")

    def protected(self, old, *, retired_candidate_plists=None):
        from app.db.session import SessionLocal
        from sqlalchemy import text

        with SessionLocal() as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            schema = (
                session.execute(text("SELECT version_num FROM alembic_version"))
                .scalars()
                .all()
            )
        db = digest({"schema": schema})
        roots = {Path(item.root) for item in old.services.values()}
        files = {}
        for root in roots:
            for name in (
                "after-market-status.json",
                "after-market-history.json",
                "market-runtime-enabled",
                "weekly-audit-enabled",
            ):
                path = root / ".run" / name
                if path.exists():
                    files[str(path)] = sha256(self.bytes(path)).hexdigest()
        # Prior failures/unknown attempts remain byte-for-byte protected.
        for pattern in (
            "*generation*.json",
            "*deployment*.json",
            "*scheduled-update.json",
        ):
            for path in self.directory.glob(pattern):
                files[str(path)] = sha256(self.bytes(path)).hexdigest()
        for name, snapshot in (retired_candidate_plists or {}).items():
            item = old.services[name]
            require(
                item.launchd_label is not None
                and not os.path.lexists(self.path(item))
                and self.definition_absent(item),
                "FAULT_RECOVERY_RETIRED_CANDIDATE_PRESENT",
            )
            raw = bytes.fromhex(snapshot["plist_hex"])
            require(sha256(raw).hexdigest() == snapshot["sha256"],
                    "FAULT_RECOVERY_RETIRED_CANDIDATE_INVALID")
            self.verify_plist(item, plistlib.loads(raw))
        files[str(self.directory / "project.env")] = sha256(
            self.bytes(self.directory / "project.env")
        ).hexdigest()
        return {"db_schema_sha256": db, "files": files}

    def installed(self, reg):
        result = {}
        for name, binding in reg.services.items():
            raw = self.bytes(self.path(binding))
            payload = plistlib.loads(raw)
            self.verify_plist(binding, payload)
            pid = self.loaded(binding, idle=name in CALENDARS, allow_idle=True)
            result[name] = {
                "plist_hex": raw.hex(),
                "sha256": sha256(raw).hexdigest(),
                "loaded_pid": pid,
            }
        result["launcher_sha256"] = sha256(
            self.bytes(self.directory / "run-local-service.sh")
        ).hexdigest()
        return result

    def verify_plist(self, binding, payload):
        env = payload.get("EnvironmentVariables", {})
        require(
            not set(env)
            - {
                "PATH",
                "GUIYI_PROJECT_ROOT",
                "GUIYI_RUNTIME_COMMIT",
                "GUIYI_RUNTIME_TAG",
                "GUIYI_RUNTIME_GENERATION",
                "GUIYI_RUNTIME_HANDOVER_ENABLED",
                "GUIYI_OBSERVATION_STREAM_ENABLED",
                "GUIYI_RUNTIME_ENV",
            },
            "FAULT_RECOVERY_PLIST_PRIVATE_CONFIG_FORBIDDEN",
        )
        require(
            payload.get("Label") == binding.label
            and tuple(payload.get("ProgramArguments", ()))
            == authorized_program_arguments(binding, self.home)
            and payload.get("WorkingDirectory")
            == (str(self.home) if binding.service in ("api", "web") else binding.root)
            and all(
                env.get(key) == value
                for key, value in {
                    "GUIYI_PROJECT_ROOT": binding.root,
                    "GUIYI_RUNTIME_COMMIT": binding.commit,
                    "GUIYI_RUNTIME_TAG": binding.tag,
                    "GUIYI_RUNTIME_GENERATION": str(binding.generation),
                    "GUIYI_RUNTIME_HANDOVER_ENABLED": "1",
                    "GUIYI_OBSERVATION_STREAM_ENABLED": "1",
                }.items()
            )
            and env.get("GUIYI_RUNTIME_ENV") in (
                None, str(self.directory / "market-tick.env"), str(self.directory / "market-minute.env"),
            ),
            "FAULT_RECOVERY_PLIST_IDENTITY_INVALID",
        )
        if binding.service in CALENDARS:
            require(
                payload.get("RunAtLoad") is False
                and payload.get("KeepAlive") is False
                and bool(payload.get("StartCalendarInterval")),
                "FAULT_RECOVERY_CALENDAR_INVALID",
            )

    def old_health(self, reg):
        return {
            name: {
                "owner": read_service_state(name),
                "raw_hex": self.bytes(self.directory / f"{name}.owner.json").hex(),
            }
            for name in CONTINUOUS
        }

    def assert_installed(self, reg, preimage):
        for name, binding in reg.services.items():
            require(
                sha256(self.bytes(self.path(binding))).hexdigest()
                == preimage[name]["sha256"],
                "FAULT_RECOVERY_PLIST_DRIFT",
            )
        require(
            sha256(self.bytes(self.directory / "run-local-service.sh")).hexdigest()
            == preimage["launcher_sha256"],
            "FAULT_RECOVERY_LAUNCHER_DRIFT",
        )

    def request_drain(self, name, generation):
        return request_drain(name, generation=generation)

    def assert_parked(self, old, effects):
        for name in CONTINUOUS:
            binding = old.services[name]
            state, control = (
                read_service_state(name),
                _read(self.directory / f"{name}.handover.json"),
            )
            request = effects["drain:" + name]
            require(
                state
                and state.get("phase") == "parked"
                and state.get("ready") is False
                and state.get("generation") == 16
                and control
                and control.get("phase") == "drain"
                and control.get("generation") == 16
                and control.get("request_id") == request
                and str(state.get("pid")) == str(self.loaded(binding)),
                "FAULT_RECOVERY_OLD_PARK_UNPROVEN",
            )

    def await_parked(self, old, effects, *, seconds):
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            try:
                self.assert_parked(old, effects)
                require(
                    all(owner_lock_available(name) for name in CONTINUOUS),
                    "FAULT_RECOVERY_OWNER_BUSY",
                )
                from app.redis_connections import get_redis_connection

                redis = get_redis_connection()
                try:
                    raw = redis.get("live:feed:heartbeat")
                    require(raw is not None, "FAULT_RECOVERY_FEED_CLOSE_MISSING")
                    feed = json.loads(raw)
                finally:
                    redis.close()
                return {
                    "owners": {name: read_service_state(name) for name in CONTINUOUS},
                    "feed_close": feed,
                    "at": datetime.now(UTC).isoformat(),
                }
            except FaultRecoveryError:
                sleep(0.1)
        raise FaultRecoveryError("FAULT_RECOVERY_OLD_PARK_TIMEOUT")

    def verify_feed_closed(self, binding, proof):
        value = proof["feed_close"]
        at = datetime.fromisoformat(value["generated_at"])
        require(
            at.tzinfo
            and 0 <= (datetime.now(UTC) - at).total_seconds() <= 30
            and value.get("runtime_generation") == 16
            and value.get("runtime_commit") == binding.commit
            and value.get("runtime_root") == binding.root
            and value.get("runtime_tag") == binding.tag
            and value.get("input_pending_count") == 0
            and value.get("subscribed_count") == 0
            and value.get("input_failure") is None,
            "FAULT_RECOVERY_FEED_CLOSE_UNPROVEN",
        )

    @contextmanager
    def owner_guards(self, old, *, create_missing=False):
        from app.runtime_cohort import OPTIONAL_CONTINUOUS, continuous_services

        descriptors = []
        names = continuous_services(old)
        if create_missing:
            names += tuple(sorted((old.services.keys() & OPTIONAL_CONTINUOUS) - set(names)))
        try:
            for name in names:
                path = self.directory / f"{name}.owner.lock"
                flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
                fd = os.open(path, flags | (os.O_CREAT if create_missing else 0), 0o600)
                descriptors.append(fd)
                info = os.fstat(fd)
                require(
                    stat.S_ISREG(info.st_mode)
                    and info.st_uid == os.getuid()
                    and info.st_nlink == 1
                    and not info.st_mode & 0o077,
                    "FAULT_RECOVERY_LOCK_INVALID",
                )
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            for fd in reversed(descriptors):
                os.close(fd)

    def after_market_guard(self):
        from app.market_data.live_recovery_guard import after_market_recovery_guard

        return after_market_recovery_guard(wait=False)

    @contextmanager
    def maintenance_guard(self):
        from app.db.session import SessionLocal
        from app.market_data.catalog import MarketCatalog
        from app.market_data.composition import canonical_root

        with SessionLocal() as session:
            lease = MarketCatalog(session, canonical_root()).acquire_maintenance_lock()
            require(lease is not None, "SOURCE_BUSY")
            try:
                yield
            finally:
                lease.release()

    def assert_idle_or_parked(self, binding, effects):
        if binding.service in CALENDARS:
            from app.runtime_scheduled import ScheduledBackend

            require(ScheduledBackend().idle(binding), "FAULT_RECOVERY_CALENDAR_BUSY")
        else:
            require(
                read_service_state(binding.service).get("phase") == "parked",
                "FAULT_RECOVERY_OLD_PARK_UNPROVEN",
            )

    def stop(self, binding):
        target = f"gui/{os.getuid()}/{binding.label}"
        self.launch("disable", target)
        if (
            self.loaded(binding, idle=binding.service in CALENDARS) is not None
            or binding.service in CALENDARS
        ):
            self.launch("bootout", target, missing=True)
        require(self.definition_absent(binding), "FAULT_RECOVERY_LABEL_STILL_LOADED")
        return {"label": binding.label, "absent": True}

    def assert_old_pids_exited(self, proof):
        deadline = monotonic() + 10
        while monotonic() < deadline:
            remaining = []
            for state in proof["owners"].values():
                try:
                    os.kill(int(state["pid"]), 0)
                    remaining.append(state["pid"])
                except ProcessLookupError:
                    continue
            if not remaining:
                return
            sleep(0.1)
        raise FaultRecoveryError("FAULT_RECOVERY_OLD_PID_EXIT_UNPROVEN")

    def retain_history(self, old, new, plan):
        from app.market_data.after_market_history import make_history, publish_history
        from app.market_data.operational_universe import load_operational_products

        source = (
            Path(old.services["after-market"].root) / ".run/after-market-status.json"
        )
        raw = self.bytes(source)
        require(
            sha256(raw).hexdigest() == plan["protected"]["files"][str(source)],
            "FAULT_RECOVERY_HISTORY_DRIFT",
        )
        history = make_history(
            raw,
            commit=old.services["after-market"].commit,
            products=load_operational_products(),
            now=datetime.now(UTC),
        )
        target = (
            Path(new.services["after-market"].root) / ".run/after-market-history.json"
        )
        require(not target.exists(), "FAULT_RECOVERY_HISTORY_TARGET_EXISTS")
        publish_history(target, history)
        require(
            not (target.parent / "after-market-status.json").exists(),
            "FAULT_RECOVERY_NATURAL_STATUS_FORGED",
        )
        return {
            "retained_sha256": sha256(self.bytes(target)).hexdigest(),
            "source_commit": history["source_commit"],
        }

    def install(self, old, new, plan):
        from app.runtime_logging import bind_launchd_log_paths

        payload = plistlib.loads(
            bytes.fromhex(plan["installed"][old.service]["plist_hex"])
        )
        env = dict(payload["EnvironmentVariables"])
        env.update(
            GUIYI_PROJECT_ROOT=new.root,
            GUIYI_RUNTIME_TAG=new.tag,
            GUIYI_RUNTIME_COMMIT=new.commit,
            GUIYI_RUNTIME_GENERATION="17",
            GUIYI_RUNTIME_HANDOVER_ENABLED="1",
            GUIYI_OBSERVATION_STREAM_ENABLED="1",
        )
        payload.update(
            EnvironmentVariables=env,
            WorkingDirectory=str(self.home)
            if new.service in ("api", "web")
            else new.root,
            ProgramArguments=list(authorized_program_arguments(new, self.home)),
            Disabled=False,
        )
        if new.service in CALENDARS:
            payload.update(RunAtLoad=False, KeepAlive=False)
        bind_launchd_log_paths(payload, new.service, self.home)
        self.verify_plist(new, payload)
        # Atomic plist replacement with fsync, same owner-private directory.
        raw = plistlib.dumps(payload)
        path = self.path(new)
        require(not path.is_symlink(), "FAULT_RECOVERY_PLIST_UNSAFE")
        import tempfile

        fd, temp = tempfile.mkstemp(prefix=".gen17-plist-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(raw)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        markers = {
            "live": "market-runtime-enabled",
            "weekly-audit": "weekly-audit-enabled",
        }
        if new.service in markers:
            source = Path(old.root) / ".run" / markers[new.service]
            require(self.bytes(source) == b"enabled\n", "FAULT_RECOVERY_MARKER_DRIFT")
            target = Path(new.root) / ".run" / markers[new.service]
            self.install_marker(target)
        return {"plist_sha256": sha256(raw).hexdigest()}

    def install_marker(self, path):
        require(not path.exists(), "FAULT_RECOVERY_MARKER_TARGET_EXISTS")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(b"enabled\n")
            file.flush()
            os.fsync(file.fileno())
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def install_launcher(self, new, plan):
        raw = self.bytes(
            Path(new.services["api"].root)
            / "scripts/ops/macos/runtime-service-dispatch.sh"
        )
        path = self.directory / "run-local-service.sh"
        require(
            sha256(self.bytes(path)).hexdigest()
            == plan["installed"]["launcher_sha256"],
            "FAULT_RECOVERY_LAUNCHER_DRIFT",
        )
        # Reuse the existing launcher only when byte-identical; replacing it is
        # a separately reviewed effect, and is unnecessary for this exact patch.
        require(self.bytes(path) == raw, "FAULT_RECOVERY_LAUNCHER_CHANGE_UNSUPPORTED")
        return {"sha256": sha256(raw).hexdigest(), "unchanged": True}

    def commit_bindings(self, new, old_hash):
        return write_bindings(new, expected_sha256=old_hash)

    def assert_new_installed(self, new):
        for binding in new.services.values():
            self.verify_plist(binding, plistlib.loads(self.bytes(self.path(binding))))

    def definition_absent(self, binding):
        from app.runtime_identity import read_launchd_service as _read_launchd_service

        return _read_launchd_service(binding.label, root=Path(binding.root)) is None

    def start(self, binding):
        require(self.definition_absent(binding), "FAULT_RECOVERY_START_LABEL_PRESENT")
        self.launch("enable", f"gui/{os.getuid()}/{binding.label}")
        self.launch("bootstrap", f"gui/{os.getuid()}", str(self.path(binding)))
        return {"label": binding.label, "bootstrapped": True}

    def verify_calendar(self, binding):
        from app.runtime_scheduled import ScheduledBackend
        from app.runtime_identity import read_launchd_service as _read_launchd_service

        require(
            _read_launchd_service(binding.label, root=Path(binding.root)) is not None
            and ScheduledBackend().idle(binding),
            "FAULT_RECOVERY_CALENDAR_IDLE_UNPROVEN",
        )
        self.verify_plist(binding, plistlib.loads(self.bytes(self.path(binding))))

    def start_calendar(self, binding):
        from app.runtime_bootstrap import BootstrapBackend

        payload = plistlib.loads(self.bytes(self.path(binding)))
        BootstrapBackend()._assert_recovery_calendar_safe(payload)
        return self.start(binding)

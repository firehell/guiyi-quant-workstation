"""macOS stopped-world transition from the retired Tick source to formal minute Redis."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timedelta
import fcntl
from hashlib import sha256
from ipaddress import ip_address
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
from time import monotonic, sleep

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_release_identity import MARKET_VERSION_PATH, declared_market_release_tag
from app.market_data.aggregation import expected_intraday_ends
from app.market_data.catalog import MarketCatalog
from app.market_data.day_preparation import DayMetadataPreparation, metadata_preparation_binding
from app.market_data.market_archive import current_retained_receipt, reference_catalog_revision
from app.market_data.market_data_service import MarketDataService
from app.market_data.market_foundation_scope import (
    formal_minute_fingerprint, require_formal_minute_binding, verify_formal_minute_preopen,
)
from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
from app.market_data.observation_stream import ObservationStream
from app.market_data.operational_universe import load_active_products, load_operational_products
from app.market_data.product_retirement import (
    MARKET_FOUNDATION_RETIRED_PRODUCTS, predecessor_44_market_scope, predecessor_51_market_scope, predecessor_59_market_scope,
)
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import private_dependency_settings, read_only_dependency_environment
from app.reference_trading.recovery_campaign import digest
from app.runtime_bindings import authorized_program_arguments
from app.runtime_cohort import continuous_services, market_source_recovery_direction, registry, require, validate
from app.runtime_cohort_errors import CohortError
from app.runtime_cohort_host import CohortHost
from app.runtime_deployment import owner_process_matches
from app.runtime_handover import _read, _write, deployment_lock, owner_lock_available, read_service_state
from app.runtime_identity import (
    SUBING_PAPER_LABEL, RuntimeIdentityError, command_result, launchd_arguments,
    launchd_environments, read_command, read_launchd_service, safe_directory, verify_loaded_service,
)
from app.runtime_market_account_readback import tq_watermark
from app.runtime_market_inactive_accounts import inactive_owner, offline_subing, retired_tq
from app.runtime_market_macos import _TQ_LABEL, _paper, _paper_identity, _private, _tq
from app.runtime_market_source_handover import (
    old_observation_snapshot,
    read_first_completed_minutes,
    preserve_stopped_observations,
    read_staged_observations,
    redis_instance,
    stage_new_observations,
    verify_preserved_observations,
)
from guiyi_quant.subing_one_lot import EXPANDED_PORTFOLIO_PRODUCTS
from guiyi_quant.trading_universe import TRADING_PRODUCTS


_REDIS_SETTING = re.compile(rb"^\s*(?:export )?REDIS_URL=")
_MARKET_SOURCE_MARKER = b"# guiyi-market-source:"
_TICK_MARKER = b"# guiyi-market-source: rqdata_tick"
_MINUTE_MARKER = b"# guiyi-market-source: rqdata_minute"
_SOURCE_OWNERS = ("market-feed", "live", "after-market")
_CONTROLLER_DEPENDENCIES = (
    "DATABASE_URL", "GUIYI_CANONICAL_DATA_ROOT", "GUIYI_LIVE_RECOVERY_ENABLED",
    "POSTGRES_PASSWORD", "REDIS_PASSWORD", "REDIS_URL",
)
_RETIRED_TICK_GENERATION = "rqdata-tick:"
_ACCOUNTS = {"tqkq": (_TQ_LABEL, "tqkq-simulation"), "subing": (SUBING_PAPER_LABEL, "subing-paper")}


def _observation_catalog(settings):
    return {
        "database": make_url(normalize_database_url(settings["DATABASE_URL"])),
        "canonical": Path(settings["GUIYI_CANONICAL_DATA_ROOT"]),
    }


def _candidate_market_component(candidate: Path) -> tuple[str, str]:
    git = ["/usr/bin/git", "-c", "core.fsmonitor=false"]
    code = "MARKET_SOURCE_COMPONENT_TAG_UNPROVEN"
    try:
        source = read_command([*git, "show", f"HEAD:{MARKET_VERSION_PATH}"], root=candidate)
        tag = declared_market_release_tag(source)
        require(tag is not None, code)
        ref = f"refs/tags/{tag}"
        require(read_command([*git, "cat-file", "-t", ref], root=candidate) == "tag", code)
        commit = read_command([*git, "rev-parse", "--verify", f"{ref}^{{commit}}"], root=candidate)
        require(re.fullmatch(r"[a-f0-9]{40}", commit) is not None, code)
        declared = read_command([*git, "show", f"{commit}:{MARKET_VERSION_PATH}"], root=candidate)
        require(declared_market_release_tag(declared) == tag, code)
        read_command([*git, "merge-base", "--is-ancestor", commit, "HEAD"], root=candidate)
    except RuntimeIdentityError:
        raise CohortError(code) from None
    return tag, commit


def _bound_operational_products(bindings):
    scopes = []
    for name in ("market-feed", "live"):
        binding = bindings.services[name]
        require(re.fullmatch(r"[a-f0-9]{40}", binding.commit) is not None, "COHORT_SCOPE_INVALID")
        raw = read_command(
            ["/usr/bin/git", "-c", "core.fsmonitor=false", "show",
             f"{binding.commit}:data/universe/operational_products.txt"],
            root=Path(binding.root),
        )
        products = tuple(raw.splitlines())
        require(products and len(set(products)) == len(products)
                and all(re.fullmatch(r"[a-z]{1,8}", product) for product in products),
                "COHORT_SCOPE_INVALID")
        scopes.append(products)
    require(scopes[0] == scopes[1], "COHORT_SCOPE_INVALID")
    return scopes[0]


@contextmanager
def _redis(url):
    with Redis.from_url(url, socket_connect_timeout=3, socket_timeout=5,
                        retry=Retry(NoBackoff(), 0)) as client:
        yield client


def _private_configuration(path):
    content = _private(path)
    settings, identity = private_dependency_settings(path)
    require(sha256(content).hexdigest() == identity["config_sha256"], "MARKET_SOURCE_CONFIG_DRIFT")
    return content, read_only_dependency_environment(settings)


def _source_markers(raw):
    return tuple(line for line in raw.splitlines() if line.lstrip().startswith(_MARKET_SOURCE_MARKER))


def _unchanged_settings(raw):
    return [line for line in raw.splitlines()
            if not _REDIS_SETTING.match(line) and line not in {_MINUTE_MARKER, _TICK_MARKER}]


def _market_config_pair(old_path, target_path):
    old, old_settings = _private_configuration(old_path)
    target, target_settings = _private_configuration(target_path)
    require(
        _unchanged_settings(old) == _unchanged_settings(target)
        and b"\r" not in target and b"\0" not in target and target.endswith(b"\n")
        and _source_markers(old) == (_TICK_MARKER,)
        and _source_markers(target) == (_MINUTE_MARKER,)
        and all(settings.get("REDIS_URL") for settings in (old_settings, target_settings))
        and old_settings["REDIS_URL"] != target_settings["REDIS_URL"],
        "MARKET_SOURCE_CONFIG_TRANSITION_INVALID",
    )
    return old, old_settings, target, target_settings


def _connects_to(client, pid):
    """Match the owner's OS socket to the verified local Redis endpoint."""
    entries = command_result(
        ["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:ESTABLISHED", "-Fn"],
        root=Path("/"),
    )
    if entries.returncode == 1 and not entries.stdout:
        return False
    require(entries.returncode == 0, "MARKET_SOURCE_TQ_SOCKET_UNPROVEN")
    settings = client.connection_pool.connection_kwargs
    host, port = settings.get("host"), settings.get("port")
    hosts = {"127.0.0.1", "::1"} if host == "localhost" else {host}
    require(hosts <= {"127.0.0.1", "::1"} and settings.get("db", 0) == 0,
            "MARKET_SOURCE_TQ_REDIS_ENDPOINT_UNPROVEN")
    connections = {tuple(map(_socket_address, line[1:].split("->", 1))) for line in entries.stdout.splitlines()
                   if line.startswith("n") and "->" in line}
    destinations = {(address, port) for address in hosts}
    connections = {pair for pair in connections if pair[1] in destinations}
    if not connections:
        return False
    clients = client.client_list()
    # Unmapped port forwards cannot associate a Redis subscriber with this PID.
    return any((_socket_address(row["addr"]), _socket_address(row["laddr"])) in connections
               and int(row["db"]) == 0 and int(row["sub"]) == len(TRADING_PRODUCTS) for row in clients)


def _target_sessions_digest(sessions):
    return digest({
        product: (contract, [(window.start, window.end) for window in windows])
        for product, (contract, windows) in sessions.items()
    })


def _socket_address(raw):
    host, sep, port = raw.rpartition(":")
    if not sep or not port.isdecimal():
        return None
    try:
        address = ip_address(host.strip("[]"))
    except ValueError:
        return None
    return (str(getattr(address, "ipv4_mapped", None) or address), int(port))


def _tq_market_pid(pid):
    result = command_result(["/usr/bin/pgrep", "-P", str(pid), "-f", "app.tq_simulation_market"], root=Path("/"))
    children = result.stdout.strip()
    if result.returncode == 1 and not children:
        raise CohortError("MARKET_SOURCE_TQ_HELPER_STARTING")
    require(result.returncode == 0, "MARKET_SOURCE_TQ_HELPER_UNPROVEN")
    require(re.fullmatch(r"[1-9][0-9]*", children), "MARKET_SOURCE_TQ_HELPER_UNPROVEN")
    command = read_command(["/bin/ps", "-p", children, "-o", "ppid=", "-o", "command="], root=Path("/"))
    parent, _, invocation = command.partition(" ")
    require(parent == str(pid) and invocation.endswith(" -m app.tq_simulation_market"),
            "MARKET_SOURCE_TQ_HELPER_UNPROVEN")
    return int(children)


def _pid_has_lock(pid, path):
    handles = command_result(["/usr/sbin/lsof", "-a", "-p", str(pid), "-Fn", str(path)], root=Path("/"))
    return handles.returncode == 0 and "n" + str(path) in handles.stdout.splitlines()


@contextmanager
def _account_lock(path, *, stopped):
    with safe_directory(path.parent) as directory:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077, "MARKET_SOURCE_ACCOUNT_LOCK_INVALID")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            require(not stopped, "MARKET_SOURCE_ACCOUNT_STILL_OWNED")
        else:
            require(stopped, "MARKET_SOURCE_ACCOUNT_OWNER_UNPROVEN")
        yield fd
    finally:
        os.close(fd)


class MarketCohortHost(CohortHost):
    @property
    def project_config(self):
        return self.directory / "project.env"

    @property
    def target_config(self):
        return self.directory / "market-minute.env"

    @property
    def legacy_source_config(self):
        return self.directory / "market-tick.env"

    def _configs(self):
        return _market_config_pair(self.legacy_source_config, self.target_config)

    def _prove_legacy_source_config(self, bindings):
        code = "MARKET_SOURCE_LEGACY_BINDINGS_UNPROVEN"
        require(bindings is not None and set(_SOURCE_OWNERS) <= bindings.services.keys(), code)
        profile = str(self.legacy_source_config)
        try:
            for name in _SOURCE_OWNERS:
                binding = bindings.services[name]
                require(binding.enabled, code)
                payload = plistlib.loads(self.bytes(self.path(binding)))
                self.verify_plist(binding, payload)
                require(payload["EnvironmentVariables"].get("GUIYI_RUNTIME_ENV") == profile, code)
                root = Path(binding.root)
                output = read_launchd_service(binding.label, root=root)
                require(output is not None, code)
                idle = name == "after-market"
                verify_loaded_service(output, root=root, commit=binding.commit, allow_idle=idle, require_idle=idle)
                require(launchd_arguments(output) == authorized_program_arguments(binding, self.home), code)
                environments = launchd_environments(output)
                require(
                    [env["GUIYI_RUNTIME_ENV"] for env in environments if "GUIYI_RUNTIME_ENV" in env] == [profile]
                    and any(env.get("GUIYI_RUNTIME_ENV") == profile
                            and env.get("GUIYI_PROJECT_ROOT") == binding.root
                            and env.get("GUIYI_RUNTIME_COMMIT") == binding.commit
                            and env.get("GUIYI_RUNTIME_TAG") == binding.tag
                            and env.get("GUIYI_RUNTIME_GENERATION") == str(binding.generation)
                            for env in environments),
                    code,
                )
        except (OSError, KeyError, ValueError, RuntimeIdentityError, plistlib.InvalidFileException):
            raise CohortError(code) from None
        raw, settings, _, _ = self._configs()
        project, _ = _private_configuration(self.project_config)
        require(_source_markers(project) in ((), (_TICK_MARKER,))
                and _unchanged_settings(project) == _unchanged_settings(raw),
                "MARKET_SOURCE_PROJECT_CONFIG_TRANSITION_INVALID")
        return raw, settings

    @staticmethod
    def _controller_environment(settings, *, source):
        env = {key: settings.get(key) for key in _CONTROLLER_DEPENDENCIES}
        return {**env, "GUIYI_MARKET_SOURCE": source, "GUIYI_RUNTIME_HANDOVER_ENABLED": "1",
                "GUIYI_OBSERVATION_STREAM_ENABLED": "1"}

    @staticmethod
    def _set_controller_environment(env):
        for key, value in env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def configure_controller(self):
        _, settings = self._prove_legacy_source_config(self.bindings())
        self._set_controller_environment(self._controller_environment(settings, source="rqdata_tick"))

    @contextmanager
    def forward_controller(self, settings):
        env = self._controller_environment(settings, source="rqdata_minute")
        original = {key: os.getenv(key) for key in env}
        try:
            self._set_controller_environment(env)
            yield
        finally:
            self._set_controller_environment(original)

    def protected(self, old, **kwargs):
        protected = super().protected(old, **kwargs)
        path = self.legacy_source_config
        if os.path.lexists(path):
            protected["files"][str(path)] = sha256(_private(path)).hexdigest()
        return protected

    def _stopped_config_preimages(self, plan):
        old, _, proposed, settings = self._configs()
        before = _private(self.project_config)
        files = plan["protected"]["files"]
        require(sha256(old).hexdigest() == files.get(str(self.legacy_source_config))
                and sha256(before).hexdigest() == files.get(str(self.project_config))
                and sha256(proposed).hexdigest() == self._target_config_sha,
                "MARKET_SOURCE_CONFIG_DRIFT")
        return before, proposed, settings

    @contextmanager
    def _catalog_session(self, settings):
        url = make_url(normalize_database_url(settings["DATABASE_URL"]))
        canonical = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
        require(url.get_backend_name() == "postgresql" and url.database == "guiyi_quant"
                and canonical.is_dir(), "MARKET_SOURCE_CATALOG_UNPROVEN")
        engine = create_engine(url, connect_args={"connect_timeout": 5})
        try:
            with Session(engine) as session, readonly_transaction(session, timeout_seconds=20):
                yield session, canonical
        finally:
            engine.dispose()

    def _authority(self, settings, old_day, source_products):
        now = self.now()
        products = load_operational_products()
        targets = frozenset(products)
        previous = frozenset(predecessor_51_market_scope(products))
        predecessor = frozenset(predecessor_59_market_scope(products))
        source_scope = frozenset(source_products)
        preparation_files = {
            targets: "market-day-metadata-preparation-minute-43.json",
            frozenset(predecessor_44_market_scope(products)): "market-day-metadata-preparation-minute-44.json",
            previous: "market-day-metadata-preparation-minute-51.json",
            predecessor: "market-day-metadata-preparation-tick-59.json",
            predecessor | MARKET_FOUNDATION_RETIRED_PRODUCTS: "market-day-metadata-preparation.json",
        }
        require(products == load_active_products()
                and len(source_products) == len(source_scope)
                and source_scope in preparation_files
                and tuple(product for product in source_products if product in targets) == products,
                "COHORT_SCOPE_INVALID")
        with self._catalog_session(settings) as (session, canonical):
            resolver = MarketPhaseResolver(session)
            market = MarketDataService(MarketCatalog(session, canonical), CanonicalMonthlyStore(canonical))
            phases, days, subscriptions, windows = {}, set(), {}, {}
            for product in source_products:
                # The old journal and old Feed must still prove the retired cutoff.
                # A retired product has no authority for a successor subscription.
                if product not in targets:
                    last = market._catalog_session_windows(product, old_day)
                    old_owner = market._catalog_dominant_segment_for_day(product, old_day)
                    require(max(w.end for w in last) + timedelta(minutes=2) <= now,
                            "MARKET_SOURCE_SESSION_BOUNDARY_UNPROVEN")
                    phases[product] = {"phase": MarketPhase.CLOSED.value, "trading_day": old_day.isoformat(),
                                       "next_session_start": None}
                    windows[product] = (old_owner.contract, last, None, ())
                    continue
                phase = resolver.resolve(product, now)
                require(phase.phase is MarketPhase.CLOSED and phase.current_session is None
                        and phase.next_session_start is not None
                        and phase.next_session_start > now + timedelta(seconds=660),
                        "MARKET_SOURCE_FULL_CLOSE_REQUIRED")
                require(resolver.completed_observation_trading_day(product, now) == old_day,
                        "MARKET_SOURCE_NEXT_DAY_UNPROVEN")
                phases[product] = {"phase": phase.phase.value,
                                   "trading_day": phase.trading_day.isoformat() if phase.trading_day else None,
                                   "next_session_start": phase.next_session_start.isoformat()}
                last = market.session_windows(symbol=product, trading_day=old_day)
                old_owner = market.dominant_segment_for_day(product, old_day)
                upcoming = resolver.resolve(product, phase.next_session_start)
                target_day = upcoming.trading_day
                require(upcoming.phase is MarketPhase.TRADING and target_day is not None
                        and target_day > old_day and upcoming.current_session is not None
                        and upcoming.current_session.start == phase.next_session_start,
                        "MARKET_SOURCE_NEXT_DAY_UNPROVEN")
                future = market.session_windows(symbol=product, trading_day=target_day)
                require(last and future and max(w.end for w in last) + timedelta(minutes=2) <= now
                        and min(w.start for w in future) == phase.next_session_start,
                        "MARKET_SOURCE_SESSION_BOUNDARY_UNPROVEN")
                new_owner = market.dominant_segment_for_day(product, target_day)
                subscriptions[product] = new_owner.contract
                windows[product] = (old_owner.contract, last, new_owner.contract, future)
                days.add(target_day)
            require(len(days) == 1, "MARKET_SOURCE_NEXT_DAY_UNPROVEN")
            day = days.pop()
            preparation_path = self.directory / preparation_files[source_scope]
            preparation_binding = metadata_preparation_binding(session, canonical, source_products)
            require(all(DayMetadataPreparation.previous_day_status(
                preparation_path, preparation_binding, checked_day,
            ) in {None, "passed"} for checked_day in (old_day, day)), "METADATA_PREPARATION_READBACK_REQUIRED")
            receipt = current_retained_receipt(self.directory / "market-foundation", now=now)
            if receipt is not None:
                require(receipt.trading_day <= old_day
                        and set(receipt.revisions) in (targets, previous, source_scope)
                        and all(reference_catalog_revision(session, p, receipt.trading_day, archive_scope=True)
                                == receipt.revisions[p] for p in products),
                        "MARKET_SOURCE_REFERENCE_RECEIPT_UNQUALIFIED")
            catalog_sha = digest({
                "windows": {p: [before, [(w.start, w.end) for w in last],
                                after, [(w.start, w.end) for w in future]]
                            for p, (before, last, after, future) in windows.items()},
                "receipt": receipt.identity if receipt else None,
            })
        window = {"mode": "closed_idle", "registered_trading_day": old_day.isoformat(),
                  "products": len(source_products), "phases": phases}
        return window, day, subscriptions, windows, catalog_sha, receipt.identity if receipt else None

    def session_proof(self):
        # The controller still holds the old source connection while changing
        # project.env. All successor observations use explicit target clients.
        settings = getattr(self, "_old_settings", None)
        if settings is None:
            _, settings, _, _ = self._configs()
        with _redis(settings["REDIS_URL"]) as old:
            old_day = ObservationStream(old, kind="source").registered_day("live")
        require(isinstance(old_day, date), "MARKET_SOURCE_CUTOFF_UNPROVEN")
        source_products = getattr(self, "_source_products", None)
        if source_products is None:
            source_products = _bound_operational_products(self.bindings())
        return self._authority(settings, old_day, source_products)[0]

    @staticmethod
    def _terminals(windows, products, frequency):
        return {p: (windows[p][0], expected_intraday_ends(windows[p][1], frequency)[-1])
                for p in products}

    @contextmanager
    def market_account_guards(self):
        # Keep detached owners fenced through CAS, startup and failure recovery.
        with ExitStack() as locks:
            self._inactive_account_guards = (locks, {})
            try:
                yield
            finally:
                self._inactive_account_guards = None

    @contextmanager
    def _inactive_lock(self, name, path):
        scope = getattr(self, "_inactive_account_guards", None)
        if scope is None:
            with _account_lock(path, stopped=True):
                yield
            return
        locks, descriptors = scope
        if name not in descriptors:
            descriptors[name] = locks.enter_context(_account_lock(path, stopped=True))
        def verify_lock():
            with safe_directory(path.parent) as directory:
                current = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            held = os.fstat(descriptors[name])
            require((held.st_dev, held.st_ino) == (current.st_dev, current.st_ino)
                    and current.st_nlink == 1 and current.st_uid == os.getuid()
                    and not current.st_mode & 0o077, "MARKET_SOURCE_ACCOUNT_LOCK_INVALID")
        verify_lock()
        try:
            yield
        finally:
            verify_lock()

    def _inactive_account(self, name):
        label, folder = _ACCOUNTS[name]
        base = self.directory / folder
        with self._inactive_lock(name, base / "owner.lock"):
            inactive_owner(self.home, label)
            if name == "tqkq":
                if not hasattr(self, "_inactive_ledger_digests"):
                    self._inactive_ledger_digests = {}
                evidence = retired_tq(base, label, self._inactive_ledger_digests)
            else:
                evidence = offline_subing(base, label)
            inactive_owner(self.home, label)
            return evidence

    def _live_account_names(self):
        return tuple(name for name in _ACCOUNTS if "disposition" not in self._accounts[name])

    def _inactive_accounts_unchanged(self):
        evidence = {}
        for name, before in self._accounts.items():
            if "disposition" in before:
                actual = self._inactive_account(name)
                require(actual == before, "MARKET_SOURCE_INACTIVE_ACCOUNT_DRIFT")
                evidence[name] = actual
        return evidence

    def _account_frontiers(self, old, old_url, day, windows):
        accounts = {}
        stable = {
            "tqkq": ("pid", "helper_pid", "plist_sha256", "config_sha256", "control_sha256",
                     "mode", "root", "commit", "tag", "watermarks"),
            "subing": ("pid", "plist_sha256", "root", "disk_commit", "run_id", "sequence",
                       "tail_hash", "watermarks", "registration_sha256", "database_sha256"),
        }
        sealed = getattr(self, "_accounts", {})
        for name, (label, folder) in _ACCOUNTS.items():
            expected_inactive = (
                "disposition" in sealed[name] if name in sealed
                else getattr(self, "preserve_inactive_accounts", False)
                     or read_launchd_service(label, root=self.home) is None
            )
            if expected_inactive:
                accounts[name] = self._inactive_account(name)
                continue
            require(not getattr(self, "preserve_inactive_accounts", False),
                    "MARKET_SOURCE_EXPECTED_INACTIVE_ACCOUNT_LOADED")
            path = self.directory / folder / "owner.lock"
            with _account_lock(path, stopped=False):
                if name == "tqkq":
                    row = _tq(self.home, self.directory, self._terminals(windows, TRADING_PRODUCTS, "60m"),
                              self.now())
                else:
                    row = _paper(
                        self.home, self.directory, self._terminals(windows, EXPANDED_PORTFOLIO_PRODUCTS, "1m"),
                        day, old_url, [redis_instance(old), ObservationStream(old, kind="completed").tail(day)],
                        generation_prefix=_RETIRED_TICK_GENERATION,
                    )
                require(row.get("status") == "verified", "MARKET_SOURCE_ACCOUNT_WATERMARK_UNPROVEN")
                require(_pid_has_lock(row["pid"], path), "MARKET_SOURCE_ACCOUNT_LOCK_OWNER_UNPROVEN")
                if name == "tqkq":
                    row["helper_pid"] = _tq_market_pid(row["pid"])
                    require(_connects_to(old, row["helper_pid"]), "MARKET_SOURCE_TQ_OLD_REDIS_UNPROVEN")
                accounts[name] = {key: row[key] for key in stable[name]}
        return accounts

    @staticmethod
    def check_controller_catalog(settings):
        from app.db.session import engine
        from app.market_data.composition import canonical_root

        require(engine.url == make_url(normalize_database_url(settings["DATABASE_URL"]))
                and canonical_root() == Path(settings["GUIYI_CANONICAL_DATA_ROOT"]),
                "MARKET_SOURCE_CONTROLLER_CATALOG_UNPROVEN")

    def freeze_market_source_handover(self, old_registry, new_registry, window):
        from app.redis_connections import get_redis_connection

        old_raw, settings = self._prove_legacy_source_config(old_registry)
        old_config, old_settings, target_config, target_settings = self._configs()
        require((old_config, old_settings) == (old_raw, settings), "MARKET_SOURCE_CONFIG_DRIFT")
        self.check_controller_catalog(old_settings)
        candidate = Path(new_registry.services["api"].root)
        source_products = _bound_operational_products(old_registry)
        require(_bound_operational_products(new_registry) == load_operational_products(),
                "COHORT_SCOPE_INVALID")
        component = _candidate_market_component(candidate)
        require(getattr(self, "_market_component", component) == component,
                "MARKET_SOURCE_COMPONENT_TAG_UNPROVEN")
        self._market_component = component
        with (_redis(old_settings["REDIS_URL"]) as old, _redis(target_settings["REDIS_URL"]) as target,
              get_redis_connection() as controller):
            old_id, target_id = redis_instance(old), redis_instance(target)
            require(redis_instance(controller) == old_id and old_id != target_id,
                    "MARKET_SOURCE_CONTROLLER_REDIS_UNPROVEN")
            canonical = Path(target_settings["GUIYI_CANONICAL_DATA_ROOT"])
            database = make_url(normalize_database_url(target_settings["DATABASE_URL"]))
            formal_minute_fingerprint(target, database, canonical)
            require(not target.info("keyspace") and len(target.client_list()) == 1,
                    "MARKET_SOURCE_TARGET_NOT_EMPTY")
            old_day = date.fromisoformat(window["registered_trading_day"])
            current, target_day, _, windows, catalog_sha, _receipt = self._authority(
                old_settings, old_day, source_products,
            )
            require(current == window, "COHORT_SESSION_CHANGED")
            until = monotonic() + 60

            def budget():
                require(monotonic() < until, "MARKET_SOURCE_OLD_SNAPSHOT_TIMEOUT")

            old_journal = old_observation_snapshot(
                old, old_day, check_budget=budget,
                terminals=self._terminals(windows, source_products, "1m"),
                **_observation_catalog(old_settings),
            )
            accounts = self._account_frontiers(old, old_settings["REDIS_URL"], old_day, windows)
        self._old_settings, self._accounts, self._old_journal = old_settings, accounts, old_journal
        self._source_products = source_products
        self._old_windows = windows
        self._old_terminals = self._terminals(windows, source_products, "1m")
        self._target_config_sha = sha256(target_config).hexdigest()
        return {
            "old_instance": old_id, "target_instance": target_id,
            "old_day": old_day.isoformat(), "target_day": target_day.isoformat(), "catalog_sha256": catalog_sha,
            "tqkq_sha256": digest(accounts["tqkq"]), "subing_sha256": digest(accounts["subing"]),
            **({"account_policy": "preserve_inactive"} if getattr(self, "preserve_inactive_accounts", False) else {}),
            "host_sha256": digest({
                "old_config": sha256(old_config).hexdigest(), "target_config": self._target_config_sha,
                "journals": old_journal,
            }),
        }

    def check_market_source_plan(self, plan):
        preserve = plan["market_source_handover"].get("account_policy") == "preserve_inactive"
        require(not getattr(self, "preserve_inactive_accounts", False) or preserve,
                "MARKET_SOURCE_EXPLICIT_INACTIVE_POLICY_REQUIRED")
        self.preserve_inactive_accounts = preserve
        require(
            self.freeze_market_source_handover(registry(plan["old"]), registry(plan["new"]), plan["window"])
            == plan["market_source_handover"],
            "MARKET_SOURCE_PLAN_DRIFT",
        )

    def prewarm(self, plan):
        result = super().prewarm(plan)
        self.check_market_source_plan(plan)
        return result

    @contextmanager
    def guards(self, plan):
        with super().guards(plan), ExitStack() as account_guards:
            self._account_guards = account_guards
            yield

    def _account_root(self, name):
        return Path(self._accounts[name].get("root", self.home))

    def _account_absent(self, name):
        return read_launchd_service(_ACCOUNTS[name][0], root=self._account_root(name)) is None

    @staticmethod
    def _pid_absent(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    def stop_old(self, plan, proof):
        stopped = super().stop_old(plan, proof)
        old_day = date.fromisoformat(plan["market_source_handover"]["old_day"])
        _, _, _, windows, _, _ = self._authority(self._old_settings, old_day, self._source_products)
        with _redis(self._old_settings["REDIS_URL"]) as old:
            accounts = self._account_frontiers(old, self._old_settings["REDIS_URL"], old_day, windows)
        require(accounts == self._accounts, "MARKET_SOURCE_STOP_ACCOUNT_DRIFT")
        self._stopped_accounts = []
        requests = {}
        for name in self._live_account_names():
            label, folder = _ACCOUNTS[name]
            target = f"gui/{os.getuid()}/{label}"
            row = accounts[name]
            requests[name] = {"label": label, "pid": row["pid"], "helper_pid": row.get("helper_pid")}
            _write(self._attempt(plan) / "market-account-stop.json", {
                "plan_sha256": plan["plan_sha256"], "requests": requests,
            })
            self._pending_account_stop = name
            self.launch("disable", target)
            self.launch("bootout", target)
            pids = [row["pid"], *([row["helper_pid"]] if name == "tqkq" else [])]
            deadline = min(self.deadline, monotonic() + 30)
            while monotonic() < deadline:
                if self._account_absent(name) and all(self._pid_absent(pid) for pid in pids):
                    break
                sleep(0.1)
            else:
                require(False, "MARKET_SOURCE_ACCOUNT_STOP_UNPROVEN")
            self._account_guards.enter_context(_account_lock(self.directory / folder / "owner.lock", stopped=True))
            self._stopped_accounts.append(name)
            self._pending_account_stop = None
        self._verify_stopped_accounts(plan, windows)
        return {**stopped, "accounts": accounts}

    def _verify_stopped_accounts(self, plan, windows):
        intent = plan["market_source_handover"]
        old_day = date.fromisoformat(intent["old_day"])
        old_url = self._old_settings["REDIS_URL"]
        self._inactive_accounts_unchanged()
        active = self._live_account_names()
        if "subing" in active:
            with _redis(old_url) as old:
                paper = _paper(
                    self.home, self.directory, self._terminals(windows, EXPANDED_PORTFOLIO_PRODUCTS, "1m"),
                    old_day, old_url, [intent["old_instance"], ObservationStream(old, kind="completed").tail(old_day)],
                    generation_prefix=_RETIRED_TICK_GENERATION, stopped=True,
                )
            previous = self._accounts["subing"]
            require(paper["status"] == "verified" and all(paper[k] == v for k, v in previous.items() if k != "pid"),
                    "MARKET_SOURCE_STOPPED_SUBING_DRIFT")
        if "tqkq" in active:
            account, base = self._check_stopped_account_config("tqkq")
            previous = self._accounts["tqkq"]
            tq = tq_watermark(base / "accounts" / account / "account.sqlite", account,
                              self._terminals(windows, TRADING_PRODUCTS, "60m"), self.now(), stopped=True)
            require(tq["status"] == "verified" and tq["watermarks"] == previous["watermarks"],
                    "MARKET_SOURCE_STOPPED_TQ_WATERMARK_DRIFT")

    def _check_stopped_account_config(self, name):
        previous = self._accounts[name]
        if name == "subing":
            root, _job, commit, run_id, registered, database = _paper_identity(self.home, self.directory, stopped=True)
            require((str(root), commit, run_id, sha256(registered).hexdigest(), sha256(database).hexdigest())
                    == tuple(previous[key] for key in ("root", "disk_commit", "run_id", "registration_sha256", "database_sha256")),
                    "MARKET_SOURCE_STOPPED_SUBING_CONFIG_DRIFT")
            return None
        from guiyi_quant.tq_simulation.worker import verify_config

        base = self.directory / _ACCOUNTS["tqkq"][1]
        raw = _private(base / "config.json")
        config = json.loads(raw)
        require(sha256(raw).hexdigest() == previous["config_sha256"]
                and sha256(_private(base / "control.json")).hexdigest() == previous["control_sha256"]
                and not os.path.lexists(base / "hold.json") and str(verify_config(config)) == previous["root"],
                "MARKET_SOURCE_STOPPED_TQ_CONFIG_DRIFT")
        return config["account_id"], base

    def _before_deadline(self):
        require(monotonic() < self.deadline, "COHORT_DOWNTIME_EXCEEDED")

    def _assert_stopped(self, plan):
        require(all(self.definition_absent(b) for b in registry(plan["old"]).services.values())
                and all(self._account_absent(name) for name in _ACCOUNTS),
                "MARKET_SOURCE_STOP_UNPROVEN")
        self._before_deadline()

    def preserve_market_source(self, plan, proof, attempt):
        self._assert_stopped(plan)
        intent = plan["market_source_handover"]
        with _redis(self._old_settings["REDIS_URL"]) as old:
            retained = preserve_stopped_observations(
                old, date.fromisoformat(intent["old_day"]),
                attempt=attempt, check_budget=self._before_deadline, terminals=self._old_terminals,
                **_observation_catalog(self._old_settings),
            )
        require({k: v for k, v in retained.items() if k != "archive_sha256"} == self._old_journal,
                "MARKET_SOURCE_STOPPED_FRONTIER_DRIFT")
        return retained

    def _target_arguments(self, plan, settings):
        intent = plan["market_source_handover"]
        window, day, subscriptions, _, catalog_sha, _ = self._authority(
            settings, date.fromisoformat(intent["old_day"]), self._source_products,
        )
        require(window == plan["window"] and catalog_sha == intent["catalog_sha256"]
                and day.isoformat() == intent["target_day"], "MARKET_SOURCE_CATALOG_DRIFT")
        return {
            "database": make_url(normalize_database_url(settings["DATABASE_URL"])),
            "canonical": Path(settings["GUIYI_CANONICAL_DATA_ROOT"]), "day": day,
            "subscriptions": subscriptions, "expected_instance": intent["target_instance"],
        }

    def stage_market_source(self, plan, proof, retained):
        self._assert_stopped(plan)
        _, _, target = self._stopped_config_preimages(plan)
        args = self._target_arguments(plan, target)
        sessions = {product: self._old_windows[product][2:] for product in args["subscriptions"]}
        sessions_sha = _target_sessions_digest(sessions)
        with _redis(target["REDIS_URL"]) as redis:
            require(len(redis.client_list()) == 1, "MARKET_SOURCE_TARGET_HAS_CLIENTS")
            binding = stage_new_observations(redis, old_instance=retained["instance"], **args)
        self._staged_arguments = args
        return {"binding": binding, "config_sha256": self._target_config_sha,
                "target_sessions_sha256": sessions_sha}

    def install(self, plan, attempt):
        self._assert_stopped(plan)
        before, target, settings = self._stopped_config_preimages(plan)
        warmup = self._prewarm_staged(plan, settings)
        result = super().install(plan, attempt)
        self._assert_stopped(plan)
        require(self._stopped_config_preimages(plan)[:2] == (before, target),
                "MARKET_SOURCE_CONFIG_DRIFT")
        self._replace_plist(self.project_config, target)
        require(_private(self.project_config) == target, "MARKET_SOURCE_CONFIG_ACTIVATION_UNKNOWN")
        return {**result, "market_config_sha256": self._target_config_sha, "market_warmup": warmup}

    def _prewarm_staged(self, plan, settings):
        candidate = registry(plan["new"]).services["market-feed"]
        staged = _read(self._attempt(plan) / "state.json")["effects"]["market_source_stage"]
        return self._prove_staged_warmup(candidate, settings, staged["binding"])

    def _prove_staged_warmup(self, candidate, settings, binding, *, direct=False, active_day=None):
        root = Path(candidate.root)
        service = "market-direct-staged" if direct else "market-source-staged"
        args = [service]
        if active_day is not None:
            require(direct, "MARKET_SOURCE_STAGED_WARMUP_UNPROVEN")
            args.extend(("--active-trading-day", active_day.isoformat()))
        from app.runtime_market_environment import MARKET_CORE_PACKAGE, service_python_command, uses_market_environment

        if direct:
            from app.compute_runtime.artifact import locked_core

            _, core_package = locked_core(root / "services/quant-api/quant-core-release.toml")
            command = [str(root / "services/quant-api/.venv/bin/python"), "-m", "app.runtime_cohort", "warmup", *args]
        else:
            core_package = root / MARKET_CORE_PACKAGE if uses_market_environment(root, "market-feed") else None
            command = service_python_command(root, "market-feed", "app.runtime_cohort", "warmup", *args)
        env = {**os.environ, **settings, "GUIYI_MARKET_SOURCE": "rqdata_minute",
               "GUIYI_PROJECT_ROOT": candidate.root, "GUIYI_RUNTIME_COMMIT": candidate.commit,
               "GUIYI_RUNTIME_TAG": candidate.tag, "GUIYI_RUNTIME_GENERATION": str(candidate.generation),
               "GUIYI_OBSERVATION_STREAM_ENABLED": "1", "GUIYI_RUNTIME_HANDOVER_ENABLED": "1",
               "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run(
            command,
            cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, check=False, timeout=min(60, max(1, self.deadline - monotonic())),
        )
        proof = json.loads(result.stdout.strip().splitlines()[-1])
        require(result.returncode == 0 and proof.get("status") == "ready"
                and proof.get("service") == service
                and self._candidate_sources(proof, root, candidate.tag, core_package=core_package)
                and proof.get("proof", {}).get("receipt_only") is True
                and (active_day is None or proof["proof"].get("active_day") == active_day.isoformat())
                and proof["proof"].get("binding") == binding, "MARKET_SOURCE_STAGED_WARMUP_UNPROVEN")
        return proof["proof"]

    def check_staged_market_source(self, plan, proof, retained, staged):
        self.check_commit(plan)
        self._assert_stopped(plan)
        active, target = _private_configuration(self.project_config)
        require(sha256(active).hexdigest() == staged["config_sha256"] and active == _private(self.target_config),
                "MARKET_SOURCE_CONFIG_DRIFT")
        self.assert_protected(plan)
        self._verify_stopped_namespaces(plan, retained, staged, target)
        candidate = Path(registry(plan["new"]).services["api"].root)
        require(_candidate_market_component(candidate) == self._market_component,
                "MARKET_SOURCE_COMPONENT_TAG_UNPROVEN")
        self._inactive_accounts_unchanged()

    def commit(self, plan):
        from app.runtime_bindings import write_bindings

        self._assert_stopped(plan)
        self._active_target(plan)
        for name, before in self._accounts.items():
            if "disposition" in before:
                label, folder = _ACCOUNTS[name]
                with self._inactive_lock(name, self.directory / folder / "owner.lock"):
                    inactive_owner(self.home, label)
        self._before_deadline()
        return write_bindings(registry(plan["new"]), expected_sha256=plan["registry_sha256"])

    def _verify_stopped_namespaces(self, plan, retained, staged, target, *, restore_budget=None):
        if restore_budget is None:
            args = self._target_arguments(plan, target)
            check_budget = self._before_deadline
        else:
            args = self._staged_arguments
            def check_budget():
                require(monotonic() < restore_budget, "MARKET_SOURCE_RESTORE_BUDGET_EXCEEDED")
        intent = plan["market_source_handover"]
        verify_preserved_observations(self._attempt(plan), retained["archive_sha256"],
                                      check_budget=check_budget)
        with (_redis(self._old_settings["REDIS_URL"]) as old, _redis(target["REDIS_URL"]) as redis):
            legacy = old_observation_snapshot(
                old, date.fromisoformat(intent["old_day"]),
                check_budget=check_budget, terminals=self._old_terminals,
                **_observation_catalog(self._old_settings),
            )
            require(legacy == {k: v for k, v in retained.items() if k != "archive_sha256"},
                    "MARKET_SOURCE_STOPPED_FRONTIER_DRIFT")
            require(read_staged_observations(redis, **args) == staged["binding"],
                    "MARKET_SOURCE_STAGED_BASELINE_UNPROVEN")

    def verify_market_source_restore(self, plan, effects):
        self._inactive_accounts_unchanged()
        require(getattr(self, "_pending_account_stop", None) is None, "MARKET_SOURCE_ACCOUNT_STOP_UNKNOWN")
        for name in getattr(self, "_stopped_accounts", ()):
            require(self._account_absent(name), "MARKET_SOURCE_ACCOUNT_STOP_UNKNOWN")
            _, folder = _ACCOUNTS[name]
            with _account_lock(self.directory / folder / "owner.lock", stopped=True):
                pass
        staged = effects.get("market_source_stage")
        active = _private(self.project_config)
        files = plan["protected"]["files"]
        legacy_path = str(self.legacy_source_config)
        if legacy_path in files:
            require(sha256(_private(self.legacy_source_config)).hexdigest() == files[legacy_path],
                    "MARKET_SOURCE_CONFIG_DRIFT")
        old_sha = files[str(self.project_config)]
        if staged is not None:
            _, target = _private_configuration(self.target_config)
            require(sha256(_private(self.target_config)).hexdigest() == staged["config_sha256"],
                    "MARKET_SOURCE_CONFIG_DRIFT")
            self._verify_stopped_namespaces(plan, effects["market_source_preserve"], staged, target,
                                            restore_budget=monotonic() + 60)
        if sha256(active).hexdigest() != old_sha:
            require(staged is not None and sha256(active).hexdigest() == staged["config_sha256"],
                    "MARKET_SOURCE_CONFIG_RESTORE_UNPROVEN")
            previous, _ = self.retained_project_config(plan)
            self._replace_plist(self.project_config, previous)
            require(_private(self.project_config) == previous, "MARKET_SOURCE_CONFIG_RESTORE_UNKNOWN")

    def _start_accounts(self, names, *, track_successor=False):
        if track_successor:
            self._successor_start_requests = []
        for name in names:
            label, _ = _ACCOUNTS[name]
            require(self._account_absent(name), "MARKET_SOURCE_ACCOUNT_ALREADY_LOADED")
            path = self.home / "Library/LaunchAgents" / (label + ".plist")
            require(sha256(self.bytes(path)).hexdigest() == self._accounts[name]["plist_sha256"],
                    "MARKET_SOURCE_ACCOUNT_PLIST_DRIFT")
            self._check_stopped_account_config(name)
            if track_successor:
                self._successor_start_requests.append(name)
            self.launch("enable", f"gui/{os.getuid()}/{label}")
            self.launch("bootstrap", f"gui/{os.getuid()}", str(path))

    def restore_old(self, plan):
        super().restore_old(plan)
        stopped = getattr(self, "_stopped_accounts", ())
        self._start_accounts(stopped)
        if stopped:
            deadline = monotonic() + 60
            day = date.fromisoformat(plan["market_source_handover"]["old_day"])
            old_url = self._old_settings["REDIS_URL"]
            while monotonic() < deadline:
                try:
                    with _redis(old_url) as old:
                        restored = self._account_frontiers(old, old_url, day, self._old_windows)
                except CohortError as exc:
                    if not _account_starting(exc):
                        raise
                else:
                    require(all(restored[name] == before or name in stopped and all(
                        restored[name][key] == value for key, value in before.items() if key not in {"pid", "helper_pid"}
                    ) for name, before in self._accounts.items()), "MARKET_SOURCE_OLD_ACCOUNT_RESTORE_DRIFT")
                    return
                sleep(0.5)
            require(False, "MARKET_SOURCE_OLD_ACCOUNT_RESTORE_UNPROVEN")

    def assert_protected(self, plan):
        self._inactive_accounts_unchanged()
        require(_source_markers(_private(self.project_config)) == (_MINUTE_MARKER,), "MARKET_SOURCE_CONFIG_DRIFT")
        current = self.protected(registry(plan["old"]))
        expected = plan["protected"]
        path = str(self.legacy_source_config)
        if path not in expected["files"]:
            current["files"].pop(path, None)  # Historical inline Tick profile.
        require(current == {**expected, "files": {**expected["files"],
                str(self.project_config): self._target_config_sha}}, "COHORT_PROTECTED_FACT_DRIFT")

    def _attempt(self, plan):
        return self.directory / "cohort-attempts" / plan["plan_sha256"]

    def _retained_config(self, plan, path):
        originals = self._attempt(plan) / "originals"
        index = json.loads(_private(originals / "index.json"))
        rows = [row for row in index["files"] if row["source"] == str(path)]
        require(len(rows) == 1 and re.fullmatch(r"[0-9]{3}\.bin", rows[0].get("file", "")),
                "MARKET_SOURCE_CONFIG_PREIMAGE_UNPROVEN")
        raw, settings = _private_configuration(originals / rows[0]["file"])
        require(sha256(raw).hexdigest() == plan["protected"]["files"].get(str(path)),
                "MARKET_SOURCE_CONFIG_PREIMAGE_UNPROVEN")
        return raw, settings

    def retained_project_config(self, plan):
        return self._retained_config(plan, self.project_config)

    def retained_market_source_config(self, plan):
        path = self.legacy_source_config
        if str(path) not in plan["protected"]["files"]:
            path = self.project_config  # Historical inline Tick profile.
        raw, settings = self._retained_config(plan, path)
        require(_source_markers(raw) == (_TICK_MARKER,), "MARKET_SOURCE_CONFIG_PREIMAGE_UNPROVEN")
        return raw, settings

    def _active_target(self, plan):
        raw, settings = _private_configuration(self.project_config)
        require(sha256(raw).hexdigest() == self._target_config_sha
                and _MINUTE_MARKER in raw.splitlines(), "MARKET_SOURCE_CONFIG_DRIFT")
        return settings

    def _ready_on_target(self, plan, settings, args, *, feed):
        new = registry(plan["new"])
        intent = plan["market_source_handover"]
        with _redis(settings["REDIS_URL"]) as target:
            require(redis_instance(target) == intent["target_instance"], "MARKET_SOURCE_INSTANCE_DRIFT")
            binding = require_formal_minute_binding(target, args["database"], args["canonical"])
            day = args["day"]
            require(verify_formal_minute_preopen(target, binding, day=day, prior_day=date.fromisoformat(intent["old_day"]),
                                               subscriptions=args["subscriptions"]),
                    "MARKET_SOURCE_CLOSED_BASELINE_DRIFT")
            modes = {}
            for name in continuous_services(new):
                if name == "market-feed" and not feed:
                    continue
                binding = new.services[name]
                if not binding.enabled:
                    continue
                state = read_service_state(name)
                if not (
                    state and state.get("phase") == "active" and state.get("ready") is True
                    and state.get("generation") == binding.generation
                    and owner_process_matches(state, binding)
                    and not owner_lock_available(name, runtime_dir=self.directory)
                    and 0 <= (self.now() - datetime.fromisoformat(state["at"])).total_seconds() <= 30
                ):
                    return None
                if name == "market-feed":
                    phases = {product: plan["window"]["phases"][product] for product in args["subscriptions"]}
                    window = {**plan["window"], "products": len(phases), "phases": phases}
                    if not self._feed_closed_healthy(binding, state, window, redis=target):
                        return None
                if name == "live":
                    pulse = json.loads(target.get(f"{name}:heartbeat") or b"{}")
                    if not (pulse.get("available") is True and pulse.get("runtime_commit") == binding.commit
                            and pulse.get("runtime_generation") == binding.generation
                            and 0 <= (self.now() - datetime.fromisoformat(pulse["generated_at"])).total_seconds() <= 30):
                        return None
                mode = "closed_idle" if name == "market-feed" else "active"
                if name == "reference-worker":
                    from app.market_data.newow.market_reference_after_close import REFERENCE_CALCULATION_PAUSED

                    mode = state.get("proof", {}).get("reference_receipts")
                    if mode not in {"waiting_archive", "current", REFERENCE_CALCULATION_PAUSED}:
                        return None
                modes[name] = mode
            return modes

    def _await_target(self, plan, *, feed, seconds):
        deadline = min(self.deadline, monotonic() + seconds)
        settings = self._active_target(plan)
        args = self._target_arguments(plan, settings)
        while monotonic() < deadline:
            modes = self._ready_on_target(plan, settings, args, feed=feed)
            if modes is not None:
                return modes
            sleep(0.2)
        require(False, "MARKET_SOURCE_TARGET_OWNERS_NOT_READY")

    def _resumed_accounts(self, plan):
        intent = plan["market_source_handover"]
        old_day = date.fromisoformat(intent["old_day"])
        _, _, _, windows, _, _ = self._authority(self._old_settings, old_day, self._source_products)
        settings = self._active_target(plan)
        old_url = self._old_settings["REDIS_URL"]

        results = self._inactive_accounts_unchanged()
        active = self._live_account_names()
        if not active:
            return results
        with _redis(settings["REDIS_URL"]) as target, _redis(old_url) as old:
            require(redis_instance(target) == intent["target_instance"] and redis_instance(old) == intent["old_instance"],
                    "MARKET_SOURCE_INSTANCE_DRIFT")
            if "tqkq" in active:
                tq = _tq(self.home, self.directory, self._terminals(windows, TRADING_PRODUCTS, "60m"), self.now())
                if tq["status"] != "verified":
                    return None
                helper = _tq_market_pid(tq["pid"])
                if not _connects_to(target, helper) or not self._resumed_account_matches("tqkq", tq):
                    return None
                results["tqkq"] = {"pid": tq["pid"], "helper_pid": helper, "target_instance": intent["target_instance"],
                                   "native_watermarks": tq["watermarks"]}
            if "subing" in active:
                paper = _paper(
                    self.home, self.directory, self._terminals(windows, EXPANDED_PORTFOLIO_PRODUCTS, "1m"),
                    old_day, old_url, [intent["old_instance"], ObservationStream(old, kind="completed").tail(old_day)],
                    generation_prefix=_RETIRED_TICK_GENERATION, active_instance=intent["target_instance"],
                )
                if (paper["status"] != "verified" or paper["heartbeat_status"] != "SESSION_CLOSED"
                        or not self._resumed_account_matches("subing", paper)):
                    return None
                results["subing"] = {"pid": paper["pid"], "run_id": paper["run_id"],
                                     "prefix_sequence": paper["sequence"], "prefix_tail_hash": paper["tail_hash"],
                                     "target_ledger_acceptance": "pending_natural_minutes"}
        return results

    def _resumed_account_matches(self, name, row):
        path = self.directory / _ACCOUNTS[name][1] / "owner.lock"
        if not _pid_has_lock(row["pid"], path):
            return False
        with _account_lock(path, stopped=False):
            pass
        previous = self._accounts[name]
        require(row["pid"] != previous["pid"]
                and all(row[key] == value for key, value in previous.items() if key not in {"pid", "helper_pid"}),
                "MARKET_SOURCE_ACCOUNT_RESUME_IDENTITY_DRIFT")
        return True

    def market_source_consumers_ready(self, plan, proof):
        modes = self._await_target(plan, feed=False, seconds=240)
        self._start_accounts(self._live_account_names(), track_successor=True)
        deadline = min(self.deadline, monotonic() + 120)
        while monotonic() < deadline:
            try:
                accounts = self._resumed_accounts(plan)
            except CohortError as exc:
                if not _account_starting(exc):
                    raise
                accounts = None  # A new owner may still be publishing its first sample.
            if accounts is not None:
                return {"continuous_modes": modes, "accounts": accounts}
            sleep(0.5)
        require(False, "MARKET_SOURCE_TARGET_ACCOUNTS_NOT_READY")

    def verify_market_source(self, plan, proof):
        modes = self._await_target(plan, feed=True, seconds=120)
        self.verify_continuous_identity(plan)
        accounts = self._resumed_accounts(plan)
        require(accounts is not None, "MARKET_SOURCE_TARGET_ACCOUNTS_NOT_READY")
        return {"continuous_modes": modes, "continuous_identity": "matched", "accounts": accounts,
                "natural_acceptance": "pending"}

    def halt_unknown(self, plan):
        new = registry(plan["new"])
        if self.bindings() != new:
            return
        service_stop_status = "attempted"
        try:
            super().halt_unknown(plan)
        except Exception:
            service_stop_status = "unproven"
        stopped = {}
        for name in getattr(self, "_successor_start_requests", ()):
            label, folder = _ACCOUNTS[name]
            target = f"gui/{os.getuid()}/{label}"
            try:
                require(self.bindings() == new, "MARKET_SOURCE_BINDINGS_DRIFT")
                self.launch("disable", target)
                if not self._account_absent(name):
                    self.launch("bootout", target)
                require(self._account_absent(name), "MARKET_SOURCE_ACCOUNT_STOP_UNPROVEN")
                with _account_lock(self.directory / folder / "owner.lock", stopped=True):
                    stopped[name] = "stopped"
            except Exception:
                stopped[name] = "unproven"
        return {"service_stop_status": service_stop_status, "account_stops": stopped}

    def _evidence(self, supplied):
        from app.runtime_cohort import _resolution_source

        _, plan = _resolution_source(supplied)
        sha = plan.get("plan_sha256")
        require(isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha),
                "COHORT_MARKET_SOURCE_PLAN_INVALID")
        validate(plan, datetime.fromisoformat(plan["created_at"]), allow_market_source=True)
        attempt = self._attempt(plan)
        require(_resolution_source(attempt / "plan.json")[1] == plan,
                "MARKET_SOURCE_PLAN_ORIGINAL_DRIFT")
        state = _read(attempt / "state.json")
        require(state is not None and state.get("plan_sha256") == sha, "MARKET_SOURCE_STATE_UNPROVEN")
        return plan, state

    def read_market_source_recovery(self, supplied):
        from app.runtime_market_forward_recovery import forward_recovery_status

        with deployment_lock(runtime_dir=self.directory):
            plan, state = self._evidence(supplied)
            pointer = _read(self.directory / "cohort-release.json")
            require(pointer is not None and pointer.get("plan_sha256") == plan["plan_sha256"],
                    "MARKET_SOURCE_STATE_DRIFT")
            bindings = self.bindings()
            direction = market_source_recovery_direction(plan, state, bindings)
            raw, settings = _private_configuration(self.project_config)
            active = sha256(raw).hexdigest()
            staged = state["effects"].get("market_source_stage")
            old, new = registry(plan["old"]), registry(plan["new"])
            binding_side = "target" if bindings == new else "legacy" if bindings == old else "unproven"
            if binding_side == "legacy" and self.binding_hash() != plan["registry_sha256"]:
                binding_side, direction = "unproven", "binding_readback_required"
            name = "unproven"
            if active == plan["protected"]["files"][str(self.project_config)]:
                name = "legacy"
            elif staged is not None and active == staged["config_sha256"]:
                try:
                    with _redis(settings["REDIS_URL"]) as redis:
                        url = make_url(normalize_database_url(settings["DATABASE_URL"]))
                        if (redis_instance(redis) == plan["market_source_handover"]["target_instance"]
                                and require_formal_minute_binding(redis, url, Path(settings["GUIYI_CANONICAL_DATA_ROOT"]))
                                == staged["binding"]):
                            name = "target"
                except (ValueError, CohortError, RedisError):
                    pass  # Redis availability cannot change the independently observed CAS side.
            require(self.bindings() == bindings and _private(self.project_config) == raw, "COHORT_BINDING_DRIFT")
            return {"status": "readback", "direction": direction, "active_configuration": name,
                    "registry": binding_side, "private_phase": state["phase"], "pointer_phase": pointer.get("phase"),
                    "same_generation_recovery": forward_recovery_status(self, plan, state),
                    "plan_sha256": plan["plan_sha256"]}

    def read_market_source_first_completed(self, supplied):
        from app.runtime_market_forward_recovery import forward_completed

        plan, state = self._evidence(supplied)
        new = registry(plan["new"])
        require((state["phase"] == "switched" or forward_completed(self, plan, state)) and self.bindings() == new,
                "MARKET_SOURCE_ACCEPTANCE_NOT_RECORDED")
        intent = plan["market_source_handover"]
        day = date.fromisoformat(intent["target_day"])
        staged = state["effects"]["market_source_stage"]
        self._target_config_sha = staged["config_sha256"]
        settings = self._active_target(plan)
        with self._catalog_session(settings) as (session, canonical), _redis(settings["REDIS_URL"]) as redis:
            market = MarketDataService(MarketCatalog(session, canonical), CanonicalMonthlyStore(canonical))
            sessions = {
                product: (
                    market.dominant_segment_for_day(product, day).contract,
                    market.session_windows(symbol=product, trading_day=day),
                )
                for product in load_operational_products()
            }
            require(sessions and _target_sessions_digest(sessions) == staged.get("target_sessions_sha256"),
                    "MARKET_SOURCE_CATALOG_DRIFT")
            require(redis_instance(redis) == intent["target_instance"], "MARKET_SOURCE_INSTANCE_DRIFT")
            require(require_formal_minute_binding(redis, session.get_bind().url, canonical) == staged["binding"],
                    "MARKET_SOURCE_FORMAL_BINDING_DRIFT")
            result = read_first_completed_minutes(redis, day, sessions=sessions, now=self.now())
            require(redis_instance(redis) == intent["target_instance"], "MARKET_SOURCE_INSTANCE_DRIFT")
        require(self.bindings() == new and self._active_target(plan) == settings, "MARKET_SOURCE_CONFIG_DRIFT")
        return {**result, "plan_sha256": plan["plan_sha256"], "target_instance": intent["target_instance"]}

    def read_market_source_accounts(self, supplied):
        plan, state = self._evidence(supplied)
        new = registry(plan["new"])
        from app.runtime_market_forward_recovery import forward_completed

        require((state["phase"] == "switched" or forward_completed(self, plan, state)) and self.bindings() == new,
                "MARKET_SOURCE_ACCOUNT_ACCEPTANCE_NOT_RECORDED")
        intent = plan["market_source_handover"]
        self._accounts = state["effects"]["old_exited"]["accounts"]
        require(set(self._accounts) == _ACCOUNTS.keys()
                and all(digest(row) == intent[f"{name}_sha256"] for name, row in self._accounts.items()),
                "MARKET_SOURCE_ACCOUNT_ACCEPTANCE_NOT_RECORDED")
        day = date.fromisoformat(intent["target_day"])
        staged = state["effects"]["market_source_stage"]
        self._target_config_sha = staged["config_sha256"]
        settings = self._active_target(plan)
        with self.market_account_guards():
            results = self._inactive_accounts_unchanged()
            active = self._live_account_names()
            with self._catalog_session(settings) as (session, canonical):
                market = MarketDataService(MarketCatalog(session, canonical), CanonicalMonthlyStore(canonical))

                def expected(products, frequency):
                    result = {}
                    for product in products:
                        end = expected_intraday_ends(market.session_windows(symbol=product, trading_day=day), frequency)[-1]
                        require(end <= self.now(), "MARKET_SOURCE_NEW_DAY_NOT_COMPLETE")
                        result[product] = (market.dominant_segment_for_day(product, day).contract, end)
                    return result

                with _redis(settings["REDIS_URL"]) as redis:
                    require(redis_instance(redis) == intent["target_instance"], "MARKET_SOURCE_INSTANCE_DRIFT")
                    require(require_formal_minute_binding(redis, session.get_bind().url, canonical) == staged["binding"],
                            "MARKET_SOURCE_FORMAL_BINDING_DRIFT")
                    if "subing" in active:
                        old = self._accounts["subing"]
                        frontier = [intent["target_instance"], ObservationStream(redis, kind="completed").tail(day)]
                        paper = _paper(
                            self.home, self.directory, expected(EXPANDED_PORTFOLIO_PRODUCTS, "1m"),
                            day, settings["REDIS_URL"], frontier, generation_prefix="rqdata-minute:",
                            prefix=[old["sequence"], old["tail_hash"]], active_instance=intent["target_instance"],
                        )
                        require(paper["status"] == "verified"
                                and all(paper[key] == old[key] for key in ("root", "disk_commit", "run_id",
                                        "registration_sha256", "database_sha256")),
                                "MARKET_SOURCE_SUBING_TAKEOVER_UNPROVEN")
                        results["subing"] = paper
                    if "tqkq" in active:
                        old_tq = self._accounts["tqkq"]
                        tq = _tq(self.home, self.directory, expected(TRADING_PRODUCTS, "60m"), self.now())
                        require(tq["status"] == "verified" and _connects_to(redis, _tq_market_pid(tq["pid"]))
                                and all(tq[key] == old_tq[key] for key in ("root", "commit", "config_sha256", "control_sha256")),
                                "MARKET_SOURCE_TQ_TAKEOVER_UNPROVEN")
                        results["tqkq"] = tq
            require(self.bindings() == new and self._active_target(plan) == settings, "MARKET_SOURCE_CONFIG_DRIFT")
            self._inactive_accounts_unchanged()
        return {"status": "target_ledger_verified" if active else "historical_accounts_preserved",
                **results, "trading_day": day.isoformat()}


def _account_starting(error):
    return str(error) in {"MARKET_HANDOFF_ACCOUNT_NOT_LOADED", "MARKET_HANDOFF_ACCOUNT_STARTING",
                          "MARKET_HANDOFF_TQ_MONITOR_IDENTITY_CHANGED", "MARKET_SOURCE_ACCOUNT_WATERMARK_UNPROVEN",
                          "MARKET_SOURCE_TQ_HELPER_STARTING", "MARKET_SOURCE_ACCOUNT_OWNER_UNPROVEN"}

"""Closed-window release of the installed Tick V2 cohort on its existing Redis."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import plistlib
import re
from time import monotonic, sleep

from sqlalchemy import func, select

from app.alerts.composition import RedisAlertHeartbeatStore
from app.alerts.models import AlertEvent
from app.api.workstation_settings import PLUS, api_profile
from app.market_data.catalog import MarketCatalog
from app.market_data.day_preparation import catalog_day_fingerprint, catalog_day_ready
from app.market_data.live_market import RedisLiveStore
from app.market_data.market_archive import current_retained_receipt, formal_archive_directory, retained_cleanup_receipt
from app.market_data.market_data_service import MarketDataService
from app.market_data.market_foundation_scope import formal_tick_initial_day, require_formal_tick_binding
from app.market_data.market_phase import MarketPhase, MarketPhaseResolver
from app.market_data.observation_stream import ObservationStream
from app.market_data.operational_universe import load_operational_products
from app.market_data.newow.market_reference_after_close import _acknowledged_routes, _current_scope_receipt
from app.market_data.session_clock import session_windows_for_trading_day
from app.market_data.storage import CanonicalMonthlyStore
from app.reference_trading.recovery_campaign import digest
from app.runtime_bootstrap import BootstrapBackend
from app.runtime_cohort import (
    CALENDARS, CONTINUOUS, _resolution_source, apply_cohort,
    freeze_cohort, registry, require, validate,
)
from app.runtime_cohort_errors import CohortError
from app.runtime_cohort_host import CohortHost
from app.runtime_deployment import assert_no_unknown_deployment, owner_process_matches
from app.runtime_handover import (
    _read, _write, cancel_drain, deployment_lock, owner_lock_available, read_service_state,
    request_drain,
)
from app.runtime_identity import file_snapshot, launchd_arguments, launchd_environments, read_command, read_launchd_service
from app.runtime_market_cohort_host import _TICK_MARKER, _private_configuration, _redis
from app.runtime_market_recovery import RecoveryHost
from app.runtime_market_scope_cutover import _retained_subscription_key, _same_day_tick_proof, _tick_journals
from app.runtime_market_source_handover import redis_instance
from app.runtime_repository import repository_common_dir, verify_shared_release_identity
from app.runtime_scheduled import ScheduledBackend
from app.runtime_workstation_forward import EXTERNAL
from app.runtime_workstation_schema import verify_installed_schema
from app.version import APP_VERSION
from app.workstation_port_release import isolated_port, quiet_backtest, verify_archive_reader

CONSUMERS = ("api", "web", "live", "alert", "reference-worker")
MARKERS = {
    "live": "market-runtime-enabled",
    "alert": "alert-runtime-enabled",
    "reference-worker": "reference-worker-enabled",
    "weekly-audit": "weekly-audit-enabled",
}
SCHEDULE_FIELDS = ("RunAtLoad", "KeepAlive", "StartCalendarInterval", "StartInterval", "WatchPaths", "QueueDirectories")


def journal_frontier(redis, day, subscriptions):
    """Verify complete journals, indices and ACKs with the original envelope bytes."""
    require(RedisLiveStore(redis).subscriptions(day) == subscriptions, "TICK_COHORT_SUBSCRIPTIONS_DRIFT")
    if redis.exists(_retained_subscription_key(day)):
        proof, _, retained = _same_day_tick_proof(redis, day, subscriptions, completed_consumers=("alert",))
        require(retained, "TICK_COHORT_RETAINED_SCOPE_UNPROVEN")
        prior = proof["selection_sha256"]
        streams = proof["streams"]
    else:
        streams, mapping = _tick_journals(redis, day, tuple(subscriptions), completed_consumers=("alert",))
        require(mapping == subscriptions, "TICK_COHORT_JOURNAL_SCOPE_DRIFT")
        prior = None
    return {"streams": streams, "prior_selection_sha256": prior}


def reference_frontier(archive, receipt, *, check_budget):
    """Check that the successor will find saved outputs for the current receipt."""
    from app.compute_runtime.canonical_publications import PublicationProgress, _PublicationState
    from app.compute_runtime.formal_publications import configured_windows
    from app.db.session import SessionLocal
    from app.market_data.newow.market_reference_after_close import latest_reference
    from app.market_data.newow.market_reference_sections import _load
    from app.reference_trading.recording_scope import FREQUENCIES, STRATEGIES

    windows = configured_windows(archive)
    if receipt is None:
        return None
    routes = _acknowledged_routes(archive, receipt.identity)
    require(routes, "TICK_COHORT_REFERENCE_RECEIPT_PENDING")
    completed = PublicationProgress(archive, windows).load(_PublicationState) if windows else {}
    for index, window in enumerate(windows):
        product = window.scope.product
        if product in receipt.revisions and window.since <= receipt.trading_day:
            require(index in completed and completed[index].identity == receipt.identity,
                    "TICK_COHORT_COMPUTE_RECEIPT_PENDING")
    checksums = []
    for product in receipt.revisions:
        for frequency in FREQUENCIES:
            for strategy in STRATEGIES:
                if strategy == "dual_fusion":
                    continue
                check_budget()
                reference = latest_reference(product, strategy, frequency, session_factory=SessionLocal)
                require(reference and reference["stream_id"] in routes and reference["cutoff"] <= receipt.finished_at,
                        "TICK_COHORT_REFERENCE_RECEIPT_PENDING")
                section = _load(archive, {**reference, "receipt": receipt.identity})
                require(section is not None, "TICK_COHORT_REFERENCE_SECTION_PENDING")
                checksums.append(digest(section))
    return digest({"routes": routes, "sections": checksums,
                   "compute": sorted((index, row.input_digest) for index, row in completed.items())})


class TickCohortHost(RecoveryHost):
    """The existing Tick owners retain their source, roles, scopes and offsets."""

    @property
    def backtest_path(self):
        return self.home / ".local/state/guiyi/backtest-center/research.sqlite3"

    def session_proof(self):
        settings, _ = self.settings()
        products = load_operational_products()
        require(len(products) == 57, "TICK_COHORT_SCOPE_DRIFT")
        with _redis(settings["REDIS_URL"]) as redis:
            day = ObservationStream(redis, kind="source").registered_day("live")
            require(day is not None, "TICK_COHORT_TRADING_DAY_UNPROVEN")
        now = self.now()
        with self._catalog_session(settings) as (session, canonical):
            resolver = MarketPhaseResolver(session)
            catalog = MarketCatalog(session, canonical)
            market = MarketDataService(catalog, CanonicalMonthlyStore(canonical))
            require(catalog_day_ready(session, products, day), "TICK_COHORT_CATALOG_UNPROVEN")
            subscriptions, windows, upcoming = {}, {}, []
            for product in products:
                phase = resolver.resolve(product, now)
                sessions = session_windows_for_trading_day(
                    session, exchange=catalog.exchange_for_symbol(product), symbol=product, trading_day=day,
                )
                require(
                    sessions and phase.phase is MarketPhase.CLOSED and phase.current_session is None
                    and phase.trading_day in (None, day) and phase.next_session_start
                    and phase.next_session_start > now + timedelta(seconds=660)
                    and all(now < item.start or item.end + timedelta(seconds=60) < now for item in sessions),
                    "TICK_COHORT_QUIET_WINDOW_REQUIRED",
                )
                next_phase = resolver.resolve(product, phase.next_session_start)
                require(next_phase.phase is MarketPhase.TRADING and next_phase.trading_day == day
                        and any(item.start == phase.next_session_start for item in sessions),
                        "TICK_COHORT_TRADING_DAY_WOULD_CHANGE")
                subscriptions[product] = market.dominant_segment_for_day(product, day).contract
                windows[product] = [(item.start.isoformat(), item.end.isoformat()) for item in sessions]
                upcoming.append(phase.next_session_start)
            return {
                "day": day.isoformat(), "subscriptions": subscriptions,
                "catalog_sha256": catalog_day_fingerprint(session, products, day),
                "session_sha256": digest(windows), "next_session": min(upcoming).isoformat(),
            }

    def protected(self, old):
        proof = super().protected(old)
        # Do not include private configuration in the generic originals copy.
        _, profile = api_profile(self.directory)
        proof["private_profiles"] = {
            "workstation": profile, "tick": self.settings()[1],
        }
        for raw in tuple(proof["files"]):
            if not Path(raw).is_relative_to(self.directory) or Path(raw).name == "project.env":
                # Account and notification profiles are protected by digest.
                if not any(Path(raw).is_relative_to(Path(item.root) / ".run") for item in old.services.values()):
                    proof["private_profiles"][raw] = proof["files"].pop(raw)
        proof["notification"] = self.notification()
        root = Path(old.services["api"].root)
        disabled, _ = self.authorities(root)
        proof["external"] = {}
        for label in EXTERNAL:
            path = self.home / "Library/LaunchAgents" / (label + ".plist")
            output = read_launchd_service(label, root=root)
            proof["external"][label] = {
                "loaded": output is not None, "disabled": disabled.get(label),
                "command_sha256": digest(launchd_arguments(output)) if output else None,
                "plist_sha256": sha256(file_snapshot(path)[0]).hexdigest() if os.path.lexists(path) else None,
            }
        return proof

    def frontier(self, window):
        settings, config = self.settings()
        day = date.fromisoformat(window["day"])
        products = tuple(window["subscriptions"])
        with _redis(settings["REDIS_URL"]) as redis:
            instance = redis_instance(redis)
            binding = require_formal_tick_binding(redis, *self._storage(settings))
            initial = formal_tick_initial_day(redis)
            require(initial is not None and initial <= day, "TICK_COHORT_REDIS_BINDING_DRIFT")
            journals = journal_frontier(redis, day, window["subscriptions"])
            unresolved = RedisAlertHeartbeatStore(redis).read_unresolved()
            require(redis_instance(redis) == instance, "TICK_COHORT_REDIS_INSTANCE_CHANGED")
        with self._catalog_session(settings) as (session, _):
            require(session.scalar(select(AlertEvent.id).where(
                AlertEvent.notification_status == "HANDOFF_PENDING").limit(1)) is None,
                "TICK_COHORT_ALERT_HANDOFF_PENDING")
            events = [tuple(row) for row in session.execute(
                select(AlertEvent.notification_status, func.count(), func.max(AlertEvent.id))
                .group_by(AlertEvent.notification_status).order_by(AlertEvent.notification_status)
            )]
        archive = formal_archive_directory()
        receipt = current_retained_receipt(archive, now=self.now())
        reference = _current_scope_receipt(receipt, set(products))
        deadline = min(getattr(self, "deadline", float("inf")), monotonic() + 60)

        def check_budget():
            require(monotonic() < deadline, "TICK_COHORT_REFERENCE_READBACK_TIMEOUT")

        reference_material = reference_frontier(archive, reference, check_budget=check_budget)
        cleanup = retained_cleanup_receipt(archive, day=day, products=products, now=self.now())
        return {
            "instance": instance, "binding": binding, "initial_day": initial.isoformat(),
            "config_sha256": config, "journals": journals,
            "alerts_sha256": digest(events), "unresolved_sha256": digest(unresolved),
            "archive_receipt": receipt.identity if receipt is not None else None,
            "reference_receipt": reference.identity if reference is not None else None,
            "reference_material_sha256": reference_material,
            "cleanup_sha256": digest(dict(cleanup)) if cleanup is not None else None,
        }

    def definitions(self, plan):
        old, new = registry(plan["old"]), registry(plan["new"])
        target = new.services["api"]
        enabled = {item.label for item in old.services.values() if item.enabled}
        disabled, loaded = self.authorities(Path(target.root))
        require(loaded == enabled and all(disabled.get(item.label, False) is not item.enabled
                                          for item in old.services.values()),
                "TICK_COHORT_LAUNCHD_SCOPE_DRIFT")
        for name, item in new.services.items():
            previous = old.services[name]
            preimage = plan["installed"][name]
            installed = plistlib.loads(bytes.fromhex(preimage["plist_hex"]))
            wanted = plistlib.loads(self._plist(item))
            env = installed["EnvironmentVariables"]
            require(env.get("GUIYI_RUNTIME_ENV") == str(self.target_config)
                    and "GUIYI_ALERT_NOTIFICATION_CONFIG_PATH" not in env,
                    "TICK_COHORT_NOT_FORMAL_RUNTIME")
            if previous.label != item.label:
                require(not os.path.lexists(self.path(item)), "TICK_COHORT_TARGET_PLIST_CONFLICT")
            if name in CALENDARS:
                require(all(installed.get(key) == wanted.get(key) for key in SCHEDULE_FIELDS),
                        "TICK_COHORT_SCHEDULE_DRIFT")
                scheduler = ScheduledBackend()
                scheduler.freeze(previous)
                require(scheduler.idle(previous), "TICK_COHORT_CALENDAR_BUSY")
                BootstrapBackend()._assert_recovery_calendar_safe(wanted, ahead_minutes=12)
            elif item.enabled:
                require(preimage["loaded"] and preimage["loaded_pid"] is not None
                        and "parked_drain" not in preimage, "TICK_COHORT_OLD_OWNER_UNPROVEN")
                output = read_launchd_service(previous.label, root=Path(previous.root))
                environments = launchd_environments(output) if output else ()
                require(any(env.get("GUIYI_RUNTIME_ENV") == str(self.target_config) for env in environments)
                        and all("GUIYI_ALERT_NOTIFICATION_CONFIG_PATH" not in env for env in environments),
                        "TICK_COHORT_NOT_FORMAL_RUNTIME")
                self.prove_running(previous)
        for name in ("api", "web"):
            isolated_port(self, old.services[name], Path(target.root))

    def tick_intent(self, plan):
        old, new = registry(plan["old"]), registry(plan["new"])
        target = new.services["api"]
        root = Path(target.root)
        require(target.tag == "v" + APP_VERSION, "TICK_COHORT_RELEASE_VERSION_DRIFT")
        contracts, market = self.release(root, target.tag, target.commit, old)
        try:
            require(version("vnpy") == "4.4.0" and version("rqdatac") == "3.5.6.1",
                    "TICK_COHORT_EVENT_ENGINE_UNPROVEN")
        except PackageNotFoundError:
            raise CohortError("TICK_COHORT_EVENT_ENGINE_UNPROVEN") from None
        require(target.contracts == contracts and all(item.contracts["db"] == contracts["db"]
                for item in old.services.values()), "TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED")
        require(all(item.contracts == self.contracts(Path(item.root)) for item in old.services.values()),
                "TICK_COHORT_OLD_CONTRACT_DRIFT")
        products = tuple(load_operational_products())
        for name in ("market-feed", "live", "alert"):
            old_root = Path(old.services[name].root)
            require(tuple(self.bytes(old_root / "data/universe/operational_products.txt").decode().splitlines()) == products,
                    "TICK_COHORT_OLD_SCOPE_DRIFT")
        settings, _ = self.settings()
        schema = verify_installed_schema(root, settings["DATABASE_URL"])
        raw, _ = _private_configuration(self.target_config)
        require(not read_command(["/bin/launchctl", "getenv", "GUIYI_BACKTEST_STORE"], root=root)
                and not re.search(rb"(?m)^\s*(?:export\s+)?GUIYI_BACKTEST_STORE\s*=", raw),
                "TICK_COHORT_BACKTEST_ENV_CONFLICT")
        require(self.bytes(self.directory / "run-local-service.sh")
                == self.bytes(root / "scripts/ops/macos/runtime-service-dispatch.sh"),
                "TICK_COHORT_LAUNCHER_DRIFT")
        for name, marker in MARKERS.items():
            require(self.bytes(Path(old.services[name].root) / ".run" / marker) == b"enabled\n",
                    "TICK_COHORT_OLD_MARKER_UNPROVEN")
        require(not os.path.lexists(root / ".run/home-projection-enabled"),
                "TICK_COHORT_OPTIONAL_MARKER_PRESENT")
        values, profile = api_profile(self.directory)
        require(PLUS <= values.keys() and Path(values["GUIYI_BACKTEST_PLUS_PYTHON"]).is_file()
                and os.access(values["GUIYI_BACKTEST_PLUS_PYTHON"], os.X_OK)
                and Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"]).is_dir()
                and Path(values["GUIYI_BACKTEST_PLUS_COST_PROFILE"]).is_file(),
                "TICK_COHORT_API_PROFILE_UNPROVEN")
        verify_archive_reader(values, required=True)
        with quiet_backtest(self.backtest_path, reserve=False):
            pass
        self.definitions(plan)
        self.schedule_history(old)
        return {"market": list(market), "schema": schema, "api_profile_sha256": profile,
                "frontier": self.frontier(plan["window"])}

    def check_plan(self, plan):
        super().check_plan(plan)
        target = registry(plan["new"]).services["api"]
        _verify_repository(registry(plan["old"]), Path(target.root), target.tag, target.commit)
        require(self.tick_intent(plan) == plan["tick"], "TICK_COHORT_INTENT_CHANGED")

    def prewarm(self, plan):
        new = registry(plan["new"])
        settings, _ = self.settings()
        expected = plan["tick"]["frontier"]
        self.deadline = monotonic() + 60
        proof = self._prove_staged_warmup(new.services["api"], settings, expected["binding"], direct=True)
        require(proof["receipt"] == expected["reference_receipt"], "TICK_COHORT_REFERENCE_RECEIPT_DRIFT")
        return proof

    def _boundary(self, plan):
        require(self.session_proof() == plan["window"], "TICK_COHORT_SESSION_CHANGED")
        require(self.frontier(plan["window"]) == plan["tick"]["frontier"], "TICK_COHORT_FRONTIER_CHANGED")

    def drain(self, plan):
        old = registry(plan["old"])
        self.drains = {}
        owners = {}
        # Stop Feed production first, then park readers at the existing ACKs.
        for name in CONTINUOUS:
            binding = old.services[name]
            guard = quiet_backtest(self.backtest_path, reserve=True) if name == "api" else None
            if guard is None:
                owners[name] = self._park(binding, plan)
            else:
                with guard:
                    owners[name] = self._park(binding, plan)
        settings, _ = self.settings()
        with _redis(settings["REDIS_URL"]) as redis:
            feed = json.loads(redis.get("live:feed:heartbeat") or "null")
        item = old.services["market-feed"]
        require(isinstance(feed, dict)
                and feed.get("runtime_generation") == item.generation
                and feed.get("runtime_commit") == item.commit
                and feed.get("runtime_root") == item.root
                and feed.get("runtime_tag") == item.tag
                and feed.get("input_pending_count") == feed.get("subscribed_count") == 0
                and feed.get("input_failure") is None
                and 0 <= (self.now() - datetime.fromisoformat(feed["generated_at"])).total_seconds() <= 90,
                "TICK_COHORT_FEED_CLOSE_UNPROVEN")
        self._boundary(plan)
        return {"owners": owners, "frontier": plan["tick"]["frontier"]}

    def _park(self, item, plan):
        def record(request):
            self.drains[item.service] = request
            _write(self.attempt / ("park-" + item.service + ".json"), {
                "generation": item.generation, "request_id": request,
            })

        request_drain(item.service, generation=item.generation, runtime_dir=self.directory, before_install=record)
        deadline = min(self.deadline, monotonic() + 30)
        pid = plan["installed"][item.service]["loaded_pid"]
        while monotonic() < deadline:
            proof = read_service_state(item.service, runtime_dir=self.directory) or {}
            if (proof.get("phase") == "parked" and proof.get("generation") == item.generation
                    and str(proof.get("pid")) == str(pid)
                    and str(self.loaded(item, allow_idle=True)) == str(pid)
                    and owner_process_matches(proof, item)
                    and owner_lock_available(item.service, runtime_dir=self.directory)):
                return proof
            sleep(0.1)
        raise CohortError("TICK_COHORT_PARK_TIMEOUT")

    @contextmanager
    def guards(self, plan):
        settings, _ = self.settings()
        with (self.guards_for_direct_start(registry(plan["old"]), settings),
              quiet_backtest(self.backtest_path, reserve=True)):
            yield

    def schedule_history(self, old):
        from app.market_data.after_market_history import NAME, read_history
        from app.market_data.late_provider_recovery import _formal_archive_blocker, _read as read_late

        run = Path(old.services["after-market"].root) / ".run"
        late = read_late(run / "late-provider-recovery-status.json")
        require(_formal_archive_blocker(run / "after-market-status.json", late) is None
                and all(row["state"] != "claimed" for row in late["runs"].values()),
                "TICK_COHORT_LATE_STATE_READBACK_REQUIRED")
        history = read_history(run / NAME, products=load_operational_products(), now=self.now())
        require(history is None or history["status"]["last_run"].get("error_code") != "COMMIT_OUTCOME_UNKNOWN",
                "TICK_COHORT_ARCHIVE_READBACK_REQUIRED")

    def preserve(self, plan, attempt):
        self.schedule_history(registry(plan["old"]))
        self._boundary(plan)
        return super().preserve(plan, attempt)

    def suspend_calendars(self, plan):
        self.attempt = self.directory / "cohort-attempts" / plan["plan_sha256"]
        return super().suspend_calendars(plan)

    def _bootout_old_once(self, binding, pid, *, deadline):
        _write(self.attempt / ("bootout-" + binding.service + ".json"), {"label": binding.label, "pid": pid})
        return super()._bootout_old_once(binding, pid, deadline=deadline)

    def stop_old(self, plan, proof):
        return CohortHost.stop_old(self, plan, proof)

    def restore_old(self, plan):
        self._boundary(plan)
        self.deadline = monotonic() + 90
        for name in CALENDARS:
            BootstrapBackend()._assert_recovery_calendar_safe(
                plistlib.loads(bytes.fromhex(plan["installed"][name]["plist_hex"])), ahead_minutes=3,
            )
        return CohortHost.restore_old(self, plan)

    def restored_service_order(self, old):
        return (*CONSUMERS, "market-feed", *CALENDARS, "home-projection")

    def _old_start_record(self, binding):
        return self.attempt / ("restore-" + binding.service + ".json")

    def cancel_restored_drains(self, preserved):
        super().cancel_restored_drains({*preserved, "market-feed"})

    def prepare_restored_service(self, binding, plan):
        if binding.service != "market-feed":
            return
        old = registry(plan["old"])
        for name in CONSUMERS:
            self._wait_ready(old.services[name])
        self._boundary(plan)
        request = getattr(self, "drains", {}).get("market-feed")
        if request is not None:
            cancel_drain("market-feed", request_id=request, runtime_dir=self.directory)

    def start_restored_service(self, binding, plan):
        if binding.service in CALENDARS:
            BootstrapBackend()._assert_recovery_calendar_safe(plistlib.loads(self.bytes(self.path(binding))))
        record = self._old_start_record(binding)
        require(_read(record) is None, "TICK_COHORT_OLD_START_READBACK_REQUIRED")
        _write(record, {"label": binding.label, "generation": binding.generation})
        if binding.service in CALENDARS:
            return self.start_calendar(binding)
        return self.start(binding)

    def restore_bootout_boundary(self, binding, request, plan, *, deadline):
        record = _read(self._old_start_record(binding))
        if record is None:
            return super().restore_bootout_boundary(binding, request, plan, deadline=deadline)
        require(record == {"label": binding.label, "generation": binding.generation}
                and self.bytes(self.path(binding)) == bytes.fromhex(plan["installed"][binding.service]["plist_hex"]),
                "TICK_COHORT_OLD_START_READBACK_REQUIRED")
        output = read_launchd_service(binding.label, root=Path(binding.root))
        require(output is not None, "TICK_COHORT_OLD_START_READBACK_REQUIRED")
        self.verify_loaded(binding, output)
        if binding.service in CALENDARS:
            self.verify_calendar(binding)
        else:
            require(str(self.loaded(binding, allow_idle=True)) != str(request["pid"]),
                    "TICK_COHORT_OLD_START_READBACK_REQUIRED")

    def assert_protected(self, plan):
        return CohortHost.assert_protected(self, plan)

    def install(self, plan, attempt):
        old, new = registry(plan["old"]), registry(plan["new"])
        self.attempt = attempt
        for name, binding in new.services.items():
            path = self.path(binding)
            expected = plan["installed"][name]["sha256"] if binding.label == old.services[name].label else None
            self._install_file(path, self._plist(binding), attempt, {path.name: expected})
        for marker in MARKERS.values():
            path = Path(new.services["api"].root) / ".run" / marker
            if not os.path.lexists(path):
                self.install_marker(path)
            require(self.bytes(path) == b"enabled\n", "TICK_COHORT_TARGET_MARKER_DRIFT")
        self.verify_installed(new)
        return {"installed": sorted(new.services)}

    def check_commit(self, plan):
        new = super().check_commit(plan)
        self.verify_installed(new)
        self._boundary(plan)
        return new

    def commit(self, plan):
        return CohortHost.commit(self, plan)

    def _start_bound(self, binding):
        path = self.attempt / ("start-" + binding.service + ".json")
        requested = _read(path)
        intent = {"generation": binding.generation, "label": binding.label}
        if not self.definition_absent(binding):
            require(requested == intent, "TICK_COHORT_UNEXPECTED_OWNER")
            return False
        require(requested is None, "TICK_COHORT_START_READBACK_REQUIRED")
        _write(path, intent)
        action = self.start_calendar if binding.service in CALENDARS else self.start
        action(binding)
        return True

    def start_consumers(self, plan):
        new = registry(plan["new"])
        for name in CONSUMERS:
            self._start_bound(new.services[name])
        return {"started": list(CONSUMERS)}

    def _wait_ready(self, item):
        deadline = min(self.deadline, monotonic() + (180 if item.service == "alert" else 45))
        while monotonic() < deadline:
            state = read_service_state(item.service, runtime_dir=self.directory) or {}
            if state.get("ready") is True:
                try:
                    return self.prove_running(item)
                except CohortError:
                    # Feed and Live clear ready during a poll.
                    if item.service not in {"market-feed", "live"}:
                        raise
            sleep(0.25)
        raise CohortError("TICK_COHORT_OWNER_NOT_READY")

    def consumers_ready(self, plan, proof):
        new = registry(plan["new"])
        ready = {name: self._wait_ready(new.services[name]) for name in CONSUMERS}
        state = read_service_state("reference-worker", runtime_dir=self.directory) or {}
        receipt = plan["tick"]["frontier"]["reference_receipt"]
        require(state.get("proof", {}).get("reference_receipts") == ("waiting_archive" if receipt is None else "current"),
                "TICK_COHORT_REFERENCE_RECEIPT_NOT_READY")
        self._boundary(plan)
        return ready

    def start_feed(self, plan):
        self._boundary(plan)
        self._start_bound(registry(plan["new"]).services["market-feed"])
        return {"started": "market-feed"}

    def verify(self, plan, proof):
        feed = self._wait_ready(registry(plan["new"]).services["market-feed"])
        return {"continuous_identity": "matched", "consumers": self.consumers_ready(plan, proof),
                "feed": feed, "frontier_preserved": True}

    def restore_calendars(self, plan):
        new = registry(plan["new"])
        for name in CALENDARS:
            BootstrapBackend()._assert_recovery_calendar_safe(plistlib.loads(self._plist(new.services[name])))
        for name in CALENDARS:
            item = new.services[name]
            started = self._start_bound(item)
            self.verify_calendar(item)
            if not started:
                self.launch("enable", f"gui/{os.getuid()}/{item.label}")
        item = new.services["home-projection"]
        require(self.definition_absent(item), "TICK_COHORT_OPTIONAL_OWNER_PRESENT")
        self.launch("disable", f"gui/{os.getuid()}/{item.label}")
        disabled, loaded = self.authorities(Path(new.services["api"].root))
        require(loaded == {item.label for item in new.services.values() if item.enabled}
                and all(disabled.get(item.label, False) is not item.enabled for item in new.services.values()),
                "TICK_COHORT_FINAL_REGISTRATION_UNPROVEN")
        return {"calendar_registration_only": True, "identity": "matched"}

    def halt_unknown(self, plan):
        # Once CAS has been attempted a readback must establish which bindings
        # won. Leave the parked old group untouched. Drain loaded new roles.
        new = registry(plan["new"])
        if self.bindings() != new:
            return
        failed = []
        for name in ("market-feed", *CONSUMERS):
            item = new.services[name]
            try:
                if not self.definition_absent(item):
                    self.request_drain(name, item.generation)
            except Exception:
                failed.append(name)
        for name in CALENDARS:
            item = new.services[name]
            try:
                self.launch("disable", f"gui/{os.getuid()}/{item.label}")
                if not self.definition_absent(item):
                    self.verify_calendar(item)
                    self.launch("bootout", f"gui/{os.getuid()}/{item.label}")
                    self._await_old_absent(item, None, deadline=monotonic() + 15)
                    path = self.attempt / ("start-" + name + ".json")
                    require(_read(path) == {"generation": item.generation, "label": item.label},
                            "TICK_COHORT_CALENDAR_READBACK_REQUIRED")
                    path.unlink()
                    self._sync_directory(self.attempt)
            except Exception:
                failed.append(name)
        if failed:
            _write(self.attempt / "halt-readback-required.json", {"services": failed})


def _verify_repository(old, root, tag, commit):
    require(old is not None, "TICK_COHORT_REGISTRY_MISSING")
    common = repository_common_dir(root)
    require(all(repository_common_dir(other) == common for other in {Path(item.root) for item in old.services.values()}),
            "TICK_COHORT_RELEASE_REPOSITORY_DRIFT")
    verify_shared_release_identity(root, tag, commit)


def freeze(host, *, candidate_root, tag, commit):
    assert_no_unknown_deployment()
    raw, _ = _private_configuration(host.target_config)
    require(raw.splitlines().count(_TICK_MARKER) == 1, "TICK_COHORT_NOT_FORMAL_RUNTIME")
    plan = freeze_cohort(host, candidate_root=candidate_root, tag=tag, commit=commit, same_redis_tick=True)
    old, _ = validate(plan, host.now(), same_redis_tick=True)
    _verify_repository(old, candidate_root, tag, commit)
    return plan


def read_outcome(host, plan):
    old, new = validate(plan, datetime.fromisoformat(plan["created_at"]), same_redis_tick=True)
    active = host.bindings()
    exact_old = active == old and host.binding_hash() == plan["registry_sha256"]
    expected_new = sha256(json.dumps(asdict(new), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    exact_new = active == new and host.binding_hash() == expected_new
    side = "old" if exact_old else "new" if exact_new else "unknown"
    state = _read(host.directory / "cohort-release.json")
    attempt = host.directory / "cohort-attempts" / plan["plan_sha256"]
    if state and state.get("plan_sha256") == plan["plan_sha256"]:
        local = _read(attempt / "state.json")
        require(_resolution_source(attempt / "plan.json")[1] == plan and local
                and local.get("plan_sha256") == state["plan_sha256"] and isinstance(local.get("effects"), dict),
                "TICK_COHORT_JOURNAL_READBACK_REQUIRED")
        # Each update fsyncs the attempt before the global pointer. A crash
        # between the two leaves the newer record in the attempt directory.
        return {"registry": side, "phase": local["phase"], "attempt": attempt, "pointer_current": local == state}
    if os.path.lexists(attempt):
        local = _read(attempt / "state.json")
        require(exact_old and (state is None or state.get("phase") in {"switched", "cancelled"})
                and _resolution_source(attempt / "plan.json")[1] == plan
                and (local is None or local == {
                    "schema_version": 1, "plan_sha256": plan["plan_sha256"], "phase": "claimed", "effects": {},
                }), "TICK_COHORT_JOURNAL_READBACK_REQUIRED")
        return {"registry": side, "phase": "claim_before_pointer", "attempt": attempt, "pointer_current": False}
    return {"registry": side, "phase": "unclaimed", "attempt": attempt}


def restore(host, plan):
    """Restore the predecessor only when its exact pre-CAS binding won."""
    with deployment_lock(runtime_dir=host.directory):
        proof = read_outcome(host, plan)
        require(proof["registry"] == "old" and proof["phase"] not in {"unclaimed", "switched"},
                "TICK_COHORT_OLD_READBACK_REQUIRED")
        if proof["phase"] == "cancelled":
            if not proof["pointer_current"]:
                host.assert_installed(registry(plan["old"]), plan["installed"])
                _write(host.directory / "cohort-release.json", _read(proof["attempt"] / "state.json"))
            return {"status": "cancelled"}
        attempt = host.attempt = proof["attempt"]
        old, new = registry(plan["old"]), registry(plan["new"])
        assert_no_unknown_deployment(cohort_plan_sha256=plan["plan_sha256"])
        if proof["phase"] == "claim_before_pointer":
            require(host.installed(old) == plan["installed"], "TICK_COHORT_INSTALLED_DRIFT")
            state = {"schema_version": 1, "phase": "cancelled", "plan_sha256": plan["plan_sha256"],
                     "effects": {"restored_by_readback": True}}
            _write(attempt / "state.json", state)
            _write(host.directory / "cohort-release.json", state)
            return {"status": "cancelled"}
        host._boundary(plan)
        host.assert_protected(plan)
        host.bootout_requests = {}
        host.drains = {}
        for name, item in old.services.items():
            host.verify_release(Path(item.root), item.tag, item.commit)
            if item.label != new.services[name].label:
                require(host.definition_absent(new.services[name]), "TICK_COHORT_UNEXPECTED_OWNER")
            bootout = _read(attempt / ("bootout-" + name + ".json"))
            if bootout is not None:
                require(bootout == {"label": item.label, "pid": plan["installed"][name]["loaded_pid"]},
                        "TICK_COHORT_BOOTOUT_READBACK_REQUIRED")
                host.bootout_requests[name] = bootout
            park = _read(attempt / ("park-" + name + ".json"))
            control = _read(host.directory / f"{name}.handover.json")
            if park is not None:
                require(park.get("generation") == item.generation
                        and re.fullmatch(r"[0-9a-f]{32}", park.get("request_id", "")),
                        "TICK_COHORT_DRAIN_READBACK_REQUIRED")
                if control and control.get("request_id") == park["request_id"]:
                    if control.get("phase") == "drain":
                        host._check_parked_control(name, item, control)
                        host.drains[name] = park["request_id"]
                    else:
                        require(control.get("phase") == "cancelled", "TICK_COHORT_DRAIN_READBACK_REQUIRED")
        host.restore_old(plan)
        host._boundary(plan)
        host.assert_protected(plan)
        state = _read(attempt / "state.json")
        state["phase"] = "cancelled"
        state["effects"]["restored_by_readback"] = True
        _write(attempt / "state.json", state)
        _write(host.directory / "cohort-release.json", state)
        return {"status": "cancelled"}


def resume(host, plan):
    """Finish a proved new binding without a second CAS or fallback to old code."""
    with deployment_lock(runtime_dir=host.directory):
        proof = read_outcome(host, plan)
        if proof["registry"] == "new" and proof["phase"] == "switched":
            if not proof["pointer_current"]:
                host.verify_installed(registry(plan["new"]))
                host.assert_protected(plan)
                _write(host.directory / "cohort-release.json", _read(proof["attempt"] / "state.json"))
            return {"status": "switched"}
        require(proof["registry"] == "new" and proof["phase"] in {
            "committing", "committed", "consumers", "consumers_complete",
            "consumers_ready", "consumers_ready_complete", "feed", "feed_complete",
            "verified", "verified_complete", "calendars_on", "calendars_on_complete", "outcome_unknown",
        }, "TICK_COHORT_FORWARD_READBACK_REQUIRED")
        attempt = host.attempt = proof["attempt"]
        new = registry(plan["new"])
        assert_no_unknown_deployment(cohort_plan_sha256=plan["plan_sha256"])
        host.verify_installed(new)
        host.assert_protected(plan)
        host._boundary(plan)
        target = new.services["api"]
        host.verify_release(Path(target.root), target.tag, target.commit)
        state = _read(attempt / "state.json")
        host.deadline = monotonic() + plan["downtime_seconds"]
        for name in CALENDARS:
            BootstrapBackend()._assert_recovery_calendar_safe(plistlib.loads(host._plist(new.services[name])),
                                                              ahead_minutes=12)
        def release_parked(name):
            item = new.services[name]
            control = _read(host.directory / f"{name}.handover.json")
            if control and control.get("generation") == item.generation and control.get("phase") != "cancelled":
                host._check_parked_control(name, item, control)
                require(_read(attempt / ("start-" + name + ".json")) == {
                    "generation": item.generation, "label": item.label,
                } and not host.definition_absent(item), "TICK_COHORT_DRAIN_READBACK_REQUIRED")
                cancel_drain(name, request_id=control["request_id"], runtime_dir=host.directory)
        try:
            for name in CONSUMERS:
                release_parked(name)
            host.start_consumers(plan)
            host.consumers_ready(plan, None)
            release_parked("market-feed")
            host.start_feed(plan)
            verified = host.verify(plan, None)
            calendars = host.restore_calendars(plan)
            host.assert_protected(plan)
        except Exception:
            host.halt_unknown(plan)
            raise CohortError("TICK_COHORT_FORWARD_READBACK_REQUIRED") from None
        state["phase"] = "switched"
        state["effects"]["verified"] = verified
        state["effects"]["calendars_on"] = calendars
        _write(attempt / "state.json", state)
        _write(host.directory / "cohort-release.json", state)
        return {"status": "switched", "readback": verified}


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    make = sub.add_parser("plan")
    make.add_argument("--candidate-root", type=Path, required=True)
    make.add_argument("--tag", required=True)
    make.add_argument("--commit", required=True)
    for mode in ("apply", "read", "resume", "restore"):
        sub.add_parser(mode).add_argument("--plan", type=Path, required=True)
    args = parser.parse_args(argv)
    host = TickCohortHost()
    try:
        if args.mode == "plan":
            out = freeze(host, candidate_root=args.candidate_root, tag=args.tag, commit=args.commit)
        else:
            _, plan = _resolution_source(args.plan)
            if args.mode == "apply":
                out = apply_cohort(host, plan, same_redis_tick=True)
            elif args.mode == "resume":
                out = resume(host, plan)
            elif args.mode == "restore":
                out = restore(host, plan)
            else:
                report = read_outcome(host, plan)
                out = {k: v for k, v in report.items() if k != "attempt"}
        print(json.dumps(out, sort_keys=True))
        return 0
    except Exception as error:
        code = str(error) if isinstance(error, CohortError) else ""
        if re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", code) is None:
            code = "TICK_COHORT_OPERATION_BLOCKED"
        print(json.dumps({"status": "blocked", "code": code}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

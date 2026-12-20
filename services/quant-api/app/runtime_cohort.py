"""All-service stopped-world release. Never accepts mixed active contracts."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import stat
import os
from pathlib import Path
import re
from time import monotonic

from app.runtime_bindings import (
    ALERT_PREDECESSOR,
    RETIRED_ALERT_SERVICE,
    _ALERT_PREDECESSOR_CAPABILITY,
    _HISTORY_CAPABILITY,
    BindingRegistry,
    SERVICES,
    ServiceBinding,
    _read as read_plan,
)
from app.runtime_contracts import REQUIRED_SERVICES, OPTIONAL_CONTINUOUS
from app.runtime_handover import _read, _write, deployment_lock
from app.reference_trading.recovery_campaign import digest
from app.runtime_cohort_errors import CohortError

CONTINUOUS = ("market-feed", "live", "api", "web")


def continuous_services(bindings):
    """Core owners plus explicitly enabled optional owners; absent stays absent."""
    return tuple(name for name in CONTINUOUS if name in bindings.services) + tuple(
        name for name in sorted(OPTIONAL_CONTINUOUS)
        if name in bindings.services and bindings.services[name].enabled
    )


def complete_service_set(names):
    return REQUIRED_SERVICES <= set(names) <= SERVICES


CALENDARS = ("after-market", "late-provider-recovery", "weekly-audit")
TERMINAL = frozenset({"switched", "cancelled"})
TICK_COHORT_KIND = "same_redis_tick_cohort_v1"
ALERT_RETIREMENT_KIND = "same_redis_alert_retirement_v1"


COLD_CUTOVER_KIND = "stopped_runtime_alert_retirement_v1"
ALERT_RETIREMENT_KINDS = frozenset({ALERT_RETIREMENT_KIND, COLD_CUTOVER_KIND})


def cold_retirement_predecessor(services):
    """Only the verified split workplace produced by application v2.0.10."""
    ports = {"api", "web"}
    if not ports <= services.keys() or not complete_service_set(set(services) - {RETIRED_ALERT_SERVICE}):
        return False
    runtime = {name: row for name, row in services.items() if name not in ports}
    if RETIRED_ALERT_SERVICE not in runtime or "home-projection" not in runtime:
        return False
    generations = {row.generation for row in runtime.values()}
    return (
        len(generations) == 1 and len({row.root for row in runtime.values()}) == 1
        and all((row.tag, row.commit) == ALERT_PREDECESSOR for row in runtime.values())
        and all(row.enabled == (name != "home-projection") for name, row in runtime.items())
        and all(
            services[name].enabled and services[name].tag == "v2.0.10"
            and services[name].commit == "8b11b9aead5c7732bb939eaaa2d5e96b1a68887c"
            for name in ports
        )
        and len({(services[name].root, services[name].generation) for name in ports}) == 1
        and services["api"].generation > next(iter(generations))
    )


def retirement_predecessor(services):
    if (
        not complete_service_set(set(services) - {RETIRED_ALERT_SERVICE})
        or RETIRED_ALERT_SERVICE not in services
        or "home-projection" not in services
        or services["home-projection"].enabled
    ):
        return False
    return (
        all((item.tag, item.commit) == ALERT_PREDECESSOR for item in services.values())
        and all(item.enabled for name, item in services.items() if name not in OPTIONAL_CONTINUOUS)
        and len({item.generation for item in services.values()}) == 1
        and len({item.root for item in services.values()}) == 1
    )
WARMUP_SAFE_CODES = frozenset(
    {
        "COHORT_OPERATION_BLOCKED",
        "COHORT_CANDIDATE_SOURCE_IDENTITY_UNPROVEN",
        "CANONICAL_PUBLICATION_LAGGING",
        "CANONICAL_PUBLICATION_ENDPOINT_INVALID",
    }
)
WARMUP_CONDITIONS = frozenset(
    {
        "subprocess_timeout",
        "execution_failed",
        "output_invalid",
        "candidate_blocked",
        "source_identity",
    }
)


def require(value, code):
    if not value:
        raise CohortError(code)


def terminal_cohort_state(directory, state):
    if state.get("phase") not in TERMINAL:
        return False
    if "market_forward_sha256" not in state:
        return True
    from app.runtime_market_forward_recovery import verified_forward_pointer

    return verified_forward_pointer(directory, state)


def registry(value, *, historical=False, history_directory=None, history_verifier=None):
    from app.runtime_bindings import historical_binding

    require(historical or history_verifier is None, "COHORT_HISTORY_SCOPE_INVALID")
    capability = _HISTORY_CAPABILITY if historical else _ALERT_PREDECESSOR_CAPABILITY
    return BindingRegistry(
        1,
        {
            k: historical_binding(
                v, directory=history_directory, verifier=history_verifier
            )
            if historical
            else ServiceBinding(**v, _history=capability if k == RETIRED_ALERT_SERVICE else None)
            for k, v in value["services"].items()
        },
        _history=capability,
    )


def _release_layout(candidate_root, tag, previous, *, historical=False):
    """Accept managed worktree paths by repository identity, never by a guessed tag."""
    candidate = Path(candidate_root)
    roots = {candidate, *(Path(row.root) for row in previous.services.values())}
    if candidate.name == "release-" + tag and all(
        root.parent == candidate.parent for root in roots
    ):
        return  # Preserve the historical layout accepted by existing plans.
    try:
        from app.core.env import PROJECT_ROOT
        from app.runtime_repository import repository_common_dir

        common = repository_common_dir(PROJECT_ROOT)
        for root in roots:
            require(
                root.is_absolute() and root == root.resolve(),
                "COHORT_RELEASE_ROOT_INVALID",
            )
            if root.exists():
                require(
                    repository_common_dir(root) == common,
                    "COHORT_RELEASE_ROOT_INVALID",
                )
            else:
                # registry(historical=True) independently requires its archive proof.
                require(historical, "COHORT_RELEASE_ROOT_INVALID")
    except (OSError, ValueError):
        raise CohortError("COHORT_RELEASE_ROOT_INVALID") from None


def _market_host(host):
    # Production hosts must opt in explicitly. The ordinary one-instance host
    # compares stream IDs directly and cannot service this plan.
    methods = (
        "freeze_market_source_handover", "check_market_source_plan", "preserve_market_source",
        "stage_market_source", "check_staged_market_source", "verify_market_source_restore",
        "market_source_consumers_ready", "verify_market_source",
    )
    require(all(callable(getattr(host, name, None)) for name in methods),
            "COHORT_MARKET_SOURCE_HANDOVER_REQUIRED")


def _valid_market_intent(value):
    fields = {
        "old_instance", "target_instance", "old_day", "target_day", "catalog_sha256",
        "tqkq_sha256", "subing_sha256",
    }
    if type(value) is not dict or not (fields <= value.keys() <= fields | {"host_sha256", "account_policy"}):
        return False
    if "account_policy" in value and value["account_policy"] != "preserve_inactive":
        return False
    from datetime import date
    try:
        old_day, target_day = (date.fromisoformat(value[field]) for field in ("old_day", "target_day"))
    except (TypeError, ValueError):
        return False
    return (
        old_day.isoformat() == value["old_day"] and target_day.isoformat() == value["target_day"]
        and old_day < target_day and value["old_instance"] != value["target_instance"]
        and all(isinstance(value[field], str) and re.fullmatch(r"[0-9a-f]{64}", value[field])
                for field in value if field not in {"old_day", "target_day", "account_policy"})
    )


def _require_forward_application_release(tag, previous):
    from app.market_release_identity import APPLICATION_TAG, market_release_version

    def version(value):
        require(re.fullmatch(APPLICATION_TAG, value) is not None, "COHORT_TAG_INVALID")
        return tuple(map(int, value[1:].split(".")))

    old_versions = [
        version(binding.tag) for binding in (previous.services.values() if previous else ())
        if market_release_version(binding.tag) is None
    ]
    require(
        version(tag) > max(old_versions, default=(0, 0, 0)),
        "COHORT_FORWARD_RELEASE_REQUIRED",
    )



def _require_cohort_source(*, market_source, same_redis_tick):
    from app.market_data.market_foundation_scope import formal_minute_requested

    # A verified stopped-world transition may read the retired Tick source.
    # Its old release remains the authority for any old Tick deployment.
    require(not same_redis_tick, "COHORT_MARKET_SOURCE_HANDOVER_REQUIRED")
    if os.getenv("GUIYI_MARKET_SOURCE") == "rqdata_tick":
        require(market_source, "COHORT_MARKET_SOURCE_HANDOVER_REQUIRED")
    else:
        require(not formal_minute_requested(), "COHORT_MARKET_SOURCE_HANDOVER_REQUIRED")


def freeze_cohort(
        host, *, candidate_root, tag, commit, market_source=False, same_redis_tick=False, retire_alert=False, cold_cutover=False,
):
    _require_cohort_source(market_source=market_source, same_redis_tick=same_redis_tick)
    if market_source:
        _market_host(host)
    require(not retire_alert or same_redis_tick, "ALERT_RETIREMENT_SAME_REDIS_REQUIRED")
    previous = host.bindings()
    require(not cold_cutover or retire_alert, "COLD_CUTOVER_RETIREMENT_REQUIRED")
    valid_topology = (cold_retirement_predecessor if cold_cutover else
                      retirement_predecessor if retire_alert else complete_service_set)
    require(
        previous is not None and valid_topology(previous.services),
        "COHORT_SERVICE_SET_INVALID",
    )
    state = _read(host.directory / "cohort-release.json")
    require(
        state is None or terminal_cohort_state(host.directory, state),
        "COHORT_RECOVERY_READBACK_REQUIRED",
    )
    _release_layout(candidate_root, tag, previous)
    host.verify_release(candidate_root, tag, commit)

    _require_forward_application_release(tag, previous)
    contracts = host.contracts(candidate_root)
    for old in previous.services.values():
        host.verify_release(Path(old.root), old.tag, old.commit)
    generation = max(v.generation for v in previous.services.values()) + 1
    new = BindingRegistry(
        1,
        {
            k: replace(
                v,
                root=str(candidate_root),
                tag=tag,
                commit=commit,
                contracts=contracts,
                generation=generation,
                launchd_label=None,
            )
            for k, v in previous.services.items()
            if not retire_alert or k != RETIRED_ALERT_SERVICE
        },
    )
    now = host.now()
    result = {
        "schema_version": 1,
        "kind": COLD_CUTOVER_KIND if cold_cutover else ALERT_RETIREMENT_KIND if retire_alert else (
            TICK_COHORT_KIND if same_redis_tick else "stopped_world_release_v1"
        ),
        "old": asdict(previous),
        "new": asdict(new),
        "registry_sha256": host.binding_hash(),
        "protected": host.protected(previous),
        "installed": host.installed(previous),
        "window": host.session_proof(),
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=15)).isoformat(),
        "downtime_seconds": 600,
    }
    if not retire_alert and any(
        value.contracts["db"] != contracts["db"] for value in previous.services.values()
    ):
        verifier = getattr(host, "schema_compatibility", None)
        require(callable(verifier), "COHORT_SCHEMA_CHANGE_UNSUPPORTED")
        result["schema_compatibility"] = verifier(previous, new)
    if market_source:
        intent = host.freeze_market_source_handover(previous, new, result["window"])
        require(_valid_market_intent(intent), "COHORT_MARKET_SOURCE_PLAN_INVALID")
        result["market_source_handover"] = intent
    if same_redis_tick:
        result["tick"] = host.tick_intent(result)
    result["plan_sha256"] = digest(result)
    return result


def _valid_tick_archive_window(window, transition):
    day = window.get("day")
    next_day = transition.get("next_trading_day")
    try:
        first = date.fromisoformat(day)
        second = date.fromisoformat(next_day)
    except (TypeError, ValueError):
        return False
    return day == first.isoformat() and next_day == second.isoformat() and second > first and all(
        isinstance(transition.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", transition[key])
        for key in ("next_catalog_sha256", "next_session_sha256")
    )


def validate(
    plan, now, *, historical=False, history_directory=None, history_verifier=None,
    allow_market_source=False, same_redis_tick=False,
):
    try:
        retire_alert = plan["kind"] in ALERT_RETIREMENT_KINDS
        allowed_kinds = {TICK_COHORT_KIND, *ALERT_RETIREMENT_KINDS} if same_redis_tick else {"stopped_world_release_v1"}
        require(
            plan["schema_version"] == 1
            and plan["kind"] in allowed_kinds
            and plan["plan_sha256"]
            == digest({k: v for k, v in plan.items() if k != "plan_sha256"}),
            "COHORT_PLAN_INVALID",
        )
        require(
            datetime.fromisoformat(plan["expires_at"])
            - datetime.fromisoformat(plan["created_at"])
            == timedelta(minutes=15),
            "COHORT_TTL_INVALID",
        )
        require(
            datetime.fromisoformat(plan["created_at"])
            <= now
            < datetime.fromisoformat(plan["expires_at"]),
            "COHORT_PLAN_EXPIRED",
        )
        old, new = (
            registry(
                plan[key],
                historical=historical,
                history_directory=history_directory,
                history_verifier=history_verifier,
            )
            for key in ("old", "new")
        )
        old_names, new_names = set(old.services), set(new.services)
        if retire_alert:
            predecessor = cold_retirement_predecessor if plan["kind"] == COLD_CUTOVER_KIND else retirement_predecessor
            valid_topology = predecessor(old.services) and old_names - {RETIRED_ALERT_SERVICE} == new_names
        elif historical:
            valid_topology = old_names == new_names and complete_service_set(old_names - {RETIRED_ALERT_SERVICE, "reference-worker"})
        else:
            valid_topology = old_names == new_names and complete_service_set(old_names)
        require(valid_topology, "COHORT_SERVICE_SET_INVALID")
        if same_redis_tick:
            require(
                complete_service_set(new_names - {"reference-worker"} if historical else new_names)
                and not retire_alert
                and all(new.services[k].enabled for k in REQUIRED_SERVICES)
                and isinstance(plan.get("tick"), dict)
                and not {"reference_receiving_handover", "market_source_handover"} & plan.keys()
                and (not retire_alert or "schema_compatibility" not in plan),
                "TICK_COHORT_PLAN_INVALID",
            )
        window = plan["window"]
        if "after_archive" in window:
            transition = window["after_archive"]
            require(
                same_redis_tick and not retire_alert
                and type(transition) is dict
                and set(transition) == {"next_trading_day", "next_catalog_sha256", "next_session_sha256"}
                and _valid_tick_archive_window(window, transition)
                and isinstance(plan["tick"].get("frontier"), dict)
                and isinstance(plan["tick"]["frontier"].get("journals"), dict)
                and isinstance(plan["tick"]["frontier"]["journals"].get("after_archive"), dict),
                "TICK_COHORT_ARCHIVE_PLAN_INVALID",
            )
        require(plan["downtime_seconds"] == 600, "COHORT_BUDGET_INVALID")
        require(
            all(old.services[k].enabled for k in CONTINUOUS),
            "COHORT_CONTINUOUS_DISABLED_UNSUPPORTED",
        )
        targets = {
            (v.root, v.tag, v.commit, v.generation) for v in new.services.values()
        }
        require(len(targets) == 1, "COHORT_TARGET_INVALID")
        target = next(iter(new.services.values()))
        _release_layout(target.root, target.tag, old, historical=historical)
        for key, value in new.services.items():
            require(
                value.enabled == old.services[key].enabled
                and value.launchd_label is None
                and value.generation
                == max(v.generation for v in old.services.values()) + 1,
                "COHORT_TARGET_INVALID",
            )
        require(
            len({tuple(sorted(v.contracts.items())) for v in new.services.values()})
            == 1,
            "COHORT_TARGET_CONTRACTS_INVALID",
        )
        changed = {
            value.contracts["db"]
            for key, value in old.services.items()
            if target.contracts["db"] != value.contracts["db"]
        }
        if retire_alert:
            from app.runtime_workstation_schema import HEAD

            require(
                plan["tick"].get("schema") == HEAD
                and isinstance(plan["tick"].get("frontier"), dict)
                and isinstance(plan["tick"]["frontier"].get("retired_alert"), dict),
                "ALERT_RETIREMENT_EVIDENCE_REQUIRED",
            )
        elif changed:
            from app.runtime_schema_compatibility import (
                validate_transition_proof,
                SchemaCompatibilityError,
            )

            proof = plan.get("schema_compatibility")
            require(
                isinstance(proof, dict) and set(proof) == changed,
                "COHORT_SCHEMA_CHANGE_UNSUPPORTED",
            )
            for fingerprint in changed:
                if same_redis_tick:
                    from app.runtime_workstation_schema import (
                        HEAD, journal_schema_transition, reference_autogenerate_transition,
                    )

                    require(plan["tick"].get("schema") == HEAD and proof[fingerprint] in (
                                journal_schema_transition(fingerprint, target.contracts["db"]),
                                reference_autogenerate_transition(fingerprint, target.contracts["db"]),
                            ),
                            "TICK_COHORT_SCHEMA_CHANGE_UNSUPPORTED")
                    continue
                try:
                    validate_transition_proof(
                        proof[fingerprint],
                        old_db=fingerprint,
                        new_db=target.contracts["db"],
                    )
                except SchemaCompatibilityError:
                    raise CohortError("COHORT_SCHEMA_CHANGE_UNSUPPORTED") from None
        else:
            require(
                "schema_compatibility" not in plan, "COHORT_SCHEMA_PROOF_UNEXPECTED"
            )
        if "market_source_handover" in plan:
            require(allow_market_source, "COHORT_MARKET_SOURCE_RECOVERY_REQUIRED")
            require(
                _valid_market_intent(plan["market_source_handover"]),
                "COHORT_MARKET_SOURCE_PLAN_INVALID",
            )
        # Previously sealed receipts retain their own topology and intent. Never
        # accept that extension for a live handover, even with a recomputed hash.
        if historical and "reference-worker" in old_names:
            require(old.services["reference-worker"].enabled, "COHORT_CONTINUOUS_DISABLED_UNSUPPORTED")
        if "reference_receiving_handover" in plan:
            require(historical and "reference-worker" in old_names and "market_source_handover" not in plan,
                    "COHORT_PLAN_INVALID")
            from app.reference_trading.receiving_handover import valid_receiving_handover_intent

            require(valid_receiving_handover_intent(
                plan["reference_receiving_handover"], target=asdict(new.services["reference-worker"])
            ), "COHORT_REFERENCE_BACKLOG_UNPROVEN")
        _require_forward_application_release(next(iter(new.services.values())).tag, old)
        return old, new
    except (KeyError, TypeError, OverflowError) as error:
        raise CohortError("COHORT_PLAN_INVALID") from error


def _check_schema(host, plan):
    if "schema_compatibility" in plan:
        verifier = getattr(host, "check_schema_compatibility", None)
        require(callable(verifier), "COHORT_SCHEMA_CHANGE_UNSUPPORTED")
        verifier(plan)


def apply_cohort(host, plan, *, same_redis_tick=False):
    market_source = "market_source_handover" in plan
    _require_cohort_source(market_source=market_source, same_redis_tick=same_redis_tick)

    def validate_current():
        return validate(plan, host.now(), allow_market_source=market_source, same_redis_tick=same_redis_tick)

    old, _new = validate_current()
    if market_source:
        _market_host(host)
    from contextlib import nullcontext
    account_guards = getattr(host, "market_account_guards", nullcontext) if market_source else nullcontext
    with deployment_lock(runtime_dir=host.directory), account_guards():
        current = _read(host.directory / "cohort-release.json")
        require(
            current is None or terminal_cohort_state(host.directory, current),
            "COHORT_RECOVERY_READBACK_REQUIRED",
        )
        require(
            host.bindings() == old and host.binding_hash() == plan["registry_sha256"],
            "COHORT_REGISTRY_DRIFT",
        )
        host.check_plan(plan)
        if market_source:
            host.check_market_source_plan(plan)
        _check_schema(host, plan)
        attempts = host.directory / "cohort-attempts"
        require(not attempts.is_symlink(), "COHORT_ATTEMPT_DIRECTORY_UNSAFE")
        attempts.mkdir(mode=0o700, exist_ok=True)
        metadata = attempts.lstat()
        require(
            attempts.resolve() == attempts
            and stat.S_ISDIR(metadata.st_mode)
            and metadata.st_uid == os.getuid()
            and stat.S_IMODE(metadata.st_mode) == 0o700,
            "COHORT_ATTEMPT_DIRECTORY_UNSAFE",
        )
        attempt = attempts / plan["plan_sha256"]
        try:
            attempt.mkdir(mode=0o700)
        except FileExistsError:
            raise CohortError("COHORT_ATTEMPT_CONSUMED") from None
        # Retain the exact consumed intent before the first service effect.
        # Historical attempts are never backfilled; their original public plan
        # remains authoritative where no private copy was created at the time.
        _write(attempt / "plan.json", plan)
        require(
            _resolution_source(attempt / "plan.json")[1] == plan,
            "COHORT_PLAN_PERSISTENCE_UNPROVEN",
        )
        state = {
            "schema_version": 1,
            "plan_sha256": plan["plan_sha256"],
            "phase": "claimed",
            "effects": {},
        }

        def persist(phase):
            state["phase"] = phase
            _write(attempt / "state.json", state)
            _write(host.directory / "cohort-release.json", state)

        persist("claimed")
        committed = False
        suspended = False
        try:
            state["effects"]["prewarm"] = host.prewarm(plan)
            persist("prewarmed")
            host.check_plan(plan)
            validate_current()
            host.deadline = monotonic() + plan["downtime_seconds"]

            def step(name, action):
                require(monotonic() < host.deadline, "COHORT_DOWNTIME_EXCEEDED")
                persist(name)
                result = action()
                state["effects"][name] = result
                persist(name + "_complete")
                return result

            suspended = True
            step("calendars_off", lambda: host.suspend_calendars(plan))
            proof = step("drain", lambda: host.drain(plan))
            with host.guards(plan):
                _check_schema(
                    host, plan
                )  # Fresh installed proof before any owner stop.
                step("old_exited", lambda: host.stop_old(plan, proof))
                step("preserve", lambda: host.preserve(plan, attempt))
                if market_source:
                    retained = step("market_source_preserve",
                                    lambda: host.preserve_market_source(plan, proof, attempt))
                    staged = step("market_source_stage",
                                  lambda: host.stage_market_source(plan, proof, retained))
                step("install", lambda: host.install(plan, attempt))
                validate_current()
                require(monotonic() < host.deadline, "COHORT_DOWNTIME_EXCEEDED")
                _check_schema(
                    host, plan
                )  # Revalidate after install, before CAS intent.
                if market_source:
                    host.check_staged_market_source(plan, proof, retained, staged)
                validate_current()
                require(monotonic() < host.deadline, "COHORT_DOWNTIME_EXCEEDED")
                persist("committing")
                committed = True  # Unknown CAS result is never an automatic rollback.
                host.commit(plan)
                persist("committed")
            step("consumers", lambda: host.start_consumers(plan))
            consumers_ready = host.market_source_consumers_ready if market_source else host.consumers_ready
            verify = host.verify_market_source if market_source else host.verify
            step("consumers_ready", lambda: consumers_ready(plan, proof))
            step("feed", lambda: host.start_feed(plan))
            readback = step("verified", lambda: verify(plan, proof))
            step("calendars_on", lambda: host.restore_calendars(plan))
            host.assert_protected(plan)
            persist("switched")
            return {"status": "switched", "readback": readback}
        except Exception as error:
            if getattr(host, "bootout_requests", None):
                state["effects"]["bootout_requests"] = dict(host.bootout_requests)
            state["error_type"] = type(error).__name__
            state["failed_phase"] = state["phase"]
            # Preserve only our bounded protocol code, never arbitrary exception
            # text (which can contain private connection or provider details).
            if isinstance(error, CohortError) and re.fullmatch(
                r"[A-Z][A-Z0-9_]{0,127}", str(error)
            ):
                state["error_code"] = str(error)
                failed_service = getattr(error, "service", None)
                if failed_service in (*CONTINUOUS, *OPTIONAL_CONTINUOUS):
                    state["failed_service"] = failed_service
                    condition = getattr(error, "warmup_condition", None)
                    if condition in WARMUP_CONDITIONS:
                        code = getattr(error, "warmup_code", None)
                        state["warmup_diagnostic"] = {
                            "condition": condition,
                            "code": code
                            if code is None
                            or isinstance(code, str)
                            and code in WARMUP_SAFE_CODES
                            else "COHORT_OPERATION_BLOCKED",
                        }
            if committed:
                try:
                    persist("outcome_unknown")
                finally:
                    try:
                        host.halt_unknown(plan)
                    except Exception:
                        pass  # Keep the nonterminal journal; only independent readback may resolve it.
                raise CohortError("COHORT_OUTCOME_UNKNOWN_READBACK_REQUIRED") from None
            try:
                if suspended:
                    if market_source:
                        # A lost stage reply has no completion effect. The
                        # durable phase, not host process memory, fences restore.
                        require(
                            state["failed_phase"] != "market_source_stage"
                            or "market_source_stage" in state["effects"],
                            "MARKET_SOURCE_STAGE_READBACK_REQUIRED",
                        )
                        require(host.bindings() == old and host.binding_hash() == plan["registry_sha256"],
                                "COHORT_REGISTRY_DRIFT")
                        host.verify_market_source_restore(plan, state["effects"])
                    host.restore_old(plan)
                persist("cancelled")
            except Exception:
                persist("restore_unknown")
                raise CohortError("COHORT_RESTORE_UNKNOWN_READBACK_REQUIRED") from None
            raise CohortError("COHORT_PRECONDITION_CANCELLED") from None


def _resolution_source(path):
    raw = read_plan(path)
    require(raw is not None, "COHORT_RESOLUTION_SOURCE_MISSING")
    try:

        def unique(pairs):
            result = {}
            for key, value in pairs:
                require(key not in result, "COHORT_RESOLUTION_SOURCE_INVALID")
                result[key] = value
            return result

        value = json.loads(raw, object_pairs_hook=unique)
        require(isinstance(value, dict), "COHORT_RESOLUTION_SOURCE_INVALID")
    except (ValueError, UnicodeError):
        raise CohortError("COHORT_RESOLUTION_SOURCE_INVALID") from None
    return raw, value


def _sync_resolution_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def market_source_recovery_direction(plan, state, observed_registry):
    """Classify an independent registry readback without starting either source."""
    require("market_source_handover" in plan, "COHORT_MARKET_SOURCE_PLAN_INVALID")
    old, new = validate(plan, datetime.fromisoformat(plan["created_at"]), allow_market_source=True)
    post_intent = {
        "committing", "committed", "consumers", "consumers_complete", "consumers_ready",
        "consumers_ready_complete", "feed", "feed_complete", "verified", "verified_complete",
        "calendars_on", "calendars_on_complete", "outcome_unknown",
    }
    pre_intent = {
        "claimed", "prewarmed", "calendars_off", "calendars_off_complete", "drain", "drain_complete",
        "old_exited", "old_exited_complete", "preserve", "preserve_complete", "market_source_preserve",
        "market_source_preserve_complete", "market_source_stage", "market_source_stage_complete",
        "install", "install_complete", "restore_unknown",
    }
    phase = state.get("phase")
    require(
        state.get("schema_version") == 1 and state.get("plan_sha256") == plan["plan_sha256"]
        and phase in (pre_intent | post_intent),
        "COHORT_MARKET_SOURCE_RECOVERY_REQUIRED",
    )
    if observed_registry == new and phase in post_intent:
        return "forward_only"
    if observed_registry == old and phase in pre_intent:
        return "target_readback_required"
    return "binding_readback_required"


def resolve_restored_cohort(host, plan_path):
    """Audit an externally restored pre-CAS attempt; never execute its plan."""
    with deployment_lock(runtime_dir=host.directory):
        plan_raw, plan = _resolution_source(Path(plan_path))
        require("market_source_handover" not in plan, "COHORT_MARKET_SOURCE_RECOVERY_REQUIRED")
        # Reuse all identity/contract validation at the historical creation time.
        # Expiry is ignored only in this audit; apply_cohort has no such bypass.
        created = datetime.fromisoformat(plan["created_at"])
        require(created <= host.now(), "COHORT_PLAN_INVALID")
        old, _new = validate(plan, created)
        require(
            host.bindings() == old and host.binding_hash() == plan["registry_sha256"],
            "COHORT_REGISTRY_DRIFT",
        )
        attempt = host.directory / "cohort-attempts" / plan["plan_sha256"]
        for directory in (attempt.parent, attempt):
            info = directory.lstat()
            require(
                directory.resolve() == directory
                and stat.S_ISDIR(info.st_mode)
                and info.st_uid == os.getuid()
                and stat.S_IMODE(info.st_mode) == 0o700,
                "COHORT_ATTEMPT_DIRECTORY_UNSAFE",
            )
        global_path, state_path = (
            host.directory / "cohort-release.json",
            attempt / "state.json",
        )
        global_raw, global_state = _resolution_source(global_path)
        attempt_raw, attempt_state = _resolution_source(state_path)
        allowed = {
            "prewarm",
            "calendars_off",
            "drain",
            "old_exited",
            "preserve",
            "install",
            "bootout_requests",
        }
        for state in (global_state, attempt_state):
            require(
                state.get("schema_version") == 1
                and state.get("phase") == "restore_unknown"
                and state.get("plan_sha256") == plan["plan_sha256"]
                and isinstance(state.get("effects"), dict)
                and set(state["effects"]) <= allowed,
                "COHORT_PRECOMMIT_RESTORE_REQUIRED",
            )
        require(global_state == attempt_state, "COHORT_RESOLUTION_STATE_MISMATCH")
        sources = (
            (Path(plan_path), plan_raw),
            (global_path, global_raw),
            (state_path, attempt_raw),
        )

        def unchanged():
            for path, expected in sources:
                require(read_plan(path) == expected, "COHORT_RESOLUTION_SOURCE_DRIFT")
            require(
                host.bindings() == old
                and host.binding_hash() == plan["registry_sha256"],
                "COHORT_REGISTRY_DRIFT",
            )

        proof = host.verify_old_restored(plan)
        require(
            isinstance(proof, dict)
            and re.fullmatch(r"[0-9a-f]{64}", proof.get("identity_sha256", ""))
            is not None,
            "COHORT_RESTORE_PROOF_INVALID",
        )
        unchanged()
        receipt_path = attempt / "recovery-readback.json"
        receipt = {
            "schema_version": 1,
            "kind": "precommit_restore_readback",
            "plan_sha256": plan["plan_sha256"],
            "source_plan_sha256": sha256(plan_raw).hexdigest(),
            "source_global_sha256": sha256(global_raw).hexdigest(),
            "source_attempt_sha256": sha256(attempt_raw).hexdigest(),
            "observed_at": host.now().isoformat(),
            "proof": proof,
        }
        if os.path.lexists(receipt_path):
            receipt_raw, existing = _resolution_source(receipt_path)
            require(
                all(
                    existing.get(key) == value
                    for key, value in receipt.items()
                    if key not in {"observed_at", "proof"}
                )
                and isinstance(existing.get("proof"), dict)
                and existing["proof"].get("identity_sha256")
                == proof["identity_sha256"],
                "COHORT_RESOLUTION_RECEIPT_MISMATCH",
            )
        else:
            receipt_raw = (
                json.dumps(receipt, sort_keys=True, indent=2) + "\n"
            ).encode()
            fd = os.open(
                receipt_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
            )
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(receipt_raw)
                    stream.flush()
                    os.fsync(stream.fileno())
            except OSError:
                require(
                    read_plan(receipt_path) == receipt_raw,
                    "COHORT_RESOLUTION_RECEIPT_WRITE_UNKNOWN",
                )
        require(
            read_plan(receipt_path) == receipt_raw, "COHORT_RESOLUTION_RECEIPT_DRIFT"
        )
        # Also sync a complete receipt recovered after an uncertain write.
        fd = os.open(receipt_path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        _sync_resolution_directory(attempt)
        unchanged()
        receipt_sha = sha256(receipt_raw).hexdigest()
        resolved = {
            **global_state,
            "phase": "cancelled",
            "resolution": {
                "kind": "precommit_restore_readback",
                "receipt_sha256": receipt_sha,
                "source_global_sha256": sha256(global_raw).hexdigest(),
                "source_attempt_sha256": sha256(attempt_raw).hexdigest(),
            },
        }
        try:
            _write(global_path, resolved)
        except OSError:
            # A failed fsync/return is not permission to replay the pointer write.
            _raw, observed = _resolution_source(global_path)
            require(observed == resolved, "COHORT_RESOLUTION_WRITE_UNKNOWN")
        _raw, observed = _resolution_source(global_path)
        require(
            observed == resolved and read_plan(state_path) == attempt_raw,
            "COHORT_RESOLUTION_WRITE_UNKNOWN",
        )
        return {
            "status": "cancelled",
            "plan_sha256": plan["plan_sha256"],
            "receipt_sha256": receipt_sha,
            "original_attempt_preserved": True,
        }


def _reexec_market_source_controller():
    import sys

    # Dependency modules capture their settings on import. Re-run the binding
    # proof with clean client instances after loading the private profile.
    marker = "GUIYI_COHORT_CONTROLLER_REEXEC"
    if os.environ.pop(marker, None) == "1":
        return
    env = {**os.environ, marker: "1"}
    os.execve(sys.executable, [sys.executable, "-I", "-B", "-m", "app.runtime_cohort", *sys.argv[1:]], env)


def _verify_market_binding(*, archive_root: Path | None = None) -> dict:
    """Prove the formal receipt source without calculating or polling Live."""
    from datetime import UTC
    from app.db.session import engine
    from app.market_data.composition import canonical_root
    from app.market_data.market_archive import current_retained_receipt, current_scope_receipt, formal_archive_root
    from app.market_data.market_foundation_scope import require_formal_minute_binding
    from app.market_data.operational_universe import load_operational_products
    from app.redis_connections import get_redis_connection

    with get_redis_connection() as redis:
        binding = require_formal_minute_binding(redis, engine.url, canonical_root())
    receipt = current_scope_receipt(
        current_retained_receipt(
            formal_archive_root() if archive_root is None else archive_root, now=datetime.now(UTC),
        ),
        set(load_operational_products()),
    )
    return {"receipt_only": True, "binding": binding,
            "receipt": None if receipt is None else receipt.identity, "natural_archive_verified": False}


def main(argv=None, *, prepare_controller=None):
    import argparse
    from app.runtime_cohort_host import CohortHost

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("plan", "plan-market-source"):
        p = sub.add_parser(mode)
        p.add_argument("--candidate-root", required=True, type=Path)
        p.add_argument("--tag", required=True)
        p.add_argument("--commit", required=True)
    for mode in ("apply-plan", "apply-market-source", "recover-market-source-forward"):
        p = sub.add_parser(mode)
        p.add_argument("--plan", required=True, type=Path)
    p = sub.add_parser("resolve-restored")
    p.add_argument("--plan", required=True, type=Path)
    p = sub.add_parser("warmup")
    p.add_argument("service", choices=(*CONTINUOUS, *sorted(OPTIONAL_CONTINUOUS),
                                      "market-source-staged", "market-direct-staged"))
    p.add_argument("--active-trading-day", type=date.fromisoformat)
    args = parser.parse_args(argv)
    try:
        if args.mode == "warmup":
            from app.runtime_deployment import warmup_service
            import guiyi_quant
            from app.core.env import PROJECT_ROOT
            from app.version import APP_VERSION

            active_day = args.active_trading_day
            require(active_day is None or args.service == "market-direct-staged", "COHORT_SESSION_CHANGED")
            if args.service in {"market-source-staged", "market-direct-staged"}:
                from app.db.session import SessionLocal
                from app.db.readonly import readonly_transaction
                from app.market_data.composition import build_market_feed_service
                from app.market_data.market_foundation_scope import formal_minute_requested
                from datetime import UTC

                require(formal_minute_requested(), "COHORT_MARKET_SOURCE_HANDOVER_REQUIRED")
                with SessionLocal() as session, readonly_transaction(session, timeout_seconds=20):
                    feed = build_market_feed_service(session)
                    if active_day is None:
                        require(feed.quiescent(datetime.now(UTC)), "MARKET_SOURCE_STAGED_FEED_NOT_QUIESCENT")
                    else:
                        from app.market_data.market_feed import _formal_rank1_conflict
                        from app.market_data.market_phase import MarketPhase

                        subscriptions = feed._store.subscriptions(active_day)
                        now = datetime.now(UTC)
                        require(feed._provider is None and feed.source_stream.registered_day("live") == active_day
                                and subscriptions is not None and set(subscriptions) == set(feed._products)
                                and _formal_rank1_conflict(feed, active_day, subscriptions) is None
                                and any(phase.trading_day == active_day and phase.phase is MarketPhase.TRADING
                                        for phase in feed._phases(now).values()),
                                "MARKET_SOURCE_STAGED_FEED_NOT_QUIESCENT")
                if args.service == "market-direct-staged":
                    from app.market_data.market_archive import formal_archive_directory

                    proof = _verify_market_binding(archive_root=formal_archive_directory())
                    if active_day is not None:
                        proof = {**proof, "active_day": active_day.isoformat()}
                else:
                    proof = _verify_market_binding()
            else:
                proof = warmup_service(args.service)
            print(
                json.dumps(
                    {
                        "status": "ready",
                        "service": args.service,
                        "proof": proof,
                        "source_roots": {
                            "app": str(Path(__file__).resolve()),
                            "core": str(Path(guiyi_quant.__file__).resolve()),
                            "project_root": str(PROJECT_ROOT),
                            "version": APP_VERSION,
                        },
                    }
                )
            )
            return 0
        market_source = args.mode in {"plan-market-source", "apply-market-source"}
        plan = None
        if args.mode in {"apply-plan", "apply-market-source"}:
            raw = read_plan(args.plan)
            require(raw is not None, "COHORT_PLAN_MISSING")
            plan = json.loads(raw)
            require(isinstance(plan, dict), "COHORT_PLAN_INVALID")
            require(("market_source_handover" in plan) == market_source,
                    "COHORT_MARKET_SOURCE_HANDOVER_REQUIRED")
        forward = args.mode == "recover-market-source-forward"
        if market_source or forward:
            from app.runtime_market_cohort_host import MarketCohortHost

            host = MarketCohortHost()
            if market_source:
                if args.mode == "apply-market-source":
                    require(plan["market_source_handover"].get("account_policy") == "preserve_inactive",
                            "MARKET_SOURCE_EXPLICIT_INACTIVE_POLICY_REQUIRED")
                host.preserve_inactive_accounts = True
                host.configure_controller()
                if prepare_controller is not None:
                    prepare_controller()
        else:
            host = CohortHost()
        if forward:
            from app.runtime_market_forward_recovery import recover_market_source_forward

            result = recover_market_source_forward(
                host, args.plan, prepare_controller=prepare_controller, require_inactive_policy=True,
            )
        elif args.mode in {"plan", "plan-market-source"}:
            result = freeze_cohort(
                host,
                candidate_root=args.candidate_root,
                tag=args.tag,
                commit=args.commit,
                market_source=market_source,
            )
        elif args.mode == "resolve-restored":
            result = resolve_restored_cohort(host, args.plan)
        else:
            result = apply_cohort(host, plan)
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception as error:
        warmup_code = getattr(error, "code", None)
        if not isinstance(warmup_code, str) or warmup_code not in WARMUP_SAFE_CODES:
            warmup_code = str(error) if str(error) in WARMUP_SAFE_CODES else None
        code = (
            warmup_code
            if args.mode == "warmup" and warmup_code
            else str(error)
            if isinstance(error, CohortError)
            else type(error).__name__
        )
        code = (
            code
            if re.fullmatch("[A-Z][A-Z0-9_]+", code or "")
            else "COHORT_OPERATION_BLOCKED"
        )
        print(json.dumps({"status": "blocked", "code": code}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main(prepare_controller=_reexec_market_source_controller))

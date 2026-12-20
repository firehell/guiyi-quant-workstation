"""Historical cohort recovery journal protocol.

The legacy 60-product launchd host and its CLI are retired. The inventory
reader verifies sealed attempts and predecessor proofs with their original
intake vocabulary. Current minute recovery lives in runtime_market_forward_recovery.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from time import monotonic
from zoneinfo import ZoneInfo

from app.runtime_cohort import (
    CohortError,
    registry,
    require,
    validate as validate_cohort,
    _resolution_source,
    _sync_resolution_directory,
)
from app.runtime_handover import _write, deployment_lock
from app.reference_trading.recovery_campaign import digest

from contextlib import ExitStack, nullcontext
from app.runtime_cohort import continuous_services as continuous_services, OPTIONAL_CONTINUOUS, CONTINUOUS, CALENDARS
from app.runtime_handover import _read as _read, owner_lock_available as owner_lock_available

KIND = "postcas_forward_recovery_v1"
STOPPED_RESUME_BUDGET_SECONDS = 1200
STOPPED_RESUME_VALIDITY = timedelta(minutes=30)
ORIGINAL_FEED_SOURCE = "original_cohort_verified_feed_halt_v1"
ORIGINAL_FEED_MODE = "original_verified_feed_halt_v1"

VERIFICATION_SUBSTEPS = frozenset(
    {
        "session_authority",
        "owner_readiness",
        "calculation_boundary",
        "receiving_snapshot",
        "receiving_continuity",
        "receiving_liveness",
        "fixed_identity",
        "deployment_identity",
        "api_http",
        "web_http",
        "post_step_guards",
        "budget",
    }
)
VERIFICATION_TIMES = (
    "observed_at",
    "before_sampled_at",
    "before_owner_cycle_at",
    "current_sampled_at",
    "current_owner_cycle_at",
)


def _safe_verification_diagnostic(host):
    value = getattr(host, "_forward_diagnostic", None)
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("substep"), str)
        or value["substep"] not in VERIFICATION_SUBSTEPS
    ):
        return None
    result = {"substep": value["substep"]}
    for key in VERIFICATION_TIMES:
        raw = value.get(key)
        if not isinstance(raw, str) or len(raw) > 40:
            continue
        try:
            at = datetime.fromisoformat(raw)
            if at.tzinfo is not None and at.utcoffset() is not None:
                result[key] = at.isoformat()
        except ValueError:
            pass
    for key, allowed in {
        "reason": {
            "owner_unavailable",
            "service_not_ready",
            "progress_pending",
            "http_unavailable",
            "reference_report_incomplete",
            "receiving_pair_pending",
            "calculation_pending",
            "calculation_unknown",
            "receiving_pair_expired",
            "receiving_cycle_stale",
        },
        "service": frozenset((*CONTINUOUS, *OPTIONAL_CONTINUOUS)),
        "report_stage": {
            "cycle",
            "receiving_cycle",
            "scan",
            "draining",
            "drained",
            "error",
        },
    }.items():
        if isinstance(value.get(key), str) and value[key] in allowed:
            result[key] = value[key]
    for key in ("pending_count", "unknown_count"):
        if type(value.get(key)) is int and 0 <= value[key] <= 2**63 - 1:
            result[key] = value[key]
    return result


def _verification_substep(host, name, *, before=None, current=None, **facts):
    diagnostic = {
        **{
            key: value
            for key, value in (_safe_verification_diagnostic(host) or {}).items()
            if key in VERIFICATION_TIMES
        },
        "substep": name,
        "observed_at": host.now().isoformat(),
    }
    for prefix, sample in (("before", before), ("current", current)):
        if isinstance(sample, dict):
            for key in ("sampled_at", "owner_cycle_at"):
                diagnostic[prefix + "_" + key] = sample.get(key)
    diagnostic.update(facts)
    host._forward_diagnostic = diagnostic


def _registered_next_session(windows, next_start, now):
    """A prepared day may precede the first Session of day-only products."""
    try:
        return (
            next_start is not None
            and bool(windows)
            and all(now < window.start < window.end for window in windows)
            and min(window.start for window in windows) == next_start
        )
    except (AttributeError, TypeError, ValueError):
        return False


def prove_same_generation_startup(
    *, now, products, resolver, registered_day, subscriptions, dominant, sessions,
    with_valid_until=False, closed_cleanup=None,
):
    """Read the existing normal startup facts; never initialize day or subscriptions."""
    from app.market_data.market_phase import MarketPhase
    from app.market_data.domain import normalize_contract_for_symbol

    cleaned = subscriptions is None and callable(closed_cleanup)
    cleanup = closed_cleanup() if cleaned else None
    require(
        not cleaned or isinstance(cleanup, dict)
        and cleanup.get("status") == "CLOSED_CLEANED"
        and cleanup.get("trading_day") == registered_day.isoformat()
        and cleanup.get("cleanup_verified") is True
        and cleanup.get("subscription_present") is False
        and cleanup.get("remaining_bar_keys") == 0
        and cleanup.get("pending_count") == 0
        and cleanup.get("natural_bar_verified") is False,
        "COHORT_FORWARD_CLEANED_AUTHORITY_UNPROVEN",
    )
    require(
        now.tzinfo is not None
        and products
        and len(set(products)) == len(products)
        and (cleaned or isinstance(subscriptions, dict)
             and set(subscriptions) == set(products)),
        "COHORT_FORWARD_STARTUP_AUTHORITY_UNPROVEN",
    )
    phases, contracts = {}, {}
    closed_idle = True
    valid_until = None
    if with_valid_until:
        local = now.astimezone(ZoneInfo("Asia/Shanghai"))
        valid_until = datetime.combine(
            local.date() + timedelta(days=1), datetime.min.time(),
            tzinfo=ZoneInfo("Asia/Shanghai"),
        )
        # A missing future Calendar snapshot changes CLOSED to UNKNOWN at
        # these resolver thresholds even without a listed Session transition.
        for hour in (6, 18):
            boundary = local.replace(hour=hour, minute=0, second=0, microsecond=0)
            if boundary > now:
                valid_until = min(valid_until, boundary)
    for product in products:
        phase = resolver.resolve(product, now)
        windows = sessions(product, registered_day) if callable(sessions) else ()
        require(bool(windows), "COHORT_FORWARD_SESSION_UNKNOWN")
        if with_valid_until:
            boundaries = []
            for window in windows:
                start, end = getattr(window, "start", None), getattr(window, "end", None)
                require(
                    isinstance(start, datetime) and start.tzinfo is not None
                    and isinstance(end, datetime) and end.tzinfo is not None
                    and start < end,
                    "COHORT_FORWARD_SESSION_UNKNOWN",
                )
                boundaries.extend(edge for edge in (start, end) if edge > now)
            next_start = phase.next_session_start
            if next_start is not None:
                require(
                    isinstance(next_start, datetime) and next_start.tzinfo is not None
                    and next_start > now,
                    "COHORT_FORWARD_SESSION_UNKNOWN",
                )
                boundaries.append(next_start)
            if phase.current_session is not None:
                boundaries.append(phase.current_session.end)
            if phase.phase is MarketPhase.BREAK and not boundaries:
                valid_until = now
            elif boundaries:
                valid_until = min(valid_until, *boundaries)
        require(
            phase.symbol == product
            and phase.phase
            in {MarketPhase.TRADING, MarketPhase.BREAK, MarketPhase.CLOSED},
            "COHORT_FORWARD_SESSION_UNKNOWN",
        )
        if phase.phase is MarketPhase.TRADING:
            require(
                phase.trading_day == registered_day
                and phase.current_session is not None
                and phase.current_session.start <= now < phase.current_session.end,
                "COHORT_FORWARD_REGISTERED_DAY_DRIFT",
            )
        elif phase.phase is MarketPhase.BREAK:
            require(
                phase.trading_day == registered_day and phase.current_session is None,
                "COHORT_FORWARD_REGISTERED_DAY_DRIFT",
            )
        else:
            require(
                phase.current_session is None
                and (
                    phase.next_session_start is None or phase.next_session_start > now
                ),
                "COHORT_FORWARD_SESSION_UNKNOWN",
            )
            require(
                phase.trading_day == registered_day
                or resolver.completed_observation_trading_day(product, now)
                == registered_day
                or _registered_next_session(windows, phase.next_session_start, now),
                "COHORT_FORWARD_REGISTERED_DAY_DRIFT",
            )
        contract = dominant(product, registered_day)
        require(
            isinstance(contract, str)
            and normalize_contract_for_symbol(product, contract) == contract
            and (cleaned or subscriptions[product] == contract),
            "COHORT_FORWARD_SUBSCRIPTION_DRIFT",
        )
        phases[product] = phase.phase.value
        contracts[product] = contract
        closed_idle = closed_idle and phase.phase is MarketPhase.CLOSED
    require(not cleaned or closed_idle, "COHORT_FORWARD_CLEANED_SESSION_DRIFT")
    proof = {
        "mode": "same_generation_closed_cleaned_startup" if cleaned else "same_generation_startup",
        "registered_trading_day": registered_day.isoformat(),
        "products": len(products),
        "phases": phases,
        "subscriptions_sha256": None if cleaned else digest(contracts),
        "closed_idle": closed_idle,
        "natural_bar_verified": False,
    }
    if cleaned:
        proof["closed_cleanup"] = cleanup
        proof["contracts_sha256"] = digest(contracts)
    return (proof, valid_until) if with_valid_until else proof


def compatible_live_restart_intent(current, frozen):
    try:
        keys = {
            "kind",
            "failure_code",
            "binding_sha256",
            "installed_sha256",
            "control_sha256",
            "observed_pids",
            "owned_pids",
            "minimum_runs",
        }
        return (
            set(current) == set(frozen) == keys
            and current["kind"] == frozen["kind"] == "draining_live_teardown_v1"
            and current["failure_code"]
            == frozen["failure_code"]
            == "COHORT_FORWARD_LIVE_DRAIN_RESTART_LOOP"
            and all(
                current[k] == frozen[k]
                for k in ("binding_sha256", "installed_sha256", "control_sha256")
            )
            and type(current["minimum_runs"]) is int
            and type(frozen["minimum_runs"]) is int
            and 2 <= frozen["minimum_runs"] <= current["minimum_runs"] <= 2**31 - 1
            and all(
                isinstance(v["observed_pids"], list)
                and 2 <= len(set(v["observed_pids"])) <= 64
                and v["observed_pids"] == sorted(set(v["observed_pids"]))
                and all(
                    type(pid) is int and 1 < pid <= 2**31 - 1
                    for pid in v["observed_pids"]
                )
                and isinstance(v["owned_pids"], list)
                and 2 <= len(set(v["owned_pids"])) <= 64
                and v["owned_pids"] == sorted(set(v["owned_pids"]))
                and set(v["owned_pids"]).issubset(v["observed_pids"])
                and all(
                    type(pid) is int and 1 < pid <= 2**31 - 1 for pid in v["owned_pids"]
                )
                for v in (current, frozen)
            )
        )
    except (KeyError, TypeError):
        return False


def valid_confirmed_live_stop(value, predecessor):
    """Exact bounded proof of this predecessor's completed Live teardown."""
    try:
        fields = {
            "predecessor_plan_sha256",
            "observed_pids",
            "live_absent",
            "observed_pids_exited",
            "owner_lock_available",
            "proof_sha256",
        }
        return (
            isinstance(value, dict)
            and set(value) == fields
            and value["predecessor_plan_sha256"] == predecessor["plan_sha256"]
            and isinstance(value["predecessor_plan_sha256"], str)
            and re.fullmatch(r"[0-9a-f]{64}", value["predecessor_plan_sha256"])
            is not None
            and isinstance(value["observed_pids"], list)
            and value["observed_pids"] == predecessor["observed_pids"]
            and 2 <= len(value["observed_pids"]) <= 64
            and value["observed_pids"] == sorted(set(value["observed_pids"]))
            and all(
                type(pid) is int and 1 < pid <= 2**31 - 1
                for pid in value["observed_pids"]
            )
            and all(
                value[key] is True
                for key in (
                    "live_absent",
                    "observed_pids_exited",
                    "owner_lock_available",
                )
            )
            and value["proof_sha256"]
            == digest({k: v for k, v in value.items() if k != "proof_sha256"})
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _verify_historical_release(host, root, tag, commit):
    """Archived identities are only available to explicitly historical readers."""
    if root.is_dir():
        return host.verify_release(root, tag, commit)
    from app.core.env import PROJECT_ROOT
    from app.runtime_retirement import verify_historical_release

    return verify_historical_release(host.directory, PROJECT_ROOT, root, tag, commit)


def _predecessor(host, path, source_identity, *, historical=False):
    """Only the one immutable failed live-stop prefix; never an allow-unknown flag."""
    raw, frozen = _resolution_source(Path(path))
    _validate(
        frozen,
        datetime.fromisoformat(frozen["created_at"]),
        historical=True,
        history_directory=host.directory,
    )  # Identity audit, not replay.
    if historical:
        original, observed_identity = (
            _historical_source(host, source_identity),
            source_identity,
        )
    else:
        original, _state, observed_identity = _source(
            host, source_identity["plan_path"]
        )
    require(
        frozen.get("mode") is None
        and frozen["source"] == source_identity == observed_identity
        and frozen["new"] == original["new"],
        "COHORT_FORWARD_PREDECESSOR_INVALID",
    )
    attempt = host.directory / "cohort-forward-recoveries" / frozen["plan_sha256"]
    _directory(attempt.parent)
    _directory(attempt)
    private_raw, private = _resolution_source(attempt / "plan.json")
    state_raw, state = _resolution_source(attempt / "state.json")
    require(
        private == frozen
        and state.get("schema_version") == 1
        and state.get("kind") == KIND
        and state.get("plan_sha256") == frozen["plan_sha256"]
        and state.get("source") == frozen["source"]
        and state.get("phase") == "outcome_unknown"
        and set(state.get("effects", {})) == {"live_stop"},
        "COHORT_FORWARD_PREDECESSOR_INVALID",
    )
    effect = state["effects"]["live_stop"]
    intent = frozen["audit"].get("live_restart_intent")
    require(
        isinstance(effect, dict)
        and set(effect) == {"phase", "observed_pids", "intent"}
        and effect["phase"] in {"bootout_requested", "bootout_waiting"}
        and effect["intent"] == intent
        and compatible_live_restart_intent(intent, intent)
        and intent["binding_sha256"]
        == digest(
            asdict(
                registry(
                    original["new"], historical=True, history_directory=host.directory
                ).services["live"]
            )
        )
        and isinstance(effect["observed_pids"], list)
        and 2 <= len(effect["observed_pids"]) <= 64
        and all(
            type(pid) is int and 1 < pid <= 2**31 - 1 for pid in effect["observed_pids"]
        )
        and effect["observed_pids"] == sorted(set(effect["observed_pids"]))
        and set(intent["observed_pids"]).issubset(effect["observed_pids"])
        and not os.path.lexists(attempt / "receipt.json"),
        "COHORT_FORWARD_PREDECESSOR_INVALID",
    )
    controller = frozen["audit"]["controller"]
    _verify_historical_release(
        host, Path(controller["root"]), controller["tag"], controller["commit"]
    )
    return {
        "plan_path": str(Path(path).resolve()),
        "plan_sha256": frozen["plan_sha256"],
        "plan_bytes_sha256": sha256(raw).hexdigest(),
        "private_plan_bytes_sha256": sha256(private_raw).hexdigest(),
        "state_bytes_sha256": sha256(state_raw).hexdigest(),
        "live_stop_sha256": digest(effect),
        "observed_pids": effect["observed_pids"],
    }, frozen


def _historical_source(host, identity):
    """Validate retained source bytes without relying on the mutable result pointer."""
    require(identity.get("kind") != ORIGINAL_FEED_SOURCE, "COHORT_FORWARD_PREDECESSOR_INVALID")
    raw, source = _resolution_source(Path(identity["plan_path"]))
    validate_cohort(
        source,
        datetime.fromisoformat(source["created_at"]),
        historical=True,
        history_directory=host.directory,
    )
    attempt = host.directory / "cohort-attempts" / source["plan_sha256"]
    _directory(attempt.parent)
    _directory(attempt)
    state_raw, state = _resolution_source(attempt / "state.json")
    require(
        sha256(raw).hexdigest() == identity["plan_bytes_sha256"]
        and sha256(state_raw).hexdigest()
        == identity["attempt_bytes_sha256"]
        == identity["global_bytes_sha256"]
        and source["plan_sha256"] == identity["plan_sha256"]
        and state.get("schema_version") == 1
        and state.get("phase") == "outcome_unknown"
        and state.get("plan_sha256") == source["plan_sha256"]
        and {"drain", "install", "consumers"} <= set(state.get("effects", {}))
        and not {"feed", "verified", "calendars_on"} & set(state["effects"]),
        "COHORT_FORWARD_PREDECESSOR_INVALID",
    )
    return source


def _intake_predecessor(host, path, identity):
    """Exactly A live-stop -> B consumers/intake halt; no recursive retry chain."""
    raw, frozen = _resolution_source(Path(path))
    _validate(
        frozen,
        datetime.fromisoformat(frozen["created_at"]),
        historical=True,
        history_directory=host.directory,
    )
    source = _historical_source(host, identity)
    require(
        frozen.get("mode") == "confirmed_live_stop"
        and frozen["source"] == identity
        and frozen["new"] == source["new"]
        and frozen["audit"]["protected"] == source["protected"],
        "COHORT_FORWARD_PREDECESSOR_INVALID",
    )
    ancestor, previous = _predecessor(
        host, frozen["predecessor"]["plan_path"], identity, historical=True
    )
    require(
        ancestor == frozen["predecessor"]
        and frozen["audit"]["new_protected"] == previous["audit"]["new_protected"],
        "COHORT_FORWARD_PREDECESSOR_DRIFT",
    )
    attempt = host.directory / "cohort-forward-recoveries" / frozen["plan_sha256"]
    _directory(attempt.parent)
    _directory(attempt)
    private_raw, private = _resolution_source(attempt / "plan.json")
    state_raw, state = _resolution_source(attempt / "state.json")
    generation = (
        registry(source["new"], historical=True, history_directory=host.directory)
        .services["live"]
        .generation
    )
    require(
        private == frozen
        and state.get("schema_version") == 1
        and state.get("kind") == KIND
        and state.get("plan_sha256") == frozen["plan_sha256"]
        and state.get("source") == identity
        and state.get("phase") == "outcome_unknown"
        and state.get("failed_stage") == "intake"
        and state.get("effects") == {"consumers": {"resumed_generation": generation}}
        and not os.path.lexists(attempt / "receipt.json"),
        "COHORT_FORWARD_PREDECESSOR_INVALID",
    )
    controller = frozen["audit"]["controller"]
    _verify_historical_release(
        host, Path(controller["root"]), controller["tag"], controller["commit"]
    )
    return {
        "plan_path": str(Path(path).resolve()),
        "plan_sha256": frozen["plan_sha256"],
        "plan_bytes_sha256": sha256(raw).hexdigest(),
        "private_plan_bytes_sha256": sha256(private_raw).hexdigest(),
        "state_bytes_sha256": sha256(state_raw).hexdigest(),
        "effects_sha256": digest(state["effects"]),
        "ancestor": ancestor,
    }, frozen


def valid_confirmed_intake_halt(value, predecessor, audit):
    try:
        fields = {
            "predecessor_plan_sha256",
            "owners_sha256",
            "controls_sha256",
            "receiving_context",
            "all_consumers_parked",
            "feed_absent",
            "current_tail_reached",
            "proof_sha256",
        }
        return (
            isinstance(value, dict)
            and set(value) == fields
            and isinstance(predecessor, dict)
            and "ancestor" in predecessor
            and value["predecessor_plan_sha256"] == predecessor["plan_sha256"]
            and value["owners_sha256"] == digest(audit["owners"])
            and value["controls_sha256"] == digest(audit["controls"])
            and value["receiving_context"] == audit["receiving_context"]
            and re.fullmatch(r"[0-9a-f]{64}", value["receiving_context"]) is not None
            and all(
                value[key] is True
                for key in (
                    "all_consumers_parked",
                    "feed_absent",
                    "current_tail_reached",
                )
            )
            and value["proof_sha256"]
            == digest({k: v for k, v in value.items() if k != "proof_sha256"})
        )
    except (KeyError, TypeError, ValueError):
        return False


def _load_selected_predecessor(host, path, identity):
    _raw, plan = _resolution_source(Path(path))
    if plan.get("mode") == "confirmed_intake_halt":
        return _feed_predecessor(host, path, identity)
    return (
        _intake_predecessor(host, path, identity)
        if plan.get("mode") == "confirmed_live_stop"
        else _predecessor(host, path, identity)
    )


def _valid_intake_result(value):
    try:
        return (
            set(value)
            == {
                "schema_version",
                "kind",
                "mode",
                "calculation_ready",
                "before_sha256",
                "after_sha256",
                "advanced_count",
                "remaining_count",
                "old_tail_reached",
            }
            and type(value["schema_version"]) is int
            and value["schema_version"] == 2
            and value["kind"] == "reference_receiving_liveness_v1"
            and value["calculation_ready"] is False
            and all(
                isinstance(value[k], str) and re.fullmatch(r"[0-9a-f]{64}", value[k])
                for k in ("before_sha256", "after_sha256")
            )
            and value["before_sha256"] != value["after_sha256"]
            and all(
                type(value[k]) is int and value[k] >= 0
                for k in ("advanced_count", "remaining_count")
            )
            and type(value["old_tail_reached"]) is bool
            and (
                (
                    value["mode"] == "durable_receiving_caught_up_idle"
                    and value["advanced_count"] == value["remaining_count"] == 0
                    and value["old_tail_reached"] is True
                )
                or (
                    value["advanced_count"] > 0
                    and (
                        (
                            value["mode"] == "durable_receiving"
                            and value["old_tail_reached"] is True
                            and value["remaining_count"] == 0
                        )
                        or (
                            value["mode"] == "durable_receiving_backlog_liveness"
                            and value["old_tail_reached"] is False
                            and value["remaining_count"] > 0
                        )
                    )
                )
            )
        )
    except (KeyError, TypeError):
        return False


def _feed_predecessor(host, path, identity):
    """Exactly A -> B -> C, where C started Feed and failed before verified completed."""
    raw, frozen = _resolution_source(Path(path))
    _validate(
        frozen,
        datetime.fromisoformat(frozen["created_at"]),
        historical=True,
        history_directory=host.directory,
    )
    source = _historical_source(host, identity)
    require(
        frozen.get("mode") == "confirmed_intake_halt"
        and frozen["source"] == identity
        and frozen["new"] == source["new"],
        "COHORT_FORWARD_PREDECESSOR_INVALID",
    )
    ancestor, previous = _intake_predecessor(
        host, frozen["predecessor"]["plan_path"], identity
    )
    require(
        ancestor == frozen["predecessor"]
        and frozen["audit"]["new_protected"] == previous["audit"]["new_protected"],
        "COHORT_FORWARD_PREDECESSOR_DRIFT",
    )
    attempt = host.directory / "cohort-forward-recoveries" / frozen["plan_sha256"]
    _directory(attempt.parent)
    _directory(attempt)
    private_raw, private = _resolution_source(attempt / "plan.json")
    state_raw, state = _resolution_source(attempt / "state.json")
    effects = state.get("effects", {})
    new = registry(source["new"], historical=True, history_directory=host.directory)
    require(
        private == frozen
        and state.get("schema_version") == 1
        and state.get("kind") == KIND
        and state.get("plan_sha256") == frozen["plan_sha256"]
        and state.get("source") == identity
        and state.get("phase") == "outcome_unknown"
        and state.get("failed_stage") == "verified"
        and set(effects) == {"consumers", "intake", "feed"}
        and effects["consumers"]
        == {"resumed_generation": new.services["live"].generation}
        and _valid_intake_result(effects["intake"])
        and effects["feed"]
        == {"bootstrapped": True, "label": new.services["market-feed"].label}
        and not os.path.lexists(attempt / "receipt.json"),
        "COHORT_FORWARD_PREDECESSOR_INVALID",
    )
    controller = frozen["audit"]["controller"]
    _verify_historical_release(
        host, Path(controller["root"]), controller["tag"], controller["commit"]
    )
    return {
        "plan_path": str(Path(path).resolve()),
        "plan_sha256": frozen["plan_sha256"],
        "plan_bytes_sha256": sha256(raw).hexdigest(),
        "private_plan_bytes_sha256": sha256(private_raw).hexdigest(),
        "state_bytes_sha256": sha256(state_raw).hexdigest(),
        "effects_sha256": digest(effects),
        "ancestor": ancestor,
        "feed_halt": True,
    }, frozen


def valid_confirmed_feed_halt(value, predecessor, audit):
    try:
        return (
            isinstance(predecessor, dict)
            and predecessor.get("feed_halt") is True
            and set(value)
            == {
                "predecessor_plan_sha256",
                "owners_sha256",
                "controls_sha256",
                "receiving_context",
                "feed_close_sha256",
                "all_consumers_parked",
                "current_tail_reached",
                "proof_sha256",
            }
            and value["predecessor_plan_sha256"] == predecessor["plan_sha256"]
            and value["owners_sha256"] == digest(audit["owners"])
            and value["controls_sha256"] == digest(audit["controls"])
            and value["receiving_context"] == audit["receiving_context"]
            and isinstance(value["receiving_context"], str)
            and re.fullmatch(r"[0-9a-f]{64}", value["receiving_context"]) is not None
            and value["feed_close_sha256"] == digest(audit["feed_close"])
            and value["all_consumers_parked"] is True
            and value["current_tail_reached"] is True
            and value["proof_sha256"]
            == digest({k: v for k, v in value.items() if k != "proof_sha256"})
        )
    except (KeyError, TypeError, ValueError):
        return False


def valid_original_verified_feed_halt(value, source, audit):
    try:
        return (
            source.get("kind") == ORIGINAL_FEED_SOURCE
            and set(value) == {
                "source_plan_sha256", "owners_sha256", "controls_sha256",
                "receiving_context", "feed_close_sha256",
                "all_consumers_parked", "current_tail_reached", "proof_sha256",
            }
            and value["source_plan_sha256"] == source["plan_sha256"]
            and value["owners_sha256"] == digest(audit["owners"])
            and value["controls_sha256"] == digest(audit["controls"])
            and value["receiving_context"] == audit["receiving_context"]
            and isinstance(value["receiving_context"], str)
            and re.fullmatch(r"[0-9a-f]{64}", value["receiving_context"]) is not None
            and value["feed_close_sha256"] == digest(audit["feed_close"])
            and value["all_consumers_parked"] is True
            and value["current_tail_reached"] is True
            and value["proof_sha256"]
            == digest({key: item for key, item in value.items() if key != "proof_sha256"})
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _valid_feed_close(proof, intent):
    try:
        at = datetime.fromisoformat(proof["observed_at"])
        return (
            set(proof)
            == {
                "kind",
                "intent_sha256",
                "observed_pids",
                "label_absent",
                "observed_pids_exited",
                "owner_lock_available",
                "frontiers_sha256",
                "observed_at",
            }
            and proof["kind"] == "feed_closed_v1"
            and intent["kind"] == "parked_feed_close_intent_v1"
            and proof["intent_sha256"] == digest(intent)
            and isinstance(proof["observed_pids"], list)
            and 1 <= len(proof["observed_pids"]) <= 64
            and all(
                type(p) is int and 1 < p <= 2**31 - 1 for p in proof["observed_pids"]
            )
            and proof["observed_pids"] == sorted(set(proof["observed_pids"]))
            and set(intent["observed_pids"]).issubset(proof["observed_pids"])
            and all(
                proof[k] is True
                for k in (
                    "label_absent",
                    "observed_pids_exited",
                    "owner_lock_available",
                )
            )
            and proof["frontiers_sha256"] == intent["frontiers_sha256"]
            and at.tzinfo is not None
            and at.utcoffset() is not None
        )
    except (KeyError, TypeError, ValueError):
        return False


def _unknown_feed_close(host, path, predecessor):
    """Only the recorded close-only identity-readback failure, never a new attempt."""
    raw, plan = _resolution_source(Path(path))
    _validate(
        plan,
        datetime.fromisoformat(plan["created_at"]),
        historical=True,
        history_directory=host.directory,
    )
    require(
        plan.get("mode") == "confirmed_feed_halt"
        and plan.get("stop_after") == "feed_close"
        and plan["predecessor"] == predecessor,
        "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
    )
    require(
        _feed_predecessor(host, predecessor["plan_path"], plan["source"])[0]
        == predecessor,
        "COHORT_FORWARD_PREDECESSOR_DRIFT",
    )
    controller = plan["audit"]["controller"]
    _verify_historical_release(
        host, Path(controller["root"]), controller["tag"], controller["commit"]
    )
    attempt = host.directory / "cohort-forward-recoveries" / plan["plan_sha256"]
    _directory(attempt.parent)
    _directory(attempt)
    private_raw, private = _resolution_source(attempt / "plan.json")
    state_raw, state = _resolution_source(attempt / "state.json")
    effect = state.get("effects", {}).get("feed_stop", {})
    pids = effect.get("observed_pids")
    require(
        private == plan
        and state.get("schema_version") == 1
        and state.get("kind") == KIND
        and state.get("plan_sha256") == plan["plan_sha256"]
        and state.get("source") == plan["source"]
        and state.get("phase") == "outcome_unknown"
        and state.get("failed_stage") == "feed_stop_intent"
        and state.get("error_type") == "RuntimeIdentityError"
        and state.get("error_code") == "SERVICE_IDENTITY_INVALID"
        and set(state.get("effects", {})) == {"feed_stop"}
        and set(effect) == {"phase", "intent", "observed_pids"}
        and effect["phase"] in {"bootout_requested", "bootout_waiting"}
        and effect["intent"] == plan["audit"]["feed_close"]
        and isinstance(pids, list)
        and 1 <= len(pids) <= 64
        and all(type(p) is int and 1 < p <= 2**31 - 1 for p in pids)
        and pids == sorted(set(pids))
        and set(effect["intent"]["observed_pids"]).issubset(pids)
        and not os.path.lexists(attempt / "receipt.json"),
        "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
    )
    identity = {
        "plan_path": str(Path(path).resolve()),
        "plan_sha256": plan["plan_sha256"],
        "plan_bytes_sha256": sha256(raw).hexdigest(),
        "private_plan_bytes_sha256": sha256(private_raw).hexdigest(),
        "state_bytes_sha256": sha256(state_raw).hexdigest(),
    }
    return identity, plan, state, attempt


def _feed_close_attempt(host, path, predecessor):
    raw, plan = _resolution_source(Path(path))
    _validate(
        plan,
        datetime.fromisoformat(plan["created_at"]),
        historical=True,
        history_directory=host.directory,
    )
    require(
        plan.get("mode") == "confirmed_feed_halt"
        and plan.get("stop_after") == "feed_close"
        and plan["predecessor"] == predecessor,
        "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
    )
    selected, _previous = _feed_predecessor(
        host, predecessor["plan_path"], plan["source"]
    )
    require(selected == predecessor, "COHORT_FORWARD_PREDECESSOR_DRIFT")
    controller = plan["audit"]["controller"]
    _verify_historical_release(
        host, Path(controller["root"]), controller["tag"], controller["commit"]
    )
    attempt = host.directory / "cohort-forward-recoveries" / plan["plan_sha256"]
    _directory(attempt.parent)
    _directory(attempt)
    private_raw, private = _resolution_source(attempt / "plan.json")
    state_raw, state = _resolution_source(attempt / "state.json")
    if state.get("phase") == "outcome_unknown":
        identity, _plan, original, _attempt = _unknown_feed_close(
            host, path, predecessor
        )
        confirmation_raw, confirmation = _resolution_source(
            attempt / "feed-close-confirmation.json"
        )
        controller = confirmation.get("controller", {})
        require(
            set(confirmation)
            == {
                "schema_version",
                "kind",
                "source_close_attempt",
                "controller",
                "feed_close",
                "recovery_started",
            }
            and confirmation.get("schema_version") == 1
            and confirmation.get("kind") == "feed_close_confirmation_v1"
            and confirmation.get("source_close_attempt") == identity
            and confirmation.get("recovery_started") is False
            and _valid_feed_close(
                confirmation.get("feed_close"), plan["audit"]["feed_close"]
            )
            and confirmation["feed_close"]["observed_pids"]
            == original["effects"]["feed_stop"]["observed_pids"],
            "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
        )
        _verify_historical_release(
            host, Path(controller["root"]), controller["tag"], controller["commit"]
        )
        return {
            **identity,
            "confirmation_bytes_sha256": sha256(confirmation_raw).hexdigest(),
        }, {
            "schema_version": 1,
            "kind": "feed_close_readback_v1",
            "source": plan["source"],
            "plan_sha256": plan["plan_sha256"],
            "feed_close": confirmation["feed_close"],
            "recovery_started": False,
            "original_attempt_preserved": True,
        }
    receipt_raw, receipt = _resolution_source(attempt / "receipt.json")
    require(
        private == plan
        and state.get("phase") == "feed_closed"
        and state.get("schema_version") == receipt.get("schema_version") == 1
        and state.get("kind") == KIND
        and state.get("plan_sha256") == plan["plan_sha256"]
        and state.get("source") == plan["source"]
        and state.get("receipt_sha256") == sha256(receipt_raw).hexdigest()
        and receipt.get("kind") == "feed_close_readback_v1"
        and receipt.get("plan_sha256") == plan["plan_sha256"]
        and receipt.get("source") == plan["source"]
        and receipt.get("recovery_started") is False
        and receipt.get("original_attempt_preserved") is True
        and set(state.get("effects", {})) == {"feed_stop"}
        and state["effects"]["feed_stop"] == receipt.get("feed_close")
        and _valid_feed_close(receipt.get("feed_close"), plan["audit"]["feed_close"]),
        "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
    )
    return {
        "plan_path": str(Path(path).resolve()),
        "plan_sha256": plan["plan_sha256"],
        "plan_bytes_sha256": sha256(raw).hexdigest(),
        "private_plan_bytes_sha256": sha256(private_raw).hexdigest(),
        "state_bytes_sha256": sha256(state_raw).hexdigest(),
        "receipt_bytes_sha256": sha256(receipt_raw).hexdigest(),
    }, receipt


def _original_feed_close_attempt(host, path, source_identity):
    """Only a terminal close receipt for this one original post-feed source."""
    raw, plan = _resolution_source(Path(path))
    _validate(
        plan, datetime.fromisoformat(plan["created_at"]), historical=True,
        history_directory=host.directory,
    )
    historical_source = _original_verified_feed_source(
        host, source_identity["plan_path"], historical=True,
    )[2]
    require(
        plan.get("mode") == ORIGINAL_FEED_MODE
        and plan.get("stop_after") == "feed_close"
        and plan.get("source") == historical_source == source_identity,
        "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
    )
    controller = plan["audit"]["controller"]
    _verify_historical_release(
        host, Path(controller["root"]), controller["tag"], controller["commit"]
    )
    attempt = host.directory / "cohort-forward-recoveries" / plan["plan_sha256"]
    _directory(attempt.parent)
    _directory(attempt)
    private_raw, private = _resolution_source(attempt / "plan.json")
    state_raw, state = _resolution_source(attempt / "state.json")
    receipt_raw, receipt = _resolution_source(attempt / "receipt.json")
    require(
        private == plan
        and state.get("phase") == "feed_closed"
        and state.get("schema_version") == receipt.get("schema_version") == 1
        and state.get("kind") == KIND
        and state.get("plan_sha256") == plan["plan_sha256"]
        and state.get("source") == source_identity
        and state.get("receipt_sha256") == sha256(receipt_raw).hexdigest()
        and receipt.get("kind") == "feed_close_readback_v1"
        and receipt.get("plan_sha256") == plan["plan_sha256"]
        and receipt.get("source") == source_identity
        and receipt.get("recovery_started") is False
        and receipt.get("original_attempt_preserved") is True
        and set(state.get("effects", {})) == {"feed_stop"}
        and state["effects"]["feed_stop"] == receipt.get("feed_close")
        and _valid_feed_close(receipt.get("feed_close"), plan["audit"]["feed_close"]),
        "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
    )
    return {
        "plan_path": str(Path(path).resolve()),
        "plan_sha256": plan["plan_sha256"],
        "plan_bytes_sha256": sha256(raw).hexdigest(),
        "private_plan_bytes_sha256": sha256(private_raw).hexdigest(),
        "state_bytes_sha256": sha256(state_raw).hexdigest(),
        "receipt_bytes_sha256": sha256(receipt_raw).hexdigest(),
    }, receipt


def _valid_continuation_actions(plan, actions):
    expected = ["feed_cancel_intent", "feed_cancel_readback",
                "feed_start_intent", "feed_label_loaded"]
    for name in CALENDARS:
        if plan["new"]["services"][name]["enabled"]:
            stage = f"calendar_{name.replace('-', '_')}"
            expected.append(stage + "_intent")
            expected.append(stage + "_readback")
    return actions == expected


def _closed_predecessors(host, entries):
    closed = set()
    if (host.directory / "release-retirements").exists():
        from app.core.env import PROJECT_ROOT
        from app.runtime_retirement import sealed_closed_attempts

        closed.update(sealed_closed_attempts(host.directory, PROJECT_ROOT, entries))
    for child, state in entries:
        if child.name in closed:
            continue
        if state.get("phase") != "recovered" or not state.get("receipt_sha256"):
            continue
        raw, receipt = _resolution_source(child / "receipt.json")
        require(
            sha256(raw).hexdigest() == state["receipt_sha256"],
            "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
        )
        original_resolution = receipt.get("original_feed_halt_resolution")
        if original_resolution is not None:
            _raw, plan = _resolution_source(child / "plan.json")
            _validate(
                plan, datetime.fromisoformat(plan["created_at"]),
                historical=True, history_directory=host.directory,
            )
            source_identity = _original_verified_feed_source(
                host, plan["source"]["plan_path"], historical=True,
            )[2]
            require(
                plan.get("mode") == ORIGINAL_FEED_MODE
                and "stop_after" not in plan
                and set(original_resolution)
                == {"kind", "source", "feed_close", "confirmation"}
                and original_resolution["kind"]
                == "original_cohort_verified_feed_halt_resolution_v1"
                and receipt.get("source") == state.get("source")
                == plan["source"] == source_identity
                and receipt.get("plan_sha256") == state.get("plan_sha256")
                == plan["plan_sha256"] == child.name
                and original_resolution["source"] == source_identity
                and original_resolution["feed_close"] == plan["original_close"]
                and original_resolution["confirmation"]
                == plan["audit"]["original_verified_feed_halt"]
                and valid_original_verified_feed_halt(
                    original_resolution["confirmation"], source_identity,
                    plan["audit"],
                ),
                "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
            )
            closure, _receipt = _original_feed_close_attempt(
                host, plan["original_close"]["plan_path"], source_identity,
            )
            require(
                closure == plan["original_close"],
                "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
            )
            effects = state.get("effects", {})
            require(
                state.get("kind") == KIND
                and receipt.get("kind") == "postcas_forward_recovery_readback"
                and receipt.get("original_attempt_preserved") is True
                and set(effects) == {"consumers", "intake", "feed", "verified", "calendars"}
                and receipt.get("intake") == effects["intake"]
                and _valid_intake_result(effects["intake"])
                and receipt.get("readback") == effects["verified"]
                and effects["verified"].get("continuous_identity") == "matched"
                and _valid_intake_result(effects["verified"].get("intake"))
                and effects["calendars"] == {
                    "calendar_registration_only": True, "identity": "matched"
                },
                "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
            )
            closed.update((closure["plan_sha256"], child.name))
            continue
        resolution = receipt.get("predecessor_resolution")
        if receipt.get("stopped_resolution") is not None:
            from app.runtime_stopped_recovery import (
                read_closed_feed, read_confirmation, valid_plan,
            )

            _raw, stopped_plan = _resolution_source(child / "plan.json")
            _validate(
                stopped_plan,
                datetime.fromisoformat(stopped_plan["created_at"]),
                historical=True,
                history_directory=host.directory,
            )
            require(
                valid_plan(stopped_plan)
                and receipt["stopped_resolution"]
                == stopped_plan["stopped_confirmation"]
                and receipt.get("source")
                == state.get("source")
                == stopped_plan["source"]
                and receipt.get("plan_sha256")
                == state.get("plan_sha256")
                == child.name
                == stopped_plan["plan_sha256"],
                "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
            )
            effects = state.get("effects", {})
            verified = effects.get("verified")
            feed_label = (
                stopped_plan["new"]["services"]["market-feed"].get("launchd_label")
                or "com.guiyi.quant-market-feed"
            )
            require(
                set(state) == {
                    "schema_version", "kind", "phase", "plan_sha256", "source",
                    "receipt_sha256", "effects",
                } | ({"actions"} if "intake_continuation" in stopped_plan else set())
                and type(state["schema_version"]) is int
                and state["schema_version"] == 1
                and state["kind"] == KIND
                and state["phase"] == "recovered"
                and set(effects) == {"consumers", "intake", "feed", "verified", "calendars"}
                and effects["consumers"] == {
                    "resumed_generation": stopped_plan["new"]["services"]["live"]["generation"]
                }
                and effects["feed"] == {"bootstrapped": True, "label": feed_label}
                and effects["feed"]["bootstrapped"] is True
                and _valid_intake_result(effects["intake"])
                and type(verified) is dict
                and set(verified) == {
                    "continuous_identity", "calculation_ready", "intake", "natural_acceptance"
                }
                and verified["continuous_identity"] == "matched"
                and verified["calculation_ready"] is False
                and verified["natural_acceptance"] == "pending"
                and _valid_intake_result(verified["intake"])
                and effects["calendars"] == {
                    "calendar_registration_only": True, "identity": "matched"
                }
                and effects["calendars"]["calendar_registration_only"] is True
                and set(receipt) == {
                    "schema_version", "kind", "plan_sha256", "source", "observed_at",
                    "intake", "readback", "natural_acceptance", "original_attempt_preserved",
                    "stopped_resolution",
                } | ({"feed_close_resolution"} if "closed_feed" in stopped_plan else set())
                  | ({"intake_continuation"} if "intake_continuation" in stopped_plan else set())
                and type(receipt["schema_version"]) is int
                and receipt["schema_version"] == 1
                and receipt["kind"] == "postcas_forward_recovery_readback"
                and receipt["intake"] == effects["intake"]
                and receipt["readback"] == verified
                and receipt["original_attempt_preserved"] is True
                and receipt["natural_acceptance"] == "pending",
                "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
            )
            confirmation = read_confirmation(host, receipt["stopped_resolution"])
            require(
                confirmation["source"] == stopped_plan["source"],
                "COHORT_FORWARD_SOURCE_DRIFT",
            )
            if "closed_feed" in stopped_plan:
                require(
                    receipt.get("feed_close_resolution") == stopped_plan["closed_feed"],
                    "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
                )
                closure, _receipt = read_closed_feed(
                    host, stopped_plan["closed_feed"]["plan_path"],
                    stopped_plan["source"], stopped_plan["stopped_confirmation"],
                )
                require(
                    closure == stopped_plan["closed_feed"],
                    "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
                )
                closed.add(closure["plan_sha256"])
            else:
                require(
                    "feed_close_resolution" not in receipt,
                    "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
                )
            if "intake_continuation" in stopped_plan:
                from app.runtime_intake_continuation import read_pin

                require(
                    receipt["intake_continuation"] == stopped_plan["intake_continuation"]
                    and _valid_continuation_actions(stopped_plan, state["actions"])
                    and all(effects[name] == value for name, value in read_pin(host, stopped_plan).items()),
                    "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
                )
                closed.add(stopped_plan["intake_continuation"]["plan_sha256"])
            closed.update(confirmation["attempts"])
            # This terminal root is proven too, even though its own historical
            # confirmation contains only the failed predecessors it resolved.
            closed.add(child.name)
            continue
        if resolution is None:
            continue
        _raw, plan = _resolution_source(child / "plan.json")
        predecessor = resolution.get("predecessor")
        if plan.get("mode") == "confirmed_feed_halt":
            _validate(
                plan,
                datetime.fromisoformat(plan["created_at"]),
                historical=True,
                history_directory=host.directory,
            )
            require(
                "stop_after" not in plan
                and plan.get("predecessor") == predecessor
                and resolution.get("kind") == "confirmed_feed_halt_resolution_v1"
                and resolution.get("successor_plan_sha256")
                == child.name
                == plan["plan_sha256"]
                == receipt.get("plan_sha256")
                == state.get("plan_sha256")
                and receipt.get("source") == state.get("source") == plan["source"]
                and resolution.get("confirmation")
                == plan["audit"].get("confirmed_feed_halt")
                and valid_confirmed_feed_halt(
                    resolution["confirmation"], predecessor, plan["audit"]
                ),
                "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
            )
            selected, _previous = _feed_predecessor(
                host, predecessor["plan_path"], plan["source"]
            )
            closure, _receipt = _feed_close_attempt(
                host, plan["audit"]["feed_close"]["attempt"]["plan_path"], selected
            )
            require(
                selected == predecessor
                and closure == plan["audit"]["feed_close"]["attempt"],
                "COHORT_FORWARD_PREDECESSOR_DRIFT",
            )
            closed.update(
                item["plan_sha256"] for item in _permitted_predecessors(selected)
            )
            continue
        if plan.get("mode") == "confirmed_intake_halt":
            _validate(
                plan,
                datetime.fromisoformat(plan["created_at"]),
                historical=True,
                history_directory=host.directory,
            )
            require(
                isinstance(predecessor, dict)
                and plan.get("predecessor") == predecessor
                and resolution.get("kind") == "confirmed_intake_halt_resolution_v1"
                and resolution.get("successor_plan_sha256")
                == child.name
                == plan.get("plan_sha256")
                == receipt.get("plan_sha256")
                == state.get("plan_sha256")
                and receipt.get("source") == state.get("source") == plan.get("source")
                and resolution.get("confirmation")
                == plan["audit"].get("confirmed_intake_halt")
                and valid_confirmed_intake_halt(
                    resolution.get("confirmation"), predecessor, plan["audit"]
                ),
                "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
            )
            selected, _before = _intake_predecessor(
                host, predecessor["plan_path"], plan["source"]
            )
            require(
                selected == predecessor, "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED"
            )
            closed.update(
                (selected["plan_sha256"], selected["ancestor"]["plan_sha256"])
            )
            continue
        require(
            isinstance(predecessor, dict)
            and plan.get("mode") == "confirmed_live_stop"
            and plan.get("predecessor") == predecessor
            and resolution.get("kind") == "confirmed_live_stop_resolution_v1"
            and resolution.get("successor_plan_sha256")
            == child.name
            == plan.get("plan_sha256")
            == receipt.get("plan_sha256")
            == state.get("plan_sha256")
            and plan["plan_sha256"]
            == digest({k: v for k, v in plan.items() if k != "plan_sha256"})
            and receipt.get("source") == state.get("source") == plan.get("source")
            and resolution.get("confirmation")
            == plan["audit"].get("confirmed_live_stop")
            and valid_confirmed_live_stop(resolution.get("confirmation"), predecessor),
            "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
        )
        name = predecessor.get("plan_sha256")
        require(
            isinstance(name, str) and re.fullmatch(r"[0-9a-f]{64}", name),
            "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
        )
        previous = host.directory / "cohort-forward-recoveries" / name
        _directory(previous)
        previous_plan_raw, previous_plan = _resolution_source(previous / "plan.json")
        previous_state_raw, previous_state = _resolution_source(previous / "state.json")
        require(
            sha256(previous_plan_raw).hexdigest()
            == predecessor["private_plan_bytes_sha256"]
            and sha256(previous_state_raw).hexdigest()
            == predecessor["state_bytes_sha256"]
            and previous_plan.get("plan_sha256")
            == name
            == previous_state.get("plan_sha256")
            and previous_state.get("phase") == "outcome_unknown"
            and previous_plan.get("source") == plan["source"]
            and digest(previous_state["effects"]["live_stop"])
            == predecessor["live_stop_sha256"],
            "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
        )
        closed.add(name)
    return closed


def _permitted_predecessors(predecessor):
    if predecessor is None:
        return []
    if predecessor.get("feed_halt") is True:
        return [
            predecessor,
            predecessor["ancestor"],
            predecessor["ancestor"]["ancestor"],
        ]
    return (
        [predecessor, predecessor["ancestor"]]
        if "ancestor" in predecessor
        else [predecessor]
    )


def _no_unresolved_recovery(
    host, predecessor=None, *, pending_feed_close=None, stopped=None,
    stopped_feed_close=None, original_close=None, original_source=None,
):
    if stopped is not None:
        from app.runtime_stopped_recovery import verify_pin

        verify_pin(host, stopped, closed_feed=stopped_feed_close)
        return
    parent = host.directory / "cohort-forward-recoveries"
    if not parent.exists():
        require(not parent.is_symlink(), "COHORT_FORWARD_DIRECTORY_UNSAFE")
        return
    _directory(parent)
    children = list(parent.iterdir())
    require(len(children) <= 1024, "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED")
    entries = []
    for child in children:
        _directory(child)
        require(
            re.fullmatch(r"[0-9a-f]{64}", child.name), "COHORT_FORWARD_DIRECTORY_UNSAFE"
        )
        _raw, state = _resolution_source(child / "state.json")
        entries.append((child, state))
    closed = _closed_predecessors(host, entries)
    for child, state in entries:
        if child.name in closed:
            continue
        if original_close is not None and child.name == original_close["plan_sha256"]:
            require(
                original_source is not None
                and _original_feed_close_attempt(
                    host, original_close["plan_path"], original_source,
                )[0] == original_close,
                "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
            )
            continue
        if (
            pending_feed_close is not None
            and child.name == pending_feed_close["plan_sha256"]
        ):
            require(
                predecessor is not None
                and predecessor.get("feed_halt") is True
                and _unknown_feed_close(
                    host, pending_feed_close["plan_path"], predecessor
                )[0]
                == pending_feed_close,
                "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
            )
            continue
        confirmation_path = child / "feed-close-confirmation.json"
        if state.get("phase") == "feed_closed" or os.path.lexists(confirmation_path):
            _raw, plan = _resolution_source(child / "plan.json")
            selected = plan.get("predecessor", {})
            require(
                (selected == predecessor and selected.get("feed_halt") is True)
                or selected.get("plan_sha256") in closed,
                "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
            )
            public = child / "plan.json"
            if state.get("phase") != "feed_closed":
                _raw, confirmation = _resolution_source(confirmation_path)
                public = Path(confirmation["source_close_attempt"]["plan_path"])
            require(
                _feed_close_attempt(host, public, selected)[0]["plan_sha256"]
                == child.name,
                "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
            )
            continue
        permitted = _permitted_predecessors(predecessor)
        selected = next(
            (item for item in permitted if child.name == item["plan_sha256"]), None
        )
        allowed = selected is not None
        if allowed:
            raw, _state = _resolution_source(child / "state.json")
            require(
                sha256(raw).hexdigest() == selected["state_bytes_sha256"],
                "COHORT_FORWARD_PREDECESSOR_DRIFT",
            )
        require(
            state.get("phase") == "recovered" or child.name in closed or allowed,
            "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED",
        )


def _directory(path):
    info = path.lstat()
    require(
        path.resolve() == path
        and stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) == 0o700,
        "COHORT_FORWARD_DIRECTORY_UNSAFE",
    )


def valid_original_verified_feed_state(plan, state):
    """Pure, exact original-journal shape for recovery and retirement audit."""
    try:
        effects = state["effects"]
        base_keys = {
            "schema_version", "plan_sha256", "phase", "effects",
            "failed_phase", "error_type",
        }
        failure = (
            state["error_type"] == "ReceivingLivenessError"
            and set(state) == base_keys
            or state["error_type"] == "CohortError"
            and state.get("error_code") == "COHORT_NEW_READY_TIMEOUT"
            and set(state) == base_keys | {"error_code"}
        )
        return (
            type(plan) is dict and type(state) is dict
            and failure
            and state["schema_version"] == 1
            and state["plan_sha256"] == plan["plan_sha256"]
            and state["phase"] == "outcome_unknown"
            and state["failed_phase"] == "verified"
            and type(effects) is dict
            and set(effects) == {
                "prewarm", "calendars_off", "drain", "old_exited",
                "preserve", "install", "consumers", "consumers_ready",
                "feed", "bootout_requests",
            }
            and effects["consumers"] == {"started": "consumers"}
            and effects["feed"] == {"started": "market-feed"}
            and effects["old_exited"].get("old_pids_exited") is True
            and effects["old_exited"].get("bootout_requests")
            == effects["bootout_requests"]
            and type(effects["preserve"].get("history_retained")) is bool
            and set(effects["install"].get("installed", ()))
            == set(plan["new"]["services"])
            and set(effects["consumers_ready"])
            == (set(CONTINUOUS) - {"market-feed"}) | ({"reference-worker"} & plan["new"]["services"].keys()) | {
                name for name in OPTIONAL_CONTINUOUS
                if plan["new"]["services"].get(name, {}).get("enabled") is True
            }
            and set(effects["drain"]) == {
                "feed_close", "owners", "progress",
                "reference_receiving_handover",
            }
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _assert_absent_preserved_history(host, plan, state, attempt, *, historical=False):
    """Accept native no-history preservation only with pinned absence evidence."""
    if state["effects"]["preserve"]["history_retained"] is True:
        return
    code = "COHORT_FORWARD_HISTORY_ABSENCE_UNPROVEN"
    raw, index = _resolution_source(attempt / "originals" / "index.json")
    require(sha256(raw).hexdigest() == state["effects"]["preserve"].get("original_index_sha256"), code)
    require(isinstance(index, dict) and index.get("schema_version") == 1
            and isinstance(index.get("files"), list), code)
    paths = [Path(plan[side]["services"]["after-market"]["root"]) / ".run" / name
             for side in ("old", "new")
             for name in ("after-market-status.json", "after-market-history.json")]
    require(all(str(path) not in plan["protected"]["files"] for path in paths), code)
    if not historical:
        require(all(not os.path.lexists(path) for path in paths), code)
    for row in index["files"]:
        require(isinstance(row, dict) and isinstance(row.get("source"), str), code)
        require(row["source"] not in {str(path) for path in paths} or row.get("present") is False, code)


def _original_verified_feed_source(host, path, *, historical=False):
    """A single original verified-phase halt, with every consumed byte pinned."""
    path = Path(path)
    raw, plan = _resolution_source(path)
    try:
        created = datetime.fromisoformat(plan["created_at"])
        require(created <= host.now(), "COHORT_FORWARD_SOURCE_INVALID")
        _old, new = validate_cohort(
            plan, created, historical=True, history_directory=host.directory,
        )
        if not historical:
            require(host.bindings() == new, "COHORT_FORWARD_REGISTRY_DRIFT")
        attempt = host.directory / "cohort-attempts" / plan["plan_sha256"]
        for directory in (attempt.parent, attempt):
            _directory(directory)
        private_raw, private = _resolution_source(attempt / "plan.json")
        attempt_raw, state = _resolution_source(attempt / "state.json")
        global_raw, global_state = (
            (attempt_raw, state) if historical else _resolution_source(
                host.directory / "cohort-release.json"
            )
        )
        require(
            private == plan and global_state == state
            and global_raw == attempt_raw
            and valid_original_verified_feed_state(plan, state),
            "COHORT_FORWARD_SOURCE_INVALID",
        )
        _assert_absent_preserved_history(host, plan, state, attempt, historical=historical)
        effects = state["effects"]
        identity = {
            "kind": ORIGINAL_FEED_SOURCE,
            "plan_path": str(path.resolve()),
            "plan_sha256": plan["plan_sha256"],
            "plan_bytes_sha256": sha256(raw).hexdigest(),
            "private_plan_bytes_sha256": sha256(private_raw).hexdigest(),
            "attempt_bytes_sha256": sha256(attempt_raw).hexdigest(),
            "global_bytes_sha256": sha256(global_raw).hexdigest(),
            "effects_sha256": digest(effects),
        }
        return plan, state, identity
    except CohortError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise CohortError("COHORT_FORWARD_SOURCE_INVALID") from None


def _source(host, path, *, allow_original=False):
    if allow_original:
        return _original_verified_feed_source(host, path)
    path = Path(path)
    raw, plan = _resolution_source(path)
    try:
        created = datetime.fromisoformat(plan["created_at"])
        require(created <= host.now(), "COHORT_FORWARD_SOURCE_INVALID")
        _old, new = validate_cohort(plan, created)  # Historical identity audit only.
        require(host.bindings() == new, "COHORT_FORWARD_REGISTRY_DRIFT")
        attempt = host.directory / "cohort-attempts" / plan["plan_sha256"]
        for directory in (attempt.parent, attempt):
            _directory(directory)
        global_raw, global_state = _resolution_source(
            host.directory / "cohort-release.json"
        )
        attempt_raw, state = _resolution_source(attempt / "state.json")
        require(
            global_state == state
            and state.get("schema_version") == 1
            and state.get("phase") == "outcome_unknown"
            and state.get("plan_sha256") == plan["plan_sha256"]
            and isinstance(state.get("effects"), dict)
            and {"drain", "install", "consumers"} <= set(state["effects"])
            and not {"feed", "verified", "calendars_on"} & set(state["effects"]),
            "COHORT_FORWARD_SOURCE_INVALID",
        )
        identity = {
            "plan_path": str(path.resolve()),
            "plan_sha256": plan["plan_sha256"],
            "plan_bytes_sha256": sha256(raw).hexdigest(),
            "attempt_bytes_sha256": sha256(attempt_raw).hexdigest(),
            "global_bytes_sha256": sha256(global_raw).hexdigest(),
        }
        return plan, state, identity
    except (KeyError, TypeError, OverflowError):
        raise CohortError("COHORT_FORWARD_SOURCE_INVALID") from None


def _validate(plan, now, *, historical=False, history_directory=None, history_verifier=None):
    from app.runtime_stopped_recovery import valid_plan as valid_stopped_plan

    try:
        continuation = plan.get("intake_continuation")
        if "intake_continuation" in plan:
            require(
                plan.get("mode") == "reconciled_stopped"
                and "closed_feed" in plan and "stop_after" not in plan
                and isinstance(continuation, dict)
                and set(continuation) == {"path", "plan_sha256", "plan_bytes_sha256", "state_bytes_sha256"}
                and Path(continuation["path"]).is_absolute()
                and all(re.fullmatch(r"[0-9a-f]{64}", continuation[key])
                        for key in continuation if key != "path")
                and isinstance(plan["audit"].get("active_consumers"), dict),
                "COHORT_FORWARD_PLAN_INVALID",
            )
        extended_budget = (
            plan.get("mode") == "reconciled_stopped"
            and "stop_after" not in plan
            and plan.get("downtime_seconds") == STOPPED_RESUME_BUDGET_SECONDS
        )
        require(
            ("stopped_confirmation" in plan)
            == (plan.get("mode") == "reconciled_stopped"),
            "COHORT_FORWARD_PLAN_INVALID",
        )
        require(
            set(plan) - {"mode", "predecessor", "stop_after", "stopped_confirmation", "closed_feed", "original_close", "intake_continuation"}
            == {
                "schema_version",
                "kind",
                "source",
                "new",
                "audit",
                "created_at",
                "expires_at",
                "downtime_seconds",
                "plan_sha256",
            }
            and type(plan["schema_version"]) is int
            and plan["schema_version"] == 1
            and plan["kind"] == KIND
            and type(plan["downtime_seconds"]) is int
            and (plan["downtime_seconds"] == 600 or extended_budget)
            and plan["plan_sha256"]
            == digest({k: v for k, v in plan.items() if k != "plan_sha256"}),
            "COHORT_FORWARD_PLAN_INVALID",
        )
        created, expires = (
            datetime.fromisoformat(plan["created_at"]),
            datetime.fromisoformat(plan["expires_at"]),
        )
        require(
            expires - created
            == (STOPPED_RESUME_VALIDITY if extended_budget else timedelta(minutes=15)),
            "COHORT_FORWARD_PLAN_INVALID",
        )
        require(created <= now < expires, "COHORT_FORWARD_PLAN_EXPIRED")
        require(
            (
                "mode" not in plan
                and "predecessor" not in plan
                and "stopped_confirmation" not in plan
            )
            or (plan.get("mode") == "reconciled_stopped" and valid_stopped_plan(plan))
            or (
                plan.get("mode") == "confirmed_live_stop"
                and isinstance(plan.get("predecessor"), dict)
                and "live_restart_intent" not in plan["audit"]
                and valid_confirmed_live_stop(
                    plan["audit"].get("confirmed_live_stop"), plan["predecessor"]
                )
            )
            or (
                plan.get("mode") == "confirmed_intake_halt"
                and "live_restart_intent" not in plan["audit"]
                and valid_confirmed_intake_halt(
                    plan["audit"].get("confirmed_intake_halt"),
                    plan.get("predecessor"),
                    plan["audit"],
                )
            )
            or (
                plan.get("mode") == "confirmed_feed_halt"
                and "live_restart_intent" not in plan["audit"]
                and valid_confirmed_feed_halt(
                    plan["audit"].get("confirmed_feed_halt"),
                    plan.get("predecessor"),
                    plan["audit"],
                )
                and (
                    (
                        plan.get("stop_after") == "feed_close"
                        and plan["audit"]["feed_close"].get("kind")
                        == "parked_feed_close_intent_v1"
                    )
                    or (
                        "stop_after" not in plan
                        and plan["audit"]["feed_close"].get("kind")
                        == "feed_close_readback_v1"
                    )
                )
            )
            or (
                plan.get("mode") == ORIGINAL_FEED_MODE
                and "predecessor" not in plan
                and "stopped_confirmation" not in plan
                and "live_restart_intent" not in plan["audit"]
                and valid_original_verified_feed_halt(
                    plan["audit"].get("original_verified_feed_halt"),
                    plan.get("source"), plan["audit"],
                )
                and (
                    (plan.get("stop_after") == "feed_close"
                     and "original_close" not in plan
                     and plan["audit"]["feed_close"].get("kind")
                     == "parked_feed_close_intent_v1")
                    or ("stop_after" not in plan
                        and isinstance(plan.get("original_close"), dict)
                        and plan["audit"]["feed_close"].get("kind")
                        == "feed_close_readback_v1")
                )
            ),
            "COHORT_FORWARD_PLAN_INVALID",
        )
        require(
            "stop_after" not in plan
            or (
                plan.get("mode") in {"confirmed_feed_halt", ORIGINAL_FEED_MODE, "reconciled_stopped"}
                and plan["stop_after"] == "feed_close"
            ),
            "COHORT_FORWARD_PLAN_INVALID",
        )
        require(
            (plan.get("mode") != ORIGINAL_FEED_MODE
             or isinstance(plan.get("source"), dict)
             and plan["source"].get("kind") == ORIGINAL_FEED_SOURCE)
            and (not isinstance(plan.get("source"), dict)
                 or plan["source"].get("kind") != ORIGINAL_FEED_SOURCE
                 or plan.get("mode") in {ORIGINAL_FEED_MODE, "reconciled_stopped"})
            and ("closed_feed" not in plan
                 or plan.get("mode") == "reconciled_stopped")
            and ("original_close" not in plan
                 or plan.get("mode") == ORIGINAL_FEED_MODE),
            "COHORT_FORWARD_PLAN_INVALID",
        )
        registry(
            plan["new"], historical=historical, history_directory=history_directory,
            history_verifier=history_verifier,
        )
    except (TypeError, KeyError, OverflowError):
        raise CohortError("COHORT_FORWARD_PLAN_INVALID") from None


def freeze_forward_recovery(
    host,
    source_plan_path,
    *,
    predecessor_recovery_plan=None,
    close_feed_only=False,
    feed_close_plan=None,
    stopped_confirmation=None,
    original_verified_feed_halt=False,
):
    """Read-only new intent; the historical plan's elapsed budget is never reused."""
    if stopped_confirmation is not None:
        require(
            predecessor_recovery_plan is None
            and type(close_feed_only) is bool
            and not original_verified_feed_halt,
            "COHORT_FORWARD_PLAN_INVALID",
        )
        from app.runtime_stopped_recovery import freeze_stopped

        return freeze_stopped(
            host, source_plan_path, stopped_confirmation,
            close_feed_only=close_feed_only, feed_close_plan=feed_close_plan,
        )
    require(type(original_verified_feed_halt) is bool, "COHORT_FORWARD_PLAN_INVALID")
    if original_verified_feed_halt:
        require(
            predecessor_recovery_plan is None
            and type(close_feed_only) is bool
            and (close_feed_only != (feed_close_plan is not None)),
            "COHORT_FORWARD_PLAN_INVALID",
        )
    source, _state, identity = _source(
        host, source_plan_path, allow_original=original_verified_feed_halt,
    )
    original_close = (
        _original_feed_close_attempt(host, feed_close_plan, identity)[0]
        if original_verified_feed_halt and feed_close_plan is not None
        else None
    )
    predecessor = (
        _load_selected_predecessor(host, predecessor_recovery_plan, identity)[0]
        if predecessor_recovery_plan is not None
        else None
    )
    _no_unresolved_recovery(
        host, predecessor, original_close=original_close,
        original_source=identity if original_verified_feed_halt else None,
    )
    require(
        type(close_feed_only) is bool
        and (not close_feed_only or feed_close_plan is None)
        and (
            original_verified_feed_halt
            or
            not close_feed_only
            and feed_close_plan is None
            or predecessor is not None
            and predecessor.get("feed_halt") is True
        ),
        "COHORT_FORWARD_PLAN_INVALID",
    )
    now = host.now()
    end = getattr(host, "monotonic", monotonic)() + 600

    def budget():
        require(
            getattr(host, "monotonic", monotonic)() < end,
            "COHORT_FORWARD_DEADLINE_EXCEEDED",
        )
        require(
            now <= host.now() < now + timedelta(minutes=15),
            "COHORT_FORWARD_PLAN_EXPIRED",
        )

    kwargs = {"predecessor": predecessor}
    if original_verified_feed_halt:
        kwargs.update(
            original_identity=identity,
            close_feed_only=close_feed_only,
            feed_close_plan=feed_close_plan,
        )
    if predecessor is not None and predecessor.get("feed_halt") is True:
        kwargs.update(close_feed_only=close_feed_only, feed_close_plan=feed_close_plan)
    audit = host.audit_forward(source, budget, **kwargs)
    budget()
    require(
        _source(host, source_plan_path, allow_original=original_verified_feed_halt)[2]
        == identity, "COHORT_FORWARD_SOURCE_DRIFT"
    )
    result = {
        "schema_version": 1,
        "kind": KIND,
        "source": identity,
        "new": source["new"],
        "audit": audit,
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=15)).isoformat(),
        "downtime_seconds": 600,
    }
    if predecessor is not None:
        require(
            _load_selected_predecessor(host, predecessor["plan_path"], identity)[0]
            == predecessor,
            "COHORT_FORWARD_PREDECESSOR_DRIFT",
        )
        result.update(
            mode="confirmed_feed_halt"
            if predecessor.get("feed_halt") is True
            else "confirmed_intake_halt"
            if "ancestor" in predecessor
            else "confirmed_live_stop",
            predecessor=predecessor,
        )
    if original_verified_feed_halt:
        result["mode"] = ORIGINAL_FEED_MODE
        if original_close is not None:
            require(
                _original_feed_close_attempt(
                    host, original_close["plan_path"], identity,
                )[0] == original_close,
                "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
            )
            result["original_close"] = original_close
    if close_feed_only:
        result["stop_after"] = "feed_close"
    result["plan_sha256"] = digest(result)
    _validate(result, host.now())
    return result


def _exclusive_json(path, value):
    raw = (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    _sync_resolution_directory(path.parent)
    require(_resolution_source(path)[0] == raw, "COHORT_FORWARD_RECEIPT_WRITE_UNKNOWN")
    return sha256(raw).hexdigest()


def confirm_unknown_feed_close(host, path):
    """Fresh read-only closure proof; preserve the consumed unknown and never launch."""
    raw, plan = _resolution_source(Path(path))
    _validate(
        plan, datetime.fromisoformat(plan["created_at"])
    )  # Historical audit, not execution.
    predecessor = _feed_predecessor(
        host, plan["predecessor"]["plan_path"], plan["source"]
    )[0]
    with deployment_lock(runtime_dir=host.directory), host.forward_guards(plan):
        identity, plan, state, attempt = _unknown_feed_close(host, path, predecessor)
        _no_unresolved_recovery(host, predecessor, pending_feed_close=identity)
        source, _original, source_identity = _source(host, plan["source"]["plan_path"])
        require(source_identity == plan["source"], "COHORT_FORWARD_SOURCE_DRIFT")
        controller = host._controller()
        end = getattr(host, "monotonic", monotonic)() + 120

        def budget():
            require(
                getattr(host, "monotonic", monotonic)() < end,
                "COHORT_FORWARD_DEADLINE_EXCEEDED",
            )

        proof = host.confirm_feed_close_unknown(source, plan, state, budget)
        require(
            _valid_feed_close(proof, plan["audit"]["feed_close"])
            and proof["observed_pids"]
            == state["effects"]["feed_stop"]["observed_pids"],
            "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
        )
        require(
            _unknown_feed_close(host, path, predecessor)[0] == identity
            and _source(host, plan["source"]["plan_path"])[2] == source_identity
            and host._controller() == controller,
            "COHORT_FORWARD_FEED_CLOSE_DRIFT",
        )
        budget()
        target = attempt / "feed-close-confirmation.json"
        if os.path.lexists(target):
            descriptor, _receipt = _feed_close_attempt(host, path, predecessor)
            fingerprint = descriptor["confirmation_bytes_sha256"]
        else:
            fingerprint = _exclusive_json(
                target,
                {
                    "schema_version": 1,
                    "kind": "feed_close_confirmation_v1",
                    "source_close_attempt": identity,
                    "controller": controller,
                    "feed_close": proof,
                    "recovery_started": False,
                },
            )
        require(
            _unknown_feed_close(host, path, predecessor)[0] == identity,
            "COHORT_FORWARD_FEED_CLOSE_DRIFT",
        )
        return {
            "status": "feed_closed_confirmed",
            "confirmation_sha256": fingerprint,
            "original_attempt_preserved": True,
            "recovery_started": False,
        }


def apply_forward_recovery(host, recovery_plan_path):
    """Resume exact new owners; no install, CAS, protocol change or old restoration."""
    _raw, plan = _resolution_source(Path(recovery_plan_path))
    _validate(plan, host.now())
    continuation = plan.get("intake_continuation")
    if continuation is not None:
        from app.runtime_intake_continuation import observe, read_pin
    valid_from = datetime.fromisoformat(plan["created_at"])
    valid_until = datetime.fromisoformat(plan["expires_at"])
    with deployment_lock(runtime_dir=host.directory), ExitStack() as continuation_guards:
        prior_attempt = (
            host.directory / "cohort-forward-recoveries" / plan["plan_sha256"]
        )
        require(
            not os.path.lexists(prior_attempt), "COHORT_FORWARD_ATTEMPT_ALREADY_EXISTS"
        )
        original_halt = plan.get("mode") == ORIGINAL_FEED_MODE
        original_source = (
            isinstance(plan.get("source"), dict)
            and plan["source"].get("kind") == ORIGINAL_FEED_SOURCE
        )
        source, _state, identity = _source(
            host, plan["source"]["plan_path"], allow_original=original_source,
        )
        predecessor = None
        if plan.get("mode") in {
            "confirmed_live_stop",
            "confirmed_intake_halt",
            "confirmed_feed_halt",
        }:
            predecessor = _load_selected_predecessor(
                host, plan["predecessor"]["plan_path"], identity
            )[0]
            require(
                predecessor == plan["predecessor"], "COHORT_FORWARD_PREDECESSOR_DRIFT"
            )
        original_close = plan.get("original_close") if original_halt else None
        if original_close is not None:
            require(
                _original_feed_close_attempt(
                    host, original_close["plan_path"], identity,
                )[0] == original_close,
                "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
            )
        terminal_pin = None
        if continuation is not None:
            inherited_effects = read_pin(host, plan)
        elif {"disabled_calendars", "closed_calendars", "terminal_recovery_lineage"} & plan["audit"].keys():
            from app.runtime_stopped_recovery import terminal_evidence_pin

            terminal_pin, check_terminal_pin = terminal_evidence_pin(host, plan)
        else:
            _no_unresolved_recovery(
                host, predecessor, stopped=plan.get("stopped_confirmation"),
                stopped_feed_close=plan.get("closed_feed"),
                original_close=original_close,
                original_source=identity if original_halt else None,
            )
        require(identity == plan["source"], "COHORT_FORWARD_SOURCE_DRIFT")
        require(source["new"] == plan["new"], "COHORT_FORWARD_REGISTRY_DRIFT")
        deadline = getattr(host, "monotonic", monotonic)() + plan["downtime_seconds"]

        def budget():
            require(
                valid_from <= host.now() < valid_until,
                "COHORT_FORWARD_PLAN_EXPIRED",
            )
            require(
                getattr(host, "monotonic", monotonic)() < deadline,
                "COHORT_FORWARD_DEADLINE_EXCEEDED",
            )

        def unchanged():
            _validate(plan, host.now())
            if terminal_pin is not None:
                check_terminal_pin()
            elif plan.get("mode") == "reconciled_stopped":
                from app.runtime_stopped_recovery import verify_pin

                verify_pin(
                    host, plan["stopped_confirmation"], own=plan["plan_sha256"],
                    closed_feed=plan.get("closed_feed"),
                    predecessor=continuation["plan_sha256"] if continuation else None,
                )
                if continuation:
                    read_pin(host, plan)
            require(
                host._controller() == plan["audit"]["controller"],
                "COHORT_FORWARD_CONTROLLER_DRIFT",
            )
            require(
                _source(
                    host, plan["source"]["plan_path"],
                    allow_original=original_source,
                )[2] == identity,
                "COHORT_FORWARD_SOURCE_DRIFT",
            )
            if predecessor is not None:
                require(
                    _load_selected_predecessor(
                        host, predecessor["plan_path"], identity
                    )[0]
                    == predecessor,
                    "COHORT_FORWARD_PREDECESSOR_DRIFT",
                )
            if plan.get("mode") == "confirmed_feed_halt" and "stop_after" not in plan:
                frozen_close = plan["audit"]["feed_close"]["attempt"]
                require(
                    _feed_close_attempt(host, frozen_close["plan_path"], predecessor)[0]
                    == frozen_close,
                    "COHORT_FORWARD_FEED_CLOSE_DRIFT",
                )
            if original_close is not None:
                require(
                    _original_feed_close_attempt(
                        host, original_close["plan_path"], identity,
                    )[0] == original_close,
                    "COHORT_FORWARD_FEED_CLOSE_DRIFT",
                )
            host.check_protected_forward(source, plan["audit"])
            budget()

        if continuation:
            continuation_guards.enter_context(host.forward_guards(source))
        with (nullcontext() if continuation else host.forward_guards(source)):
            kwargs = {"expected": plan["audit"], "predecessor": predecessor}
            if original_halt:
                kwargs.update(
                    original_identity=identity,
                    close_feed_only=plan.get("stop_after") == "feed_close",
                    feed_close_plan=(
                        original_close["plan_path"]
                        if original_close is not None else None
                    ),
                )
            if plan.get("mode") == "confirmed_feed_halt":
                kwargs.update(
                    close_feed_only=plan.get("stop_after") == "feed_close",
                    feed_close_plan=(
                        plan["audit"]["feed_close"]["attempt"]["plan_path"]
                        if "stop_after" not in plan
                        else None
                    ),
                )
            if continuation:
                audit = plan["audit"]
                unchanged()
                require(
                    observe(host, source, audit, budget) == audit["active_consumers"],
                    "COHORT_FORWARD_OWNER_UNPROVEN",
                )
                host.check_continuation_calendar_window(source, budget)
            elif plan.get("mode") == "reconciled_stopped":
                from app.runtime_stopped_recovery import audit_for_plan

                audit = audit_for_plan(
                    host, source, plan["stopped_confirmation"], budget,
                    closed_feed=plan.get("closed_feed"), terminal_pin=terminal_pin,
                )
            else:
                audit = host.audit_forward(source, budget, **kwargs)
            budget()
            require(audit == plan["audit"], "COHORT_FORWARD_AUDIT_DRIFT")
            unchanged()
        parent = host.directory / "cohort-forward-recoveries"
        require(not parent.is_symlink(), "COHORT_FORWARD_DIRECTORY_UNSAFE")
        parent.mkdir(mode=0o700, exist_ok=True)
        _directory(parent)
        attempt = parent / plan["plan_sha256"]
        try:
            attempt.mkdir(mode=0o700)
        except FileExistsError:
            raise CohortError("COHORT_FORWARD_ATTEMPT_ALREADY_EXISTS") from None
        _directory(attempt)
        _sync_resolution_directory(parent)
        _exclusive_json(attempt / "plan.json", plan)
        journal = {
            "schema_version": 1,
            "kind": KIND,
            "plan_sha256": plan["plan_sha256"],
            "source": identity,
            "phase": "claimed",
            "effects": dict(inherited_effects) if continuation else {},
        }
        if continuation:
            journal["actions"] = []
        mutated = False

        def persist(phase):
            journal["phase"] = phase
            _write(attempt / "state.json", journal)

        persist("claimed")
        try:

            def step(name, action):
                nonlocal mutated
                unchanged()
                persist(name)
                if name in {"intake", "verified"}:
                    host._forward_diagnostic = None
                if not continuation:
                    mutated = True  # An uncertain command return is never permission to retry.
                result = action()
                if name == "verified":
                    _verification_substep(host, "post_step_guards")
                unchanged()
                journal["effects"][name] = result
                persist(name + "_complete")
                return result

            if plan.get("stop_after") == "feed_close":
                calendars_closed = None
                if "disabled_calendars" in plan["audit"]:
                    from app.runtime_stopped_recovery import close_disabled_calendars

                    def record_calendar(names):
                        journal["effects"]["calendars_closed"] = {"bootout_requested": names}
                        persist("calendar_stop_intent")

                    calendars_closed = step(
                        "calendars_closed",
                        lambda: close_disabled_calendars(
                            host, source, plan["audit"], budget, record_calendar
                        ),
                    )

                def record_feed_stop(value):
                    journal["effects"]["feed_stop"] = value
                    persist("feed_stop_intent")

                proof = step(
                    "feed_stop",
                    lambda: host.stop_parked_feed(
                        source, plan["audit"], budget, record_feed_stop
                    ),
                )
                require(
                    _valid_feed_close(proof, plan["audit"]["feed_close"]),
                    "COHORT_FORWARD_FEED_CLOSE_UNPROVEN",
                )
                receipt = {
                    "schema_version": 1,
                    "kind": "feed_close_readback_v1",
                    "plan_sha256": plan["plan_sha256"],
                    "source": identity,
                    "feed_close": proof,
                    "original_attempt_preserved": True,
                    "recovery_started": False,
                }
                if calendars_closed is not None:
                    receipt["calendars_closed"] = calendars_closed
                journal["receipt_sha256"] = _exclusive_json(
                    attempt / "receipt.json", receipt
                )
                unchanged()
                persist("feed_closed")
                return {
                    "status": "feed_closed",
                    "receipt_sha256": journal["receipt_sha256"],
                    "recovery_started": False,
                    "original_attempt_preserved": True,
                }

            if not continuation and predecessor is None and "live_restart_intent" in plan["audit"]:

                def record_stop(value):
                    journal["effects"]["live_stop"] = value
                    persist("live_stop_intent")

                step(
                    "live_stop",
                    lambda: host.stop_draining_live(
                        source, plan["audit"], budget, record_stop
                    ),
                )
            if continuation:
                intake = inherited_effects["intake"]

                def record_action(stage):
                    nonlocal mutated
                    journal["actions"].append(stage)
                    persist(stage)
                    if stage.endswith("_intent"):
                        mutated = True

                step("feed", lambda: host.resume_feed(
                    source, plan["audit"], budget, record=record_action,
                ))
                continuation_guards.close()
            else:
                step(
                    "consumers",
                    lambda: host.resume_consumers(source, plan["audit"], budget),
                )
                intake = step(
                    "intake", lambda: host.await_consumers(source, plan["audit"], budget)
                )
                step("feed", lambda: host.resume_feed(source, plan["audit"], budget))
            readback = step(
                "verified", lambda: host.verify_forward(source, plan["audit"], budget)
            )
            if continuation:
                step("calendars", lambda: host.forward_calendars(
                    source, budget, record=record_action,
                ))
            else:
                step("calendars", lambda: host.forward_calendars(source, budget))
            original_pointer = None
            if terminal_pin is not None:
                # step() already ran the full unchanged() readback after calendars.
                original_pointer = _resolution_source(host.directory / "cohort-release.json")[0]
                require(sha256(original_pointer).hexdigest() == identity["global_bytes_sha256"],
                        "COHORT_FORWARD_SOURCE_DRIFT")
            else:
                unchanged()
            if continuation:
                require(_valid_continuation_actions(plan, journal["actions"]),
                        "COHORT_FORWARD_RECOVERY_READBACK_REQUIRED")
            receipt = {
                "schema_version": 1,
                "kind": "postcas_forward_recovery_readback",
                "plan_sha256": plan["plan_sha256"],
                "source": identity,
                "observed_at": host.now().isoformat(),
                "intake": intake,
                "readback": readback,
                "natural_acceptance": "pending",
                "original_attempt_preserved": True,
            }
            if plan.get("mode") == "reconciled_stopped":
                receipt["stopped_resolution"] = plan["stopped_confirmation"]
                if "closed_feed" in plan:
                    receipt["feed_close_resolution"] = plan["closed_feed"]
            if continuation:
                receipt["intake_continuation"] = continuation
            if predecessor is not None:
                receipt["predecessor_resolution"] = {
                    "kind": "confirmed_feed_halt_resolution_v1"
                    if predecessor.get("feed_halt") is True
                    else "confirmed_intake_halt_resolution_v1"
                    if "ancestor" in predecessor
                    else "confirmed_live_stop_resolution_v1",
                    "predecessor": predecessor,
                    "successor_plan_sha256": plan["plan_sha256"],
                    "confirmation": plan["audit"][
                        "confirmed_feed_halt"
                        if predecessor.get("feed_halt") is True
                        else "confirmed_intake_halt"
                        if "ancestor" in predecessor
                        else "confirmed_live_stop"
                    ],
                }
            if original_halt:
                receipt["original_feed_halt_resolution"] = {
                    "kind": "original_cohort_verified_feed_halt_resolution_v1",
                    "source": identity,
                    "feed_close": original_close,
                    "confirmation": plan["audit"]["original_verified_feed_halt"],
                }
            receipt_sha = _exclusive_json(attempt / "receipt.json", receipt)
            journal["receipt_sha256"] = receipt_sha
            persist("recovered")
            if original_pointer is None:
                unchanged()
            else:
                check_terminal_pin()
                require(
                    _resolution_source(host.directory / "cohort-release.json")[0]
                    == original_pointer
                    and _source(
                        host, plan["source"]["plan_path"], allow_original=original_source,
                    )[2] == identity
                    and host.bindings() == registry(plan["new"])
                    and host._controller() == plan["audit"]["controller"],
                    "COHORT_FORWARD_SOURCE_DRIFT",
                )
                budget()
            # This is a new recovery result. The original attempt is never rewritten.
            result = {
                "schema_version": 1,
                "kind": "postcas_forward_recovery_result",
                "phase": "switched",
                "source_phase": "outcome_unknown",
                "plan_sha256": plan["plan_sha256"],
                "source_plan_sha256": identity["plan_sha256"],
                "receipt_sha256": receipt_sha,
                "original_attempt_preserved": True,
            }
            if predecessor is not None:
                result["predecessor_resolution"] = {
                    "predecessor_plan_sha256": predecessor["plan_sha256"],
                    "receipt_sha256": receipt_sha,
                }
            if original_halt:
                result["original_feed_halt_resolution"] = {
                    "source_plan_sha256": identity["plan_sha256"],
                    "feed_close_plan_sha256": original_close["plan_sha256"],
                    "receipt_sha256": receipt_sha,
                }
            target = host.directory / "cohort-release.json"
            try:
                _write(target, result)
            except OSError:
                require(
                    _resolution_source(target)[1] == result,
                    "COHORT_FORWARD_POINTER_WRITE_UNKNOWN",
                )
            require(
                _resolution_source(target)[1] == result,
                "COHORT_FORWARD_POINTER_WRITE_UNKNOWN",
            )
            return {
                "status": "recovered",
                "receipt_sha256": receipt_sha,
                "original_attempt_preserved": True,
                "natural_acceptance": "pending",
            }
        except Exception as error:
            from app.runtime_fault_recovery import FaultRecoveryError
            from app.runtime_identity import RuntimeIdentityError
            from app.runtime_deployment import DeploymentError
            from app.reference_trading.receiving_liveness import ReceivingLivenessError

            # Only our typed boundary errors carry public codes. Arbitrary
            # exception text can contain credentials, SQL or provider responses.
            trusted = type(error) in (
                CohortError,
                FaultRecoveryError,
                RuntimeIdentityError,
                DeploymentError,
                ReceivingLivenessError,
            )
            candidate = getattr(error, "code", None) if trusted else None
            if trusted and not isinstance(candidate, str):
                candidate = str(error)
            code = (
                candidate
                if isinstance(candidate, str)
                and re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", candidate)
                else "COHORT_FORWARD_STEP_FAILED"
            )
            allowed_types = {
                "CohortError",
                "FaultRecoveryError",
                "RuntimeIdentityError",
                "DeploymentError",
                "RuntimeError",
                "TypeError",
                "ValueError",
                "KeyError",
                "OSError",
                "PermissionError",
                "FileNotFoundError",
                "BlockingIOError",
                "TimeoutExpired",
                "CalledProcessError",
                "ReceivingLivenessError",
            }
            error_type = type(error).__name__
            stage = journal["phase"]
            journal["error_code"] = code
            journal["error_type"] = (
                error_type if error_type in allowed_types else "REDACTED"
            )
            journal["failed_stage"] = (
                stage
                if isinstance(stage, str) and re.fullmatch(r"[a-z][a-z_]{0,63}", stage)
                else "unknown"
            )
            if stage in {"intake", "verified"}:
                diagnostic = _safe_verification_diagnostic(host)
                if diagnostic is not None:
                    journal[stage + "_diagnostic"] = diagnostic
            try:
                persist("outcome_unknown" if mutated else "precondition_blocked")
            finally:
                if mutated and not continuation and plan.get("stop_after") != "feed_close":
                    try:
                        host.halt_unknown(source)
                    except Exception:
                        pass
            raise CohortError(
                "COHORT_FORWARD_OUTCOME_UNKNOWN" if mutated else code
            ) from None

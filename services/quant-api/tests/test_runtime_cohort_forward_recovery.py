"""Exercise the historical recovery journal protocol without a service host."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256
import json

import pytest

from app.runtime_handover import _write
from tests.test_runtime_cohort import Host, plan


def typed_intake():
    return {
        "schema_version": 2,
        "kind": "reference_receiving_liveness_v1",
        "mode": "durable_receiving_caught_up_idle",
        "calculation_ready": False,
        "before_sha256": "a" * 64,
        "after_sha256": "b" * 64,
        "advanced_count": 0,
        "remaining_count": 0,
        "old_tail_reached": True,
    }


def fixture(tmp_path):
    host = Host(tmp_path)
    source = plan(host)
    path = tmp_path / "source.json"
    _write(path, source)
    host.registry = __import__("app.runtime_cohort", fromlist=["registry"]).registry(
        source["new"]
    )
    directory = host.directory / "cohort-attempts" / source["plan_sha256"]
    directory.mkdir(parents=True, mode=0o700)
    directory.parent.chmod(0o700)
    state = {
        "schema_version": 1,
        "plan_sha256": source["plan_sha256"],
        "phase": "outcome_unknown",
        "effects": {
            "drain": {"owners": {}, "progress": {}},
            "install": {},
            "consumers": {},
        },
        "error_code": "COHORT_WINDOW_TOO_SHORT_OR_UNKNOWN",
    }
    _write(directory / "state.json", state)
    _write(host.directory / "cohort-release.json", state)
    audit = {
        "registry_sha256": host.binding_hash(),
        "installed_sha256": "a" * 64,
        "old_exited_sha256": "b" * 64,
        "protected": source["protected"],
        "new_protected": {"scope": "new-frozen"},
        "owners": {"reference-worker": {"pid": 100, "generation": 29}},
        "controls": {"reference-worker": {"request_id": "c" * 32}},
        "receiving": {"kind": "test_source_proof", "cursor": 10},
        "window": host.session_proof(),
        "controller": {
            "root": str(host.root),
            "tag": "v1.16.15",
            "commit": "d" * 40,
            "tracked_sha256": "e" * 64,
        },
    }
    host._controller = lambda: deepcopy(audit["controller"])

    def check_protected(source, frozen):
        module().require(
            audit["new_protected"] == frozen["new_protected"],
            "COHORT_FORWARD_NEW_PROTECTED_DRIFT",
        )

    host.check_protected_forward = check_protected
    host.audit_forward = lambda source, check_budget, **kwargs: deepcopy(audit)
    host.forward_guards = lambda source: nullcontext()
    host.resume_consumers = lambda *args: (
        host.calls.append("consumers") or {"resumed": True}
    )
    host.await_consumers = lambda *args: host.calls.append("intake") or typed_intake()
    host.resume_feed = lambda *args: host.calls.append("feed") or {"started": True}
    host.verify_forward = lambda *args: host.calls.append("verified") or {
        "continuous_identity": "matched",
        "calculation_ready": False,
        "intake": typed_intake(),
        "natural_acceptance": "pending",
    }
    host.forward_calendars = lambda *args: host.calls.append("calendars") or {
        "calendar_registration_only": True, "identity": "matched",
    }
    host.halt_unknown = lambda *args: host.calls.append("halt")
    host.monotonic = lambda: 0.0
    return host, source, path, directory, state, audit


def module():
    from app import runtime_cohort_recovery

    return runtime_cohort_recovery


def test_forward_recovery_has_new_identity_keeps_original_unknown_and_never_cas(
    tmp_path,
):
    host, source, path, attempt, state, _ = fixture(tmp_path)
    original = (attempt / "state.json").read_bytes()
    frozen = module().freeze_forward_recovery(host, path)
    assert frozen["kind"] == "postcas_forward_recovery_v1"
    assert frozen["plan_sha256"] != source["plan_sha256"]
    assert frozen["source"]["attempt_bytes_sha256"] == sha256(original).hexdigest()
    target = tmp_path / "recovery.json"
    _write(target, frozen)
    result = module().apply_forward_recovery(host, target)
    assert result["status"] == "recovered"
    assert host.calls == ["consumers", "intake", "feed", "verified", "calendars"]
    assert (attempt / "state.json").read_bytes() == original
    global_state = json.loads((host.directory / "cohort-release.json").read_bytes())
    assert global_state["kind"] == "postcas_forward_recovery_result"
    assert global_state["source_phase"] == state["phase"] == "outcome_unknown"
    assert global_state["phase"] == "switched"
    receipt = (
        host.directory
        / "cohort-forward-recoveries"
        / frozen["plan_sha256"]
        / "receipt.json"
    )
    assert sha256(receipt.read_bytes()).hexdigest() == global_state["receipt_sha256"]
    assert result["natural_acceptance"] == "pending"


@pytest.mark.parametrize(
    "phase", ["restore_unknown", "switched", "committed", "cancelled"]
)
def test_only_postcas_unknown_can_be_frozen(tmp_path, phase):
    host, _, path, attempt, state, _ = fixture(tmp_path)
    state["phase"] = phase
    _write(attempt / "state.json", state)
    _write(host.directory / "cohort-release.json", state)
    with pytest.raises(ValueError, match="FORWARD_SOURCE_INVALID"):
        module().freeze_forward_recovery(host, path)
    assert host.calls == []


def test_old_or_other_registry_never_enters_forward_recovery(tmp_path):
    host, _, path, _, _, _ = fixture(tmp_path)
    host.registry = host.old
    with pytest.raises(ValueError, match="FORWARD_REGISTRY_DRIFT"):
        module().freeze_forward_recovery(host, path)


@pytest.mark.parametrize(
    "field",
    [
        "installed_sha256",
        "old_exited_sha256",
        "controls",
        "owners",
        "receiving",
        "protected",
    ],
)
def test_fresh_audit_drift_before_effects_rejects(tmp_path, field):
    host, _, path, attempt, _, audit = fixture(tmp_path)
    frozen = module().freeze_forward_recovery(host, path)
    target = tmp_path / "recovery.json"
    _write(target, frozen)
    audit[field] = "changed"
    before = (attempt / "state.json").read_bytes()
    with pytest.raises(ValueError, match="FORWARD_AUDIT_DRIFT"):
        module().apply_forward_recovery(host, target)
    assert not host.calls
    assert (attempt / "state.json").read_bytes() == before


def test_original_unknown_drift_is_never_overwritten(tmp_path):
    host, _, path, attempt, state, _ = fixture(tmp_path)
    target = tmp_path / "recovery.json"
    _write(target, module().freeze_forward_recovery(host, path))
    _write(attempt / "state.json", {**state, "error_code": "DIFFERENT"})
    with pytest.raises(ValueError, match="FORWARD_SOURCE_(DRIFT|INVALID)"):
        module().apply_forward_recovery(host, target)
    assert host.calls == []


def test_failed_new_resume_preserves_both_unknown_attempts_and_never_restores(tmp_path):
    host, _, path, attempt, _, _ = fixture(tmp_path)
    original = (attempt / "state.json").read_bytes()
    global_original = (host.directory / "cohort-release.json").read_bytes()
    target = tmp_path / "recovery.json"
    frozen = module().freeze_forward_recovery(host, path)
    _write(target, frozen)

    def fail(*args):
        raise RuntimeError("private error must not be persisted")

    host.await_consumers = fail
    with pytest.raises(ValueError, match="FORWARD_OUTCOME_UNKNOWN"):
        module().apply_forward_recovery(host, target)
    assert host.calls == ["consumers", "halt"]
    assert (attempt / "state.json").read_bytes() == original
    assert (host.directory / "cohort-release.json").read_bytes() == global_original
    recovery = (
        host.directory
        / "cohort-forward-recoveries"
        / frozen["plan_sha256"]
        / "state.json"
    )
    assert json.loads(recovery.read_bytes())["phase"] == "outcome_unknown"
    assert b"private error" not in recovery.read_bytes()
    with pytest.raises(ValueError, match="FORWARD_ATTEMPT_ALREADY_EXISTS"):
        module().apply_forward_recovery(host, target)


def test_expired_new_plan_cannot_resume_old_consumed_plan(tmp_path):
    host, _, path, _, _, _ = fixture(tmp_path)
    target = tmp_path / "recovery.json"
    _write(target, module().freeze_forward_recovery(host, path))
    now = host.now()
    host.now = lambda: now + timedelta(minutes=15)
    with pytest.raises(ValueError, match="FORWARD_PLAN_EXPIRED"):
        module().apply_forward_recovery(host, target)
    assert host.calls == []


def test_slow_fresh_audit_cannot_cross_budget_then_resume(tmp_path):
    host, _, path, _, _, audit = fixture(tmp_path)
    target = tmp_path / "recovery.json"
    _write(target, module().freeze_forward_recovery(host, path))
    clock = [0]
    host.monotonic = lambda: clock[0]

    def slow(*args, **kwargs):
        clock[0] = 601
        return deepcopy(audit)

    host.audit_forward = slow
    with pytest.raises(ValueError, match="FORWARD_DEADLINE_EXCEEDED"):
        module().apply_forward_recovery(host, target)
    assert host.calls == []


def test_full_plan_validation_does_not_scale_with_budget_callbacks(
    tmp_path, monkeypatch,
):
    prepared = []
    for callback_count in (10, 1000):
        directory = tmp_path / str(callback_count)
        directory.mkdir(mode=0o700)
        host, _, source_path, _, _, audit = fixture(directory)
        target = directory / "recovery.json"
        _write(target, module().freeze_forward_recovery(host, source_path))

        def audit_with_callbacks(
            _source, check_budget, *, count=callback_count, proof=audit, **_kwargs
        ):
            for _ in range(count):
                check_budget()
            return deepcopy(proof)

        host.audit_forward = audit_with_callbacks
        prepared.append((host, target))

    validate = module()._validate
    calls = [0]

    def counted(*args, **kwargs):
        calls[0] += 1
        return validate(*args, **kwargs)

    monkeypatch.setattr(module(), "_validate", counted)
    totals = []
    for host, target in prepared:
        before = calls[0]
        assert module().apply_forward_recovery(host, target)["status"] == "recovered"
        totals.append(calls[0] - before)
    assert totals[0] == totals[1]
    assert 1 < totals[0] < 30


def test_action_plan_mutation_is_rejected_before_next_stage(tmp_path, monkeypatch):
    host, _, source_path, _, _, _ = fixture(tmp_path)
    target = tmp_path / "recovery.json"
    frozen = module().freeze_forward_recovery(host, source_path)
    _write(target, frozen)
    resolution_source = module()._resolution_source
    captured = {}

    def capture(path):
        raw, value = resolution_source(path)
        if path == target:
            captured["plan"] = value
        return raw, value

    monkeypatch.setattr(module(), "_resolution_source", capture)

    def mutate(_source, _audit, check_budget):
        check_budget()
        host.calls.append("consumers")
        captured["plan"]["audit"]["controller"]["tag"] = "changed"
        return {"resumed": True}

    host.resume_consumers = mutate
    with pytest.raises(ValueError, match="FORWARD_OUTCOME_UNKNOWN"):
        module().apply_forward_recovery(host, target)
    assert host.calls == ["consumers", "halt"]
    state_path = (
        host.directory
        / "cohort-forward-recoveries"
        / frozen["plan_sha256"]
        / "state.json"
    )
    state = json.loads(state_path.read_bytes())
    assert state["error_code"] == "COHORT_FORWARD_PLAN_INVALID"
    assert state["failed_stage"] == "consumers"


@pytest.mark.parametrize(
    ("clock", "error_code"),
    (
        ("wall", "COHORT_FORWARD_PLAN_EXPIRED"),
        ("monotonic", "COHORT_FORWARD_DEADLINE_EXCEEDED"),
    ),
)
def test_hot_budget_still_aborts_mid_action_at_original_limits(
    tmp_path, clock, error_code
):
    host, _, source_path, _, _, _ = fixture(tmp_path)
    target = tmp_path / "recovery.json"
    frozen = module().freeze_forward_recovery(host, source_path)
    _write(target, frozen)
    expires = datetime.fromisoformat(frozen["expires_at"])
    ticks = [0.0]
    host.monotonic = lambda: ticks[0]

    def cross_limit(_source, _audit, check_budget):
        check_budget()
        host.calls.append("consumers")
        if clock == "wall":
            host.now = lambda: expires
        else:
            ticks[0] = 600.0
        check_budget()
        return {"resumed": True}

    host.resume_consumers = cross_limit
    with pytest.raises(ValueError, match="FORWARD_OUTCOME_UNKNOWN"):
        module().apply_forward_recovery(host, target)
    assert host.calls == ["consumers", "halt"]
    state_path = (
        host.directory
        / "cohort-forward-recoveries"
        / frozen["plan_sha256"]
        / "state.json"
    )
    state = json.loads(state_path.read_bytes())
    assert state["error_code"] == error_code
    assert state["failed_stage"] == "consumers"


@pytest.mark.parametrize("phase", ["TRADING", "BREAK", "CLOSED"])
def test_samegen_startup_accepts_authoritative_current_day_without_promotion_rest(
    tmp_path, phase
):
    from datetime import date
    from types import SimpleNamespace
    from app.market_data.market_phase import MarketPhase

    now = Host(tmp_path).now()
    day = now.date()
    session = (
        SimpleNamespace(
            start=now - timedelta(minutes=1), end=now + timedelta(minutes=1)
        )
        if phase == "TRADING"
        else None
    )
    row = SimpleNamespace(
        symbol="rb",
        phase=MarketPhase(phase),
        trading_day=day,
        current_session=session,
        next_session_start=now + timedelta(seconds=1),
    )
    resolver = SimpleNamespace(
        resolve=lambda *args: row, completed_observation_trading_day=lambda *args: day
    )
    result = module().prove_same_generation_startup(
        now=now,
        products=("rb",),
        resolver=resolver,
        registered_day=day,
        subscriptions={"rb": "RB2701"},
        dominant=lambda *args: "RB2701",
        sessions=lambda *args: (object(),),
    )
    assert result["mode"] == "same_generation_startup"
    assert result["registered_trading_day"] == date.isoformat(day)


def test_bounded_startup_window_preserves_proof_and_stops_at_session_end(tmp_path):
    from types import SimpleNamespace
    from app.market_data.market_phase import MarketPhase

    now = Host(tmp_path).now()
    day = now.date()
    session = SimpleNamespace(
        start=now - timedelta(minutes=1), end=now + timedelta(seconds=1)
    )
    phase = SimpleNamespace(
        symbol="rb", phase=MarketPhase.TRADING, trading_day=day,
        current_session=session, next_session_start=None,
    )
    kwargs = dict(
        now=now, products=("rb",),
        resolver=SimpleNamespace(resolve=lambda *_: phase),
        registered_day=day, subscriptions={"rb": "RB2701"},
        dominant=lambda *_: "RB2701", sessions=lambda *_: (session,),
    )
    proof = module().prove_same_generation_startup(**kwargs)
    bounded, valid_until = module().prove_same_generation_startup(
        **kwargs, with_valid_until=True,
    )
    assert bounded == proof
    assert valid_until == session.end


@pytest.mark.parametrize("hour", (6, 18))
def test_bounded_startup_window_stops_at_missing_calendar_threshold(hour):
    from datetime import datetime
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo
    from app.market_data.market_phase import MarketPhase

    zone = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 10, 30, hour - 1, 59, 59, 500000, tzinfo=zone)
    day = now.date()
    session = SimpleNamespace(
        start=now.replace(hour=0), end=now.replace(hour=1),
    )
    phase = SimpleNamespace(
        symbol="rb", phase=MarketPhase.CLOSED, trading_day=day,
        current_session=None, next_session_start=None,
    )
    proof, valid_until = module().prove_same_generation_startup(
        now=now, products=("rb",),
        resolver=SimpleNamespace(resolve=lambda *_: phase),
        registered_day=day, subscriptions={"rb": "RB2701"},
        dominant=lambda *_: "RB2701", sessions=lambda *_: (session,),
        with_valid_until=True,
    )
    assert proof["phases"] == {"rb": "CLOSED"}
    assert valid_until == now.replace(hour=hour, minute=0, second=0, microsecond=0)


@pytest.mark.parametrize(
    "drift", ["unknown", "ownerday", "rank1", "subscription", "sessions", "no_owner"]
)
def test_samegen_startup_rejects_authority_drift_and_never_guesses_closed_day(
    tmp_path, drift
):
    from types import SimpleNamespace
    from app.market_data.market_phase import MarketPhase

    now = Host(tmp_path).now()
    day = now.date()
    row = SimpleNamespace(
        symbol="rb",
        phase=MarketPhase.UNKNOWN if drift == "unknown" else MarketPhase.CLOSED,
        trading_day=None
        if drift == "no_owner"
        else day + timedelta(days=1)
        if drift == "ownerday"
        else day,
        current_session=None,
        next_session_start=now + timedelta(seconds=1),
    )
    resolver = SimpleNamespace(
        resolve=lambda *args: row,
        completed_observation_trading_day=lambda *args: (
            None if drift in {"ownerday", "no_owner"} else day
        ),
    )
    with pytest.raises(ValueError):
        module().prove_same_generation_startup(
            now=now,
            products=("rb",),
            resolver=resolver,
            registered_day=day,
            subscriptions={"rb": "RB2605"}
            if drift == "subscription"
            else {"rb": "RB2701"},
            dominant=lambda *args: "RB2605" if drift == "rank1" else "RB2701",
            sessions=lambda *args: () if drift == "sessions" else (object(),),
        )


def test_clean_but_different_controller_after_atomic_step_is_rejected(tmp_path):
    host, _, path, _, _, audit = fixture(tmp_path)
    target = tmp_path / "recovery.json"
    _write(target, module().freeze_forward_recovery(host, path))

    def drift(*args):
        host.calls.append("consumers")
        host._controller = lambda: {**audit["controller"], "commit": "f" * 40}
        return {"resumed": True}

    host.resume_consumers = drift
    with pytest.raises(ValueError, match="FORWARD_OUTCOME_UNKNOWN"):
        module().apply_forward_recovery(host, target)
    assert host.calls == ["consumers", "halt"]


def test_unresolved_new_recovery_cannot_be_hidden_by_freezing_another_plan(tmp_path):
    host, _, path, _, _, _ = fixture(tmp_path)
    root = host.directory / "cohort-forward-recoveries"
    root.mkdir(mode=0o700)
    attempt = root / ("f" * 64)
    attempt.mkdir(mode=0o700)
    _write(attempt / "state.json", {"phase": "outcome_unknown"})
    with pytest.raises(ValueError, match="FORWARD_RECOVERY_READBACK_REQUIRED"):
        module().freeze_forward_recovery(host, path)


def test_explicit_live_teardown_is_recorded_before_any_bootout_or_resume(tmp_path):
    host, _, path, _, _, audit = fixture(tmp_path)
    audit["live_restart_intent"] = {
        "kind": "draining_live_teardown_v1",
        "observed_pids": [101, 102],
    }
    target = tmp_path / "recovery.json"
    frozen = module().freeze_forward_recovery(host, path)
    _write(target, frozen)

    def stop(source, audit, budget, record):
        record({"phase": "bootout_requested", "observed_pids": [101, 102, 103]})
        journal = (
            host.directory
            / "cohort-forward-recoveries"
            / frozen["plan_sha256"]
            / "state.json"
        )
        assert json.loads(journal.read_bytes())["effects"]["live_stop"][
            "observed_pids"
        ] == [101, 102, 103]
        host.calls.append("bootout_once")
        return {"phase": "absent_exited", "observed_pids": [101, 102, 103]}

    host.stop_draining_live = stop
    module().apply_forward_recovery(host, target)
    assert host.calls == [
        "bootout_once",
        "consumers",
        "intake",
        "feed",
        "verified",
        "calendars",
    ]


def test_live_restart_pid_drift_only_inside_exact_compatible_intent():
    base = {
        "kind": "draining_live_teardown_v1",
        "failure_code": "COHORT_FORWARD_LIVE_DRAIN_RESTART_LOOP",
        "binding_sha256": "a" * 64,
        "installed_sha256": "b" * 64,
        "control_sha256": "c" * 64,
        "observed_pids": [101, 102],
        "owned_pids": [101, 102],
        "minimum_runs": 141,
    }
    current = {
        **base,
        "observed_pids": [103, 104],
        "owned_pids": [103, 104],
        "minimum_runs": 143,
    }
    assert module().compatible_live_restart_intent(current, base)
    for field, value in [
        ("control_sha256", "d" * 64),
        ("binding_sha256", "d" * 64),
        ("installed_sha256", "d" * 64),
        ("minimum_runs", 140),
    ]:
        assert not module().compatible_live_restart_intent(
            {**current, field: value}, base
        )


def test_unknown_bootout_result_never_retries_or_resumes_other_services(tmp_path):
    host, _, path, attempt, _, audit = fixture(tmp_path)
    original = (attempt / "state.json").read_bytes()
    audit["live_restart_intent"] = {
        "kind": "draining_live_teardown_v1",
        "observed_pids": [101, 102],
    }
    frozen = module().freeze_forward_recovery(host, path)
    target = tmp_path / "recovery.json"
    _write(target, frozen)

    def uncertain(source, audit, budget, record):
        record({"phase": "bootout_requested", "observed_pids": [101, 102]})
        host.calls.append("bootout_once")
        raise OSError("private command output")

    host.stop_draining_live = uncertain
    with pytest.raises(ValueError, match="FORWARD_OUTCOME_UNKNOWN"):
        module().apply_forward_recovery(host, target)
    assert host.calls == ["bootout_once", "halt"]
    assert (attempt / "state.json").read_bytes() == original
    state = json.loads(
        (
            host.directory
            / "cohort-forward-recoveries"
            / frozen["plan_sha256"]
            / "state.json"
        ).read_bytes()
    )
    assert state["phase"] == "outcome_unknown"
    assert state["effects"]["live_stop"]["phase"] == "bootout_requested"


def test_second_prefrozen_plan_cannot_retry_first_unknown_recovery(tmp_path):
    host, _, path, _, _, _ = fixture(tmp_path)
    first = module().freeze_forward_recovery(host, path)
    now = host.now()
    host.now = lambda: now + timedelta(seconds=1)
    second = module().freeze_forward_recovery(host, path)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    _write(a, first)
    _write(b, second)

    def fail(*args):
        raise RuntimeError("failure")

    host.await_consumers = fail
    with pytest.raises(ValueError, match="FORWARD_OUTCOME_UNKNOWN"):
        module().apply_forward_recovery(host, a)
    host.calls = []
    with pytest.raises(ValueError, match="FORWARD_RECOVERY_READBACK_REQUIRED"):
        module().apply_forward_recovery(host, b)
    assert not host.calls


def test_new_protected_drift_after_resume_stops_before_feed_and_keeps_original(
    tmp_path,
):
    host, _, path, attempt, _, audit = fixture(tmp_path)
    original = (attempt / "state.json").read_bytes()
    target = tmp_path / "recovery.json"
    _write(target, module().freeze_forward_recovery(host, path))

    def drift(*args):
        host.calls.append("consumers")
        audit["new_protected"] = {"scope": "changed"}
        return {"resumed": True}

    host.resume_consumers = drift
    with pytest.raises(ValueError, match="FORWARD_OUTCOME_UNKNOWN"):
        module().apply_forward_recovery(host, target)
    assert host.calls == ["consumers", "halt"]
    assert (attempt / "state.json").read_bytes() == original


def predecessor_case(tmp_path):
    host, source, path, original_attempt, _, audit = fixture(tmp_path)
    intent = {
        "kind": "draining_live_teardown_v1",
        "failure_code": "COHORT_FORWARD_LIVE_DRAIN_RESTART_LOOP",
        "binding_sha256": module().digest(
            __import__("dataclasses").asdict(
                module().registry(source["new"]).services["live"]
            )
        ),
        "installed_sha256": "b" * 64,
        "control_sha256": "c" * 64,
        "observed_pids": [101, 102],
        "owned_pids": [101, 102],
        "minimum_runs": 141,
    }
    audit["live_restart_intent"] = intent
    first = module().freeze_forward_recovery(host, path)
    a_path = tmp_path / "predecessor.json"
    _write(a_path, first)
    parent = host.directory / "cohort-forward-recoveries"
    parent.mkdir(mode=0o700)
    attempt = parent / first["plan_sha256"]
    attempt.mkdir(mode=0o700)
    _write(attempt / "plan.json", first)
    state = {
        "schema_version": 1,
        "kind": module().KIND,
        "plan_sha256": first["plan_sha256"],
        "source": first["source"],
        "phase": "outcome_unknown",
        "effects": {
            "live_stop": {
                "phase": "bootout_requested",
                "observed_pids": [101, 102, 103],
                "intent": intent,
            }
        },
        "error_code": "COHORT_FORWARD_STEP_FAILED",
    }
    _write(attempt / "state.json", state)
    audit.pop("live_restart_intent")
    proof = {
        "predecessor_plan_sha256": first["plan_sha256"],
        "observed_pids": [101, 102, 103],
        "live_absent": True,
        "observed_pids_exited": True,
        "owner_lock_available": True,
    }
    proof["proof_sha256"] = module().digest(proof)
    audit["confirmed_live_stop"] = proof
    return host, path, a_path, attempt, original_attempt, audit


def test_confirmed_prefix_new_attempt_continues_without_bootout_and_resolves_only_predecessor(
    tmp_path,
):
    host, path, a_path, a_attempt, cohort_attempt, audit = predecessor_case(tmp_path)
    old_a = (a_attempt / "state.json").read_bytes()
    old_cohort = (cohort_attempt / "state.json").read_bytes()
    frozen = module().freeze_forward_recovery(
        host, path, predecessor_recovery_plan=a_path
    )
    assert frozen["mode"] == "confirmed_live_stop"
    b_path = tmp_path / "continuation.json"
    _write(b_path, frozen)
    host.stop_draining_live = lambda *args: pytest.fail(
        "confirmed prefix must never bootout"
    )
    assert module().apply_forward_recovery(host, b_path)["status"] == "recovered"
    assert host.calls == ["consumers", "intake", "feed", "verified", "calendars"]
    assert (a_attempt / "state.json").read_bytes() == old_a
    assert (cohort_attempt / "state.json").read_bytes() == old_cohort
    b_attempt = host.directory / "cohort-forward-recoveries" / frozen["plan_sha256"]
    receipt = json.loads((b_attempt / "receipt.json").read_bytes())
    assert (
        receipt["predecessor_resolution"]["predecessor"]["plan_sha256"]
        == json.loads(a_path.read_bytes())["plan_sha256"]
    )
    module()._no_unresolved_recovery(
        host
    )  # Original A remains unknown, but exact B receipt proves closure.
    calls = list(host.calls)
    with pytest.raises(ValueError, match="ATTEMPT_ALREADY_EXISTS"):
        module().apply_forward_recovery(host, b_path)
    assert host.calls == calls
    (b_attempt / "receipt.json").write_bytes(b'{"tampered":true}')
    with pytest.raises(ValueError, match="READBACK_REQUIRED"):
        module()._no_unresolved_recovery(host)


def test_confirmed_prefix_rejects_another_unresolved_attempt(tmp_path):
    host, path, a_path, _, _, _ = predecessor_case(tmp_path)
    other = host.directory / "cohort-forward-recoveries" / ("e" * 64)
    other.mkdir(mode=0o700)
    _write(other / "state.json", {"phase": "outcome_unknown"})
    with pytest.raises(ValueError, match="READBACK_REQUIRED"):
        module().freeze_forward_recovery(host, path, predecessor_recovery_plan=a_path)
    assert host.calls == []


def test_confirmed_prefix_predecessor_bytes_drift_rejects_before_any_action(tmp_path):
    host, path, a_path, a_attempt, _, _ = predecessor_case(tmp_path)
    frozen = module().freeze_forward_recovery(
        host, path, predecessor_recovery_plan=a_path
    )
    b_path = tmp_path / "continuation.json"
    _write(b_path, frozen)
    state = json.loads((a_attempt / "state.json").read_bytes())
    state["error_code"] = "CHANGED"
    _write(a_attempt / "state.json", state)
    with pytest.raises(ValueError, match="PREDECESSOR"):
        module().apply_forward_recovery(host, b_path)
    assert host.calls == []


def test_safe_failure_diagnostics_preserve_stage_type_and_trusted_code_only(tmp_path):
    from app.runtime_identity import RuntimeIdentityError

    host, _, path, _, _, _ = fixture(tmp_path)
    target = tmp_path / "recovery.json"
    frozen = module().freeze_forward_recovery(host, path)
    _write(target, frozen)

    def fail(*args):
        raise RuntimeIdentityError("IDENTITY_UNAVAILABLE")

    host.await_consumers = fail
    with pytest.raises(ValueError):
        module().apply_forward_recovery(host, target)
    state = json.loads(
        (
            host.directory
            / "cohort-forward-recoveries"
            / frozen["plan_sha256"]
            / "state.json"
        ).read_bytes()
    )
    assert state["failed_stage"] == "intake"
    assert state["error_type"] == "RuntimeIdentityError"
    assert state["error_code"] == "IDENTITY_UNAVAILABLE"


@pytest.mark.parametrize("wrong", ["target", "intent_binding", "extra_effect"])
def test_predecessor_requires_exact_current_target_binding_and_stop_only(
    tmp_path, wrong
):
    host, path, a_path, a_attempt, _, _ = predecessor_case(tmp_path)
    first = json.loads(a_path.read_bytes())
    state = json.loads((a_attempt / "state.json").read_bytes())
    if wrong == "target":
        first["new"]["services"]["live"]["generation"] += 1
    elif wrong == "intent_binding":
        first["audit"]["live_restart_intent"]["binding_sha256"] = "f" * 64
        state["effects"]["live_stop"]["intent"] = first["audit"]["live_restart_intent"]
    else:
        state["effects"]["consumers"] = {"unknown": True}
    if wrong != "extra_effect":
        first["plan_sha256"] = module().digest(
            {k: v for k, v in first.items() if k != "plan_sha256"}
        )
        state["plan_sha256"] = first["plan_sha256"]
        destination = a_attempt.parent / first["plan_sha256"]
        a_attempt.rename(destination)
        a_attempt = destination
    _write(a_path, first)
    _write(a_attempt / "plan.json", first)
    _write(a_attempt / "state.json", state)
    with pytest.raises(ValueError, match="PREDECESSOR"):
        module()._predecessor(host, a_path, module()._source(host, path)[2])
    assert not host.calls


@pytest.mark.parametrize("wrong", ["missing", "none", "false", "hash", "pids", "id"])
def test_confirmed_live_stop_proof_requires_complete_exact_shape(wrong):
    pred = {"plan_sha256": "a" * 64, "observed_pids": [101, 102]}
    proof = {
        "predecessor_plan_sha256": "a" * 64,
        "observed_pids": [101, 102],
        "live_absent": True,
        "observed_pids_exited": True,
        "owner_lock_available": True,
    }
    proof["proof_sha256"] = module().digest(proof)
    assert module().valid_confirmed_live_stop(proof, pred)
    if wrong == "missing":
        proof.pop("live_absent")
    elif wrong == "none":
        proof = None
    elif wrong == "false":
        proof["owner_lock_available"] = False
    elif wrong == "hash":
        proof["proof_sha256"] = "f" * 64
    elif wrong == "pids":
        proof["observed_pids"] = [101]
    else:
        proof["predecessor_plan_sha256"] = "b" * 64
    assert not module().valid_confirmed_live_stop(proof, pred)


def test_self_consistent_receipt_with_false_prefix_proof_cannot_resolve_unknown(
    tmp_path,
):
    host, path, a_path, _, _, _ = predecessor_case(tmp_path)
    frozen = module().freeze_forward_recovery(
        host, path, predecessor_recovery_plan=a_path
    )
    b_path = tmp_path / "continuation.json"
    _write(b_path, frozen)
    module().apply_forward_recovery(host, b_path)
    attempt = host.directory / "cohort-forward-recoveries" / frozen["plan_sha256"]
    plan = json.loads((attempt / "plan.json").read_bytes())
    receipt = json.loads((attempt / "receipt.json").read_bytes())
    state = json.loads((attempt / "state.json").read_bytes())
    confirmation = plan["audit"]["confirmed_live_stop"]
    confirmation["live_absent"] = False
    confirmation["proof_sha256"] = module().digest(
        {k: v for k, v in confirmation.items() if k != "proof_sha256"}
    )
    plan["plan_sha256"] = module().digest(
        {k: v for k, v in plan.items() if k != "plan_sha256"}
    )
    receipt["plan_sha256"] = plan["plan_sha256"]
    receipt["predecessor_resolution"]["successor_plan_sha256"] = plan["plan_sha256"]
    receipt["predecessor_resolution"]["confirmation"] = confirmation
    state["plan_sha256"] = plan["plan_sha256"]
    destination = attempt.parent / plan["plan_sha256"]
    attempt.rename(destination)
    _write(destination / "plan.json", plan)
    _write(destination / "receipt.json", receipt)
    state["receipt_sha256"] = sha256(
        (destination / "receipt.json").read_bytes()
    ).hexdigest()
    _write(destination / "state.json", state)
    with pytest.raises(ValueError, match="READBACK_REQUIRED"):
        module()._no_unresolved_recovery(host)


def intake_halt_case(tmp_path):
    host, path, a_path, a_attempt, cohort_attempt, audit = predecessor_case(tmp_path)
    b = module().freeze_forward_recovery(host, path, predecessor_recovery_plan=a_path)
    b_path = tmp_path / "intake-halt.json"
    _write(b_path, b)
    b_attempt = host.directory / "cohort-forward-recoveries" / b["plan_sha256"]
    b_attempt.mkdir(mode=0o700)
    _write(b_attempt / "plan.json", b)
    _write(
        b_attempt / "state.json",
        {
            "schema_version": 1,
            "kind": module().KIND,
            "plan_sha256": b["plan_sha256"],
            "source": b["source"],
            "phase": "outcome_unknown",
            "failed_stage": "intake",
            "effects": {
                "consumers": {
                    "resumed_generation": module()
                    .registry(b["new"])
                    .services["live"]
                    .generation
                }
            },
            "error_code": "COHORT_FORWARD_STEP_FAILED",
        },
    )
    audit.pop("confirmed_live_stop")
    audit["receiving_context"] = "f" * 64

    def current_audit(source, budget, **kwargs):
        frozen = deepcopy(audit)
        proof = {
            "predecessor_plan_sha256": b["plan_sha256"],
            "owners_sha256": module().digest(frozen["owners"]),
            "controls_sha256": module().digest(frozen["controls"]),
            "receiving_context": frozen["receiving_context"],
            "all_consumers_parked": True,
            "feed_absent": True,
            "current_tail_reached": True,
        }
        proof["proof_sha256"] = module().digest(proof)
        frozen["confirmed_intake_halt"] = proof
        return frozen

    host.audit_forward = current_audit
    return host, path, b_path, a_attempt, b_attempt, cohort_attempt, audit


def test_intake_halt_continues_exact_two_prefixes_without_rewriting_or_bootout(
    tmp_path,
):
    host, path, b_path, a_attempt, b_attempt, cohort_attempt, _ = intake_halt_case(
        tmp_path
    )
    originals = {
        p: (p / "state.json").read_bytes()
        for p in (a_attempt, b_attempt, cohort_attempt)
    }
    frozen = module().freeze_forward_recovery(
        host, path, predecessor_recovery_plan=b_path
    )
    assert frozen["mode"] == "confirmed_intake_halt"
    c_path = tmp_path / "current.json"
    _write(c_path, frozen)
    host.stop_draining_live = lambda *args: pytest.fail("must not bootout")
    assert module().apply_forward_recovery(host, c_path)["status"] == "recovered"
    assert host.calls == ["consumers", "intake", "feed", "verified", "calendars"]
    assert all((p / "state.json").read_bytes() == raw for p, raw in originals.items())
    module()._no_unresolved_recovery(host)
    with pytest.raises(ValueError, match="ATTEMPT_ALREADY_EXISTS"):
        module().apply_forward_recovery(host, c_path)


@pytest.mark.parametrize(
    "mutation",
    [
        "feed_effect",
        "wrong_stage",
        "wrong_generation",
        "third_unknown",
        "old_state_drift",
    ],
)
def test_intake_halt_rejects_any_prefix_or_unresolved_ambiguity(tmp_path, mutation):
    host, path, b_path, a_attempt, b_attempt, _, _ = intake_halt_case(tmp_path)
    state = json.loads((b_attempt / "state.json").read_bytes())
    if mutation == "feed_effect":
        state["effects"]["feed"] = {"started": True}
    elif mutation == "wrong_stage":
        state["failed_stage"] = "feed"
    elif mutation == "wrong_generation":
        state["effects"]["consumers"]["resumed_generation"] += 1
    elif mutation == "old_state_drift":
        a = json.loads((a_attempt / "state.json").read_bytes())
        a["error_code"] = "CHANGED"
        _write(a_attempt / "state.json", a)
    else:
        other = b_attempt.parent / ("e" * 64)
        other.mkdir(mode=0o700)
        _write(other / "state.json", {"phase": "outcome_unknown"})
    _write(b_attempt / "state.json", state)
    with pytest.raises(ValueError):
        module().freeze_forward_recovery(host, path, predecessor_recovery_plan=b_path)
    assert host.calls == []


@pytest.mark.parametrize(
    "drift", ["receipt", "b_state", "a_state", "public_b", "source_state"]
)
def test_intake_halt_closure_revalidates_all_retained_bytes(tmp_path, drift):
    host, path, b_path, a_attempt, b_attempt, cohort_attempt, _ = intake_halt_case(
        tmp_path
    )
    frozen = module().freeze_forward_recovery(
        host, path, predecessor_recovery_plan=b_path
    )
    c_path = tmp_path / "current.json"
    _write(c_path, frozen)
    module().apply_forward_recovery(host, c_path)
    c_attempt = b_attempt.parent / frozen["plan_sha256"]
    target = {
        "receipt": c_attempt / "receipt.json",
        "b_state": b_attempt / "state.json",
        "a_state": a_attempt / "state.json",
        "public_b": b_path,
        "source_state": cohort_attempt / "state.json",
    }[drift]
    value = json.loads(target.read_bytes())
    value["tampered"] = True
    _write(target, value)
    with pytest.raises(ValueError):
        module()._no_unresolved_recovery(host)


def changed_receiving_context_case(tmp_path):
    from tests.reference_trading.test_receiving_liveness import _setup
    from app.reference_trading.receiving_liveness import receiving_context_identity

    directory = tmp_path / "receiving"
    directory.mkdir(mode=0o700)
    _, protocol, _, _, _, capture, sample = _setup(directory)
    capture("11-0")
    capture("12-0")
    before = sample()
    active = protocol.read()
    active["activated_at"] = "2026-10-27T08:00:01+00:00"
    _write(protocol.path, active)
    return receiving_context_identity(before), sample(1), sample(2)


def test_verified_failure_persists_safe_substep_and_sample_times(tmp_path):
    from app.reference_trading.receiving_liveness import ReceivingLivenessError

    host, _, path, original_attempt, _, _ = fixture(tmp_path)
    before = (original_attempt / "state.json").read_bytes()
    frozen = module().freeze_forward_recovery(host, path)
    target = tmp_path / "recovery.json"
    _write(target, frozen)

    def fail(*args):
        host._forward_diagnostic = {
            "substep": "receiving_liveness",
            "observed_at": host.now().isoformat(),
            "before_sampled_at": host.now().isoformat(),
            "before_owner_cycle_at": host.now().isoformat(),
            "current_sampled_at": host.now().isoformat(),
            "current_owner_cycle_at": host.now().isoformat(),
            "private": "must never persist",
        }
        raise ReceivingLivenessError("REFERENCE_RECEIVING_LIVENESS_UNPROVEN")

    host.verify_forward = fail
    with pytest.raises(ValueError, match="FORWARD_OUTCOME_UNKNOWN"):
        module().apply_forward_recovery(host, target)
    state = json.loads(
        (
            host.directory
            / "cohort-forward-recoveries"
            / frozen["plan_sha256"]
            / "state.json"
        ).read_bytes()
    )
    assert state["failed_stage"] == "verified"
    assert state["error_type"] == "ReceivingLivenessError"
    assert state["error_code"] == "REFERENCE_RECEIVING_LIVENESS_UNPROVEN"
    assert state["verified_diagnostic"]["substep"] == "receiving_liveness"
    assert state["verified_diagnostic"]["before_sampled_at"] == host.now().isoformat()
    assert "private" not in state["verified_diagnostic"]
    assert (original_attempt / "state.json").read_bytes() == before


def test_cleaned_same_generation_startup_keeps_absent_subscription_and_session_bound(tmp_path):
    from types import SimpleNamespace
    from app.market_data.market_phase import MarketPhase
    now = Host(tmp_path).now()
    day = now.date()
    future = SimpleNamespace(start=now + timedelta(hours=1), end=now + timedelta(hours=2))
    phase = SimpleNamespace(symbol="rb", phase=MarketPhase.CLOSED, trading_day=day,
        current_session=None, next_session_start=future.start)
    cleanup = dict(status="CLOSED_CLEANED", trading_day=day.isoformat(), cleanup_verified=True,
        subscription_present=False, remaining_bar_keys=0, pending_count=0, natural_bar_verified=False)
    kwargs = dict(now=now, products=("rb",), registered_day=day,
        resolver=SimpleNamespace(resolve=lambda *_: phase), subscriptions=None,
        dominant=lambda *_: "RB2701", sessions=lambda *_: (future,), closed_cleanup=lambda: cleanup)
    proof, until = module().prove_same_generation_startup(**kwargs, with_valid_until=True)
    assert proof["mode"] == "same_generation_closed_cleaned_startup"
    assert proof["subscriptions_sha256"] is None and proof["closed_cleanup"] == cleanup
    assert until == future.start
    for key, value in (("cleanup_verified", False), ("pending_count", 1),
                       ("subscription_present", True), ("remaining_bar_keys", 1)):
        bad = dict(cleanup, **{key: value})
        with pytest.raises(module().CohortError, match="CLEANED_AUTHORITY_UNPROVEN"):
            module().prove_same_generation_startup(**dict(kwargs, closed_cleanup=lambda: bad))
    for subscriptions in ({}, {"rb": "RB2702"}):
        with pytest.raises(module().CohortError):
            module().prove_same_generation_startup(**dict(kwargs, subscriptions=subscriptions))
    phase.phase = MarketPhase.BREAK
    with pytest.raises(module().CohortError, match="CLEANED_SESSION_DRIFT"):
        module().prove_same_generation_startup(**kwargs)
    phase.phase = MarketPhase.CLOSED
    with pytest.raises(module().CohortError, match="CLEANED_AUTHORITY_UNPROVEN"):
        module().prove_same_generation_startup(**dict(kwargs, closed_cleanup=lambda: None))




def test_retired_intake_host_and_cli_are_absent():
    assert not hasattr(module(), "ForwardRecoveryHost")
    assert not hasattr(module(), "main")

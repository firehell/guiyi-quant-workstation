"""A new post-CAS recovery never replays or rewrites the consumed cohort."""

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


def native(tmp_path):
    from app.runtime_cohort_recovery import ForwardRecoveryHost

    host = ForwardRecoveryHost()
    host.directory = tmp_path
    return host


def bounded_window(host, proof=None):
    value = {} if proof is None else proof

    def read(*, with_valid_until=False):
        return (value, host.now() + timedelta(seconds=60)) if with_valid_until else value

    return read


def test_native_parked_proof_requires_actual_matching_pid_and_free_lock(
    tmp_path, monkeypatch
):
    from app import runtime_cohort_recovery as m

    host, source, _, _, _, _ = fixture(tmp_path)
    current = native(tmp_path)
    current.loaded = lambda binding, **kwargs: (
        100 if binding.service != "market-feed" else None
    )
    current.definition_absent = lambda binding: binding.service == "market-feed"
    monkeypatch.setattr(
        m,
        "read_service_state",
        lambda service, **kwargs: {"phase": "parked", "pid": 100, "generation": 29},
    )
    monkeypatch.setattr(m, "owner_process_matches", lambda *args: True)
    monkeypatch.setattr(m, "owner_lock_available", lambda *args, **kwargs: True)
    proof = current._parked_owners(source)
    assert proof["reference-worker"]["pid"] == 100
    monkeypatch.setattr(m, "owner_lock_available", lambda *args, **kwargs: False)
    with pytest.raises(ValueError, match="FORWARD_OWNER_UNPROVEN"):
        current._parked_owners(source)


@pytest.mark.parametrize(
    "field,value", [("generation", 28), ("phase", "active"), ("pid", 99)]
)
def test_native_no_parked_label_or_stale_owner_shortcut(
    tmp_path, monkeypatch, field, value
):
    from app import runtime_cohort_recovery as m

    _, source, _, _, _, _ = fixture(tmp_path)
    current = native(tmp_path)
    current.loaded = lambda binding, **kwargs: (
        100 if binding.service != "market-feed" else None
    )
    current.definition_absent = lambda binding: binding.service == "market-feed"
    state = {"phase": "parked", "pid": 100, "generation": 29, field: value}
    monkeypatch.setattr(m, "read_service_state", lambda *args, **kwargs: state)
    monkeypatch.setattr(m, "owner_process_matches", lambda *args: True)
    monkeypatch.setattr(m, "owner_lock_available", lambda *args, **kwargs: True)
    with pytest.raises(ValueError, match="FORWARD_OWNER_UNPROVEN"):
        current._parked_owners(source)


def test_native_control_proof_freezes_request_and_generation(tmp_path):
    _, source, _, _, _, _ = fixture(tmp_path)
    current = native(tmp_path)
    for service in ("market-feed", "live", "reference-worker", "api", "web"):
        _write(
            tmp_path / (service + ".handover.json"),
            {
                "schema_version": 1,
                "service": service,
                "generation": 29,
                "phase": "drain",
                "request_id": "a" * 32,
            },
        )
    proof = current._controls(source)
    assert proof["reference-worker"]["request_id"] == "a" * 32
    _write(
        tmp_path / "reference-worker.handover.json",
        {**proof["reference-worker"], "generation": 28},
    )
    with pytest.raises(ValueError, match="FORWARD_DRAIN_UNPROVEN"):
        current._controls(source)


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


def test_native_startup_uses_only_native_source_and_completed_registrations(
    tmp_path, monkeypatch
):
    from contextlib import nullcontext
    from fnmatch import fnmatchcase
    from types import SimpleNamespace
    from app.market_data.observation_stream import ObservationStream
    from app.market_data.market_phase import MarketPhase
    from app.market_data.operational_universe import load_operational_products
    import app.db.session as database
    import app.db.readonly as readonly
    import app.market_data.composition as composition

    current = native(tmp_path)
    now = Host(tmp_path).now()
    current.now = lambda: now
    day = now.date()
    # This controller recovers the original 60-product topology.
    legacy_products = tuple(name for name in load_operational_products() if name not in {"ic", "im"})
    products = (*legacy_products, "pd", "pt", "rs")

    class Redis:
        def __init__(self):
            self.values = {
                "live:observations:registered:source:live": day.isoformat(),
                "live:observations:registered:completed:reference": day.isoformat(),
            }

        def get(self, key):
            return self.values.get(key)

        def scan_iter(self, *, match):
            return (key for key in self.values if fnmatchcase(key, match))

        def close(self):
            pass

    redis = Redis()
    source = ObservationStream(redis, kind="source")
    contracts = {p: p.upper() + "2701" for p in products}
    resolver = SimpleNamespace(
        resolve=lambda p, n: SimpleNamespace(
            symbol=p,
            phase=MarketPhase.TRADING,
            trading_day=day,
            current_session=SimpleNamespace(
                start=now - timedelta(seconds=1), end=now + timedelta(minutes=1)
            ),
        )
    )
    feed = SimpleNamespace(
        _products=products,
        source_stream=source,
        _phase_resolver=resolver,
        _store=SimpleNamespace(_redis=redis, subscriptions=lambda day: contracts),
        _dominant_source=SimpleNamespace(dominant_for_day=lambda p, d: contracts[p]),
        _coverage_session_source=lambda *args: (object(),),
    )
    monkeypatch.setattr(database, "SessionLocal", lambda: nullcontext(object()))
    monkeypatch.setattr(
        readonly, "readonly_transaction", lambda *args, **kwargs: nullcontext()
    )
    monkeypatch.setattr(composition, "build_market_feed_service", lambda s: feed)
    assert current.recovery_window()["registered_trading_day"] == day.isoformat()


def test_resume_releases_kernel_owner_locks_before_cancelling_parked_process(
    tmp_path, monkeypatch
):
    import fcntl
    import os
    from threading import Thread
    from app import runtime_cohort_recovery as m
    import app.reference_trading.receiving_liveness as liveness

    _, source, _, _, _, _ = fixture(tmp_path)
    current = native(tmp_path)
    fixed = {"all": "exact"}
    audit = {
        "controller": {"fixed": "controller"},
        "controls": {},
        "owners": {"parked": "proven"},
        "installed_sha256": m.digest(fixed),
        "receiving": "proof",
    }
    for name in m.CONTINUOUS:
        (tmp_path / (name + ".owner.lock")).write_bytes(b"")
        (tmp_path / (name + ".owner.lock")).chmod(0o600)
        control = {
            "schema_version": 1,
            "service": name,
            "generation": 29,
            "phase": "drain",
            "request_id": "a" * 32,
        }
        _write(tmp_path / (name + ".handover.json"), control)
        audit["controls"][name] = control
    current.forward_guards = lambda *args: nullcontext()
    current._controls = lambda *args: deepcopy(audit["controls"])
    current._parked_owners = lambda *args, **kwargs: audit["owners"]
    current._controller = lambda: audit["controller"]
    current.bindings = lambda: m.registry(source["new"])
    current.check_protected_forward = lambda *args: None
    current._fixed = lambda *args: fixed
    current._snapshot = lambda *args: {}
    current._old_exited = lambda *args: None
    current._calculation_boundary = lambda: None
    current.recovery_window = lambda: None
    monkeypatch.setattr(liveness, "receiving_snapshot_identity", lambda v: "proof")
    results = []

    def cancel(name, **kwargs):
        def parked_resume():
            fd = os.open(tmp_path / (name + ".owner.lock"), os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                results.append("resumed")
            except BlockingIOError:
                results.append("RUNTIME_OWNER_BUSY")
            finally:
                os.close(fd)

        thread = Thread(target=parked_resume)
        thread.start()
        thread.join(2)

    monkeypatch.setattr(m, "cancel_drain", cancel)
    current.resume_consumers(source, audit, lambda: None)
    assert results == ["resumed"] * (len(m.CONTINUOUS) - 1)


def test_cli_errors_never_echo_private_exception(tmp_path, monkeypatch, capsys):
    m = module()
    monkeypatch.setattr(m, "ForwardRecoveryHost", lambda: object())

    def fail(*args):
        raise RuntimeError("private://password")

    monkeypatch.setattr(m, "freeze_forward_recovery", fail)
    assert (
        m.main(
            [
                "plan",
                "--source-plan",
                str(tmp_path / "input"),
                "--output",
                str(tmp_path / "output"),
            ]
        )
        == 2
    )
    captured = capsys.readouterr()
    assert not captured.out
    assert json.loads(captured.err) == {
        "status": "blocked",
        "code": "COHORT_FORWARD_OPERATION_FAILED",
    }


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


def test_active_capture_calculation_interleave_waits_for_fresh_round_within_budget(
    tmp_path, monkeypatch
):
    from app import runtime_cohort_recovery as m
    import app.reference_trading.receiving_liveness as liveness
    from tests.reference_trading.test_receiving_liveness import NOW

    host, source, _, _, _, _ = fixture(tmp_path)
    current = native(host.directory)
    current.now = host.now
    current.monotonic = lambda: 0.0
    current.recovery_window = bounded_window(
        current, {"mode": "same_generation_startup", "closed_idle": False}
    )
    current._active = lambda binding: {
        "at": current.now().isoformat(),
        "pid": 100,
        "generation": binding.generation,
        "service": binding.service,
        "phase": "active",
        "ready": True,
        "proof": {
            "receiving": {"protocol_version": 2, "intake_error": None},
            "reference_runtime": {"stage": "receiving_cycle"},
        },
    }
    pending = iter([(1, 0), (0, 0), (0, 0)])
    current._read_calculation_boundary = lambda: next(pending)
    count = [0]

    def snapshot(*args, **kwargs):
        count[0] += 1
        return {
            "owner_cycle_at": (NOW + timedelta(seconds=count[0])).isoformat()
        }

    current._snapshot = snapshot
    current._fixed = lambda *args: None
    monkeypatch.setattr(m, "port_is_ready", lambda name: True)
    monkeypatch.setattr(m, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        liveness, "receiving_sample_is_fresh", lambda *args, **kwargs: True
    )
    monkeypatch.setattr(
        liveness,
        "verify_receiving_continuity",
        lambda before, after: liveness.verify_receiving_nonregression(before, after),
    )
    monkeypatch.setattr(
        liveness,
        "verify_receiving_nonregression",
        lambda *args, **kwargs: {"advanced_count": 1, "caught_up_idle": False},
    )
    monkeypatch.setattr(
        liveness,
        "prove_receiving_liveness",
        lambda *args, **kwargs: {
            "mode": "durable_receiving",
            "calculation_ready": False,
        },
    )
    result = current.await_consumers(source, {}, lambda: None)
    assert result["calculation_ready"] is False
    assert count[0] == 2  # No sample accepted in the legal capture->calculation gap.


def test_calculation_unknown_is_rejected_in_both_parked_and_active_modes(tmp_path):
    current = native(tmp_path)
    current._read_calculation_boundary = lambda: (0, 1)
    for active in (False, True):
        with pytest.raises(ValueError, match="FORWARD_CALCULATION_UNKNOWN"):
            current._calculation_boundary(active=active)


def test_unresolved_new_recovery_cannot_be_hidden_by_freezing_another_plan(tmp_path):
    host, _, path, _, _, _ = fixture(tmp_path)
    root = host.directory / "cohort-forward-recoveries"
    root.mkdir(mode=0o700)
    attempt = root / ("f" * 64)
    attempt.mkdir(mode=0o700)
    _write(attempt / "state.json", {"phase": "outcome_unknown"})
    with pytest.raises(ValueError, match="FORWARD_RECOVERY_READBACK_REQUIRED"):
        module().freeze_forward_recovery(host, path)


def test_native_verify_preserves_api_version_gate(tmp_path, monkeypatch):
    import app.services.deployment_identity as identities
    import urllib.request

    host, source, _, _, _, _ = fixture(tmp_path)
    current = native(host.directory)
    current._await = lambda *args, **kwargs: {"mode": "durable_receiving"}
    current._fixed = lambda *args: None
    monkeypatch.setattr(
        identities,
        "deployment_identity_health",
        lambda **kwargs: {
            "services": {
                module().IDENTITY_NAMES.get(name, name): {"status": "matched"}
                for name in module().CONTINUOUS
            }
        },
    )

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            return b'{"version":"0.0.0"}'

    monkeypatch.setattr(urllib.request, "urlopen", lambda *args, **kwargs: Response())
    with pytest.raises(ValueError, match="FORWARD_API_VERSION_MISMATCH"):
        current.verify_forward(source, {}, lambda: None)
    assert current._forward_diagnostic["substep"] == "api_http"


@pytest.mark.parametrize(
    "failed_substep", ("deployment_identity", "api_http", "web_http")
)
def test_native_verified_diagnostic_locates_the_actual_check_without_private_text(
    tmp_path, monkeypatch, failed_substep
):
    import app.services.deployment_identity as identities
    import urllib.request

    host, source, _, _, _, _ = fixture(tmp_path)
    current = native(host.directory)
    current._await = lambda *args, **kwargs: {"mode": "durable_receiving"}

    def identity(**kwargs):
        if failed_substep == "deployment_identity":
            raise OSError("private identity error")
        return {
            "services": {
                module().IDENTITY_NAMES.get(name, name): {"status": "matched"}
                for name in module().CONTINUOUS
            }
        }

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            tag = module().registry(source["new"]).services["api"].tag
            return json.dumps({"version": tag[1:]}).encode()

    def request(url, **kwargs):
        if ("8000" in url and failed_substep == "api_http") or (
            "5173" in url and failed_substep == "web_http"
        ):
            raise OSError("private network error")
        return Response()

    monkeypatch.setattr(identities, "deployment_identity_health", identity)
    monkeypatch.setattr(urllib.request, "urlopen", request)
    with pytest.raises(OSError):
        current.verify_forward(source, {}, lambda: None)
    diagnostic = module()._safe_verification_diagnostic(current)
    assert diagnostic["substep"] == failed_substep
    assert "private" not in json.dumps(diagnostic)


@pytest.mark.parametrize("substep", ("private arbitrary error", [], None))
def test_arbitrary_diagnostic_labels_are_not_persistable(tmp_path, substep):
    current = native(tmp_path)
    current._forward_diagnostic = {"substep": substep, "private": "hidden"}
    assert module()._safe_verification_diagnostic(current) is None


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


def prepared_native_stop(tmp_path, monkeypatch):
    m = module()
    host, source, _, _, _, audit = fixture(tmp_path)
    current = native(host.directory)
    intent = {
        "kind": "draining_live_teardown_v1",
        "failure_code": "COHORT_FORWARD_LIVE_DRAIN_RESTART_LOOP",
        "binding_sha256": "a" * 64,
        "installed_sha256": "b" * 64,
        "control_sha256": "c" * 64,
        "observed_pids": [101, 102],
        "owned_pids": [101, 102],
        "minimum_runs": 141,
    }
    audit["live_restart_intent"] = intent
    audit["controls"]["live"] = {"request_id": "c" * 32}
    current.forward_guards = lambda *args: nullcontext()
    current.check_protected_forward = lambda *args: None
    current._fixed = lambda *args: {"live": {"sha256": "b" * 64}}
    audit["installed_sha256"] = m.digest(current._fixed())
    current._controls = lambda *args: audit["controls"]
    current._live_launchd_sample = lambda *args: {"pid": 104, "runs": 143}
    current._live_restart_intent = lambda *args, **kwargs: {
        **intent,
        "observed_pids": [103, 104],
        "owned_pids": [103, 104],
        "minimum_runs": 143,
    }
    current._parked_owners = lambda *args, **kwargs: audit["owners"]
    current._snapshot = lambda *args: {}
    current._calculation_boundary = lambda: True
    current._old_exited = lambda *args: None
    current.recovery_window = lambda: {"mode": "same_generation_startup"}
    current.monotonic = lambda: 0
    current._controller = lambda: audit["controller"]
    calls = []
    absent = [False]

    def launch(*args, **kwargs):
        calls.append(args[0])
        absent[0] = True

    current.launch = launch
    current.definition_absent = lambda *args: absent[0]
    monkeypatch.setattr(m, "owner_lock_available", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        m.os, "kill", lambda pid, signal: (_ for _ in ()).throw(ProcessLookupError())
    )
    import app.reference_trading.receiving_liveness as liveness

    monkeypatch.setattr(
        liveness, "receiving_snapshot_identity", lambda value: audit["receiving"]
    )
    recorded = []
    return current, source, audit, calls, recorded


def test_native_stop_issues_one_bootout_tracks_all_pids_and_requires_exit_before_resume(
    tmp_path, monkeypatch
):
    current, source, audit, calls, recorded = prepared_native_stop(
        tmp_path, monkeypatch
    )
    result = current.stop_draining_live(
        source, audit, lambda: None, lambda value: recorded.append(deepcopy(value))
    )
    assert calls == ["bootout"]
    assert recorded[0]["phase"] == "bootout_requested"
    assert result["observed_pids"] == [101, 102, 103, 104]
    assert result["phase"] == "absent_exited"
    assert current._live_stopped is True


@pytest.mark.parametrize(
    "state,drift",
    [
        ("spawn scheduled", None),
        ("running", None),
        ("running", "command"),
        ("spawn scheduled", "root"),
        ("running", "generation"),
    ],
)
def test_live_sample_known_restart_state_preserves_every_identity_check(
    tmp_path, monkeypatch, state, drift
):
    from app import runtime_cohort_recovery as m
    import app.runtime_identity as identity
    from app.runtime_bindings import authorized_program_arguments

    host, source, _, _, _, _ = fixture(tmp_path)
    current = native(host.directory)
    binding = m.registry(source["new"]).services["live"]
    arguments = authorized_program_arguments(binding, current.home)
    if drift == "command":
        arguments = ("/bin/bash", "/foreign/launcher", "live")
    root = "/foreign/root" if drift == "root" else binding.root
    generation = 28 if drift == "generation" else binding.generation
    lines = [
        binding.label + " = {",
        " state = " + state,
        " working directory = " + binding.root,
        " runs = 141",
        " last exit code = 1",
    ]
    if state == "running":
        lines.append(" pid = 101")
    lines += [
        " arguments = {",
        *arguments,
        " }",
        " environment = {",
        " GUIYI_PROJECT_ROOT => " + root,
        " GUIYI_RUNTIME_COMMIT => " + binding.commit,
        " GUIYI_RUNTIME_TAG => " + binding.tag,
        " GUIYI_RUNTIME_GENERATION => " + str(generation),
        " }",
        "}",
    ]
    monkeypatch.setattr(
        identity, "read_launchd_service", lambda *args, **kwargs: "\n".join(lines)
    )
    monkeypatch.setattr(
        m,
        "read_service_state",
        lambda *args, **kwargs: {
            "phase": "active",
            "pid": 101,
            "generation": binding.generation,
        },
    )
    monkeypatch.setattr(m, "owner_lock_available", lambda *args, **kwargs: False)
    if drift:
        with pytest.raises(ValueError):
            current._live_launchd_sample(source)
    else:
        sample = current._live_launchd_sample(source)
        assert sample["pid"] == (101 if state == "running" else None)
        assert sample["runs"] == 141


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


def test_live_intent_keeps_unowned_observed_pid_and_requires_two_owned(
    tmp_path, monkeypatch
):
    m = module()
    host, source, _, _, _, _ = fixture(tmp_path)
    current = native(host.directory)
    current.monotonic = lambda: 0
    current._controls = lambda source: {"live": {"fixed": "control"}}
    samples = iter(
        [
            {"pid": None, "observed_pid": 101, "runs": 141},
            {"pid": 102, "observed_pid": 102, "runs": 142},
            {"pid": 103, "observed_pid": 103, "runs": 143},
        ]
    )
    current._live_launchd_sample = lambda source: next(samples)
    monkeypatch.setattr(m, "sleep", lambda seconds: None)
    result = current._live_restart_intent(
        source, "b" * 64, {"fixed": "control"}, lambda: None
    )
    assert result["owned_pids"] == [102, 103]
    assert result["observed_pids"] == [101, 102, 103]
    assert current._observed_live_pids == {101, 102, 103}


def test_label_absent_but_unowned_inflight_pid_alive_never_allows_resume(
    tmp_path, monkeypatch
):
    m = module()
    current, source, audit, calls, recorded = prepared_native_stop(
        tmp_path, monkeypatch
    )
    current._observed_live_pids = {
        99
    }  # Earlier fresh apply-audit sample must also survive normalization.
    current._live_launchd_sample = lambda source: {
        "pid": None,
        "observed_pid": 105,
        "runs": 144,
    }

    def kill(pid, signal):
        if pid == 105:
            return None
        raise ProcessLookupError()

    monkeypatch.setattr(m.os, "kill", kill)
    monkeypatch.setattr(m, "sleep", lambda seconds: None)
    checks = [0]

    def budget():
        checks[0] += 1
        if checks[0] > 20:
            raise m.CohortError("COHORT_FORWARD_DEADLINE_EXCEEDED")

    with pytest.raises(ValueError, match="DEADLINE_EXCEEDED"):
        current.stop_draining_live(
            source, audit, budget, lambda value: recorded.append(deepcopy(value))
        )
    assert calls == ["bootout"]
    assert set(recorded[0]["observed_pids"]) == {99, 101, 102, 103, 104, 105}
    assert not getattr(current, "_live_stopped", False)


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


def protected_native(tmp_path):
    import plistlib

    m = module()
    host, source, _, _, _, _ = fixture(tmp_path)
    current = native(host.directory)
    old, new = m.registry(source["old"]), m.registry(source["new"])
    old_root, new_root = (
        host.old.services["live"].root,
        host.registry.services["live"].root,
    )
    markers = (
        "market-runtime-enabled",
        "reference-worker-enabled",
        "weekly-audit-enabled",
    )
    for root in (old_root, new_root):
        run = __import__("pathlib").Path(root) / ".run"
        run.mkdir()
        for name in markers:
            (run / name).write_bytes(b"enabled\n")
        (run / "after-market-history.json").write_bytes(
            ("old-original" if root == old_root else "promoted-copy").encode()
        )
    shared = current.directory / "private-state.json"
    shared.write_bytes(b"private-unchanged")
    snapshots = {}
    for reg, root in ((old, old_root), (new, new_root)):
        run = __import__("pathlib").Path(root) / ".run"
        snapshots[root] = {
            "db_scope_policy_identity_sha256": "a" * 64,
            "files": {
                str(path): sha256(path.read_bytes()).hexdigest()
                for path in (*run.iterdir(), shared)
            },
        }
    source["protected"] = deepcopy(snapshots[old_root])
    current._controller = lambda: {"fixed": "controller"}
    current.bindings = lambda: new
    current.verify_release = lambda *args: None
    current.contracts = lambda root: new.services["live"].contracts
    current.protected = lambda reg: deepcopy(
        snapshots[next(iter(reg.services.values())).root]
    )
    current.check_schema_compatibility = lambda source: None
    current.path = lambda binding: current.directory / (binding.service + ".plist")
    for binding in new.services.values():
        current.path(binding).write_bytes(plistlib.dumps({}))
    launcher = current.directory / "run-local-service.sh"
    launcher.write_bytes(b"launcher")
    source["installed"]["launcher_sha256"] = sha256(launcher.read_bytes()).hexdigest()
    current.bytes = lambda path: __import__("pathlib").Path(path).read_bytes()
    current.verify_plist = lambda *args: None
    return current, source, snapshots, old_root, new_root


def test_native_fixed_preserves_old_and_independently_pins_new_root_state(tmp_path):
    current, source, snapshots, old_root, new_root = protected_native(tmp_path)
    assert (
        snapshots[old_root] != snapshots[new_root]
    )  # History hashes may differ; identities keep real paths.
    current._fixed(source, lambda: None)
    current.check_protected_forward(source, {"new_protected": snapshots[new_root]})
    assert source["protected"] == snapshots[old_root]


@pytest.mark.parametrize(
    "drift",
    [
        "old_history",
        "old_stable",
        "db_scope",
        "new_private_added",
        "shared_missing",
        "new_history_after_freeze",
        "marker_bad",
        "marker_missing",
    ],
)
def test_native_protected_preimages_reject_every_non_root_drift(tmp_path, drift):
    from pathlib import Path

    current, source, snapshots, old_root, new_root = protected_native(tmp_path)
    frozen = deepcopy(snapshots[new_root])
    if drift == "old_history":
        snapshots[old_root]["files"][
            str(Path(old_root) / ".run/after-market-history.json")
        ] = "f" * 64
    elif drift == "old_stable":
        snapshots[old_root]["files"][str(current.directory / "private-state.json")] = (
            "f" * 64
        )
    elif drift == "db_scope":
        snapshots[new_root]["db_scope_policy_identity_sha256"] = "f" * 64
    elif drift == "new_private_added":
        snapshots[new_root]["files"][
            str(Path(new_root) / "notification-private.json")
        ] = "f" * 64
    elif drift == "shared_missing":
        snapshots[new_root]["files"].pop(str(current.directory / "private-state.json"))
    elif drift == "new_history_after_freeze":
        snapshots[new_root]["files"][
            str(Path(new_root) / ".run/after-market-history.json")
        ] = "f" * 64
    elif drift == "marker_bad":
        (Path(new_root) / ".run/market-runtime-enabled").write_bytes(b"other\n")
    elif drift == "marker_missing":
        (Path(new_root) / ".run/market-runtime-enabled").unlink()
    current._expected_new_protected = frozen
    with pytest.raises(ValueError, match="PROTECTED|ACTIVATION"):
        current._fixed(source, lambda: None)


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


def confirmed_native(tmp_path, monkeypatch):
    m = module()
    host, path, a_path, _, _, _ = predecessor_case(tmp_path)
    source, _, identity = m._source(host, path)
    pred, previous = m._predecessor(host, a_path, identity)
    current = native(host.directory)
    current.bindings = host.bindings
    current.verify_release = lambda *args: None
    expected = dict(previous["audit"]["owners"])
    expected["live"] = {
        "phase": "absent",
        "generation": m.registry(source["new"]).services["live"].generation,
    }
    current.definition_absent = lambda binding: True
    current._parked_owners = lambda *args, **kwargs: expected
    current.check_protected_forward = lambda *args: None
    current.check_schema_compatibility = lambda *args: None
    current._old_exited = lambda *args: None
    current._calculation_boundary = lambda: True
    current._snapshot = lambda *args: {}
    monkeypatch.setattr(m, "owner_lock_available", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        m.os, "kill", lambda *args: (_ for _ in ()).throw(ProcessLookupError())
    )
    import app.reference_trading.receiving_liveness as liveness

    monkeypatch.setattr(
        liveness,
        "receiving_snapshot_identity",
        lambda v: previous["audit"]["receiving"],
    )
    return current, source, pred, previous


def test_native_confirmed_prefix_is_readonly_and_never_launches(tmp_path, monkeypatch):
    current, source, pred, _ = confirmed_native(tmp_path, monkeypatch)
    current.launch = lambda *args, **kwargs: pytest.fail("readback must not launch")
    proof = current.confirm_live_stop(source, pred, lambda: None)
    assert module().valid_confirmed_live_stop(proof, pred)
    assert current._live_stopped is True


@pytest.mark.parametrize(
    "wrong",
    ["live_present", "lock_busy", "pid_alive", "other_owner", "source", "pending"],
)
def test_native_confirmed_prefix_rejects_incomplete_readback(
    tmp_path, monkeypatch, wrong
):
    current, source, pred, _ = confirmed_native(tmp_path, monkeypatch)
    if wrong == "live_present":
        current.definition_absent = lambda binding: False
    elif wrong == "lock_busy":
        monkeypatch.setattr(
            module(), "owner_lock_available", lambda *args, **kwargs: False
        )
    elif wrong == "pid_alive":
        monkeypatch.setattr(module().os, "kill", lambda *args: None)
    elif wrong == "other_owner":
        current._parked_owners = lambda *args, **kwargs: {}
    elif wrong == "source":
        import app.reference_trading.receiving_liveness as liveness

        monkeypatch.setattr(
            liveness, "receiving_snapshot_identity", lambda v: "changed"
        )
    else:

        def pending():
            raise module().CohortError("COHORT_FORWARD_CALCULATION_UNKNOWN")

        current._calculation_boundary = pending
    with pytest.raises(ValueError):
        current.confirm_live_stop(source, pred, lambda: None)
    assert not getattr(current, "_live_stopped", False)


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


def await_intake_case(tmp_path, monkeypatch):
    import app.reference_trading.receiving_liveness as liveness
    from tests.reference_trading.test_receiving_liveness import NOW

    m = module()
    host, source, _, _, _, _ = fixture(tmp_path)
    current = native(host.directory)
    current.now = host.now
    current.monotonic = lambda: 0.0
    current.recovery_window = bounded_window(current, {"closed_idle": False})
    current._active = lambda binding: {
        "at": current.now().isoformat(),
        "pid": 100,
        "generation": binding.generation,
        "service": binding.service,
        "ready": True,
        "proof": {
            "receiving": {"protocol_version": 2, "intake_error": None},
            "reference_runtime": {"stage": "receiving_cycle"},
        },
    }
    current._calculation_boundary = lambda **kwargs: True
    count = [0]

    def sample(*args, **kwargs):
        count[0] += 1
        return {
            "owner_cycle_at": (NOW + timedelta(seconds=count[0])).isoformat(),
            "sequence": count[0],
        }

    current._snapshot = sample
    current._fixed = lambda *args: None
    monkeypatch.setattr(m, "port_is_ready", lambda name: True)
    monkeypatch.setattr(m, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        liveness, "receiving_sample_is_fresh", lambda *args, **kwargs: True
    )
    monkeypatch.setattr(
        liveness,
        "verify_receiving_continuity",
        lambda before, after: liveness.verify_receiving_nonregression(before, after),
    )
    return current, source, liveness, count


def test_intake_zero_progress_waits_then_accepts_later_real_progress(
    tmp_path, monkeypatch
):
    current, source, liveness, count = await_intake_case(tmp_path, monkeypatch)
    monkeypatch.setattr(
        liveness,
        "verify_receiving_nonregression",
        lambda before, after, **kwargs: {
            "advanced_count": int(after["sequence"] >= 3),
            "caught_up_idle": False,
        },
    )

    def prove(before, after, **kwargs):
        assert after["sequence"] >= 3, "no progress yet"
        return {"mode": "durable_receiving"}

    monkeypatch.setattr(liveness, "prove_receiving_liveness", prove)
    assert (
        current.await_consumers(source, {}, lambda: None)["mode"] == "durable_receiving"
    )
    assert count[0] == 3


def test_intake_nonregression_failure_is_fatal_without_waiting(tmp_path, monkeypatch):
    current, source, liveness, count = await_intake_case(tmp_path, monkeypatch)

    def broken(*args, **kwargs):
        raise liveness.ReceivingLivenessError("REFERENCE_RECEIVING_LIVENESS_UNPROVEN")

    monkeypatch.setattr(liveness, "verify_receiving_nonregression", broken)
    monkeypatch.setattr(
        liveness, "prove_receiving_liveness", lambda *args, **kwargs: {"mode": "wrong"}
    )
    with pytest.raises(liveness.ReceivingLivenessError):
        current.await_consumers(source, {}, lambda: None)
    assert count[0] == 2


def test_intake_pending_does_not_extend_original_budget(tmp_path, monkeypatch):
    current, source, liveness, count = await_intake_case(tmp_path, monkeypatch)
    monkeypatch.setattr(
        liveness,
        "verify_receiving_nonregression",
        lambda *args, **kwargs: {"advanced_count": 0, "caught_up_idle": False},
    )
    monkeypatch.setattr(
        liveness,
        "prove_receiving_liveness",
        lambda *args, **kwargs: pytest.fail("pending is not ready"),
    )
    checks = [0]

    def budget():
        checks[0] += 1
        if checks[0] >= 5:
            raise module().CohortError("COHORT_FORWARD_DEADLINE_EXCEEDED")

    with pytest.raises(ValueError, match="DEADLINE_EXCEEDED"):
        current.await_consumers(source, {}, budget)
    assert count[0] == 4


@pytest.mark.parametrize("tail_gap", [False, True])
def test_native_intake_halt_requires_current_parked_owners_and_complete_current_frontier(
    tmp_path, monkeypatch, tail_gap
):
    import app.reference_trading.receiving_liveness as liveness

    m = module()
    host, path, b_path, _, _, _, audit = intake_halt_case(tmp_path)
    audit["owners"]["live"] = {"pid": 101, "generation": 29, "phase": "parked"}
    source, _, identity = m._source(host, path)
    predecessor, previous = m._intake_predecessor(host, b_path, identity)
    current = native(host.directory)
    current.now = host.now
    current.bindings = host.bindings
    current.binding_hash = host.binding_hash
    current._fixed = lambda *args: (
        setattr(current, "_new_protected", audit["new_protected"]) or {}
    )
    current._old_exited = lambda *args: "old-exited"
    current._controls = lambda *args: deepcopy(audit["controls"])
    seen = []

    def parked(*args, **kwargs):
        seen.append(kwargs)
        return deepcopy(audit["owners"])

    current._parked_owners = parked
    current.definition_absent = lambda binding: True
    current._calculation_boundary = lambda **kwargs: True
    current._snapshot = lambda *args: {
        "old_tail_reached": True,
        "days": {
            "2026-10-27": {
                "ack": "10-0",
                "current_tail": "11-0" if tail_gap else "10-0",
                "final_tail": "11-0" if tail_gap else "10-0",
            }
        },
    }
    current.recovery_window = lambda: {"mode": "same_generation_startup"}
    current._controller = host._controller
    current.confirm_live_stop = lambda *args: pytest.fail(
        "current Live has been restarted; old absent proof is invalid"
    )
    monkeypatch.setattr(m, "_source", lambda *args: (source, {}, identity))
    original = m._resolution_source

    def read(path):
        raw, value = original(path)
        if str(path).endswith("state.json") and "cohort-attempts" in str(path):
            value = deepcopy(value)
            value["effects"]["drain"]["progress"] = {
                name: {} for name in ("market-feed", "live")
            }
        return raw, value

    monkeypatch.setattr(m, "_resolution_source", read)
    monkeypatch.setattr(m, "_intake_predecessor", lambda *args: (predecessor, previous))
    monkeypatch.setattr(m, "observation_progress", lambda *args: {})
    monkeypatch.setattr(m, "recovery_progress_reached", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        liveness, "receiving_context_identity", lambda snapshot: "f" * 64
    )
    monkeypatch.setattr(
        liveness, "receiving_snapshot_identity", lambda snapshot: "a" * 64
    )
    if tail_gap:
        with pytest.raises(ValueError, match="LEGACY_FRONTIER_UNPROVEN"):
            current.audit_forward(source, lambda: None, predecessor=predecessor)
    else:
        result = current.audit_forward(source, lambda: None, predecessor=predecessor)
        assert m.valid_confirmed_intake_halt(
            result["confirmed_intake_halt"], predecessor, result
        )
    assert seen == [{"allow_live_restart": False, "live_absent": False}]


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


def test_first_receiving_sample_cannot_replace_frozen_protocol_context(
    tmp_path, monkeypatch
):
    from tests.reference_trading.test_receiving_liveness import NOW

    current, source, _, count = await_intake_case(tmp_path, monkeypatch)
    context, first, second = changed_receiving_context_case(tmp_path)
    samples = iter([first, second])
    current.now = lambda: NOW + timedelta(seconds=2)

    def snapshot(*args, **kwargs):
        count[0] += 1
        return next(samples)

    current._snapshot = snapshot
    with pytest.raises(ValueError, match="COHORT_FORWARD_RECEIVING_CONTEXT_DRIFT"):
        current.await_consumers(source, {"receiving_context": context}, lambda: None)
    assert count[0] == 1


def test_feed_drain_is_not_cancelled_when_frozen_protocol_context_changed(
    tmp_path, monkeypatch
):
    m = module()
    host, source, _, _, _, audit = fixture(tmp_path)
    context, changed, _ = changed_receiving_context_case(tmp_path)
    audit["receiving_context"] = context
    current = native(host.directory)
    current._controller = host._controller
    current._protected_preimages = lambda source: deepcopy(audit["new_protected"])
    current._snapshot = lambda *args, **kwargs: changed
    current._fixed = lambda *args: None
    current.recovery_window = lambda: {"closed_idle": False}
    current.definition_absent = lambda binding: True
    control = {"request_id": "a" * 32}
    audit["controls"]["market-feed"] = control
    _write(host.directory / "market-feed.handover.json", control)
    calls = []
    monkeypatch.setattr(
        m, "cancel_drain", lambda *args, **kwargs: calls.append("cancel")
    )
    current.start = lambda binding: calls.append("start")
    with pytest.raises(ValueError, match="COHORT_FORWARD_RECEIVING_CONTEXT_DRIFT"):
        current.resume_feed(source, audit, lambda: None)
    assert calls == []


def timed_receiving_case(
    tmp_path, monkeypatch, *, regress=False, offsets=(0, 31, 32), same_cycle=False
):
    """Use the real DB/journal proof while replacing only OS readiness and time."""
    from tests.reference_trading.test_receiving_liveness import _setup, NOW
    from app.reference_trading.receiving_liveness import receiving_context_identity

    host, source, _, _, _, _ = fixture(tmp_path)
    data = tmp_path / "receiving"
    data.mkdir(mode=0o700)
    _, _, journal, _, _, capture, sample = _setup(data)
    current = native(host.directory)
    elapsed = [0]
    samples = []
    current.monotonic = lambda: elapsed[0]
    current.now = lambda: NOW + timedelta(seconds=elapsed[0])
    current.recovery_window = bounded_window(current)
    current._active = lambda binding: {
        "at": current.now().isoformat(),
        "pid": 100,
        "generation": binding.generation,
        "service": binding.service,
        "ready": True,
        "proof": {
            "receiving": {"protocol_version": 2, "intake_error": None},
            "reference_runtime": {"stage": "receiving_cycle"},
        },
    }
    current._calculation_boundary = lambda **kwargs: True
    current._fixed = lambda *args: None
    if regress:
        capture("11-0")
    context = receiving_context_identity(sample())

    def snapshot(*args, **kwargs):
        index = len(samples)
        elapsed[0] = offsets[index]
        if index == 1:
            if regress:
                from tests.reference_trading.test_receiving_handover import DAY

                journal.redis.values[journal.cursor_key("reference", DAY)] = "10-0"
            else:
                capture("11-0")
        elif index == 2:
            capture("12-0")
        value = sample(elapsed[0])
        if same_cycle:
            from app.reference_trading.inbox import _digest

            value["owner_cycle_at"] = NOW.isoformat()
            value["snapshot_sha256"] = _digest(
                {k: v for k, v in value.items() if k != "snapshot_sha256"}
            )
        samples.append(value)
        return value

    current._snapshot = snapshot
    monkeypatch.setattr(module(), "port_is_ready", lambda name: True)
    monkeypatch.setattr(module(), "sleep", lambda seconds: None)
    return current, source, {"receiving_context": context}, samples


def test_native_snapshot_preserves_only_its_trusted_budget_abort(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace
    from app.reference_trading import receiving_liveness as liveness

    host, source, _, _, _, _ = fixture(tmp_path)
    current = native(host.directory)
    current.now = host.now
    current._reference_receiving_context = lambda _target: nullcontext(
        (SimpleNamespace(read=lambda: {"status": "active", "intake_error": None}),
         object(), object(), None)
    )
    source["reference_receiving_handover"] = {}
    attempt = host.directory / "cohort-attempts" / source["plan_sha256"]
    _, original = module()._resolution_source(attempt / "state.json")
    original["effects"]["drain"]["reference_receiving_handover"] = {}
    _write(attempt / "state.json", original)
    calls = [0]

    def budget():
        calls[0] += 1
        if calls[0] == 4:  # Third callback inside snapshot_receiving.
            raise module().CohortError("COHORT_FORWARD_DEADLINE_EXCEEDED")

    def aborted_snapshot(*_args, check_budget, **_kwargs):
        for _ in range(3):
            check_budget()

    monkeypatch.setattr(liveness, "snapshot_receiving", aborted_snapshot)
    with pytest.raises(ValueError, match="COHORT_FORWARD_DEADLINE_EXCEEDED"):
        current._snapshot(source, budget, state={"at": host.now().isoformat()})
    assert calls == [4]

    monkeypatch.setattr(
        liveness, "snapshot_receiving",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(liveness.ReceivingControlAbort()),
    )
    with pytest.raises(ValueError, match="REFERENCE_RECEIVING_LIVENESS_UNPROVEN"):
        current._snapshot(source, lambda: None, state={"at": host.now().isoformat()})


@pytest.mark.parametrize("feed", [False, True])
def test_old_sample_rolls_only_after_continuity_then_two_fresh_cycles_prove_liveness(
    tmp_path, monkeypatch, feed
):
    current, source, audit, samples = timed_receiving_case(tmp_path, monkeypatch)
    proof = current._await(source, audit, lambda: None, feed=feed)
    assert proof["advanced_count"] == 1
    assert proof["before_sha256"] == samples[1]["snapshot_sha256"]
    assert proof["after_sha256"] == samples[2]["snapshot_sha256"]
    assert len(samples) == 3


def test_await_accepts_26_second_cycles_after_six_second_snapshot(
    tmp_path, monkeypatch
):
    from tests.reference_trading.test_receiving_liveness import NOW

    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 26)
    )
    snapshot = current._snapshot

    def slow_snapshot(*args, **kwargs):
        value = snapshot(*args, **kwargs)
        if len(samples) == 2:
            current.now = lambda: NOW + timedelta(seconds=32)
        return value

    current._snapshot = slow_snapshot
    proof = current.await_consumers(source, audit, lambda: None)
    assert proof["advanced_count"] == 1
    assert proof["before_sha256"] == samples[0]["snapshot_sha256"]
    assert proof["after_sha256"] == samples[1]["snapshot_sha256"]


def test_await_samples_live_ready_before_expensive_session_proof(
    tmp_path, monkeypatch
):
    current, source, audit, _samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 1)
    )
    active = current._active
    live_reads = [0]
    session_reads = []

    def transient_live(binding):
        state = active(binding)
        if binding.service == "live":
            live_reads[0] += 1
            if live_reads[0] == 1:
                state["ready"] = False
        return state

    def session_proof(*, with_valid_until=False):
        session_reads.append(live_reads[0])
        assert live_reads[0] >= 2
        value = {}
        return (value, current.now() + timedelta(seconds=60)) if with_valid_until else value

    current._active = transient_live
    current.recovery_window = session_proof
    proof = current.await_consumers(source, audit, lambda: None)
    assert proof["advanced_count"] == 1
    assert session_reads == [3]
    assert live_reads[0] == 5  # One transient miss, two samples, two final reads.


def test_transient_final_live_poll_reuses_verified_candidate(
    tmp_path, monkeypatch
):
    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 1)
    )
    active = current._active
    live_reads = [0]
    session_reads = [0]

    def transient_live(binding):
        state = active(binding)
        if binding.service == "live":
            live_reads[0] += 1
            if live_reads[0] == 3:
                state["ready"] = False  # First candidate's final owner check.
        return state

    current._active = transient_live
    def session_proof(*, with_valid_until=False):
        session_reads[0] += 1
        value = {}
        return (value, current.now() + timedelta(seconds=60)) if with_valid_until else value

    current.recovery_window = session_proof
    proof = current.await_consumers(source, audit, lambda: None)
    assert proof["before_sha256"] == samples[0]["snapshot_sha256"]
    assert proof["after_sha256"] == samples[1]["snapshot_sha256"]
    assert session_reads == [1]
    assert live_reads == [5]


def test_session_boundary_drops_candidate_before_full_resample(
    tmp_path, monkeypatch
):
    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 1, 2)
    )
    windows = [0]

    def session_proof(*, with_valid_until=False):
        windows[0] += 1
        proof = {}
        valid_until = current.now() if windows[0] == 1 else current.now() + timedelta(seconds=60)
        return (proof, valid_until) if with_valid_until else proof

    current.recovery_window = session_proof
    result = current.await_consumers(source, audit, lambda: None)
    assert result["after_sha256"] == samples[2]["snapshot_sha256"]
    assert len(samples) == 3
    assert windows == [2]


def test_sample_expiry_never_erases_an_ack_regression(tmp_path, monkeypatch):
    from app.reference_trading.receiving_liveness import ReceivingLivenessError

    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, regress=True
    )
    with pytest.raises(ReceivingLivenessError):
        current.await_consumers(source, audit, lambda: None)
    assert len(samples) == 2


def test_same_owner_cycle_cannot_hide_an_intermediate_ack_regression(
    tmp_path, monkeypatch
):
    from app.reference_trading.receiving_liveness import ReceivingLivenessError

    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, regress=True, offsets=(0, 1, 2), same_cycle=True
    )
    with pytest.raises(ReceivingLivenessError):
        current.await_consumers(source, audit, lambda: None)
    assert len(samples) == 2


def test_repeated_expiry_cannot_extend_the_feed_wait_budget(tmp_path, monkeypatch):
    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 31, 62, 93, 124)
    )
    with pytest.raises(ValueError, match="COHORT_FORWARD_READY_TIMEOUT"):
        current._await(source, audit, lambda: None, feed=True)
    assert len(samples) == 5


def test_fixed_identity_check_cannot_return_a_proof_that_expired_during_check(
    tmp_path, monkeypatch
):
    from tests.reference_trading.test_receiving_liveness import NOW

    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 31, 32, 64, 65)
    )
    delayed = [False]

    def fixed(*args):
        if not delayed[0]:
            delayed[0] = True
            current.now = lambda: NOW + timedelta(seconds=63)

    original_snapshot = current._snapshot

    def sample(*args, **kwargs):
        value = original_snapshot(*args, **kwargs)
        current.now = lambda: NOW + timedelta(seconds=current.monotonic())
        return value

    current._snapshot = sample
    current._fixed = fixed
    proof = current._await(source, audit, lambda: None, feed=True)
    assert proof["before_sha256"] == samples[3]["snapshot_sha256"]
    assert proof["after_sha256"] == samples[4]["snapshot_sha256"]


@pytest.mark.parametrize("slow_check", ["fixed", "final_owners"])
def test_slow_successful_checks_do_not_consume_transient_poll_retry_window(
    tmp_path, monkeypatch, slow_check
):
    from tests.reference_trading.test_receiving_liveness import NOW

    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 1)
    )
    ticks = [0.0]
    monotonic = current.monotonic
    current.monotonic = lambda: monotonic() + ticks[0]
    current.now = lambda: NOW + timedelta(seconds=current.monotonic())
    fixed_checks = [0]
    snapshot = current._snapshot

    def two_fresh_samples(*args, **kwargs):
        assert len(samples) < 2, "healthy fresh candidate was incorrectly discarded"
        return snapshot(*args, **kwargs)

    current._snapshot = two_fresh_samples

    def fixed(*args):
        fixed_checks[0] += 1
        if slow_check == "fixed":
            ticks[0] += 2

    current._fixed = fixed
    active = current._active

    def final_owners(binding):
        if fixed_checks[0] and slow_check == "final_owners":
            ticks[0] += 0.4
        return active(binding)

    current._active = final_owners
    proof = current._await(source, audit, lambda: None, feed=True)
    assert fixed_checks == [1]
    assert len(samples) == 2
    assert proof["after_sha256"] == samples[1]["snapshot_sha256"]



def test_slow_identity_then_transient_feed_poll_reuses_fresh_candidate(
    tmp_path, monkeypatch
):
    from tests.reference_trading.test_receiving_liveness import NOW

    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 1)
    )
    elapsed = current.monotonic
    extra = [0.0]
    current.monotonic = lambda: elapsed() + extra[0]
    current.now = lambda: NOW + timedelta(seconds=current.monotonic())

    def advance(seconds):
        extra[0] += seconds

    monkeypatch.setattr(module(), "sleep", advance)
    windows = []
    fixed = []
    recovery_window = current.recovery_window
    active = current._active

    def session_proof(**kwargs):
        windows.append(current.monotonic())
        advance(0.9)
        return recovery_window(**kwargs)

    def fixed_identity(*args):
        fixed.append(current.monotonic())
        advance(1.1)

    def active_owner(binding):
        state = active(binding)
        if binding.service == "market-feed" and fixed:
            state["ready"] = current.monotonic() - fixed[0] >= 1.25
        return state

    current.recovery_window = session_proof
    current._fixed = fixed_identity
    current._active = active_owner
    proof = current._await(source, audit, lambda: None, feed=True)
    assert len(windows) == len(fixed) == 1
    assert len(samples) == 2
    assert proof["after_sha256"] == samples[1]["snapshot_sha256"]


def test_final_owner_checks_cannot_overrun_overall_ready_deadline(
    tmp_path, monkeypatch
):
    from tests.reference_trading.test_receiving_liveness import NOW

    current, source, audit, _ = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 1)
    )
    ticks = [0.0]
    monotonic = current.monotonic
    current.monotonic = lambda: monotonic() + ticks[0]
    current.now = lambda: NOW + timedelta(seconds=current.monotonic())
    fixed = [False]
    current._fixed = lambda *args: fixed.__setitem__(0, True)
    active = current._active

    def overdue_owner(binding):
        if fixed[0]:
            ticks[0] += 121
        return active(binding)

    current._active = overdue_owner
    with pytest.raises(ValueError, match="COHORT_FORWARD_READY_TIMEOUT"):
        current._await(source, audit, lambda: None, feed=True)


@pytest.mark.parametrize("invalid_at", ["expired_during_checks", "future", "missing"])
def test_final_owner_samples_must_all_be_fresh_at_acceptance(
    tmp_path, monkeypatch, invalid_at
):
    from tests.reference_trading.test_receiving_liveness import NOW

    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 1, 4)
    )
    ticks = [0.0]
    monotonic = current.monotonic
    current.monotonic = lambda: monotonic() + ticks[0]
    current.now = lambda: NOW + timedelta(seconds=current.monotonic())
    fixed = [False]
    current._fixed = lambda *args: fixed.__setitem__(0, True)
    active, snapshot = current._active, current._snapshot

    def final_owners(binding):
        state = active(binding)
        if fixed[0] and len(samples) == 2:
            if binding.service == "market-feed":
                if invalid_at == "expired_during_checks":
                    state["at"] = (NOW - timedelta(seconds=28)).isoformat()
                elif invalid_at == "future":
                    state["at"] = (NOW + timedelta(seconds=60)).isoformat()
                else:
                    del state["at"]
            elif invalid_at == "expired_during_checks":
                ticks[0] += 0.5
        return state

    def fresh_next_sample(*args, **kwargs):
        if len(samples) == 2:
            ticks[0] = 0
        return snapshot(*args, **kwargs)

    current._active, current._snapshot = final_owners, fresh_next_sample
    proof = current._await(source, audit, lambda: None, feed=True)
    assert len(samples) == 3
    assert proof["after_sha256"] == samples[2]["snapshot_sha256"]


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


def test_calendar_due_window_waits_without_repeating_prior_registration(tmp_path, monkeypatch):
    from app import runtime_cohort_recovery as m
    from app.runtime_bootstrap import BootstrapError
    from app.services import deployment_identity

    _, source, _, _, _, _ = fixture(tmp_path)
    host = native(tmp_path)
    calls = []
    host._fixed = lambda *args: None
    host.recovery_window = lambda: None
    host.monotonic = lambda: 0
    monkeypatch.setattr(m, "sleep", lambda seconds: calls.append("wait"))
    bindings = m.registry(source["new"])
    monkeypatch.setattr(
        deployment_identity,
        "deployment_identity_health",
        lambda **kwargs: {"services": {
            m.IDENTITY_NAMES.get(name, name): {"status": "matched" if binding.enabled else "disabled"}
            for name, binding in bindings.services.items()
        }},
    )
    host.launch = lambda *args: None

    def start(binding):
        name = binding.service
        calls.append(name)
        if name == "late-provider-recovery" and calls.count(name) == 1:
            raise BootstrapError("BOOTSTRAP_RECOVERY_CALENDAR_DUE")

    host.start_calendar = start
    assert host.forward_calendars(source, lambda: None)["identity"] == "matched"
    assert calls[:4] == ["after-market", "late-provider-recovery", "wait", "late-provider-recovery"]


def test_feed_poll_allows_sampling_but_requires_final_ready_owner(tmp_path, monkeypatch):
    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 1)
    )
    active = current._active
    feed_reads = []

    def active_owner(binding):
        state = active(binding)
        if binding.service == "market-feed":
            feed_reads.append(len(samples))
            state["ready"] = len(samples) == 2
        return state

    current._active = active_owner
    proof = current._await(source, audit, lambda: None, feed=True)
    assert feed_reads == [0, 1, 2, 2]
    assert proof["after_sha256"] == samples[1]["snapshot_sha256"]


def test_feed_poll_failure_does_not_authorize_receiving_sample(tmp_path, monkeypatch):
    current, source, audit, samples = timed_receiving_case(
        tmp_path, monkeypatch, offsets=(0, 1)
    )
    active = current._active
    feed_reads = []

    def active_owner(binding):
        state = active(binding)
        if binding.service == "market-feed":
            feed_reads.append(len(samples))
            if len(feed_reads) <= 2:
                state.update(ready=False, proof={"failure_code": "FEED_POLL_FAILED"})
        return state

    current._active = active_owner
    proof = current._await(source, audit, lambda: None, feed=True)
    assert feed_reads == [0, 0, 0, 1, 2, 2]
    assert proof["after_sha256"] == samples[1]["snapshot_sha256"]

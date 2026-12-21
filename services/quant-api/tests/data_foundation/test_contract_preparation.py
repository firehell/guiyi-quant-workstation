from dataclasses import asdict, replace
import json
from datetime import UTC, date, datetime, timedelta

import pytest

from app.market_data.contract_preparation import ContractPreparation, PreparationDemand, PreparationPlan

NOW = datetime(2026, 10, 26, 13, tzinfo=UTC)
DAY = date(2026, 10, 27)


def demand(frequencies=("5m",), through=date(2026, 10, 26), fingerprint="scope"):
    return PreparationDemand("rb", "RB2701", DAY, date(2026, 1, 1), date(2027, 1, 16), through,
                             frequencies, fingerprint)


def system(tmp_path, *, demands=None, result=None, ready=True, busy=False, clock=None, costs=(1, 100)):
    calls = []
    demands = demands if demands is not None else [demand()]
    def plan(item, frequency, check):
        calls.append(("plan", frequency))
        check()
        return PreparationPlan("a" * 64, *costs)
    def apply(item, frequency, frozen, reserve, check):
        if busy:
            return {"status": "busy"}
        reserve()
        calls.append(("apply", frequency))
        check()
        if isinstance(result, BaseException):
            raise result
        return result or {"status": "passed", "applied": 1}
    def readback(item, frequency):
        calls.append(("readback", frequency))
        return ready
    service = ContractPreparation(state_path=tmp_path / "state.json", binding_id="test", discover=lambda now: demands,
                                  plan=plan, apply=apply, readback=readback, monotonic=clock)
    return service, calls


def test_discovery_deduplicates_after_restart_and_readiness_requires_readback(tmp_path):
    service, calls = system(tmp_path)
    service.tick(NOW)
    assert calls == [("plan", "5m"), ("apply", "5m"), ("readback", "5m")]
    assert next(iter(service.snapshot()["requests"].values()))["units"]["5m"]["status"] == "READY"
    restarted, calls = system(tmp_path)
    restarted.tick(NOW)
    assert calls == []


def test_lease_busy_consumes_no_attempt_or_budget(tmp_path):
    service, _ = system(tmp_path, busy=True)
    service.tick(NOW)
    item = next(iter(service.snapshot()["requests"].values()))["units"]["5m"]
    assert item["status"] == "WAITING_LEASE"
    assert item["attempts"] == 0
    assert service.snapshot()["budgets"] == {}


@pytest.mark.parametrize("result", [{"status": "partial", "applied": 1}, {"status": "failed"}, ValueError("PROVIDER_SECRET_URL")])
def test_failed_partial_unknown_never_retry(tmp_path, result):
    service, _ = system(tmp_path, result=result)
    service.tick(NOW)
    restarted, calls = system(tmp_path)
    restarted.tick(NOW + timedelta(hours=2))
    assert calls == []
    item = next(iter(restarted.snapshot()["requests"].values()))["units"]["5m"]
    assert item["status"] == "READBACK_REQUIRED"


def test_inflight_crash_reserves_before_provider_and_restart_never_retries(tmp_path):
    service, _ = system(tmp_path, result=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        service.tick(NOW)
    restarted, calls = system(tmp_path)
    restarted.tick(NOW)
    assert calls == []
    assert next(iter(restarted.snapshot()["requests"].values()))["units"]["5m"]["status"] == "READBACK_REQUIRED"


def test_only_source_not_ready_receives_one_retry_after_hour(tmp_path):
    result = {"status": "failed", "applied": 0, "reason": "RQDATA_NOT_READY"}
    service, calls = system(tmp_path, result=result)
    service.tick(NOW)
    service.tick(NOW + timedelta(minutes=59))
    assert len([x for x in calls if x[0] == "apply"]) == 1
    service.tick(NOW + timedelta(hours=1))
    service.tick(NOW + timedelta(hours=2))
    assert len([x for x in calls if x[0] == "apply"]) == 2


def test_frequency_failure_does_not_hide_intraday_readiness(tmp_path):
    service, _ = system(tmp_path, demands=[demand(("5m", "1w"))], ready=False)
    def applied(item, frequency, frozen, reserve, check):
        reserve()
        return {"status": "failed", "applied": 0} if frequency == "1w" else {"status": "passed"}
    service.apply = applied
    service.readback = lambda item, frequency: frequency == "5m"
    service.tick(NOW)
    units = next(iter(service.snapshot()["requests"].values()))["units"]
    assert units["5m"]["status"] == "READY"
    assert units["1w"]["status"] == "READBACK_REQUIRED"


def test_contract_and_day_budget_reserved_before_source(tmp_path):
    service, calls = system(tmp_path, demands=[demand(("5m", "15m"))], costs=(40, 100))
    service.tick(NOW)
    assert len([x for x in calls if x[0] == "apply"]) == 1
    units = next(iter(service.snapshot()["requests"].values()))["units"]
    assert units["15m"]["status"] == "BUDGET_EXCEEDED"


def test_request_only_records_hint_and_cannot_expand_discovery(tmp_path):
    service, calls = system(tmp_path, demands=[])
    service.request("cu", "CU2701", DAY, ("1w",))
    assert calls == []
    service.tick(NOW)
    assert calls == []
    assert service.snapshot()["requests"] == {}


def test_elapsed_budget_checked_before_source(tmp_path):
    times = iter([0, 1201, 1201])
    service, calls = system(tmp_path, clock=lambda: next(times))
    service.tick(NOW)
    assert not any(x[0] == "apply" for x in calls)


def test_state_binding_mismatch_and_corrupt_state_fail_closed(tmp_path):
    service, _ = system(tmp_path)
    service.tick(NOW)
    other, calls = system(tmp_path)
    other.binding_id = "other"
    assert other.tick(NOW) == "CONTRACT_PREPARATION_STATE_INVALID"
    assert calls == []


def test_success_receipt_without_independent_readback_is_not_ready(tmp_path):
    service, _ = system(tmp_path, ready=False)
    service.tick(NOW)
    unit = next(iter(service.snapshot()["requests"].values()))["units"]["5m"]
    assert unit["status"] == "READBACK_REQUIRED"
    assert unit["reason"] == "CONTRACT_PREPARATION_READBACK_FAILED"


def test_shared_minute_source_failure_cannot_retry_via_other_consumer_frequency(tmp_path):
    service, calls = system(tmp_path, demands=[demand(("5m", "15m"))], result={"status": "partial", "applied": 1})
    service.tick(NOW)
    assert len([item for item in calls if item[0] == "apply"]) == 1
    units = next(iter(service.snapshot()["requests"].values()))["units"]
    assert units["15m"]["reason"] == "PRIOR_ATTEMPT_UNRESOLVED"


def test_advancing_cutoff_supersedes_unreserved_admission_retry(tmp_path):
    original = demand(("1m", "5m"))
    service, calls = system(tmp_path, demands=[original])

    def drift(*args):
        raise ValueError("CONTRACT_PREPARATION_AUTHORITY_DRIFT")

    service.apply = drift
    assert service.tick(NOW) is None
    prior = service.snapshot()["requests"][original.key]["units"]
    assert prior["1m"]["status"] == "PENDING" and prior["1m"]["attempts"] == 0
    assert prior["5m"]["status"] == "WAITING_DEPENDENCY"
    assert not service.snapshot()["budgets"]
    advanced = replace(original, trading_day=DAY + timedelta(days=1), through=DAY)
    restarted, calls = system(tmp_path, demands=[advanced])
    assert restarted.tick(NOW + timedelta(days=1)) is None
    assert [freq for action, freq in calls if action == "apply"] == ["1m", "5m"]
    assert all(unit["status"] == "READY" for unit in restarted.snapshot()["requests"][advanced.key]["units"].values())


def test_advancing_cutoff_cannot_clear_unknown_attempt(tmp_path):
    original = demand()
    service, _ = system(tmp_path, demands=[original], result={"status": "failed"})
    service.tick(NOW)
    next_cutoff = PreparationDemand("rb", "RB2701", date(2026, 10, 28), original.listed_date,
                                    original.expired_date, date(2026, 10, 27), ("5m",), "scope")
    restarted, calls = system(tmp_path, demands=[next_cutoff])
    restarted.tick(NOW + timedelta(days=1))
    assert calls == []


def test_day_budget_is_shared_by_independent_contracts(tmp_path):
    demands = [PreparationDemand(product, contract, DAY, date(2026, 1, 1), date(2027, 1, 16),
                                  date(2026, 10, 26), ("1d",), "scope")
               for product, contract in (("rb", "RB2701"), ("cu", "CU2701"), ("al", "AL2701"), ("jm", "JM2701"), ("j", "J2701"))]
    service, calls = system(tmp_path, demands=demands, costs=(64, 100))
    service.tick(NOW)
    assert len([item for item in calls if item[0] == "apply"]) == 4
    assert service.snapshot()["budgets"][DAY.isoformat()]["requests"] == 256


def test_expected_bar_budget_exhaustion_has_no_source_attempt(tmp_path):
    service, calls = system(tmp_path, costs=(1, 2_000_001))
    service.tick(NOW)
    assert not any(item[0] == "apply" for item in calls)
    assert service.snapshot()["budgets"] == {}


def test_snapshot_rejects_tampered_identity_before_planning(tmp_path):
    import json
    service, _ = system(tmp_path)
    service.tick(NOW)
    state = service.snapshot()
    next(iter(state["requests"].values()))["identity"]["contract"] = "RB2705"
    service.path.write_text(json.dumps(state))
    restarted, calls = system(tmp_path)
    assert restarted.tick(NOW) == "CONTRACT_PREPARATION_STATE_INVALID"
    assert calls == []


def test_superseded_ready_records_archive_without_losing_attempt_evidence(tmp_path):
    original = demand()
    service, _ = system(tmp_path, demands=[original])
    service.tick(NOW)
    later = PreparationDemand("rb", "RB2701", date(2026, 10, 28), original.listed_date,
                              original.expired_date, date(2026, 10, 27), original.frequencies, "scope")
    service.discover = lambda now: (later,)
    service.tick(NOW + timedelta(days=1))
    state = service.snapshot()
    assert set(state["requests"]) == {later.key}
    scope_key, proof = next(iter(state["archives"].items()))
    archived = service._read_archive(scope_key, proof)
    assert archived["request_key"] == original.key
    assert archived["record"]["units"]["5m"]["history"][0]["plan_sha256"] == "a" * 64
    assert archived["previous"] is None
    # Restart never re-executes the retained latest READY cutoff.
    restarted, calls = system(tmp_path, demands=[later])
    restarted.tick(NOW + timedelta(days=1))
    assert calls == []


def test_archive_corruption_blocks_new_mutation_and_keeps_current_record(tmp_path):
    original = demand()
    service, _ = system(tmp_path, demands=[original])
    service.tick(NOW)
    later = PreparationDemand("rb", "RB2701", date(2026, 10, 28), original.listed_date,
                              original.expired_date, date(2026, 10, 27), original.frequencies, "scope")
    service.discover = lambda now: (later,)
    service.tick(NOW + timedelta(days=1))
    proof = next(iter(service.snapshot()["archives"].values()))
    path = service.archive_root / proof["file"]
    path.chmod(0o600)
    path.write_text("{}")
    restarted, calls = system(tmp_path, demands=[later])
    assert restarted.tick(NOW + timedelta(days=1)) == "CONTRACT_PREPARATION_STATE_INVALID"
    assert calls == []


def test_failed_archive_write_never_removes_online_proof(tmp_path, monkeypatch):
    original = demand()
    service, _ = system(tmp_path, demands=[original])
    service.tick(NOW)
    later = PreparationDemand("rb", "RB2701", date(2026, 10, 28), original.listed_date,
                              original.expired_date, date(2026, 10, 27), original.frequencies, "scope")
    service.discover = lambda now: (later,)
    def fail(*args):
        raise ValueError("CONTRACT_PREPARATION_ARCHIVE_INVALID")
    monkeypatch.setattr(service, "_archive", fail)
    assert service.tick(NOW + timedelta(days=1)) == "CONTRACT_PREPARATION_ARCHIVE_INVALID"
    assert set(service.snapshot()["requests"]) == {original.key, later.key}


def test_retry_retains_first_attempt_hash_and_failure(tmp_path):
    service, _ = system(tmp_path, result={"status": "failed", "applied": 0, "reason": "RQDATA_NOT_READY"})
    service.tick(NOW)
    service.tick(NOW + timedelta(hours=1))
    unit = next(iter(service.snapshot()["requests"].values()))["units"]["5m"]
    assert len(unit["history"]) == 2
    assert unit["history"][0]["reason"] == "RQDATA_NOT_READY"
    assert unit["history"][0]["status"] == "WAITING_SOURCE"
    assert unit["history"][1]["status"] == "READBACK_REQUIRED"


def test_shared_source_wait_does_not_block_its_own_one_hour_retry(tmp_path):
    service, calls = system(tmp_path, demands=[demand(("5m", "15m"))])
    first = True
    def applied(item, frequency, frozen, reserve, check):
        nonlocal first
        reserve()
        calls.append(("apply", frequency))
        if first:
            first = False
            return {"status": "failed", "applied": 0, "reason": "RQDATA_NOT_READY"}
        return {"status": "passed", "applied": 1}
    service.apply = applied
    service.tick(NOW)
    unit = next(iter(service.snapshot()["requests"].values()))["units"]["15m"]
    assert unit["status"] == "WAITING_DEPENDENCY"
    assert unit["attempts"] == 0
    service.tick(NOW + timedelta(hours=1))
    units = next(iter(service.snapshot()["requests"].values()))["units"]
    assert units["5m"]["status"] == units["15m"]["status"] == "READY"
    assert [item for item in calls if item[0] == "apply"] == [("apply", "5m"), ("apply", "5m"), ("apply", "15m")]


def test_native_noop_requires_readback_and_does_not_spend_provider_budget(tmp_path):
    service, calls = system(tmp_path, result={"status": "noop", "applied": 0}, costs=(0, 0))
    service.tick(NOW)
    unit = next(iter(service.snapshot()["requests"].values()))["units"]["5m"]
    assert unit["status"] == "READY"
    assert calls[-1] == ("readback", "5m")
    assert service.snapshot()["budgets"][DAY.isoformat()]["requests"] == 0


def test_ready_hint_forces_fresh_readonly_readback_and_never_reapplies(tmp_path):
    service, calls = system(tmp_path)
    service.tick(NOW)
    calls.clear()
    service.request("rb", "RB2701", DAY, ("5m",))
    service.readback = lambda *args: False
    service.tick(NOW)
    assert calls == []  # Even native planning/apply would be an unintended retry.
    unit = next(iter(service.snapshot()["requests"].values()))["units"]["5m"]
    assert unit["status"] == "READBACK_REQUIRED"
    assert unit["reason"] == "CONTRACT_PREPARATION_READY_INPUT_DRIFT"
    restarted, calls = system(tmp_path)
    restarted.request("rb", "RB2701", DAY, ("5m",))
    restarted.tick(NOW + timedelta(hours=2))
    assert calls == []


@pytest.fixture
def retained_preparation(tmp_path, monkeypatch):
    from app.market_data import contract_preparation_retention as retention

    service, _ = system(tmp_path, result={"status": "partial", "applied": 1})
    service.tick(NOW)
    state = service.snapshot()
    item = demand()
    record = state["requests"][item.key]
    digest = retention.reservation_digest(record["identity"], "5m", record["units"]["5m"])
    monkeypatch.setattr(retention, "RETAINED_BINDING_ID", "test")
    monkeypatch.setattr(retention, "RETAINED_RESERVATIONS", frozenset({digest}))
    return service, state


def test_retained_unknown_survives_restart_hint_cutoff_and_budget_expiry(tmp_path, retained_preparation):
    _, state = retained_preparation
    initial = demand()
    advanced = replace(initial, trading_day=DAY + timedelta(days=1), through=DAY,
                       frequencies=("15m",), scope_fingerprint="changed-scope")
    new_contract = replace(initial, product="au", contract="AU2702", trading_day=DAY + timedelta(days=3),
                           through=DAY + timedelta(days=2), scope_fingerprint="separate")
    restarted, calls = system(tmp_path, demands=[initial, advanced, new_contract])
    assert restarted.request(initial.product, initial.contract, DAY, ("5m",))
    assert restarted.tick(NOW + timedelta(days=4)) is None

    after = restarted.snapshot()
    assert after["requests"][initial.key] == state["requests"][initial.key]
    assert after["requests"][advanced.key]["units"]["15m"]["status"] == "WAITING_DEPENDENCY"
    assert calls == [("plan", "5m"), ("apply", "5m"), ("readback", "5m")]
    assert after["budgets"][DAY.isoformat()] == state["budgets"][DAY.isoformat()]


@pytest.mark.parametrize("drift", ["missing_file", "missing_unit", "status", "attempt", "history", "budget"])
def test_retained_unknown_drift_stops_before_native_plan(tmp_path, retained_preparation, drift):
    service, state = retained_preparation
    unit = state["requests"][demand().key]["units"]["5m"]
    if drift == "missing_file":
        service.path.unlink()
    else:
        if drift == "missing_unit":
            del state["requests"][demand().key]["units"]["5m"]
        elif drift == "status":
            unit["status"] = "READY"
        elif drift == "attempt":
            unit["plan_sha256"] = "b" * 64
        elif drift == "history":
            unit["history"] = []
        else:
            unit["reserved_bars"] = 0
        service._write(state)
    restarted, calls = system(tmp_path)
    assert restarted.tick(NOW + timedelta(days=4)) == "CONTRACT_PREPARATION_STATE_INVALID"
    assert calls == []


def test_live_handoff_accepts_only_retained_unknowns_and_candidate_code(retained_preparation):
    from app.core.env import PROJECT_ROOT
    from app.market_data.contract_preparation_runtime import preparation_handoff_digest

    service, state = retained_preparation
    original = service.path.read_bytes()
    assert len(preparation_handoff_digest(service.path, candidate_root=PROJECT_ROOT)) == 64
    assert service.path.read_bytes() == original
    with pytest.raises(ValueError, match="CONTRACT_PREPARATION_RETENTION_UNPROVEN"):
        preparation_handoff_digest(service.path, candidate_root=service.path.parent)
    extra = demand(("1d",))
    state["requests"][extra.key] = {
        "identity": json.loads(json.dumps(asdict(extra), default=str)),
        "units": {"1d": {"status": "READBACK_REQUIRED", "attempts": 1}}
    }
    service._write(state)
    with pytest.raises(ValueError, match="CONTRACT_PREPARATION_READBACK_REQUIRED"):
        preparation_handoff_digest(service.path, candidate_root=PROJECT_ROOT)
    for status in ("INFLIGHT", "WAITING_SOURCE", "WAITING_LEASE"):
        state["requests"][extra.key]["units"]["1d"]["status"] = status
        service._write(state)
        with pytest.raises(ValueError, match="CONTRACT_PREPARATION_READBACK_REQUIRED"):
            preparation_handoff_digest(service.path, candidate_root=PROJECT_ROOT)


def test_handoff_rejects_missing_reviewed_ledger_even_before_target_starts(tmp_path, retained_preparation):
    from app.core.env import PROJECT_ROOT
    from app.market_data.contract_preparation_runtime import preparation_handoff_digest

    service, _ = retained_preparation
    service.path.unlink()
    with pytest.raises(ValueError, match="CONTRACT_PREPARATION_RETENTION_UNPROVEN"):
        preparation_handoff_digest(service.path, candidate_root=PROJECT_ROOT, expected_binding_id="test")


def test_reviewed_ledger_binding_survives_only_exact_formal_scope_extension(tmp_path, monkeypatch):
    from sqlalchemy.engine import make_url

    from app.market_data import contract_preparation_retention as retention
    from app.market_data.contract_preparation_runtime import preparation_binding_id

    database = make_url("postgresql+psycopg://market@127.0.0.1:5545/guiyi_test")
    root = tmp_path / "canonical"
    old_scope = ("rb", "pg")
    new_scope = (*old_scope, "ic", "im")
    previous = preparation_binding_id(database, root, old_scope, formal_minute=True)
    monkeypatch.setattr(retention, "RETAINED_BINDING_ID", previous)
    assert preparation_binding_id(database, root, new_scope, formal_minute=True) == previous
    assert preparation_binding_id(database, root, (*new_scope, "jm"), formal_minute=True) != previous
    assert preparation_binding_id(database, tmp_path / "other", new_scope, formal_minute=True) != previous
    assert preparation_binding_id(database, root, new_scope, formal_minute=False) != previous


@pytest.mark.parametrize("formal_minute", [False, True])
def test_preparation_ledger_keeps_predecessor_binding_after_retirement(tmp_path, formal_minute):
    from sqlalchemy.engine import make_url

    from app.market_data.contract_preparation_runtime import preparation_binding_id
    from app.market_data.operational_universe import load_operational_products
    from app.market_data.product_retirement import predecessor_59_market_scope

    database = make_url("postgresql+psycopg://market@127.0.0.1:5545/guiyi_test")
    products = load_operational_products()
    predecessor = predecessor_59_market_scope(products)
    assert preparation_binding_id(database, tmp_path, products, formal_minute=formal_minute) == (
        preparation_binding_id(database, tmp_path, predecessor, formal_minute=formal_minute)
    )


def test_explicit_formal_handoff_rejects_missing_config_and_ledger(tmp_path, monkeypatch):
    from app.core.env import PROJECT_ROOT
    from app.market_data import contract_preparation_runtime as runtime

    monkeypatch.setattr(runtime, "contract_preparation_state_path", lambda: tmp_path / "state.json")
    with pytest.raises(ValueError, match="CONTRACT_PREPARATION_HANDOFF_UNPROVEN"):
        runtime.verify_live_preparation_handoff(PROJECT_ROOT, formal_minute=True)
    assert runtime.verify_live_preparation_handoff(PROJECT_ROOT) is None


def test_formal_handoff_cannot_adopt_another_ledger(tmp_path):
    from app.market_data.contract_preparation_runtime import preparation_handoff_digest

    service, _ = system(tmp_path)
    service.tick(NOW)
    with pytest.raises(ValueError, match="CONTRACT_PREPARATION_RETENTION_UNPROVEN"):
        preparation_handoff_digest(service.path, expected_binding_id="a different formal binding", require_state=True)


def test_transient_preflight_failure_can_reenter_once_without_reserving(tmp_path):
    service, calls = system(tmp_path)
    original = service.plan
    def fail(*args):
        raise TimeoutError("sensitive")
    service.plan = fail
    service.tick(NOW)
    assert not service.snapshot()["budgets"]
    service.plan = original
    service.tick(NOW + timedelta(seconds=55))
    assert not calls
    service.tick(NOW + timedelta(minutes=1))
    unit = next(iter(service.snapshot()["requests"].values()))["units"]["5m"]
    assert unit["status"] == "READY" and unit["attempts"] == 1
    assert unit["admission_retry"] == "PREPARATION_TIMEOUT"
    assert "sensitive" not in str(unit)


def test_complete_coverage_releases_only_zero_attempt_waiters(tmp_path):
    from app.market_data.contract_preparation import FREQUENCIES
    selected = demand(FREQUENCIES)
    service, calls = system(tmp_path, demands=[selected], costs=(0, 0))
    state = service.snapshot()
    state["requests"][selected.key] = {
        "identity": json.loads(json.dumps(asdict(selected), default=str)),
        "units": {k: {"attempts": 0, "status": "READBACK_REQUIRED", "reason": "CONTRACT_PREPARATION_FAILED"}
                  for k in FREQUENCIES}}
    state["requests"][selected.key]["units"]["1m"]["attempts"] = 1
    service._write(state)
    service.tick(NOW)
    units = service.snapshot()["requests"][selected.key]["units"]
    assert units["1m"]["status"] == "READBACK_REQUIRED"
    assert units["1d"]["status"] == "READY"
    assert units["1d"]["verified_from"]["reason"] == "CONTRACT_PREPARATION_FAILED"
    assert ("plan", "1m") in calls
    assert not any(op == "apply" or (op == "readback" and freq == "1m") for op, freq in calls)
    assert not service.snapshot()["budgets"]


def test_source_retry_lease_busy_cannot_admit_sibling(tmp_path):
    service, _ = system(tmp_path, demands=[demand(("1m", "5m"))])
    calls = []
    def apply(item, frequency, frozen, reserve, check):
        calls.append(frequency)
        if len(calls) == 2:
            return {"status": "busy"}
        reserve()
        if len(calls) == 1:
            return {"status": "failed", "applied": 0, "reason": "RQDATA_NOT_READY"}
        return {"status": "passed", "applied": 1}
    service.apply = apply
    service.tick(NOW)
    service.tick(NOW + timedelta(hours=1))
    assert calls == ["1m", "1m"]
    units = next(iter(service.snapshot()["requests"].values()))["units"]
    assert units["1m"]["status"] == "WAITING_SOURCE"
    assert units["5m"]["status"] == "WAITING_DEPENDENCY"
    service.tick(NOW + timedelta(hours=1, minutes=1))
    assert calls == ["1m", "1m", "1m", "5m"]


def test_retained_daily_quality_binds_everything_except_review_clock(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from app.market_data import contract_preparation_retention as retention

    now = datetime.now(UTC)
    identity = {"contract": "EG2702", "trading_day": "2026-12-21"}
    key = retention._digest({"contract": "EG2702"})
    unit = {"status": "READBACK_REQUIRED", "reason": "PRICE_UNAVAILABLE",
            "attempts": 1, "reserved_bars": 202, "history": [{"reserved_requests": 11}]}
    digest = retention.reservation_digest(identity, "1d", unit)
    monkeypatch.setattr(retention, "EG2702_DAILY", digest)
    monkeypatch.setattr(retention, "EG2702_REVIEWED_AT", now - timedelta(hours=1))
    monkeypatch.setattr(retention, "RETAINED_RESERVATIONS", frozenset({digest}))
    state = {"binding_id": retention.RETAINED_BINDING_ID,
             "requests": {key: {"identity": identity, "units": {"1d": unit}}}}
    for minutes in (30, 15):
        unit["checked_at"] = (now - timedelta(minutes=minutes)).isoformat()
        assert retention.retained_reservations(state) == {(key, "1d")}
    for change in ({"history": []}, {"reserved_bars": 0}, {"reason": "other"},
                   {"checked_at": now.replace(tzinfo=None).isoformat()},
                   {"checked_at": (now - timedelta(days=1)).isoformat()},
                   {"checked_at": (now + timedelta(days=1)).isoformat()}):
        state["requests"][key]["units"]["1d"] = unit | change
        with pytest.raises(ValueError):
            retention.retained_reservations(state)


def test_eb_daily_retains_exact_unresolved_attempt_only(monkeypatch):
    from app.market_data import contract_preparation_retention as retention

    identity = {"contract": "EB2702", "trading_day": "2026-12-22"}
    key = retention._digest({"contract": "EB2702"})
    unit = {"status": "READBACK_REQUIRED", "reason": "PRICE_UNAVAILABLE",
            "attempts": 1, "reserved_bars": 203, "history": [{"reserved_requests": 11}]}
    digest = retention.reservation_digest(identity, "1d", unit)
    assert retention.EB2702_DAILY in retention.RETAINED_RESERVATIONS
    from datetime import UTC, datetime, timedelta
    reviewed = datetime.now(UTC) - timedelta(minutes=30)
    monkeypatch.setattr(retention, "EB2702_DAILY", digest)
    monkeypatch.setattr(retention, "EB2702_REVIEWED_AT", reviewed)
    monkeypatch.setattr(retention, "RETAINED_RESERVATIONS", frozenset({digest}))
    state = {"binding_id": retention.RETAINED_BINDING_ID,
             "requests": {key: {"identity": identity, "units": {"1d": unit}}}}
    with pytest.raises(ValueError):
        retention.retained_reservations(state)
    for minutes in (0, 15):
        unit["checked_at"] = (reviewed + timedelta(minutes=minutes)).isoformat()
        assert retention.retained_reservations(state) == {(key, "1d")}
    for change in ({"attempts": 2}, {"status": "READY"}, {"history": []},
                   {"reserved_bars": 0}, {"reason": "other"}, {"missing_bars": 203},
                   {"checked_at": (reviewed - timedelta(seconds=1)).isoformat()},
                   {"checked_at": (reviewed + timedelta(days=1)).isoformat()},
                   {"checked_at": reviewed.replace(tzinfo=None).isoformat()}):
        state["requests"][key]["units"]["1d"] = unit | change
        with pytest.raises(ValueError):
            retention.retained_reservations(state)

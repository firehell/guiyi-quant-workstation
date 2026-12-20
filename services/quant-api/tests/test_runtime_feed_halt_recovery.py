"""Only the exact verified-stage Feed failure can be closed, never retried."""

from copy import deepcopy
import json

import pytest

from app import runtime_cohort_recovery as m
from app.runtime_handover import _write
from tests.test_runtime_cohort_forward_recovery import intake_halt_case


def feed_halt_case(tmp_path):
    host, path, b_path, a_attempt, b_attempt, original, audit = intake_halt_case(
        tmp_path
    )
    c = m.freeze_forward_recovery(host, path, predecessor_recovery_plan=b_path)
    c_path = tmp_path / "feed-halt.json"
    _write(c_path, c)
    c_attempt = host.directory / "cohort-forward-recoveries" / c["plan_sha256"]
    c_attempt.mkdir(mode=0o700)
    _write(c_attempt / "plan.json", c)
    _write(
        c_attempt / "state.json",
        {
            "schema_version": 1,
            "kind": m.KIND,
            "plan_sha256": c["plan_sha256"],
            "source": c["source"],
            "phase": "outcome_unknown",
            "failed_stage": "verified",
            "effects": {
                "consumers": {
                    "resumed_generation": m.registry(c["new"])
                    .services["live"]
                    .generation
                },
                "intake": {
                    "schema_version": 2,
                    "kind": "reference_receiving_liveness_v1",
                    "mode": "durable_receiving_caught_up_idle",
                    "calculation_ready": False,
                    "before_sha256": "1" * 64,
                    "after_sha256": "2" * 64,
                    "advanced_count": 0,
                    "remaining_count": 0,
                    "old_tail_reached": True,
                },
                "feed": {
                    "bootstrapped": True,
                    "label": m.registry(c["new"]).services["market-feed"].label,
                },
            },
        },
    )
    audit.pop("confirmed_live_stop", None)
    audit["owners"]["market-feed"] = {"pid": 40577, "phase": "parked", "generation": 29}
    audit["controls"]["market-feed"] = {"request_id": "a" * 32}
    intent = {
        "kind": "parked_feed_close_intent_v1",
        "observed_pids": [40577],
        "binding_sha256": "b" * 64,
        "frontiers_sha256": "c" * 64,
    }
    audit["feed_close"] = intent

    def current_audit(
        source, budget, *, predecessor=None, feed_close_plan=None, **kwargs
    ):
        value = deepcopy(audit)
        if feed_close_plan is not None:
            identity, receipt = m._feed_close_attempt(
                host, feed_close_plan, predecessor
            )
            value["owners"]["market-feed"] = {"phase": "absent", "generation": 29}
            value["feed_close"] = {
                "kind": "feed_close_readback_v1",
                "attempt": identity,
                "proof": receipt["feed_close"],
            }
        value["confirmed_feed_halt"] = {
            "predecessor_plan_sha256": predecessor["plan_sha256"],
            "owners_sha256": m.digest(value["owners"]),
            "controls_sha256": m.digest(value["controls"]),
            "receiving_context": value["receiving_context"],
            "feed_close_sha256": m.digest(value["feed_close"]),
            "all_consumers_parked": True,
            "current_tail_reached": True,
        }
        p = value["confirmed_feed_halt"]
        p["proof_sha256"] = m.digest(p)
        return value

    host.audit_forward = current_audit

    def stop(source, frozen, budget, record):
        host.calls.append("feed_stop")
        effect = {
            "phase": "bootout_requested",
            "intent": frozen["feed_close"],
            "observed_pids": frozen["feed_close"]["observed_pids"],
        }
        record(effect)
        return {
            "kind": "feed_closed_v1",
            "intent_sha256": m.digest(effect["intent"]),
            "observed_pids": effect["observed_pids"],
            "label_absent": True,
            "observed_pids_exited": True,
            "owner_lock_available": True,
            "frontiers_sha256": effect["intent"]["frontiers_sha256"],
            "observed_at": host.now().isoformat(),
        }

    host.stop_parked_feed = stop
    host.halt_unknown = lambda *args: host.calls.append("halt")
    return host, path, c_path, (a_attempt, b_attempt, c_attempt, original)


def close_plan(host, path, c_path, tmp_path):
    frozen = m.freeze_forward_recovery(
        host, path, predecessor_recovery_plan=c_path, close_feed_only=True
    )
    target = tmp_path / "close-only.json"
    _write(target, frozen)
    return frozen, target


def test_close_only_never_resumes_or_updates_global_success_and_preserves_all_failures(
    tmp_path,
):
    host, path, c_path, attempts = feed_halt_case(tmp_path)
    before = {p: (p / "state.json").read_bytes() for p in attempts}
    pointer = (host.directory / "cohort-release.json").read_bytes()
    frozen, target = close_plan(host, path, c_path, tmp_path)
    result = m.apply_forward_recovery(host, target)
    assert result["status"] == "feed_closed"
    assert host.calls == ["feed_stop"]
    assert (host.directory / "cohort-release.json").read_bytes() == pointer
    assert all((p / "state.json").read_bytes() == value for p, value in before.items())
    assert frozen["stop_after"] == "feed_close"
    with pytest.raises(ValueError, match="ATTEMPT_ALREADY_EXISTS"):
        m.apply_forward_recovery(host, target)
    with pytest.raises(ValueError, match="READBACK_REQUIRED"):
        m._no_unresolved_recovery(host)  # Closing Feed does not resolve A/B/C.


@pytest.mark.parametrize(
    "wrong", ["stage", "feed", "calendar", "intake", "fourth_unknown", "ancestor"]
)
def test_only_exact_c_prefix_can_plan_feed_close(tmp_path, wrong):
    host, path, c_path, attempts = feed_halt_case(tmp_path)
    a, _, c, _ = attempts
    state = json.loads((c / "state.json").read_text())
    if wrong == "stage":
        state["failed_stage"] = "calendars"
    elif wrong == "feed":
        state["effects"]["feed"]["label"] = "other"
    elif wrong == "calendar":
        state["effects"]["calendars"] = {}
    elif wrong == "intake":
        state["effects"]["intake"]["calculation_ready"] = True
    elif wrong == "fourth_unknown":
        other = c.parent / ("e" * 64)
        other.mkdir(mode=0o700)
        _write(other / "state.json", {"phase": "outcome_unknown"})
    else:
        old = json.loads((a / "state.json").read_text())
        old["error_code"] = "CHANGED"
        _write(a / "state.json", old)
    _write(c / "state.json", state)
    with pytest.raises(ValueError):
        close_plan(host, path, c_path, tmp_path)
    assert host.calls == []


def test_uncertain_feed_stop_is_not_reissued_or_selected_as_a_new_predecessor(tmp_path):
    host, path, c_path, _ = feed_halt_case(tmp_path)
    frozen, target = close_plan(host, path, c_path, tmp_path)

    def uncertain(source, audit, budget, record):
        record(
            {
                "phase": "bootout_requested",
                "intent": audit["feed_close"],
                "observed_pids": [40577],
            }
        )
        host.calls.append("feed_stop")
        raise OSError("private native result")

    host.stop_parked_feed = uncertain
    with pytest.raises(ValueError, match="OUTCOME_UNKNOWN"):
        m.apply_forward_recovery(host, target)
    assert host.calls == ["feed_stop"]
    with pytest.raises(ValueError):
        m.apply_forward_recovery(host, target)
    with pytest.raises(ValueError):
        close_plan(host, path, c_path, tmp_path)
    with pytest.raises(ValueError):
        m.freeze_forward_recovery(host, path, predecessor_recovery_plan=target)
    assert host.calls == ["feed_stop"]


def test_normal_recovery_requires_exact_successful_closure_and_only_then_resolves_c_chain(
    tmp_path,
):
    host, path, c_path, attempts = feed_halt_case(tmp_path)
    _, close = close_plan(host, path, c_path, tmp_path)
    m.apply_forward_recovery(host, close)
    host.calls.clear()
    frozen = m.freeze_forward_recovery(
        host, path, predecessor_recovery_plan=c_path, feed_close_plan=close
    )
    target = tmp_path / "resume.json"
    _write(target, frozen)
    assert "stop_after" not in frozen
    assert m.apply_forward_recovery(host, target)["status"] == "recovered"
    assert host.calls == ["consumers", "intake", "feed", "verified", "calendars"]
    m._no_unresolved_recovery(host)


def test_close_receipt_state_or_private_plan_drift_blocks_before_resume(tmp_path):
    host, path, c_path, _ = feed_halt_case(tmp_path)
    frozen, close = close_plan(host, path, c_path, tmp_path)
    m.apply_forward_recovery(host, close)
    target = tmp_path / "resume.json"
    _write(
        target,
        m.freeze_forward_recovery(
            host, path, predecessor_recovery_plan=c_path, feed_close_plan=close
        ),
    )
    host.calls.clear()
    attempt = host.directory / "cohort-forward-recoveries" / frozen["plan_sha256"]
    receipt = json.loads((attempt / "receipt.json").read_text())
    receipt["feed_close"]["observed_pids_exited"] = False
    _write(attempt / "receipt.json", receipt)
    with pytest.raises(ValueError):
        m.apply_forward_recovery(host, target)
    assert host.calls == []


def test_close_receipt_drift_between_stages_blocks_the_next_resume(tmp_path):
    host, path, c_path, _ = feed_halt_case(tmp_path)
    frozen, close = close_plan(host, path, c_path, tmp_path)
    m.apply_forward_recovery(host, close)
    target = tmp_path / "resume.json"
    _write(
        target,
        m.freeze_forward_recovery(
            host, path, predecessor_recovery_plan=c_path, feed_close_plan=close
        ),
    )
    receipt = (
        host.directory
        / "cohort-forward-recoveries"
        / frozen["plan_sha256"]
        / "receipt.json"
    )

    def drift(*args):
        host.calls.append("consumers")
        data = json.loads(receipt.read_text())
        data["feed_close"]["observed_pids_exited"] = False
        _write(receipt, data)
        return {"resumed": True}

    host.calls.clear()
    host.resume_consumers = drift
    with pytest.raises(ValueError, match="OUTCOME_UNKNOWN"):
        m.apply_forward_recovery(host, target)
    assert host.calls == ["consumers", "halt"]


@pytest.mark.parametrize(
    "mode,old_tail,remaining",
    [
        ("durable_receiving", False, 1),
        ("durable_receiving_backlog_liveness", True, 0),
    ],
)
def test_impossible_historical_intake_modes_cannot_be_selected(
    tmp_path, mode, old_tail, remaining
):
    host, path, c_path, attempts = feed_halt_case(tmp_path)
    c = attempts[2]
    state = json.loads((c / "state.json").read_text())
    state["effects"]["intake"].update(
        mode=mode,
        advanced_count=1,
        old_tail_reached=old_tail,
        remaining_count=remaining,
    )
    _write(c / "state.json", state)
    with pytest.raises(ValueError):
        close_plan(host, path, c_path, tmp_path)


@pytest.mark.parametrize("changed", ["stop_after", "invalid_end", "full_receipt"])
def test_closure_end_and_terminal_receipt_cannot_be_relabelled_as_recovery(
    tmp_path, changed
):
    host, path, c_path, _ = feed_halt_case(tmp_path)
    frozen, close = close_plan(host, path, c_path, tmp_path)
    if changed in {"stop_after", "invalid_end"}:
        bad = deepcopy(frozen)
        if changed == "stop_after":
            bad.pop("stop_after")
        else:
            bad["stop_after"] = "calendars"
        bad["plan_sha256"] = m.digest(
            {k: v for k, v in bad.items() if k != "plan_sha256"}
        )
        _write(close, bad)
        with pytest.raises(ValueError):
            m.apply_forward_recovery(host, close)
        assert host.calls == []
    else:
        m.apply_forward_recovery(host, close)
        attempt = host.directory / "cohort-forward-recoveries" / frozen["plan_sha256"]
        receipt = json.loads((attempt / "receipt.json").read_text())
        receipt["recovery_started"] = True
        _write(attempt / "receipt.json", receipt)
        with pytest.raises(ValueError):
            m.freeze_forward_recovery(
                host, path, predecessor_recovery_plan=c_path, feed_close_plan=close
            )


def unknown_close_case(tmp_path):
    from app.runtime_identity import RuntimeIdentityError

    host, path, c_path, attempts = feed_halt_case(tmp_path)
    frozen, close = close_plan(host, path, c_path, tmp_path)
    original_stop = host.stop_parked_feed
    proofs = []

    def failed(source, audit, budget, record):
        proofs.append(original_stop(source, audit, budget, record))
        raise RuntimeIdentityError("SERVICE_IDENTITY_INVALID")

    host.stop_parked_feed = failed
    with pytest.raises(ValueError, match="OUTCOME_UNKNOWN"):
        m.apply_forward_recovery(host, close)
    host.confirm_feed_close_unknown = lambda *args: deepcopy(proofs[0])
    host.calls.clear()
    return host, path, c_path, frozen, close, attempts


def test_readonly_confirmation_preserves_unknown_and_unblocks_only_its_exact_closure(
    tmp_path,
):
    host, path, c_path, frozen, close, attempts = unknown_close_case(tmp_path)
    attempt = host.directory / "cohort-forward-recoveries" / frozen["plan_sha256"]
    state = (attempt / "state.json").read_bytes()
    originals = {p: (p / "state.json").read_bytes() for p in attempts}
    result = m.confirm_unknown_feed_close(host, close)
    assert result["status"] == "feed_closed_confirmed"
    assert host.calls == []
    assert (attempt / "state.json").read_bytes() == state
    assert not (attempt / "receipt.json").exists()
    assert all((p / "state.json").read_bytes() == raw for p, raw in originals.items())
    confirmation = (attempt / "feed-close-confirmation.json").read_bytes()
    assert (
        m.confirm_unknown_feed_close(host, close)["status"] == "feed_closed_confirmed"
    )
    assert (attempt / "feed-close-confirmation.json").read_bytes() == confirmation
    resume = m.freeze_forward_recovery(
        host, path, predecessor_recovery_plan=c_path, feed_close_plan=close
    )
    assert "confirmation_bytes_sha256" in resume["audit"]["feed_close"]["attempt"]


@pytest.mark.parametrize(
    "wrong", ["extra_unknown", "extra_effect", "false_exit", "confirmation_drift"]
)
def test_readonly_confirmation_never_grants_a_generic_unknown_exception(
    tmp_path, wrong
):
    host, path, c_path, frozen, close, _ = unknown_close_case(tmp_path)
    attempt = host.directory / "cohort-forward-recoveries" / frozen["plan_sha256"]
    if wrong == "extra_unknown":
        p = attempt.parent / ("e" * 64)
        p.mkdir(mode=0o700)
        _write(p / "state.json", {"phase": "outcome_unknown"})
    elif wrong == "extra_effect":
        state = json.loads((attempt / "state.json").read_text())
        state["effects"]["consumers"] = {}
        _write(attempt / "state.json", state)
    elif wrong == "false_exit":
        actual = host.confirm_feed_close_unknown
        host.confirm_feed_close_unknown = lambda *args: {
            **actual(*args),
            "observed_pids_exited": False,
        }
    else:
        m.confirm_unknown_feed_close(host, close)
        p = attempt / "feed-close-confirmation.json"
        value = json.loads(p.read_text())
        value["source_close_attempt"]["state_bytes_sha256"] = "0" * 64
        _write(p, value)
    with pytest.raises(ValueError):
        m.confirm_unknown_feed_close(host, close)
    assert host.calls == []

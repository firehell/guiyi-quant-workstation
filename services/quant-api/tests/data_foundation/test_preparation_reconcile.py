import hashlib
import json
from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace

import pytest

from app.market_data import preparation_reconcile as recovery
from app.market_data.contract_preparation import ContractPreparation, PreparationDemand, FREQUENCIES


@pytest.fixture
def scope(tmp_path):
    demand = PreparationDemand("zn", "ZN2702", date(2026, 12, 18), date(2026, 2, 25),
                               date(2027, 2, 15), date(2026, 12, 17), FREQUENCIES, "formal")
    prep = ContractPreparation(state_path=tmp_path/"ledger", binding_id="test", discover=lambda _: (),
                               plan=None, apply=None, readback=lambda *_: True)
    from dataclasses import asdict
    state = prep.snapshot()
    state["requests"][demand.key] = {
        "identity": json.loads(json.dumps(asdict(demand), default=str)),
        "units": {freq: {"attempts": 0, "status": "WAITING_DEPENDENCY", "reason": "PRIOR_ATTEMPT_UNRESOLVED"}
                  for freq in FREQUENCIES}}
    prep._write(state)
    lease = SimpleNamespace(assert_held=lambda: None)
    @contextmanager
    def authority(lock):
        yield demand, lease if lock else None
    return prep, authority, demand, lease


def test_reconcile_is_readonly_until_hash_locked_and_requires_full_scope(scope):
    prep, authority, demand, lease = scope
    before = prep.path.read_bytes()
    token = recovery.reconcile(prep, authority)["plan_sha256"]
    assert prep.path.read_bytes() == before
    with pytest.raises(ValueError, match="UNEXPECTED_RECEIPT"):
        recovery.reconcile(prep, authority, receipt="a"*64)
    with pytest.raises(ValueError, match="DRIFT"):
        recovery.reconcile(prep, authority, expected="0"*64)
    prep.readback = lambda d, f: f != "1w"
    with pytest.raises(ValueError, match="INCOMPLETE"):
        recovery.reconcile(prep, authority, expected=token)
    prep.readback = lambda *_: True
    def lost():
        raise RuntimeError("LOST")
    lease.assert_held = lost
    with pytest.raises(RuntimeError, match="LOST"):
        recovery.reconcile(prep, authority, expected=token)
    assert prep.path.read_bytes() == before


def test_attempt_linked_only_to_verified_unit(scope, monkeypatch):
    prep, authority, demand, lease = scope
    state = prep.snapshot()
    item = state["requests"][demand.key]["units"]["1m"]
    history = dict(status="READBACK_REQUIRED", reason="PARTIAL", reserved_requests=11,
                   reserved_bars=92265, plan_sha256="b"*64, started_at="2026-12-17T12:40:54Z")
    item.update(history, attempts=1, history=[history])
    day = demand.trading_day.isoformat()
    state["budgets"][day] = dict(requests=11, bars=92265,
        contracts={demand.contract_key: dict(requests=11, bars=92265)})
    prep._write(state)
    with pytest.raises(ValueError, match="RECEIPT_REQUIRED"):
        recovery.reconcile(prep, authority)
    from app import runtime_handover
    directory = prep.path.parent.resolve()
    monkeypatch.setattr(runtime_handover, "runtime_directory", lambda: directory)
    path = directory / "market-foundation" / "manual-maintenance" / "zn" / demand.contract
    path.mkdir(parents=True)

    def receipt(**overrides):
        report = dict(schema_version=2, command="data.contract-warmup", readonly=False,
                      symbol="zn", contract=demand.contract, frequency="1m", provider="rqdata",
                      effective_window={"start": demand.listed_date.isoformat(), "through": demand.through.isoformat()},
                      status="passed", applied=5, blocked=0, failed=0, failures=[], plan_sha256="d"*64)
        raw = json.dumps(report | overrides).encode()
        digest = hashlib.sha256(raw).hexdigest()
        target = path / (digest + ".json")
        target.write_bytes(raw)
        target.chmod(0o600)
        return digest

    for invalid in (receipt(frequency="1d"), receipt(contract="ZN2701"), receipt(plan_sha256="b"*64),
                    receipt(applied=0), receipt(readonly=True), receipt(status="partial")):
        with pytest.raises(ValueError, match="RECEIPT_MISMATCH"):
            recovery.reconcile(prep, authority, receipt=invalid)

    digest = receipt()
    token = recovery.reconcile(prep, authority, receipt=digest)["plan_sha256"]
    recovery.reconcile(prep, authority, receipt=digest, expected=token)
    actual = prep.snapshot()
    assert actual["budgets"] == state["budgets"]
    units = actual["requests"][demand.key]["units"]
    assert all(v["status"] == "READY" for v in units.values())
    assert units["1m"]["history"] == [history]
    assert units["1m"]["reconciliation"]["receipt_sha256"] == digest
    assert units["1d"]["reconciliation"]["receipt_sha256"] is None
    assert recovery.reconcile(prep, authority, expected=token)["previous"] == {}
    state["budgets"][day]["requests"] -= 1
    prep._write(state)
    with pytest.raises(ValueError, match="BUDGET_DRIFT"):
        recovery.reconcile(prep, authority, receipt=digest)

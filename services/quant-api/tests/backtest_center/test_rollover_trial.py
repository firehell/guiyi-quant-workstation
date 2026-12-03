from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace

import pytest

from app.backtest_center.codec import encode
from app.backtest_center.errors import BacktestError
from app.backtest_center.native_plus import NativeRun
from app.backtest_center.rollover_evidence import load_rollover_evidence
from app.backtest_center.rollover_trial import POLICY, NativeRolloverTrial, settlement_attribution
from guiyi_quant.newow.product_contracts import ActionKind


@pytest.mark.parametrize(("multiplier", "gross"), [(5, "330"), (10, "660"), (60, "3960")])
def test_settlement_applies_old_close_to_old_pre_settle_and_new_open_to_new_mark(multiplier, gross):
    old, new = "FU2606", "FU2609"
    marks = [{"contract": old, "settlement": "4576", "previous_settlement": "4417", "quantity": 0},
             {"contract": new, "settlement": "4206", "previous_settlement": "4074", "quantity": 1}]
    fills = [{"contract": old, "side": "SELL", "quantity": 1, "price": "4483", "fee": "4.483"},
             {"contract": new, "side": "BUY", "quantity": 1, "price": "4140", "fee": "4.140"}]
    assert settlement_attribution(marks, fills, {old: 1}, multiplier=multiplier) == 2 * Decimal(gross) - Decimal("8.623")
    assert [Decimal(mark["net"]) for mark in marks] == [Decimal(gross) - Decimal(fee) for fee in ("4.483", "4.140")]
    with pytest.raises(BacktestError, match="ROLLOVER_SETTLEMENT_INVENTORY_MISMATCH"):
        settlement_attribution(marks, fills[1:], {old: 1})


def test_new_leg_waits_for_strictly_later_time_and_native_flat(monkeypatch):
    submitted = []
    monkeypatch.setattr(NativeRun, "submit", lambda self, *args: submitted.append(args))
    new = SimpleNamespace(contract="FU2609")
    trial = object.__new__(NativeRolloverTrial)
    trial.old, trial.new = "FU2606", new.contract
    trial.roll_close = None
    trial.fills = []
    trial.positions = lambda: {"FU2606": 1}
    close_time = datetime.fromisoformat("2026-05-15T21:02:00+08:00")
    after = datetime.fromisoformat("2026-05-15T21:03:00+08:00")
    attempt = {}
    trial.submit_leg(new, ActionKind.BUILD, None, after, attempt)
    assert not submitted and attempt["reason"] == "ROLLOVER_WAITING_FOR_OLD_CLOSE"
    trial.roll_close = {"native_fill_at": close_time.isoformat()}
    trial.submit_leg(new, ActionKind.BUILD, None, close_time, {})
    assert not submitted
    with pytest.raises(BacktestError, match="ROLLOVER_ORDER_POSITION_MISMATCH"):
        trial.submit_leg(new, ActionKind.BUILD, SimpleNamespace(available_at=after), after, {})
    trial.positions = dict
    trial.submit_leg(new, ActionKind.BUILD, SimpleNamespace(available_at=close_time), after, {})
    assert not submitted
    trial.submit_leg(new, ActionKind.BUILD, SimpleNamespace(available_at=after), after, {})
    assert len(submitted) == 1 and submitted[0][-1]["role"] == "ROLL_OPEN_NEW"


def test_rollover_evidence_requires_a_preconfigured_immutable_digest(tmp_path, monkeypatch):
    monkeypatch.delenv("GUIYI_BACKTEST_ROLLOVER_EVIDENCE", raising=False)
    with pytest.raises(BacktestError, match="ROLLOVER_EVIDENCE_NOT_CONFIGURED"):
        load_rollover_evidence()
    artifact = tmp_path / "result.json"
    old, new = "FU2606", "FU2609"
    points = (
        ("NATURAL_OPEN_OLD", old, "BUY", {}, {old: 1}, "14:55:02", "14:56:00", "14:57:00"),
        ("ROLL_CLOSE_OLD", old, "SELL", {old: 1}, {}, "21:00:00", "21:01:00", "21:02:00"),
        ("ROLL_OPEN_NEW", new, "BUY", {}, {new: 1}, "21:45:02", "21:46:00", "21:47:00"),
    )
    evidence = {"status": "PASSED", "qualification": "TRIAL", "run_id": "a" * 64, "execution_policy": POLICY,
                "old_contract": old, "new_contract": new, "start": "2026-05-15", "end": "2026-05-18",
                "fills": [{"role": role, "contract": contract, "side": side, "positions_before": before,
                           "positions_after": after, "signal_available_at": f"2026-05-15T{available}+08:00",
                           "modeled_fill_at": f"2026-05-15T{modeled}+08:00",
                           "native_fill_at": f"2026-05-15T{native}+08:00"}
                          for role, contract, side, before, after, available, modeled, native in points],
                "settlements": [{"trading_day": day, "marks": [{"contract": old}, {"contract": new}]}
                                for day in ("2026-05-15", "2026-05-18")]}
    artifact.write_text(encode(evidence))
    monkeypatch.setenv("GUIYI_BACKTEST_ROLLOVER_EVIDENCE", str(artifact))
    monkeypatch.setenv("GUIYI_BACKTEST_ROLLOVER_EVIDENCE_SHA256", sha256(artifact.read_bytes()).hexdigest())
    assert load_rollover_evidence() == evidence
    artifact.write_text(encode({**evidence, "run_id": "b" * 64}))
    with pytest.raises(BacktestError, match="ROLLOVER_EVIDENCE_INVALID"):
        load_rollover_evidence()
    artifact.write_text(encode({**evidence, "fills": []}))
    monkeypatch.setenv("GUIYI_BACKTEST_ROLLOVER_EVIDENCE_SHA256", sha256(artifact.read_bytes()).hexdigest())
    with pytest.raises(BacktestError, match="ROLLOVER_EVIDENCE_INVALID"):
        load_rollover_evidence()

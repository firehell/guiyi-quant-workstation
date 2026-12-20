from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_shared_reconcile as audit
from tests.unit.subing_original.test_account import minute


def request(account, row):
    bar = row.execution.bar
    identity = f"{account.run_id}:SIMULATION_ONLY:{bar.bar_end.isoformat()}"
    candidate = {
        "simulation_only_intent_id": identity, "bar_end": bar.bar_end, "day": bar.trading_day,
        "period": "RECHECK_ENTRY", "owner_order": False, "applied": "OPEN_ORDER_PENDING_AFTER_SIGNAL",
        "signal": {"status": "OPEN", "counterfactual": False, "intent": None, "model_sha256": audit.MODEL_SHA},
    }
    order = OpenRequest(identity, bar.product, bar.physical_contract, "LONG", 4,
                        row.received_at + timedelta(microseconds=1), bar.close - D(2), identity)
    account.apply(SubmitOpenings(order.confirmed_at, (order,)))
    return order, candidate


def feed(account, source, *rows):
    batch = MinuteBatch(rows)
    account.apply(batch)
    source["minutes"].append(journal._record(batch))


def _scenario():
    account = OriginalAccount("shared-audit", ResearchPolicy(("jm", "rb")))
    data = {"minutes": []}
    first = minute(1)
    feed(account, data, first, minute(1, product="rb", contract="RB2605"))
    placed, candidate = request(account, first)
    feed(account, data, minute(2))
    exit_order = ExitObligation("fixed-real-policy-clear", placed.decision_id, placed.contract, "CLEAR",
                                4, 4, minute(2).received_at, ("test-only",), ("given",))
    account.apply(SubmitExit(exit_order))
    feed(account, data, minute(3, volume=2))
    feed(account, data, minute(1, day=1))
    return account, data, [candidate]


def test_reconciles_cash_fifo_close_today_previous_day_and_resume():
    account, data, candidates = _scenario()
    result = audit.reconcile(account, data, candidates)
    assert result["minute_rows"] == 5 and result["minute_batches"] == 4
    assert result["cash"] == "999906"
    fills = result["received_fills"]
    assert [f["fee"] for f in fills] == ["4", "6", "4"]
    assert [f["fee_kind"] for f in fills] == ["open", "close_today", "close"]
    assert [f["slippage_cost_in_fill"] for f in fills] == ["40", "20", "20"]
    assert result["remaining"] == {}
    assert set(result["restart_checkpoints"]) == {"pending_open", "pending_exit", "midpoint"}
    assert list(result["daily"]) == ["2026-02-04", "2026-02-05"]


def test_shared_margin_refuses_second_product_after_committing_first():
    account = OriginalAccount("capital-audit", ResearchPolicy(("jm", "rb"), initial_cash=D(1000)))
    data = {"minutes": []}
    first = minute(1)
    feed(account, data, first)
    _, jm = request(account, first)
    rb_bar = minute(2, product="rb", contract="RB2605")
    feed(account, data, minute(2), rb_bar)
    _, rb = request(account, rb_bar)
    feed(account, data, minute(3), minute(3, product="rb", contract="RB2605"))
    result = audit.reconcile(account, data, [jm, rb])
    assert result["candidate_bound_open_requests"] == 2
    assert result["received_fills"][0]["required_margin_at_quote"] == "404.0"
    assert result["account_order_events"][-1]["reason"] == "SHARED_MARGIN_LIMIT"
    assert result["terminal_valuation"]["margin"] == "400.0"


def test_account_day_loss_exit_starts_later_than_the_mark_that_created_it():
    account = OriginalAccount("day-cut", ResearchPolicy(("jm",), day_loss_limit=D(50)))
    data = {"minutes": []}
    first = minute(1)
    feed(account, data, first)
    _, candidate = request(account, first)
    feed(account, data, minute(2))
    feed(account, data, minute(3, close="95"))
    feed(account, data, minute(4, close="94"))
    result = audit.reconcile(account, data, [candidate])
    opening, forced = result["received_fills"]
    assert opening["action"] == "OPEN" and forced["action"] == "CLEAR"
    assert forced["decision_confirmed_at"] == minute(3).received_at.isoformat()
    assert forced["bar_end"] == minute(4).received_at.isoformat()
    assert "RESEARCH_DAY_LOSS_LIMIT" in forced["decision_id"]


def test_pending_exit_survives_rollover_when_old_leg_has_no_original_bar():
    account = OriginalAccount("roll-audit", ResearchPolicy(("jm",)))
    data = {"minutes": []}
    first = minute(1)
    feed(account, data, first)
    placed, candidate = request(account, first)
    feed(account, data, minute(2))
    exit_order = ExitObligation("old-leg-clear", placed.decision_id, placed.contract, "CLEAR",
                                4, 4, minute(2).received_at, ("test-only",), ("given",))
    account.apply(SubmitExit(exit_order))
    feed(account, data, minute(1, day=1, contract="JM2609"))
    result = audit.reconcile(account, data, [candidate])
    assert result["terminal_valuation"]["equity"] is None
    assert result["terminal_valuation"]["margin"] is None
    assert result["pending_exits"]["JM2605"]["remaining"] == 4


def test_readback_rejects_orders_in_inputs_and_orphan_simulation_orders():
    account, data, candidates = _scenario()
    with pytest.raises(ValueError, match="NEW_SIGNAL_COVERAGE"):
        audit.reconcile(account, data, [])
    changed = {**data, "minutes": [*data["minutes"], {"kind": "SubmitOpenings", "value": {}}]}
    with pytest.raises(ValueError, match="SOURCE_CONTAINS_ORDER"):
        audit.reconcile(account, changed, candidates)
    with pytest.raises(ValueError, match="SOURCE_TAPE_MISMATCH"):
        audit.reconcile(account, {**data, "minutes": data["minutes"][1:]}, candidates)


def test_readback_rejects_a_counterfactual_or_tampered_receipt():
    account, data, candidates = _scenario()
    candidate = {**candidates[0], "signal": {**candidates[0]["signal"], "counterfactual": True}}
    with pytest.raises(ValueError, match="DISCONNECTED_SIMULATION_SIGNAL"):
        audit.reconcile(account, data, [candidate])
    account.fills[-1] = replace(account.fills[-1], fee=D(999))
    with pytest.raises(ValueError, match="FILL_REPLAY"):
        audit.reconcile(account, data, candidates)


def test_submission_is_bound_to_the_frozen_model_and_independent_signal():
    account, data, candidates = _scenario()
    candidate, = candidates
    at = candidate["bar_end"].isoformat()
    signal = {"bar_end": at, "confirmed_at": at, "trading_day": str(candidate["day"]), "frequency": "15m",
              "product": "jm", "contract": "JM2605", "side": "LONG", "status": "OPEN", "learned": candidate["signal"]}
    proof = {
        "model_sha256": audit.MODEL_SHA, "market_payload_sha256": audit.payload_hash(data), "executable": False,
        "summary": {"orders": 0, "fills": 0}, "batches": [{"at": at, "events": [signal]}],
    }
    report = audit.reconcile(account, data, candidates, signal_payload=proof)
    assert report["independent_signal_payload_sha256"] == audit.payload_hash(proof)
    false_model = {**candidate, "signal": {**candidate["signal"], "model_sha256": "b" * 64}}
    with pytest.raises(ValueError, match="DISCONNECTED_SIMULATION_SIGNAL"):
        audit.reconcile(account, data, [false_model], signal_payload=proof)
    false_clock = {**signal, "confirmed_at": (candidate["bar_end"] + timedelta(minutes=1)).isoformat()}
    with pytest.raises(ValueError, match="A_SIGNAL_FORECAST_OR_CLOCK"):
        audit.reconcile(account, data, candidates, signal_payload={**proof, "batches": [{"at": at, "events": [false_clock]}]})

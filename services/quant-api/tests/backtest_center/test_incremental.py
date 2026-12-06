from datetime import date, datetime
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_costs import OpeningBudget, PS_SAME_SESSION_OPENING_BUDGET
from app.backtest_center.incremental import TIMELINE_VERSION, VERSION, Continuation, cost_prefix, execution_identity
from app.backtest_center.native_strategy import decode_strategy_state, encode_strategy_state, strategy_for
from app.backtest_center.rollover_checkpoint import input_prefix, verify
from app.backtest_center.worker import Settings, Worker, _checkpoint_mac, _local_key

FIRST = date(2026, 1, 9)
NEXT = date(2026, 1, 12)
SETTLEMENT = "2026-01-09T15:30:00+08:00"
NIGHT = datetime.fromisoformat("2026-01-09T21:00:00+08:00")


def test_resume_requires_unchanged_market_costs_and_next_session():
    costs = SimpleNamespace(rows={FIRST: {"fee": "1"}}, margin_at_settlement={FIRST: {"margin": "0.15"}},
                            minimum_market_bounds={FIRST: (5, 1, 60)}, opening_budget=None)
    packet = SimpleNamespace(
        days={FIRST: None, NEXT: None}, prefix_by_day={FIRST: "stable", NEXT: "extended"},
        sessions=[SimpleNamespace(day=NEXT, start=NIGHT)],
    )
    identity = execution_identity({"end": FIRST.isoformat(), "contract": "FU2603"}, packet, costs)
    assert identity == execution_identity({"end": NEXT.isoformat(), "contract": "FU2603"}, packet, costs)
    source = {
        "run_id": "source",
        "checkpoint": {"version": VERSION, "through": FIRST.isoformat(), "settled_at": SETTLEMENT,
                       "market_prefix": "stable", "cost_prefix": cost_prefix(costs, FIRST),
                       "execution_identity": identity},
        "result": {"equity": [{"trading_day": FIRST.isoformat()}],
                   "report": {"native_settlements": [{"at": SETTLEMENT, "trading_day": FIRST.isoformat()}]}},
    }
    assert Continuation.verify(source, packet, costs, identity).through == FIRST
    costs.minimum_market_bounds[FIRST] = (8, 1, 60)
    with pytest.raises(BacktestError, match="BACKTEST_INCREMENTAL_PREFIX_CHANGED"):
        Continuation.verify(source, packet, costs, identity)
    costs.minimum_market_bounds[FIRST] = (5, 1, 60)
    packet.sessions.clear()
    with pytest.raises(BacktestError, match="BACKTEST_INCREMENTAL_NO_NEW_TRADING_DAY"):
        Continuation.verify(source, packet, costs, identity)
    packet.sessions.append(SimpleNamespace(day=NEXT, start=NIGHT))
    for field in ("market_prefix", "cost_prefix", "execution_identity"):
        changed = {**source, "checkpoint": {**source["checkpoint"], field: "changed"}}
        with pytest.raises(BacktestError, match="BACKTEST_INCREMENTAL_PREFIX_CHANGED"):
            Continuation.verify(changed, packet, costs, identity)


def test_resume_binds_scoped_opening_budget_through_settlement():
    costs = SimpleNamespace(rows={FIRST: {"fee": "1"}, NEXT: {"fee": "1"}},
                            margin_at_settlement={FIRST: {"margin": "0.15"}, NEXT: {"margin": "0.15"}},
                            minimum_market_bounds={FIRST: (10, 1, 1000), NEXT: (10, 1, 1000)},
                            opening_budget=OpeningBudget(PS_SAME_SESSION_OPENING_BUDGET, {FIRST: (5, 50), NEXT: (5, 50)}))
    prefix = cost_prefix(costs, FIRST)
    costs.opening_budget.days[NEXT] = (5, 40)
    assert cost_prefix(costs, FIRST) == prefix
    costs.opening_budget.days[FIRST] = (5, 40)
    assert cost_prefix(costs, FIRST) != prefix


def test_worker_binds_opaque_state_to_local_key_source_snapshot_and_result(tmp_path):
    source_id, result, snapshot = "source", {"equity": [{"equity": "99"}]}, {"code_sha256": "original"}
    archived = {"run": {"snapshot": snapshot}, "result": result}
    store = SimpleNamespace(path=tmp_path / "private.sqlite", extension_source=lambda _: archived)
    worker = Worker(Settings(store.path, None, None), store)
    checkpoint = {"native": {"portfolio": "opaque"}, "through": FIRST.isoformat()}
    key = _local_key(worker.checkpoint_key, create=True)
    archived["checkpoint"] = {**checkpoint, "hmac": _checkpoint_mac(key, source_id, snapshot, result, checkpoint)}
    assert worker._continuation(source_id) == ({"run_id": source_id, "result": result, "checkpoint": checkpoint}, snapshot)
    for field, value in (
        ("run", {"snapshot": {"code_sha256": "edited"}}),
        ("result", {"equity": [{"equity": "100"}]}),
        ("checkpoint", {**archived["checkpoint"], "native": {"portfolio": "edited"}}),
    ):
        original = archived[field]
        archived[field] = value
        with pytest.raises(BacktestError, match="BACKTEST_CHECKPOINT_UNAUTHENTICATED"):
            worker._continuation(source_id)
        archived[field] = original
    worker.checkpoint_key.unlink()
    with pytest.raises(BacktestError, match="BACKTEST_CHECKPOINT_UNAUTHENTICATED"):
        worker._continuation(source_id)


def test_timeline_accepts_new_leg_but_rejects_a_revised_existing_prefix():
    def leg(index, contract, start):
        return SimpleNamespace(index=index, contract=contract,
                               config=SimpleNamespace(start=start, warmup_start=FIRST, signal_publications=()),
                               packet=SimpleNamespace(days={FIRST: None, NEXT: None},
                                                      prefix_by_day={FIRST: "first", NEXT: "appended"},
                                                      sessions=[SimpleNamespace(day=NEXT, start=NIGHT)]),
                               costs=SimpleNamespace(rows={FIRST: {"fee": "1"}}, margin_at_settlement={FIRST: {}},
                                                     minimum_market_bounds=None, opening_budget=None))

    old, new = leg(0, "FU2603", FIRST), leg(1, "FU2604", NEXT)
    rank1 = [{"trading_day": FIRST.isoformat(), "contract": old.contract},
             {"trading_day": NEXT.isoformat(), "contract": new.contract}]
    run = SimpleNamespace(legs=[old, new], rank1=rank1, days={FIRST: old, NEXT: new}, execution_days=(FIRST, NEXT))
    source = {"checkpoint": {"version": TIMELINE_VERSION, "through": FIRST.isoformat(), "settled_at": SETTLEMENT,
                             "prefix": input_prefix([old], rank1[:1], FIRST), "active": 0},
              "result": {"equity": [{"trading_day": FIRST.isoformat()}],
                         "report": {"native_settlements": [{"at": SETTLEMENT, "trading_day": FIRST.isoformat()}]}}}
    assert verify(run, source) == (FIRST, NEXT)
    new.packet.prefix_by_day[FIRST] = "new contract warmup was not part of the source"
    assert verify(run, source) == (FIRST, NEXT)
    old.packet.prefix_by_day[FIRST] = "corrected old minute"
    with pytest.raises(BacktestError, match="BACKTEST_INCREMENTAL_PREFIX_CHANGED"):
        verify(run, source)


@pytest.mark.parametrize("mode", ("newow_trend", "newow_main_rise", "newow_dual_fusion", "newow_oscillation"))
def test_timeline_strategy_state_can_be_archived_for_every_mode(mode):
    state = strategy_for(mode).seed()
    assert decode_strategy_state(encode_strategy_state(state)) == state


def test_history_dispatch_reuses_an_earlier_checkpoint_after_input_revision_and_retry():
    dispatch = run_path(str(Path(__file__).resolve().parents[4] / "scripts/backtest_history.py"))["dispatch"]
    selection = {"product": "rb", "strategy_id": "newow_trend", "signal_frequency": "5m",
                 "start": "2026-12-01", "end": "2026-12-04"}
    prefixes = [
        {"run_id": run, "can_extend": True, "config": {"end": end}, "created_at": end,
         "snapshot": {"continuation_policy": TIMELINE_VERSION},
         "submission_identity": {"selection_proof": {"selection": {**selection, "end": end}}}}
        for run, end in [("revised", "2026-12-03"), ("stable", "2026-12-02")]
    ]
    attempted = []

    def request(path, body=None):
        if path.startswith("/runs?"):
            return {"items": prefixes, "total": 2}
        if path == "/preflight":
            return {"status": "READY", "preflight_id": "b" * 64}
        if path.endswith("/extend"):
            attempted.append((path, body))
            run = "changed" if "revised" in path else "interrupted" if len(attempted) == 2 else "recovered"
            return {"run_id": run}
        if path == "/runs/changed":
            return {"run_id": "changed", "status": "FAILED", "diagnostic": "BACKTEST_INCREMENTAL_PREFIX_CHANGED"}
        if path == "/runs/interrupted":
            return {"run_id": "interrupted", "status": "FAILED", "diagnostic": "BACKTEST_INTERRUPTED_BEFORE_PUBLICATION"}
        if path == "/runs/recovered":
            return {"run_id": "recovered", "status": "SUCCEEDED", "source_run_id": "stable",
                    "result_digest": "d" * 64, "incremental": {"through": "2026-12-02"}}
        if path == "/runs/recovered/report":
            return {"evaluation_trading_days": ["2026-12-04"]}
        if path == "/runs/recovered/settlements/2026-12-04":
            return {"trading_day": "2026-12-04"}
        pytest.fail(path)

    result = dispatch(request, selection)
    assert result["run_id"] == "recovered" and result["source_run_id"] == "stable"
    assert result["rejected_prefixes"] == [{"run_id": "revised", "code": "BACKTEST_INCREMENTAL_PREFIX_CHANGED"}]
    assert len({body["request_key"] for _, body in attempted}) == 3
    assert all(body["preflight_id"] == "b" * 64 for _, body in attempted)

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import statistics_research as api
from app.backtest_center.contracts import RunConfig
from app.backtest_center.store import RunStore
from app.research_center.advanced import create_request, run_binding, search_input, verified_search_owner
from app.research_center.inputs import ResearchError


def test_plan_validates_every_native_fold_before_publication():
    config = RunConfig.model_validate({"product": "fu", "contract": "FU2603", "warmup_start": "2025-12-22",
                                       "start": "2026-01-06", "end": "2026-01-23"})
    fold = {
        "train_warmup_start": date(2020, 1, 1), "train_start": date(2026, 1, 6),
        "train_end": date(2026, 1, 14), "test_warmup_start": date(2025, 12, 22),
        "test_start": date(2026, 1, 15), "test_end": date(2026, 1, 23),
    }
    with pytest.raises(ValidationError, match="BACKTEST_WINDOW_TOO_LARGE"):
        create_request(config, [0, 1], [fold], "statistics-v02:test")
    experiment = create_request(config, [0, 1], [{**fold, "train_warmup_start": date(2025, 12, 22)}],
                                "statistics-v02:test")
    assert experiment.kind == "oos"
    assert experiment.configs[0].parameters == {}
    assert int(experiment.configs[1].parameters["execution_delay_minutes"]) == 1


def test_search_source_digest_binds_owner_configuration_and_verified_snapshot():
    publication = {"run_id": "a", "result_digest": "a" * 64,
                   "config": {"slippage_ticks": 0}, "snapshot": {"data_revision": "old"}}
    owner = Path("/tmp/backtests.sqlite3")
    original = run_binding(owner, publication)
    assert run_binding(owner, {**publication, "config": {"slippage_ticks": 1}}) != original
    assert run_binding(owner, {**publication, "snapshot": {"data_revision": "new"}}) != original
    assert run_binding(owner.with_name("other.sqlite3"), publication) != original



def test_search_rejects_cross_main_checkpoint_at_discovery_and_saved_submission(tmp_path, monkeypatch):
    owner = tmp_path.resolve() / "backtests.sqlite3"
    owner.touch()
    base = RunConfig.model_validate({
        "product": "fu", "contract": "FU2603", "warmup_start": "2025-12-22",
        "start": "2026-01-06", "end": "2026-01-23",
    })
    snapshot = {
        "engine": {"name": "rqalpha-plus"}, "rollover_policy": "verified-rollover",
        "contract_segments": [{"contract": "FU2603"}, {"contract": "FU2605"}],
    }
    native = {"run_id": "base", "config": base.model_dump(mode="json"),
              "snapshot": snapshot, "result_digest": "a" * 64}
    reader = SimpleNamespace(research_publication=lambda _run_id: native)
    monkeypatch.setattr(RunStore, "open_reader", lambda _path: reader)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(backtest_store=SimpleNamespace(path=owner))))
    config = api.Search.model_validate({
        "kind": "search", "base_run_id": "base", "choices": [0, 1], "budget": 2,
        "folds": [{"train_warmup_start": "2025-12-22", "train_start": "2026-01-06",
                   "train_end": "2026-01-14", "test_warmup_start": "2025-12-22",
                   "test_start": "2026-01-15", "test_end": "2026-01-23"}],
    })
    with pytest.raises(ResearchError, match="RESEARCH_SEARCH_RUN_INELIGIBLE"):
        search_input(request, config)

    result = {"source": {"kind": "search", "run_id": "base", "run_binding": run_binding(owner, native)}}
    task_id = uuid4()
    monkeypatch.setattr(api.Store, "get", lambda _store, _task_id: {
        "id": task_id, "status": "SUCCEEDED", "result": result,
    })
    assert verified_search_owner(request, result) == (owner, reader)
    with pytest.raises(HTTPException) as caught:
        api.submit_experiment(task_id, None, request)
    assert caught.value.status_code == 409
    assert caught.value.detail == {"code": "RESEARCH_SEARCH_RUN_INELIGIBLE"}

    # A checkpoint-capable Run with only its first physical contract is still eligible.
    snapshot["contract_segments"] = snapshot["contract_segments"][:1]
    assert search_input(request, config)["base_config"]["contract"] == "FU2603"

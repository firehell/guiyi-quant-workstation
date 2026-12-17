from types import SimpleNamespace
from pathlib import Path

import pytest

from app.backtest_center import luyao_space_review as review
from app.backtest_center.codec import digest, encode
from app.backtest_center.errors import BacktestError
from app.backtest_center.store import RunStore


def test_bound_case_set_and_immutable_readback(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "runs.sqlite3")
    from app.backtest_center.contracts import RunConfig
    legacy = RunConfig(strategy_id="luyao_mechanical", product="jm", contract="JM2505",
                       start="2025-01-02", end="2025-01-02", warmup_start="2024-12-18",
                       signal_frequency="30m", slippage_ticks=1)
    run_id = store.submit("fixture", dict(legacy.model_dump(), strategy_id="newow_trend"))["run_id"]
    with store.connection(write=True) as db:
        db.execute("UPDATE bt_runs SET config=? WHERE run_id=?", (legacy.model_dump_json(), run_id))
    store.claim()
    store.admit(run_id, {"data_revision": "a" * 64})
    publication = dict(summary={}, bars=[], equity=[], trades=[], markers=[], report={
        "attempts": [{"signal_id": "first", "role": "STRATEGY_OPEN", "reason": "INSUFFICIENT_REWARD_SPACE"}]
    })
    store.publish(run_id, publication)
    body = dict(source_run_id=run_id, source_result_digest=digest(publication), cases=[])
    monkeypatch.setattr(review.Settings, "local", lambda: review.Settings(
        store.path, Path(__file__).resolve(), tmp_path))
    monkeypatch.setattr(review.subprocess, "run", lambda *a, **kw: SimpleNamespace(
        returncode=0, stdout=encode(body)))
    with pytest.raises(BacktestError, match="CASE_MISMATCH"):
        review.run_review(store, run_id)
    with pytest.raises(BacktestError, match="NOT_FOUND"):
        review.read_review(store, run_id)
    body["cases"].append({"signal_id": "first"})
    result = review.run_review(store, run_id)
    assert result["review_digest"] == digest(body)
    monkeypatch.setattr(review.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected recompute"))
    assert review.run_review(store, run_id) == result
    assert store.research_publication(run_id)["result_digest"] == digest(publication)
    with store.connection(write=True) as db:
        db.execute("UPDATE bt_luyao_space_review SET payload='{}' WHERE run_id=?", (run_id,))
    with pytest.raises(BacktestError, match="DIGEST_MISMATCH"):
        review.read_review(store, run_id)

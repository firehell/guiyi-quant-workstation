from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from app.reference_trading.contracts import manifest_sha256
from app.reference_trading.fusion_recovery import (
    WeeklySourceActions,
    verify_weekly_source_window,
)


@dataclass
class Row:
    physical_contract: str
    owner_segment_id: str
    fingerprint: str
    eligible: bool = False
    strategy_input: bool = True
    calculation_segment_id: str = "s"
    bar_end: int = 1


@dataclass
class Request:
    identity: object
    since: date


@pytest.mark.parametrize(
    "change",
    ("none", "older_input", "eligibility", "fingerprint", "source_digest", "cutoff"),
)
def test_wider_week_requires_full_owner_history_and_same_source_binding(
    monkeypatch, change
):
    stream = SimpleNamespace(frequency="1w")
    target = Request(stream, date(2026, 11, 2))
    rows = [Row("SC2701", "owner", "a"), Row("SC2701", "owner", "b", True, bar_end=2)]
    earlier = Row("SC2601", "old", "c")
    since = date(2023, 1, 1)
    bound = {
        "product": "sc",
        "frequency": "1w",
        "since": str(target.since),
        "through": "2026-11-27",
        "as_of": "2026-11-27T07:00:00+00:00",
    }
    saved = dict(bound, since=str(since))

    def integrity(scope):
        return {"request": scope, "evidence_sha256": "a" * 64}

    narrow = {"query_since": str(target.since)}
    wide = {"query_since": str(since)}
    models = []

    def read(req):
        wider = req.since == since
        source_rows = [earlier, *rows] if wider else list(rows)
        if wider:
            if change == "older_input":
                source_rows.insert(1, replace(rows[0], fingerprint="prior", bar_end=0))
            elif change == "eligibility":
                source_rows[1] = replace(rows[0], eligible=True)
            elif change == "fingerprint":
                source_rows[1] = replace(rows[0], fingerprint="changed")
        snapshot = SimpleNamespace(
            stream=stream,
            bars=source_rows,
            dependency_manifest=wide if wider else narrow,
            source_integrity=integrity(saved if wider else bound),
            source_token="invalid"
            if wider and change == "source_digest"
            else manifest_sha256(wide if wider else narrow),
            completed_through=datetime(2026, 11, 27, 7, tzinfo=UTC)
            if not wider or change != "cutoff"
            else None,
            close=lambda: models.append(req.since),
        )
        return snapshot

    monkeypatch.setattr(
        "app.reference_trading.service._seed_checkpoint", lambda stream: (None, None)
    )
    monkeypatch.setattr(
        "app.reference_trading.service._advance_batch",
        lambda *_: (None, (), (), "schema"),
    )
    args = (
        read,
        target,
        stream,
        wide,
        {"source_integrity": integrity(saved), "request": saved},
        narrow,
        integrity(bound),
    )
    if change == "none":
        fresh, actions = verify_weekly_source_window(*args)
        assert fresh == wide
        assert actions.owners == {("SC2701", "owner")}
        assert actions.pending == {}
    else:
        with pytest.raises(ValueError, match="SOURCE_SNAPSHOT_CONFLICT"):
            verify_weekly_source_window(*args)
    assert models == [since, target.since]


def test_wider_week_verifies_saved_action_wire_sequence_and_owner():
    key = (1, "SC2701", "owner", "s")
    action = SimpleNamespace(
        bar_end=1,
        physical_contract="SC2701",
        segment_id="owner",
        calculation_segment_id="s",
    )
    proof = WeeklySourceActions(
        {("SC2701", "owner")}, {key: [{"sequence": 0}, {"sequence": 1}]}
    )
    assert not proof.consume(
        SimpleNamespace(physical_contract="SC2601", segment_id="old"), {}
    )
    assert proof.consume(action, {"sequence": 0})
    assert proof.consume(action, {"sequence": 1})
    with pytest.raises(ValueError, match="SOURCE_SNAPSHOT_CONFLICT"):
        proof.consume(action, {"sequence": 2})
    with pytest.raises(ValueError, match="SOURCE_SNAPSHOT_CONFLICT"):
        WeeklySourceActions(proof.owners, {key: [{"sequence": 1}]}).consume(
            action, {"sequence": 0}
        )


@pytest.mark.parametrize("wrong_prior", (False, True))
def test_preplan_recovery_excludes_other_streams_and_plan_bearing_failures(
    tmp_path, wrong_prior
):
    from app.reference_trading.refresh_recovery import recover_blocked_planning
    from tests.reference_trading.test_refresh_planning_failure_recovery import (
        prepared,
        END,
    )

    runner, item, *_ = prepared(tmp_path)
    state = runner.state.read()
    prior = {"status": "blocked", "reason": "REFERENCE_FUSION_SOURCE_NOT_READY"}
    if wrong_prior:
        prior["plan"] = {"unexpected": True}
    state["routes"][item.identity.stream_id] = prior
    runner.state.write(state)
    original = runner.state.path.read_bytes()
    with pytest.raises(ValueError, match="NOT_ELIGIBLE"):
        recover_blocked_planning(runner, item.identity.stream_id, now=END)
    assert runner.state.path.read_bytes() == original


def test_weekly_publication_drift_before_install_keeps_original_control(
    tmp_path, monkeypatch
):
    from contextlib import nullcontext
    from app.reference_trading import advance_recovery, refresh_recovery
    from app.reference_trading.historical_refresh import (
        canonical_newow_history_identity,
    )
    from tests.reference_trading.test_refresh_planning_failure_recovery import (
        prepared,
        END,
    )

    runner, original, _, _, _ = prepared(tmp_path)
    route = replace(
        original, identity=canonical_newow_history_identity("si", "dual_fusion", "1w")
    )
    runner._routes = lambda: (route,)
    key = route.identity.stream_id
    state = runner.state.read()
    state["routes"][key] = {
        "status": "blocked",
        "reason": "REFERENCE_FUSION_SOURCE_NOT_READY",
    }
    runner.state.write(state)
    original_bytes = runner.state.path.read_bytes()
    with pytest.raises(ValueError, match="NOT_ELIGIBLE"):
        refresh_recovery.recover_blocked_planning(runner, key, now=END)
    calls = []

    def verify(product):
        calls.append(product)
        if len(calls) == 2:
            raise ValueError("MARKET_ARCHIVE_SOURCE_CHANGED")

    runner._verify_publication = verify
    monkeypatch.setattr(
        refresh_recovery,
        "_planning_failure_readback",
        lambda *_: {"snapshot": "stable"},
    )
    monkeypatch.setattr(
        refresh_recovery, "_verified_plan_input", lambda *_: nullcontext()
    )
    monkeypatch.setattr(
        advance_recovery, "_readback_transaction", lambda *_: nullcontext()
    )
    monkeypatch.setattr(
        advance_recovery, "_readback", lambda *_, **__: {"proof": "stable"}
    )
    with pytest.raises(ValueError, match="MARKET_ARCHIVE_SOURCE_CHANGED"):
        refresh_recovery.recover_blocked_planning(runner, key, now=END, apply=True)
    assert calls == ["si", "si"]
    assert runner.state.path.read_bytes() == original_bytes
    assert not list(tmp_path.glob("*.recovery-*.json"))

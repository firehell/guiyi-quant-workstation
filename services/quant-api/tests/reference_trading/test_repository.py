from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from guiyi_quant.newow.product_adapters import seed_replay_state
from guiyi_quant.reference_trading import (
    ActionKind,
    CompletedReferenceBar,
    ReferenceAction,
    ReferenceState,
    ReferenceTransition,
    StreamIdentity,
    reduce_reference,
)
from guiyi_quant.reference_trading.adapters import AdapterCheckpoint

from app.db.base import Base
from app.reference_trading.contracts import PreparedBatch, SeedChunk, SourceAction
from app.reference_trading.repository import ReferenceRepository, RepositoryConflict


AT = datetime(2026, 9, 19, 7, tzinfo=UTC)


def _stream() -> StreamIdentity:
    return StreamIdentity(
        strategy_code="newow-trend", formula_versions=("v1",), profile_id="default",
        reference_model_version="reference-v2", futures_adaptation_version="futures-v1",
        product="RB", frequency="1d", series_kind="actual_dominant",
        recording_mode="historical_replay", observation_policy_version=None,
    )


def _digest(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _seed_repository(*, fault=None, sqlite_path=None, dependency_manifest=None):
    engine = create_engine(
        f"sqlite+pysqlite:///{sqlite_path}" if sqlite_path is not None
        else "sqlite+pysqlite:///:memory:"
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    repository = ReferenceRepository(factory, fault_injector=fault)
    stream = _stream()
    stored = repository.ensure_stream(stream)
    manifest = dependency_manifest or {"dataset_revision": "fixture-v1"}
    revision = repository.create_revision(stream.stream_id, stored.row_version, _digest(manifest))
    checkpoint = AdapterCheckpoint(
        seed_replay_state(), stream=stream, reference_state=ReferenceState.flat(stream),
    )
    root = sha256(b"seed").hexdigest()
    repository.stage_seed_chunk(revision, SeedChunk("seed", 0, 1, root, "seed"))
    token = repository.seal_seed(
        revision, manifest, checkpoint, "newow_product_replay_v1"
    )
    return repository, factory, stream, revision, manifest, token


def _open_batch(stream, revision, manifest, token, *, batch_key="bar-1", evidence=None):
    action = ReferenceAction(
        stream=stream, source_action_id="build-1", physical_contract="RB2610",
        owner_segment_id="owner-1", calculation_segment_id="calc-1",
        bar_end=AT, trading_day=date(2026, 9, 19), sequence=0,
        kind=ActionKind.OPEN_LONG, reference_price=Decimal("3500.123456789"),
    )
    transition = reduce_reference(
        ReferenceState.flat(stream), actions=(action,),
        completed_bar=CompletedReferenceBar(
            "RB2610", "owner-1", "calc-1", AT, date(2026, 9, 19),
            Decimal("3501.123456789"),
        ),
    )
    checkpoint = AdapterCheckpoint(
        seed_replay_state(), AT, "fingerprint-1", "RB2610", "owner-1", "calc-1",
        stream, transition.state,
    )
    return PreparedBatch(
        stream_id=stream.stream_id,
        revision_id=revision,
        batch_key=batch_key,
        expected=token,
        dependency_manifest=manifest,
        source_actions=(SourceAction(action),),
        transitions=(transition,),
        checkpoint=checkpoint,
        strategy_schema="newow_product_replay_v1",
        source_evidence=evidence or {"bar": "fixture-1"},
    )


def test_commit_batch_is_atomic_durable_and_idempotent_before_cas() -> None:
    repository, _factory, stream, revision, manifest, token = _seed_repository()
    prepared = _open_batch(stream, revision, manifest, token)

    committed = repository.commit_batch(token, prepared)
    assert committed.outcome == "committed"
    assert committed.seq == 2
    assert repository.commit_batch(token, prepared).outcome == "noop"
    assert repository.read_batch(stream.stream_id, revision, "bar-1") == committed
    loaded, checkpoint = repository.load_checkpoint(stream.stream_id, revision)
    assert loaded.seq == 2
    assert checkpoint.reference_state == prepared.checkpoint.reference_state


def test_source_reverification_is_ordered_cas_diagnostic_without_reference_advance() -> None:
    from sqlalchemy import select
    from app.reference_trading.models import ReferenceBatch, ReferenceStream
    from app.reference_trading.page_material_query import latest_input_integrity
    from app.reference_trading.page_material_storage import input_integrity_binding

    manifest = {"query_since": "2026-09-01", "dataset_revision": "fixture-v1"}
    repository, factory, stream, revision, manifest, seed = _seed_repository(
        dependency_manifest=manifest,
    )
    repository.commit_batch(seed, _open_batch(stream, revision, manifest, seed))
    current, _ = repository.load_checkpoint(stream.stream_id, revision)
    repository.publish_revision(stream.stream_id, revision, current.row_version, _digest(manifest))
    request = SimpleNamespace(identity=stream, since=date(2026, 9, 1),
                              through=date(2026, 9, 19), as_of=AT)

    def record(source_hash, token):
        source_request = {"product": "rb", "frequency": "1d", "since": "2026-09-01",
                          "through": "2026-09-19", "as_of": AT.isoformat()}
        source = {"schema": "reference_mds_source_integrity_v1",
                  "source_schema": "newow_completed_source_evidence_v1",
                  "request": source_request, "evidence_sha256": source_hash}
        result = input_integrity_binding(SimpleNamespace(
            source_integrity=source, source_token=_digest(manifest),
        ), request, stream_id=stream.stream_id, revision_id=revision,
            seq=token.seq, manifest_sha256=_digest(manifest))
        key = "source-verify:" + sha256((
            result["binding_sha256"] + str(token.row_version)
        ).encode()).hexdigest()
        return key, result

    first = repository.load_checkpoint(stream.stream_id, revision)[0]
    key1, h1 = record("a" * 64, first)
    repository.record_diagnostic(stream.stream_id, revision, key1,
        {"input_integrity_v1": h1}, "CANONICAL_INPUTS_REVERIFIED", expected_checkpoint=first)
    repository.record_diagnostic(stream.stream_id, revision, key1,
        {"input_integrity_v1": h1}, "CANONICAL_INPUTS_REVERIFIED", expected_checkpoint=first)
    from app.reference_trading.snapshot_observations import observed_snapshots
    build_at = datetime.now(UTC)
    previous = observed_snapshots(factory, stream.stream_id, build_at, build_at)
    assert [(row["revision_id"], row["seq"]) for row in previous] == [(revision, first.seq)]
    from sqlalchemy import update
    from app.reference_trading.snapshot_observations import record_observation
    record_observation(factory, {"stream_id": stream.stream_id, "revision_id": revision, "seq": first.seq})
    with factory.begin() as session:
        session.execute(update(ReferenceBatch).where(ReferenceBatch.batch_key.like("published-history:%"))
                        .values(processed_at=previous[0]["observed_at"]))
    assert observed_snapshots(factory, stream.stream_id, build_at, build_at) == previous
    second = repository.load_checkpoint(stream.stream_id, revision)[0]
    assert second.seq == first.seq and second.state_hash == first.state_hash
    assert second.row_version == first.row_version + 1
    with pytest.raises(RepositoryConflict, match="STALE_CHECKPOINT"):
        key2, h2 = record("b" * 64, first)
        repository.record_diagnostic(stream.stream_id, revision, key2,
            {"input_integrity_v1": h2}, "CANONICAL_INPUTS_REVERIFIED", expected_checkpoint=first)
    key2, h2 = record("b" * 64, second)
    repository.record_diagnostic(stream.stream_id, revision, key2,
        {"input_integrity_v1": h2}, "CANONICAL_INPUTS_REVERIFIED", expected_checkpoint=second)
    third = repository.load_checkpoint(stream.stream_id, revision)[0]
    key3, h1_again = record("a" * 64, third)
    repository.record_diagnostic(stream.stream_id, revision, key3,
        {"input_integrity_v1": h1_again}, "CANONICAL_INPUTS_REVERIFIED", expected_checkpoint=third)
    with factory() as session:
        batch = session.scalar(select(ReferenceBatch).where(
            ReferenceBatch.stream_id == stream.stream_id,
            ReferenceBatch.revision_id == revision,
            ReferenceBatch.seq == first.seq,
        ))
        assert latest_input_integrity(session, batch) == h1_again
        diagnostics = session.scalars(select(ReferenceBatch).where(
            ReferenceBatch.kind == "diagnostic",
            ReferenceBatch.stream_id == stream.stream_id,
        )).all()
        assert len(diagnostics) == 4
        assert {row.expected_seq for row in diagnostics} == {first.seq}
        assert all(row.seq is None for row in diagnostics)
        assert session.get(ReferenceStream, stream.stream_id).latest_seq == first.seq


def test_same_batch_identity_with_changed_payload_conflicts() -> None:
    repository, _factory, stream, revision, manifest, token = _seed_repository()
    repository.commit_batch(token, _open_batch(stream, revision, manifest, token))

    with pytest.raises(RepositoryConflict, match="BATCH_CONTENT_CONFLICT"):
        repository.commit_batch(
            token,
            _open_batch(
                stream, revision, manifest, token,
                evidence={"bar": "same-identity-different-content"},
            ),
        )


def test_same_batch_identity_cannot_hide_changed_source_fact() -> None:
    repository, _factory, stream, revision, manifest, token = _seed_repository()
    prepared = _open_batch(stream, revision, manifest, token)
    repository.commit_batch(token, prepared)
    changed_action = replace(
        prepared.source_actions[0].action, physical_contract="RB2611",
    )
    changed = replace(
        prepared,
        source_actions=(replace(prepared.source_actions[0], action=changed_action),),
    )

    with pytest.raises(RepositoryConflict, match="BATCH_CONTENT_CONFLICT"):
        repository.commit_batch(token, changed)


def test_different_batch_with_stale_expected_fails_without_implicit_retry() -> None:
    repository, _factory, stream, revision, manifest, token = _seed_repository()
    repository.commit_batch(token, _open_batch(stream, revision, manifest, token))

    with pytest.raises(RepositoryConflict, match="STALE_CHECKPOINT"):
        repository.commit_batch(
            token, _open_batch(stream, revision, manifest, token, batch_key="bar-2")
        )
    assert repository.read_batch(stream.stream_id, revision, "bar-2") is None


def test_fault_after_actions_rolls_back_batch_actions_and_checkpoint() -> None:
    def fault(stage: str) -> None:
        if stage == "after_actions":
            raise RuntimeError("injected")

    repository, _factory, stream, revision, manifest, token = _seed_repository(fault=fault)
    with pytest.raises(RuntimeError, match="injected"):
        repository.commit_batch(token, _open_batch(stream, revision, manifest, token))

    assert repository.read_batch(stream.stream_id, revision, "bar-1") is None
    loaded, checkpoint = repository.load_checkpoint(stream.stream_id, revision)
    assert loaded == token
    assert checkpoint.reference_state.open_trade is None


def test_no_signal_sealed_batch_advances_checkpoint_without_inventing_actions() -> None:
    repository, _factory, stream, revision, manifest, token = _seed_repository()
    transition = reduce_reference(
        ReferenceState.flat(stream),
        completed_bar=CompletedReferenceBar(
            "RB2610", "owner-1", "calc-1", AT, date(2026, 9, 19), Decimal("3500"),
        ),
    )
    prepared = PreparedBatch(
        stream.stream_id, revision, "sealed-no-signal", token, manifest, (),
        (transition,),
        AdapterCheckpoint(
            seed_replay_state(), AT, "fingerprint-no-signal", "RB2610", "owner-1",
            "calc-1", stream, transition.state,
        ),
        "newow_product_replay_v1", {"bar": "no-signal"},
    )

    committed = repository.commit_batch(token, prepared)
    loaded, checkpoint = repository.load_checkpoint(stream.stream_id, revision)

    assert committed.seq == 2
    assert loaded.seq == 2
    assert checkpoint.reference_state.computed_through == AT
    assert checkpoint.reference_state.open_trade is None


def test_same_bar_unsealed_action_then_seal_is_two_legal_atomic_batches() -> None:
    repository, _factory, stream, revision, manifest, token = _seed_repository()
    action = ReferenceAction(
        stream=stream, source_action_id="build-unsealed", physical_contract="RB2610",
        owner_segment_id="owner-1", calculation_segment_id="calc-1",
        bar_end=AT, trading_day=date(2026, 9, 19), sequence=0,
        kind=ActionKind.OPEN_LONG, reference_price=Decimal("3500"),
    )
    unsealed = reduce_reference(ReferenceState.flat(stream), actions=(action,))
    first = PreparedBatch(
        stream.stream_id, revision, "unsealed-action", token, manifest,
        (SourceAction(action),), (unsealed,),
        AdapterCheckpoint(
            seed_replay_state(), None, None, "RB2610", "owner-1", "calc-1",
            stream, unsealed.state,
        ),
        "newow_product_replay_v1", {"bar": "unsealed"},
    )
    repository.commit_batch(token, first)
    next_token, restored = repository.load_checkpoint(stream.stream_id, revision)
    sealed = reduce_reference(
        restored.reference_state,
        completed_bar=CompletedReferenceBar(
            "RB2610", "owner-1", "calc-1", AT, date(2026, 9, 19), Decimal("3501"),
        ),
    )
    second = PreparedBatch(
        stream.stream_id, revision, "seal-same-bar", next_token, manifest, (),
        (sealed,),
        AdapterCheckpoint(
            seed_replay_state(), AT, "fingerprint-sealed", "RB2610", "owner-1",
            "calc-1", stream, sealed.state,
        ),
        "newow_product_replay_v1", {"bar": "sealed"},
    )

    result = repository.commit_batch(next_token, second)
    final_token, checkpoint = repository.load_checkpoint(stream.stream_id, revision)

    assert result.seq == 3
    assert final_token.seq == 3
    assert checkpoint.reference_state.computed_through == AT
    assert checkpoint.reference_state.open_trade is not None


def test_checkpoint_cannot_diverge_from_the_durable_open_projection() -> None:
    repository, _factory, stream, revision, manifest, seed = _seed_repository()
    repository.commit_batch(seed, _open_batch(stream, revision, manifest, seed))
    token, loaded = repository.load_checkpoint(stream.stream_id, revision)
    assert loaded.reference_state is not None
    divergent_state = replace(loaded.reference_state, open_trade=None)
    divergent = ReferenceTransition(
        state=divergent_state, changed_trades=(), marks=(), diagnostics=(),
    )
    prepared = PreparedBatch(
        stream.stream_id, revision, "divergent-flat", token, manifest, (),
        (divergent,),
        AdapterCheckpoint(
            seed_replay_state(), AT, "divergent", "RB2610", "owner-1", "calc-1",
            stream, divergent_state,
        ),
        "newow_product_replay_v1", {"bar": "divergent"},
    )

    with pytest.raises(RepositoryConflict, match="CHECKPOINT_OPEN_DIVERGENCE"):
        repository.commit_batch(token, prepared)

    restored_token, restored = repository.load_checkpoint(stream.stream_id, revision)
    assert restored_token == token
    assert restored.reference_state is not None
    assert restored.reference_state.open_trade is not None


def test_checkpoint_watermark_cannot_move_backwards() -> None:
    repository, _factory, stream, revision, manifest, seed = _seed_repository()
    repository.commit_batch(seed, _open_batch(stream, revision, manifest, seed))
    token, _ = repository.load_checkpoint(stream.stream_id, revision)
    earlier = AT.replace(day=18)
    regressed = reduce_reference(
        ReferenceState.flat(stream),
        completed_bar=CompletedReferenceBar(
            "RB2610", "owner-1", "calc-1", earlier, date(2026, 9, 18), Decimal("3490"),
        ),
    )
    prepared = PreparedBatch(
        stream.stream_id, revision, "regressed", token, manifest, (), (regressed,),
        AdapterCheckpoint(
            seed_replay_state(), earlier, "regressed", "RB2610", "owner-1", "calc-1",
            stream, regressed.state,
        ),
        "newow_product_replay_v1", {"bar": "regressed"},
    )

    with pytest.raises(RepositoryConflict, match="CHECKPOINT_WATERMARK_REGRESSION"):
        repository.commit_batch(token, prepared)


def test_checkpoint_read_does_not_load_historical_manifest_or_page_material():
    from sqlalchemy import event
    repository, factory, stream, revision, _manifest, expected = _seed_repository()
    engine = factory.kw["bind"]
    selects = []
    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().upper().startswith("SELECT") and "reference_batches" in statement:
            selects.append(statement.lower().split(" from ")[0])
    event.listen(engine, "before_cursor_execute", capture)
    try:
        token, checkpoint = repository.load_checkpoint(stream.stream_id, revision)
        assert token == expected
        assert checkpoint.stream == stream
        assert selects
        assert all("dependency_manifest" not in statement and "source_evidence" not in statement
                   for statement in selects)
        state = repository.read_state(stream.stream_id, revision)
        selects.clear()
        receipt = repository.read_batch(stream.stream_id, revision, state.checkpoint_batch_key)
        assert receipt.seq == token.seq
        assert receipt.checkpoint_hash == token.state_hash
        assert selects
        assert all("dependency_manifest" not in statement and "source_evidence" not in statement
                   for statement in selects)
    finally:
        event.remove(engine, "before_cursor_execute", capture)

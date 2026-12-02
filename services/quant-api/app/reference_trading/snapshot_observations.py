"""Point-in-time historical snapshot identities witnessed by the native Reference archive."""
from datetime import UTC

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from app.db.readonly import readonly_transaction
from .models import ReferenceBatch
from .query import QueryConflict
from .repository import ReferenceRepository, RepositoryConflict


def record_observation(factory, reference):
    sequence = reference["seq"]
    try:
        ReferenceRepository(factory).record_diagnostic(
            reference["stream_id"], reference["revision_id"], f"published-history:{sequence}",
            {"seq": sequence}, "PUBLISHED_HISTORY_SNAPSHOT_OBSERVED",
        )
    except RepositoryConflict as exc:
        # The reader raced a publisher. This attempt cannot witness the selected identity.
        if str(exc) != "STALE_CHECKPOINT":
            raise


def observed_snapshots(factory, stream_id, first, last):
    # Both diagnostic types are recorded under the stream lock after checking the published pointer.
    obs, batch = aliased(ReferenceBatch), aliased(ReferenceBatch)
    criteria = (obs.stream_id == stream_id, obs.kind == "diagnostic", obs.outcome == "diagnostic",
        or_(and_(obs.batch_key.like("source-verify:%"), obs.diagnostics[0].as_string() == "CANONICAL_INPUTS_REVERIFIED"),
            and_(obs.batch_key.like("published-history:%"), obs.diagnostics[0].as_string() == "PUBLISHED_HISTORY_SNAPSHOT_OBSERVED")))
    prior = select(func.max(obs.processed_at)).where(*criteria, obs.processed_at < first).correlate(None).scalar_subquery()
    with factory() as session, readonly_transaction(session, timeout_seconds=15):
        rows = session.execute(select(obs.stream_id, obs.revision_id, obs.expected_seq.label("seq"),
            obs.processed_at.label("observed_at"), batch.computed_through.label("cutoff")).join(batch, and_(
                obs.stream_id == batch.stream_id, obs.revision_id == batch.revision_id, obs.expected_seq == batch.seq,
                batch.kind == "calculation", batch.outcome == "committed")).where(*criteria,
                or_(obs.processed_at == prior, obs.processed_at >= first), obs.processed_at < last)
            .distinct().order_by(obs.processed_at).limit(4097)).mappings().all()
    if len(rows) > 4096:
        raise QueryConflict("PRESENTATION_BUDGET_EXCEEDED")
    return [{**r, "cutoff": aware(r["cutoff"]), "observed_at": aware(r["observed_at"])} for r in rows]


def aware(value):
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)

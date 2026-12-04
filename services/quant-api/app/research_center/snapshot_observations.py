"""Point-in-time historical snapshot identities witnessed by the native Reference archive."""
from datetime import UTC

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from app.db.readonly import readonly_transaction
from app.reference_trading.models import ReferenceBatch
from app.reference_trading.query import HistoricalReferenceQuery, POLICY_VERSION, QueryConflict, _encode


def observed_snapshots(factory, stream_id, first, last):
    # Accept only retained observations that witnessed a committed archive calculation.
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

def observed_snapshot_token(factory, observation, through):
    """Build the native presentation token for an already witnessed revision."""
    stream_id, revision_id, seq = (observation[key] for key in ("stream_id", "revision_id", "seq"))
    with factory() as session, readonly_transaction(session, timeout_seconds=15):
        dependency = HistoricalReferenceQuery._manifest_digest(session, stream_id, revision_id, seq)
    window_end = through.isoformat()
    return _encode({
        "kind": "snapshot", "stream": stream_id, "revision": revision_id, "seq": seq,
        "since": window_end, "through": window_end, "cutoff": observation["cutoff"].isoformat(),
        "policy": POLICY_VERSION, "dependency": dependency,
    })

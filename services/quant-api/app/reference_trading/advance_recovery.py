"""Reattach a cancelled historical advance to its verified, unconsumed input tail."""

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from hashlib import sha256
from itertools import islice
import json

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.db.readonly import readonly_transaction
from app.reference_trading.contracts import CheckpointToken, manifest_sha256, prove_dependency_append
from app.reference_trading.fingerprint_proof import fingerprint_sequence
from app.reference_trading.historical_refresh import _history_route_supported
from app.reference_trading.manifest_storage import resolve_manifest
from app.reference_trading.models import ReferenceBatch, ReferenceRevision, ReferenceStream
from app.reference_trading.planning import plan_from_dict
from app.reference_trading.refresh_recovery import _archive_recovery, _verified_plan_input
from app.reference_trading.repository import RepositoryConflict, _aware, _checkpoint_hash, _identity_from_row
from guiyi_quant.reference_trading.strategy_checkpoint import adapter_checkpoint_from_json


def _require(condition, reason='REFRESH_RECOVERY_READBACK_REQUIRED'):
    if not condition:
        raise ValueError(reason)


@contextmanager
def _readback_transaction(session, apply):
    if not apply:
        with readonly_transaction(session, timeout_seconds=120):
            yield
        return
    # Every native calculation writer takes the stream row first. Hold it
    # until the control-file replacement and fsync finish. There is no DB write.
    dialect = session.get_bind().dialect.name
    if dialect == 'postgresql':
        session.execute(text("SET LOCAL lock_timeout = '5s'"))
        session.execute(text("SET LOCAL statement_timeout = '120s'"))
    elif dialect == 'sqlite':
        session.execute(text('BEGIN IMMEDIATE'))
    else:
        raise ValueError('REFRESH_RECOVERY_LOCK_UNAVAILABLE')
    try:
        yield
    finally:
        session.rollback()


def _readback(session, frozen, *, lock):
    identity = frozen.request.identity
    stream_id = identity.stream_id
    stmt = select(ReferenceStream).where(ReferenceStream.stream_id == stream_id)
    stream = session.scalar(stmt.with_for_update() if lock else stmt)
    _require(stream is not None and _identity_from_row(stream) == identity
             and stream.health == 'READY' and stream.active_revision_id is not None)
    revisions = session.scalars(select(ReferenceRevision).where(
        ReferenceRevision.stream_id == stream_id)).all()
    active = [row for row in revisions if row.status == 'active']
    _require(len(active) == 1 and active[0].revision_id == stream.active_revision_id)
    revision = active[0]
    _require(all(row.status != 'candidate' and row.dependency_digest != frozen.dependency_digest
                 for row in revisions))
    checkpoint = session.get(ReferenceBatch, revision.checkpoint_batch_id)
    _require(checkpoint is not None and checkpoint.stream_id == stream_id
             and checkpoint.revision_id == revision.revision_id
             and checkpoint.kind == 'calculation' and checkpoint.outcome == 'committed'
             and checkpoint.seq == revision.last_seq == stream.latest_seq
             and checkpoint.expected_seq == checkpoint.seq - 1
             and checkpoint.checkpoint_text and checkpoint.strategy_schema
             and _checkpoint_hash(checkpoint.checkpoint_text) == checkpoint.post_state_hash
             and checkpoint.computed_through is not None
             and _aware(checkpoint.computed_through) < frozen.target_completed_through)
    decoded = adapter_checkpoint_from_json(checkpoint.checkpoint_text, expected_stream=identity,
                                           expected_strategy_schema=checkpoint.strategy_schema)
    _require(decoded.reference_state is not None
             and decoded.reference_state.computed_through == _aware(checkpoint.computed_through))
    batches = (ReferenceBatch.stream_id == stream_id,
               ReferenceBatch.revision_id == revision.revision_id)
    maximum, count = session.execute(select(func.max(ReferenceBatch.seq), func.count(
        ReferenceBatch.seq)).where(*batches)).one()
    _require(maximum == count == checkpoint.seq)
    previous = session.scalar(select(ReferenceBatch.post_state_hash).where(
        *batches, ReferenceBatch.seq == checkpoint.expected_seq,
        ReferenceBatch.outcome == 'committed'))
    _require(previous and previous == checkpoint.pre_state_hash)
    prior = resolve_manifest(session, checkpoint)
    evidence = checkpoint.source_evidence
    start, end = evidence.get('start_input_index'), evidence.get('end_input_index')
    old_leaves = fingerprint_sequence(prior.get('input_fingerprints'))
    new_leaves = fingerprint_sequence(frozen.input_manifest.get('input_fingerprints'))
    _require(type(start) is int and type(end) is int
             and 0 <= start < end == len(old_leaves) < len(new_leaves) == frozen.input_count
             and prior.get('query_since') == frozen.request.since.isoformat()
             and evidence.get('first_fingerprint') == old_leaves[start]
             and evidence.get('last_fingerprint') == old_leaves[end - 1]
             and evidence.get('source_token') == revision.dependency_digest)
    # Both native build and native advance bind these five facts into the key.
    prefix, _, digest = checkpoint.batch_key.partition(':')
    key_material = [revision.revision_id, previous, evidence['source_token'],
                    old_leaves[start], old_leaves[end - 1]]
    _require(prefix in {'calculation', 'advance'} and digest == sha256(
        json.dumps(key_material, separators=(',', ':')).encode()).hexdigest())
    extension = prove_dependency_append(prior, frozen.input_manifest,
                                        appended_ranges=tuple(islice(new_leaves, end, None)))
    _require(extension.expected_prior_digest == revision.dependency_digest
             and extension.new_digest == frozen.dependency_digest == frozen.source_token)
    # Stored manifests can be references or deltas. The native source_token on
    # each calculation receipt survives both encodings, including old revisions.
    hit = session.scalar(select(ReferenceBatch.batch_id).where(
        ReferenceBatch.stream_id == stream_id,
        ReferenceBatch.source_evidence['source_token'].as_string() == frozen.source_token,
    ).limit(1))
    _require(hit is None)
    return dict(stream_id=stream_id, revision_id=revision.revision_id,
                row_version=stream.row_version, seq=checkpoint.seq,
                batch_id=checkpoint.batch_id, checkpoint_sha256=checkpoint.post_state_hash,
                prior_digest=revision.dependency_digest, frozen_digest=frozen.dependency_digest,
                consumed_inputs=end, frozen_inputs=frozen.input_count)


def recover_cancelled_advance(store, stream_id, expected_plan_hash, *, service,
                              apply=False, expected_proof=None, verify_publication=None, hold_for_verified_advance=False):
    """Dry-run returns the exact approval proof. Apply rechecks it under native locks.

    The caller supplies the native historical service inside its component lease.
    Only the existing control entry is replaced. Actual advance remains the
    scheduler's responsibility with its normal frozen-source and commit guards.
    Optional verify_publication(frozen_stream_plan) checks the caller's retained
    publication receipt and endpoint under that same source pin.
    """
    with (store.exclusive() if apply else nullcontext(True)) as acquired:
        _require(acquired, 'REFRESH_RECOVERY_BUSY')
        state = store.read()
        prior = state['routes'].get(stream_id)
        _require(isinstance(prior, dict) and set(prior) == {'plan', 'reason', 'status'}
                 and prior['status'] == 'blocked' and prior['reason'] == 'NEWOW_READ_CANCELLED',
                 'REFRESH_RECOVERY_NOT_ELIGIBLE')
        plan = plan_from_dict(store.read_plan(prior['plan']))
        _require(plan.operation == 'advance' and len(plan.streams) == 1
                 and plan.plan_hash == expected_plan_hash, 'REFRESH_PLAN_SCOPE_DRIFT')
        frozen = plan.streams[0]
        _require(frozen.request.identity.stream_id == stream_id
                 and frozen.request.identity.strategy_code.startswith('newow_')
                 and _history_route_supported(frozen.request.identity), 'REFRESH_PLAN_SCOPE_DRIFT')
        with _verified_plan_input(frozen, service), service._repository._session_factory() as session:
            with _readback_transaction(session, apply):
                proof = dict(plan_hash=plan.plan_hash, **_readback(session, frozen, lock=apply))
                if verify_publication is not None:
                    verify_publication(frozen)
                _require(store.read() == state, 'REFRESH_RECOVERY_ROUTE_CHANGED')
                if apply:
                    _require(proof == expected_proof, 'REFRESH_RECOVERY_PROOF_CHANGED')
                    original = sha256(store.path.read_bytes()).hexdigest()
                    archive_digest = _archive_recovery(store, {
                        'version': 'reference_cancelled_advance_recovery_v1',
                        'stream_id': stream_id, 'prior': prior, 'readback': proof,
                    })
                    _require(store.read() == state and sha256(store.path.read_bytes()).hexdigest() == original,
                             'REFRESH_RECOVERY_ROUTE_CHANGED')
                    state['routes'][stream_id] = {
                        **prior, 'status': 'blocked' if hold_for_verified_advance else 'pending',
                        'reason': 'VERIFIED_ADVANCE_PREPARED' if hold_for_verified_advance else 'INTERRUPTED',
                        'recovery_archive_sha256': archive_digest,
                    }
                    store.write(state)
                    _require(store.read() == state, 'REFRESH_RECOVERY_WRITE_UNKNOWN')
                return proof


class VerifiedAdvance:
    """Require the approved origin and each native successor under the writer's row lock."""

    def __init__(self, frozen, proof, verify_publication):
        self.frozen = frozen
        self.proof = {key: value for key, value in proof.items() if key != 'plan_hash'}
        self.verify_publication = verify_publication
        self.expected = CheckpointToken(proof['stream_id'], proof['revision_id'], proof['seq'],
                                        proof['row_version'], proof['checkpoint_sha256'])
        _require(proof['stream_id'] == frozen.request.identity.stream_id
                 and proof['frozen_digest'] == frozen.dependency_digest
                 and proof['frozen_inputs'] == frozen.input_count
                 and 0 < proof['consumed_inputs'] < frozen.input_count
                 and callable(verify_publication), 'REFRESH_RECOVERY_PROOF_CHANGED')

    def check_token(self, token):
        if token != self.expected:
            raise RepositoryConflict('REFRESH_RECOVERY_READBACK_CHANGED')

    def check_origin(self, state):
        self.check_token(state.checkpoint)
        _require(state.revision_status == 'active'
                 and state.revision_id == state.stream.active_revision_id == self.expected.revision_id
                 and state.dependency_digest == self.proof['prior_digest'] != self.frozen.dependency_digest
                 and state.source_evidence.get('end_input_index') == self.proof['consumed_inputs'],
                 'REFRESH_RECOVERY_READBACK_CHANGED')

    def before_commit(self, session, stream_id):
        try:
            _require(stream_id == self.expected.stream_id, 'REFRESH_RECOVERY_READBACK_CHANGED')
            if self.expected.seq == self.proof['seq']:
                _require(_readback(session, self.frozen, lock=False) == self.proof,
                         'REFRESH_RECOVERY_READBACK_CHANGED')
            else:
                # Creating a candidate takes the stream lock without incrementing
                # its row_version. Check explicitly between approved chunks.
                candidate = select(ReferenceRevision.revision_id).where(
                    ReferenceRevision.stream_id == stream_id, ReferenceRevision.status == 'candidate')
                _require(not session.scalar(select(candidate.exists())), 'REFRESH_RECOVERY_READBACK_CHANGED')
            # Fusion consumes two separately mutable saved generations. Lock
            # them for this commit as well as the output stream held by the repository.
            dependencies = self.frozen.input_manifest.get('source_dependencies', ())
            for dep in sorted(dependencies, key=lambda item: item['stream_id']):
                row = session.execute(select(
                    ReferenceStream.latest_seq, ReferenceRevision.dependency_digest,
                ).join(ReferenceRevision, (ReferenceRevision.stream_id == ReferenceStream.stream_id)
                       & (ReferenceRevision.revision_id == ReferenceStream.active_revision_id)).where(
                    ReferenceStream.stream_id == dep['stream_id'],
                    ReferenceRevision.revision_id == dep['revision_id'],
                    ReferenceRevision.status == 'active',
                ).with_for_update(read=True, nowait=True)).one_or_none()
                _require(row == (dep['seq'], dep['dependency_digest']), 'REFRESH_RECOVERY_SOURCE_CHANGED')
            self.verify_publication(self.frozen.request.identity.product)
        except ValueError as error:
            raise RepositoryConflict(str(error)) from error
        except DBAPIError as error:
            if getattr(error.orig, 'sqlstate', None) == '55P03':
                raise RepositoryConflict('SOURCE_BUSY') from error
            raise

    def accept_receipt(self, receipt):
        _require(receipt.outcome == 'committed' and receipt.revision_id == self.expected.revision_id
                 and receipt.seq == self.expected.seq + 1, 'REFRESH_RECOVERY_READBACK_CHANGED')
        self.expected = replace(self.expected, seq=receipt.seq, row_version=self.expected.row_version + 1,
                                state_hash=receipt.checkpoint_hash)


    def _confirm_final(self, session, result):
        token = self.expected
        stream = session.scalar(select(ReferenceStream).where(
            ReferenceStream.stream_id == token.stream_id).with_for_update())
        revision = session.get(ReferenceRevision, (token.stream_id, token.revision_id))
        _require(result.status == 'completed' and result.snapshot is not None and result.last_batch_key
                 and result.snapshot.stream_id == token.stream_id
                 and result.snapshot.revision_id == result.active_revision_id == token.revision_id
                 and result.snapshot.seq == token.seq > self.proof['seq']
                 and result.completed_bars == self.frozen.input_count - self.proof['consumed_inputs']
                 and stream is not None and _identity_from_row(stream) == self.frozen.request.identity
                 and stream.health == 'READY' and stream.active_revision_id == token.revision_id
                 and stream.row_version == token.row_version and stream.latest_seq == token.seq
                 and revision is not None and revision.status == 'active' and revision.last_seq == token.seq
                 and revision.dependency_digest == self.frozen.dependency_digest,
                 'REFRESH_RECOVERY_READBACK_CHANGED')
        batch = session.get(ReferenceBatch, revision.checkpoint_batch_id)
        _require(batch is not None and batch.stream_id == token.stream_id and batch.revision_id == token.revision_id
                 and batch.kind == 'calculation' and batch.outcome == 'committed' and batch.seq == token.seq
                 and batch.batch_key == result.last_batch_key and batch.expected_seq == token.seq - 1
                 and batch.post_state_hash == token.state_hash and batch.checkpoint_text
                 and _checkpoint_hash(batch.checkpoint_text) == token.state_hash
                 and _aware(batch.computed_through) == self.frozen.target_completed_through
                 and batch.source_evidence.get('source_token') == self.frozen.source_token
                 and batch.source_evidence.get('end_input_index') == self.frozen.input_count
                 and manifest_sha256(resolve_manifest(session, batch)) == self.frozen.dependency_digest,
                 'REFRESH_RECOVERY_READBACK_CHANGED')
        # Recheck candidates, locked fusion inputs and the retained receipt
        # after the last commit; hold these locks until the control CAS returns.
        self.before_commit(session, token.stream_id)

    def finish_control(self, repository, store, state, result):
        from app.reference_trading.historical_refresh import RefreshStateError, _reason

        key = self.expected.stream_id
        expected_entry = state['routes'][key]
        if result.status == 'completed':
            try:
                with repository._session_factory() as session, _readback_transaction(session, True):
                    self._confirm_final(session, result)
                    current = store.read()
                    _require(current == state, 'REFRESH_RECOVERY_STATE_CHANGED')
                    del current['routes'][key]
                    store.write(current)
                    if store.read() != current:
                        raise RefreshStateError('REFRESH_STATE_WRITE_UNKNOWN')
                    state.update(current)
                    return None
            except (ValueError, RepositoryConflict, DBAPIError) as error:
                if isinstance(error, RefreshStateError):
                    raise
                reason = _reason(error)
        else:
            reason = result.reason or 'REFRESH_READBACK_REQUIRED'

        # Only rewrite this attempt. Preserve any change to another route,
        # and never overwrite a target already replaced by a different writer.
        current = store.read()
        if current['routes'].get(key) != expected_entry:
            raise RefreshStateError('REFRESH_RECOVERY_STATE_CHANGED')
        current['routes'][key] = {**expected_entry, 'status': 'blocked', 'reason': reason}
        store.write(current)
        if store.read() != current:
            raise RefreshStateError('REFRESH_STATE_WRITE_UNKNOWN')
        state.update(current)
        return reason

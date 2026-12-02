"""Reconcile a planless blocked refresh against its completed native calculation."""

from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import datetime
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.db.readonly import readonly_transaction
from app.market_data.market_archive import reference_catalog_revision
from app.reference_trading.contracts import manifest_sha256
from app.reference_trading.historical_refresh import _history_route_supported
from app.reference_trading.models import ReferenceBatch, ReferenceRevision, ReferenceStream
from app.reference_trading.page_material_query import select_page_material
from app.reference_trading.page_material_storage import validate_input_integrity, verify_source_integrity
from app.reference_trading.planning import canonical_sha256
from app.reference_trading.refresh_recovery import _archive_recovery, _progress


def _require(condition, reason='REFRESH_RECOVERY_READBACK_REQUIRED'):
    if not condition:
        raise ValueError(reason)


def _archive_matches(repository, receipt, product):
    with repository._session_factory() as session, readonly_transaction(session, timeout_seconds=30):
        revision = reference_catalog_revision(session, product, receipt.trading_day, archive_scope=True)
    _require(revision == receipt.revisions[product], 'MARKET_ARCHIVE_SOURCE_CHANGED')


@contextmanager
def _lock_generation(repository, stream_id):
    """Prevent revision insertion, checkpoint advancement or publication during control CAS."""
    with repository._session_factory() as session:
        _require(session.get_bind().dialect.name == 'postgresql', 'REFRESH_RECOVERY_LOCK_REQUIRED')
        try:
            row = session.scalar(select(ReferenceStream.stream_id).where(
                ReferenceStream.stream_id == stream_id).with_for_update(nowait=True))
            _require(row == stream_id)
            session.execute(select(ReferenceRevision.revision_id).where(
                ReferenceRevision.stream_id == stream_id).order_by(
                ReferenceRevision.revision_id).with_for_update(nowait=True)).all()
        except DBAPIError as error:
            if getattr(error.orig, 'sqlstate', None) == '55P03':
                raise ValueError('SOURCE_BUSY') from None
            raise
        try:
            yield
        finally:
            session.rollback()


def _verify_generation_chain(rows, last_seq, final_hash):
    """Every sequenced row is the single seed seal or its native successor."""
    previous = None
    count = 0
    for count, row in enumerate(rows, start=1):
        _require(row.seq == count and row.expected_seq == count - 1
                 and row.kind == ('seed_seal' if count == 1 else 'calculation')
                 and row.outcome == 'committed' and row.pre_state_hash == previous
                 and isinstance(row.checkpoint_text, str) and row.checkpoint_text
                 and sha256(row.checkpoint_text.encode()).hexdigest() == row.post_state_hash)
        previous = row.post_state_hash
    _require(count == last_seq and previous == final_hash)


def _completed_generation(repository, route, endpoint, day):
    key = route.identity.stream_id
    state = repository.read_state(key)
    token, checkpoint = repository.load_checkpoint(key, state.revision_id)
    _require(state.stream.health == 'READY' and state.revision_status == 'active'
             and state.stream.active_revision_id == state.revision_id
             and state.checkpoint == token and token.seq == state.stream.latest_seq
             and checkpoint.stream == route.identity and checkpoint.computed_through == endpoint
             and state.dependency_digest == manifest_sha256(state.dependency_manifest))
    progress = _progress(repository, state)
    receipt = progress['last_receipt']
    _require(receipt['revision_id'] == state.revision_id and receipt['outcome'] == 'committed')
    with repository._session_factory() as session, readonly_transaction(session, timeout_seconds=30):
        revisions = session.execute(select(
            ReferenceRevision.revision_id, ReferenceRevision.status, ReferenceRevision.last_seq,
            ReferenceRevision.checkpoint_batch_id, ReferenceRevision.dependency_digest,
        ).where(ReferenceRevision.stream_id == key).order_by(ReferenceRevision.revision_id)).all()
        active = [row for row in revisions if row.status == 'active']
        _require(len(active) == 1 and active[0].revision_id == state.revision_id
                 and active[0].last_seq == token.seq
                 and active[0].dependency_digest == state.dependency_digest
                 and all(row.status != 'candidate' for row in revisions))
        batch = session.get(ReferenceBatch, active[0].checkpoint_batch_id)
        _require(batch and batch.stream_id == key and batch.revision_id == state.revision_id
                 and batch.kind == 'calculation' and batch.outcome == 'committed'
                 and batch.seq == token.seq and batch.expected_seq == token.seq - 1
                 and batch.post_state_hash == token.state_hash
                 and batch.batch_key == state.checkpoint_batch_key)
        chain = session.execute(select(
            ReferenceBatch.seq, ReferenceBatch.expected_seq, ReferenceBatch.kind,
            ReferenceBatch.outcome, ReferenceBatch.pre_state_hash,
            ReferenceBatch.post_state_hash, ReferenceBatch.checkpoint_text,
        ).where(ReferenceBatch.stream_id == key, ReferenceBatch.revision_id == state.revision_id,
                ReferenceBatch.seq.is_not(None)).order_by(ReferenceBatch.seq)
            .execution_options(yield_per=32))
        _verify_generation_chain(chain, token.seq, token.state_hash)
        # Also inspect unsequenced rows, including diagnostics from unknown writes.
        later = select(ReferenceBatch.batch_id).where(
            ReferenceBatch.stream_id == key, ReferenceBatch.batch_id != batch.batch_id,
            ReferenceBatch.processed_at >= batch.processed_at,
        )
        _require(not session.scalar(select(later.exists())))
        batch_id = batch.batch_id
        payload_hash = batch.payload_hash
    material = select_page_material(repository._session_factory, key, cutoff=endpoint,
                                    generation=(state.revision_id, token.seq))
    _require(material and material.cutoff == endpoint and material.through == day)
    material.envelope(state.dependency_manifest, route.identity)
    binding = material.field['binding']
    request = binding['request']
    _require(state.source_evidence.get('end_input_index') == binding['input_count']
             and state.source_evidence.get('source_token') == state.dependency_digest
             and request['since'] == route.since.isoformat()
             and request['through'] == day.isoformat()
             and datetime.fromisoformat(request['as_of']) == endpoint)
    integrity = state.source_evidence.get('input_integrity_v1')
    source = validate_input_integrity(integrity, expected_binding={
        'schema': 'reference_input_integrity_v1', 'stream_id': key,
        'revision_id': state.revision_id, 'seq': token.seq,
        'manifest_sha256': state.dependency_digest, 'source_token': state.dependency_digest,
        'source_integrity': binding['source_integrity'], 'request': request,
    })
    return {
        'revision_id': state.revision_id, 'row_version': token.row_version, 'seq': token.seq,
        'checkpoint_hash': token.state_hash, 'batch_id': batch_id,
        'batch_key': state.checkpoint_batch_key, 'batch_payload_hash': payload_hash,
        'progress': progress, 'revisions': [list(row) for row in revisions],
        'manifest_sha256': state.dependency_digest, 'input_count': binding['input_count'],
        'material_payload_hash': material.field['payload_hash'], 'source': source,
    }


def reconcile_completed_refresh(runner, stream_id, *, now, read_receipt,
                               apply=False, expected_proof=None):
    """Check the retained archive twice; CAS only a control item with no work left."""
    prior = {'status': 'blocked', 'reason': 'REFRESH_FAILED_READBACK_REQUIRED'}
    with runner.state.exclusive() as acquired:
        _require(acquired, 'SOURCE_BUSY')
        state = runner.state.read()
        _require(state['routes'].get(stream_id) == prior, 'REFRESH_RECOVERY_NOT_ELIGIBLE')
        routes = [item for item in runner._routes() if item.identity.stream_id == stream_id]
        _require(len(routes) == 1, 'REFRESH_RECOVERY_SCOPE_CONFLICT')
        route = routes[0]
        _require(_history_route_supported(route.identity) and route.reason is None
                 and route.since is not None and route.identity.strategy_code in {
                     'newow_trend', 'newow_oscillation', 'newow_main_rise',
                 } and runner._verify_publication is not None, 'REFRESH_RECOVERY_NOT_ELIGIBLE')
        product = route.identity.product
        receipt = read_receipt()
        _require(receipt and product in receipt.revisions and receipt.finished_at <= now,
                 'MARKET_ARCHIVE_SOURCE_CHANGED')
        endpoint, day = runner._endpoint(route, receipt.finished_at)
        _require(endpoint == route.computed_through and endpoint <= receipt.finished_at
                 and day == receipt.trading_day, 'AUTHORITATIVE_ENDPOINT_CONFLICT')
        with runner._components(now=lambda: now) as (_, service):
            runner._verify_publication(product)
            _archive_matches(service._repository, receipt, product)
            before = _completed_generation(service._repository, route, endpoint, day)
            reader = service._reader._newow_for(route.identity)
            _require(verify_source_integrity(reader, before['source']), 'SOURCE_CHANGED')
            guard = _lock_generation(service._repository, stream_id) if apply else nullcontext()
            with guard:
                after = _completed_generation(service._repository, route, endpoint, day)
                _require(after == before, 'REFRESH_RECOVERY_READBACK_CHANGED')
                _require(read_receipt() == receipt, 'MARKET_ARCHIVE_SOURCE_CHANGED')
                runner._verify_publication(product)
                _archive_matches(service._repository, receipt, product)
                proof = {
                    'version': 'reference_completed_refresh_reconciliation_v1', 'stream_id': stream_id,
                    'prior': prior, 'archive_identity': receipt.identity,
                    'archive_revision': receipt.revisions[product], 'trading_day': day.isoformat(),
                    'endpoint': endpoint.isoformat(), 'generation': after,
                }
                digest = canonical_sha256(proof)
                if apply:
                    _require(expected_proof == digest, 'REFRESH_RECOVERY_HASH_CONFLICT')
                    _require(runner.state.read() == state, 'REFRESH_RECOVERY_STATE_CHANGED')
                    _archive_recovery(runner.state, proof)
                    _require(runner.state.read() == state, 'REFRESH_RECOVERY_STATE_CHANGED')
                    updated = deepcopy(state)
                    del updated['routes'][stream_id]
                    runner.state.write(updated)
                    _require(runner.state.read() == updated, 'REFRESH_STATE_WRITE_UNKNOWN')
                return {'status': 'reconciled' if apply else 'ready', 'proof': proof,
                        'recovery_sha256': digest}

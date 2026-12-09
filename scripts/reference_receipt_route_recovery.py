"""Recover one historical Reference route against its exact formal Market receipt."""

from argparse import ArgumentParser
from datetime import UTC, datetime
import json
import re

from sqlalchemy import select

from app.db.readonly import readonly_transaction
from app.market_data.live_recovery_guard import _file_guard
from app.market_data.market_archive import current_retained_receipt, formal_archive_root, reference_catalog_revision
from app.market_data.newow.market_reference_after_close import _current_scope_receipt
from app.reference_trading.advance_recovery import recover_cancelled_advance
from app.reference_trading.completed_refresh_recovery import _lock_generation, reconcile_completed_refresh
from app.reference_trading.endpoint_refresh_recovery import reconcile_endpoint_refresh, verify_endpoint_generation
from app.reference_trading.historical_refresh import build_historical_refresh
from app.reference_trading.models import ReferenceRevision
from app.reference_trading.page_material_query import select_page_material
from app.reference_trading.plan_bundle import canonical_size_digest, read_plan
from app.reference_trading.planning import canonical_sha256, plan_from_dict
from app.reference_trading.refresh_recovery import recover_blocked_planning
from app.reference_trading.repository import ReferenceRepository


def require(ok, code):
    if not ok:
        raise ValueError(code)


def recover(factory, root, receipt, current, stream_id, expected=None, *, verify_archive=None, resume_prepared=False):
    require(not resume_prepared or verify_archive is not None, 'REFRESH_RECOVERY_SCOPE_CONFLICT')
    def verify(product):
        require(current() == receipt, 'MARKET_ARCHIVE_SOURCE_CHANGED')
        with factory() as session, readonly_transaction(session, timeout_seconds=30):
            revision = reference_catalog_revision(session, product, receipt.trading_day, archive_scope=True)
        require(revision == receipt.revisions.get(product), 'MARKET_ARCHIVE_SOURCE_CHANGED')

    runner = build_historical_refresh(factory, state_path=root/'newow-historical-refresh-state.json',
                                      publication_products=tuple(receipt.revisions), verify_publication=verify)
    routes = [r for r in runner._eligible_routes() if r.identity.stream_id == stream_id]
    require(len(routes) == 1, 'REFRESH_RECOVERY_SCOPE_CONFLICT')
    route = routes[0]
    product = route.identity.product
    verify(product)
    endpoint, trading_day = runner._endpoint(route, receipt.finished_at)
    if verify_archive is not None:
        require(expected is not None and re.fullmatch('[0-9a-f]{64}', verify_archive),
                'REFRESH_RECOVERY_SCOPE_CONFLICT')
        archive = runner.state.path.with_name(runner.state.path.name + '.recovery-' + verify_archive + '.json')
        record = read_plan(archive, trusted_root=runner.state.path.parent)
        require(canonical_size_digest(record)[1] == verify_archive and record['stream_id'] == stream_id,
                'REFRESH_RECOVERY_ARCHIVE_CONFLICT')
        reason = record['prior']['reason']
    else:
        prior = runner.state.read()['routes'].get(stream_id, {})
        require(prior.get('status') == 'blocked', 'REFRESH_RECOVERY_NOT_ELIGIBLE')
        reason = prior.get('reason')

    def prove(apply, native):
        if reason == 'NEWOW_READ_CANCELLED':
            plan = plan_from_dict(runner.state.read_plan(prior['plan']))
            item, = plan.streams
            require(item.target_completed_through == endpoint and item.request.through == trading_day,
                    'AUTHORITATIVE_ENDPOINT_CONFLICT')
            with runner._components(now=lambda: receipt.finished_at) as (_, service):
                verify(product)
                result = recover_cancelled_advance(
                    runner.state, stream_id, plan.plan_hash, service=service,
                    verify_publication=lambda frozen: verify(frozen.request.identity.product), apply=apply, expected_proof=native, hold_for_verified_advance=True,
                )
            return result, canonical_sha256(result), plan.plan_hash, result
        if reason == 'REFERENCE_FUSION_SOURCE_NOT_READY':
            require(route.identity.frequency == '1w' and route.identity.strategy_code == 'newow_dual_fusion',
                    'REFRESH_RECOVERY_NOT_ELIGIBLE')
            result = recover_blocked_planning(runner, stream_id, now=receipt.finished_at,
                                              apply=apply, expected_recovery_sha256=native, hold_for_verified_advance=True)
            return (result['recovery_sha256'], result['recovery_sha256'], result['recovery']['new_plan_hash'],
                    result['recovery']['readback']['append'])
        require(reason in {'REFRESH_FAILED_READBACK_REQUIRED', 'AUTHORITATIVE_ENDPOINT_UNAVAILABLE'},
                'REFRESH_RECOVERY_NOT_ELIGIBLE')
        reconcile = (reconcile_endpoint_refresh if reason == 'AUTHORITATIVE_ENDPOINT_UNAVAILABLE'
                     else reconcile_completed_refresh)
        result = reconcile(runner, stream_id, now=datetime.now(UTC), read_receipt=current,
                           apply=apply, expected_proof=native)
        record = result['proof']
        evidence = record if reason == 'AUTHORITATIVE_ENDPOINT_UNAVAILABLE' else record['generation']
        return result['recovery_sha256'], result['recovery_sha256'], None, evidence

    if verify_archive is None:
        native, digest, plan_hash, generation = prove(False, None)
    elif reason == 'NEWOW_READ_CANCELLED' and record['version'] == 'reference_cancelled_advance_recovery_v1':
        generation = record['readback']
        digest, plan_hash = canonical_sha256(generation), generation['plan_hash']
    elif (reason == 'REFERENCE_FUSION_SOURCE_NOT_READY'
          and record['version'] == 'reference_refresh_planning_failure_recovery_v1'):
        generation = record['readback']['append']
        digest, plan_hash = canonical_sha256(record), record['new_plan_hash']
    elif reason == 'AUTHORITATIVE_ENDPOINT_UNAVAILABLE':
        require(record['version'] == 'reference_endpoint_refresh_reconciliation_v1',
                'REFRESH_RECOVERY_ARCHIVE_CONFLICT')
        generation, digest, plan_hash = record, canonical_sha256(record), None
    else:
        require(reason == 'REFRESH_FAILED_READBACK_REQUIRED'
                and record['version'] == 'reference_completed_refresh_reconciliation_v1',
                'REFRESH_RECOVERY_ARCHIVE_CONFLICT')
        generation = record['generation']
        digest, plan_hash = canonical_sha256(record), None
    binding = dict(stream=stream_id, product=product, reason=reason, receipt=receipt.identity,
                   catalog_revision=receipt.revisions[product], endpoint=endpoint.isoformat(),
                   trading_day=trading_day.isoformat(), native_sha256=digest, plan_hash=plan_hash)
    proof_hash = canonical_sha256(binding)
    if expected is None:
        return dict(status='ready', proof_sha256=proof_hash, **binding)
    require(proof_hash == expected, 'REFRESH_RECOVERY_HASH_CONFLICT')
    if verify_archive is None:
        _, applied_digest, applied_plan, _ = prove(True, native)
        require((digest, plan_hash) == (applied_digest, applied_plan), 'REFRESH_RECOVERY_WRITE_UNKNOWN')
    require(not resume_prepared or plan_hash is not None, 'REFRESH_RECOVERY_NOT_ELIGIBLE')
    if plan_hash and (verify_archive is None or resume_prepared):
        with runner.state.exclusive() as acquired:
            require(acquired, 'REFRESH_RECOVERY_BUSY')
            state = runner.state.read()
            pending = state['routes'].get(stream_id, {})
            if resume_prepared:
                require(pending.get('recovery_archive_sha256') == verify_archive
                        and pending.get('reason') == 'VERIFIED_ADVANCE_PREPARED',
                        'REFRESH_RECOVERY_STATE_CHANGED')
            require(pending.get('status') == 'blocked' and pending.get('reason') == 'VERIFIED_ADVANCE_PREPARED'
                    and plan_from_dict(runner.state.read_plan(pending['plan'])).plan_hash == plan_hash,
                    'REFRESH_RECOVERY_STATE_CHANGED')
            completed = runner._execute(route, endpoint, trading_day, pending, state, receipt.finished_at,
                                        lambda: False, None, verified_advance=(plan_hash, generation))
            require(completed and stream_id not in runner.state.read()['routes'], 'REFRESH_RECOVERY_READBACK_REQUIRED')
    if reason == 'AUTHORITATIVE_ENDPOINT_UNAVAILABLE':
        saved = verify_endpoint_generation(runner, route, receipt, endpoint, trading_day, generation,
                                           read_receipt=current)
        return dict(status='verified', proof_sha256=proof_hash, revision=saved['revision_id'],
                    seq=saved['seq'], **binding)
    repository = ReferenceRepository(factory)
    with _lock_generation(repository, stream_id):
        require(stream_id not in runner.state.read()['routes'], 'REFRESH_RECOVERY_READBACK_REQUIRED')
        verify(product)
        renewed = [r for r in runner._eligible_routes() if r.identity.stream_id == stream_id]
        require(len(renewed) == 1 and renewed[0].computed_through == endpoint and not renewed[0].reason,
                'REFRESH_RECOVERY_READBACK_REQUIRED')
        require(not runner._needs_source_verification(renewed[0], receipt.finished_at, lambda: False),
                'REFRESH_RECOVERY_READBACK_REQUIRED')
        saved = repository.read_state(stream_id)
        require(saved.revision_id == saved.stream.active_revision_id == generation['revision_id']
                and saved.revision_status == 'active' and saved.stream.latest_seq == saved.checkpoint.seq,
                'REFRESH_RECOVERY_READBACK_CHANGED')
        with factory() as session, readonly_transaction(session, timeout_seconds=30):
            current_ids = session.scalars(select(ReferenceRevision.revision_id).where(
                ReferenceRevision.stream_id == stream_id,
                ReferenceRevision.status.in_(('active', 'candidate')),
            )).all()
        require(current_ids == [generation['revision_id']]
                and saved.stream.row_version - generation['row_version'] == saved.checkpoint.seq - generation['seq'],
                'REFRESH_RECOVERY_READBACK_CHANGED')
        if plan_hash:
            require(saved.checkpoint.seq > generation['seq']
                    and saved.dependency_digest == generation['frozen_digest']
                    and saved.source_evidence.get('end_input_index') == generation['frozen_inputs'],
                    'REFRESH_RECOVERY_READBACK_CHANGED')
        else:
            require(saved.checkpoint.seq == generation['seq']
                    and saved.checkpoint.state_hash == generation['checkpoint_hash']
                    and saved.stream.row_version == generation['row_version']
                    and saved.dependency_digest == generation['manifest_sha256'],
                    'REFRESH_RECOVERY_READBACK_CHANGED')
        material = select_page_material(factory, stream_id, cutoff=endpoint,
                                        generation=(saved.revision_id, saved.checkpoint.seq))
        require(material and material.cutoff == endpoint and material.through == trading_day
                and material.field['binding']['end_input_index'] == saved.source_evidence['end_input_index'],
                'REFRESH_RECOVERY_READBACK_CHANGED')
        material.envelope(saved.dependency_manifest, route.identity)
        return dict(status='verified', proof_sha256=proof_hash, revision=saved.revision_id,
                    seq=saved.checkpoint.seq, **binding)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--receipt', required=True)
    parser.add_argument('--stream-id', required=True)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--verify-only', nargs=2, metavar=('PROOF', 'ARCHIVE'),
                        help='Verify the saved result against the dry-run proof and native recovery archive.')
    action.add_argument('--resume-prepared', nargs=2, metavar=('PROOF', 'ARCHIVE'),
                        help='Execute a verified advance staged before any business write.')
    action.add_argument('--apply-proof', help='Apply one previously verified dry-run digest.')
    args = parser.parse_args()
    require(re.fullmatch('[0-9a-f]{64}', args.receipt)
            and re.fullmatch('reference-stream:[0-9a-f]{64}', args.stream_id)
            and (args.apply_proof is None or re.fullmatch('[0-9a-f]{64}', args.apply_proof)),
            'REFRESH_RECOVERY_SCOPE_CONFLICT')
    from app.db.session import SessionLocal, engine
    from app.market_data.composition import canonical_root
    from app.market_data.market_foundation_scope import require_formal_minute_binding
    from app.market_data.operational_universe import load_operational_products
    from app.redis_connections import get_redis_connection

    root = formal_archive_root()
    products = set(load_operational_products())
    def current():
        receipt = _current_scope_receipt(current_retained_receipt(root, now=datetime.now(UTC)), products)
        require(receipt and receipt.identity == args.receipt, 'MARKET_ARCHIVE_SOURCE_CHANGED')
        return receipt

    with get_redis_connection() as redis:
        require_formal_minute_binding(redis, engine.url, canonical_root())
    with _file_guard('newow-receipt.lock', root=root/'live-recovery-guards', legacy_root=True, wait=False):
        proof, archive = args.verify_only or args.resume_prepared or (args.apply_proof, None)
        require(proof is None or re.fullmatch('[0-9a-f]{64}', proof), 'REFRESH_RECOVERY_SCOPE_CONFLICT')
        result = recover(SessionLocal, root, current(), current, args.stream_id, proof, verify_archive=archive,
                         resume_prepared=bool(args.resume_prepared))
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        reason = str(exc)
        raise SystemExit(reason if re.fullmatch('[A-Z0-9_]{1,128}', reason)
                         else 'REFRESH_RECOVERY_READBACK_REQUIRED') from None

"""Reconcile a planless A/AG daily endpoint failure against exact completed history."""

from contextlib import ExitStack, contextmanager
from copy import deepcopy

from app.reference_trading.completed_refresh_recovery import (
    _archive_matches, _completed_generation, _lock_generation, _require,
)
from app.reference_trading.historical_refresh import canonical_newow_history_identity
from app.reference_trading.page_material_storage import verify_source_integrity
from app.reference_trading.planning import canonical_sha256
from app.reference_trading.query import POLICY_VERSION, _decode
from app.reference_trading.refresh_recovery import _archive_recovery


_VERSION = 'reference_endpoint_refresh_reconciliation_v1'
_PRIOR = {'status': 'blocked', 'reason': 'AUTHORITATIVE_ENDPOINT_UNAVAILABLE'}
_STRATEGIES = ('trend', 'oscillation', 'main_rise', 'dual_fusion')


def _scope(runner, key):
    routes = runner._eligible_routes()

    def unique(stream_id):
        matches = [r for r in routes if r.identity.stream_id == stream_id]
        _require(len(matches) == 1, 'REFRESH_RECOVERY_SCOPE_CONFLICT')
        return matches[0]

    route = unique(key)
    _require(route.identity.product in {'a', 'ag'} and route.identity.frequency == '1d',
             'REFRESH_RECOVERY_SCOPE_CONFLICT')
    product = route.identity.product
    identities = {s: canonical_newow_history_identity(product, s, '1d') for s in _STRATEGIES}
    _require(route.identity in identities.values() and runner._verify_publication is not None,
             'REFRESH_RECOVERY_SCOPE_CONFLICT')
    if route.identity == identities['dual_fusion']:
        bases = [unique(identities[s].stream_id) for s in ('trend', 'oscillation')]
    else:
        bases = []
    _require(all(r.reason is None and r.since is not None for r in (route, *bases)),
             'REFRESH_RECOVERY_READBACK_REQUIRED')
    return route, bases


def _dependencies(manifest, bases, generations, endpoint, day):
    saved = manifest.get('source_dependencies', [])
    _require(isinstance(saved, list) and len(saved) == len(bases), 'REFRESH_RECOVERY_SOURCE_CHANGED')
    result = []
    for dep, base in zip(saved, bases, strict=True):
        key = base.identity.stream_id
        gen = generations[key]
        expected = {'stream_id': key, 'revision_id': gen['revision_id'], 'seq': gen['seq'],
                    'dependency_digest': gen['manifest_sha256']}
        _require(isinstance(dep, dict) and set(dep) == set(expected) | {'snapshot'}
                 and all(dep[k] == v for k, v in expected.items()), 'REFRESH_RECOVERY_SOURCE_CHANGED')
        snapshot = _decode(dep['snapshot'], kind='snapshot')
        _require(snapshot == {
            'kind': 'snapshot', 'stream': key, 'revision': gen['revision_id'],
            'seq': gen['seq'], 'dependency': gen['manifest_sha256'], 'policy': POLICY_VERSION,
            'since': base.since.isoformat(), 'through': day.isoformat(), 'cutoff': endpoint.isoformat(),
        }, 'REFRESH_RECOVERY_SOURCE_CHANGED')
        result.append({'stream_id': key, 'snapshot': dep['snapshot'], 'generation': gen})
    return result


@contextmanager
def _verified(runner, key, receipt, *, read_receipt, lock, now):
    route, bases = _scope(runner, key)
    product = route.identity.product
    _require(receipt and product in receipt.revisions and receipt.finished_at <= now
             and read_receipt() == receipt, 'MARKET_ARCHIVE_SOURCE_CHANGED')
    endpoint, day = runner._endpoint(route, receipt.finished_at)
    _require(endpoint <= receipt.finished_at and day == receipt.trading_day
             and all(r.computed_through == endpoint for r in (route, *bases)),
             'AUTHORITATIVE_ENDPOINT_CONFLICT')
    with runner._components(now=lambda: now) as (_, service), ExitStack() as locks:
        repository = service._repository
        group = (route, *bases)
        if lock:
            for member_key in sorted(r.identity.stream_id for r in group):
                locks.enter_context(_lock_generation(repository, member_key))
        runner._verify_publication(product)
        _archive_matches(repository, receipt, product)

        def read_group():
            generations = {r.identity.stream_id: _completed_generation(repository, r, endpoint, day)
                           for r in group}
            saved = repository.read_state(key)
            _require(saved.dependency_digest == generations[key]['manifest_sha256']
                     and saved.checkpoint.state_hash == generations[key]['checkpoint_hash'],
                     'REFRESH_RECOVERY_READBACK_CHANGED')
            deps = _dependencies(saved.dependency_manifest, bases, generations, endpoint, day)
            return generations, deps

        before, dependencies = read_group()
        for member in group:
            reader = service._reader._newow_for(member.identity)
            _require(verify_source_integrity(reader, before[member.identity.stream_id]['source']),
                     'SOURCE_CHANGED')
        after, latest_dependencies = read_group()
        _require(before == after and dependencies == latest_dependencies, 'REFRESH_RECOVERY_READBACK_CHANGED')
        _require(read_receipt() == receipt, 'MARKET_ARCHIVE_SOURCE_CHANGED')
        runner._verify_publication(product)
        _archive_matches(repository, receipt, product)
        yield {
            'version': _VERSION, 'stream_id': key, 'prior': dict(_PRIOR),
            'archive_identity': receipt.identity, 'archive_revision': receipt.revisions[product],
            'trading_day': day.isoformat(), 'endpoint': endpoint.isoformat(),
            'generation': after[key], 'dependencies': dependencies,
        }


def reconcile_endpoint_refresh(runner, stream_id, *, now, read_receipt, apply=False, expected_proof=None):
    """Remove only a proven complete control entry. Leave all database generations in place."""
    with runner.state.exclusive() as acquired:
        _require(acquired, 'SOURCE_BUSY')
        state = runner.state.read()
        _require(state['routes'].get(stream_id) == _PRIOR, 'REFRESH_RECOVERY_NOT_ELIGIBLE')
        with _verified(runner, stream_id, read_receipt(), read_receipt=read_receipt,
                       lock=apply, now=now) as proof:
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
            return {'status': 'reconciled' if apply else 'ready', 'proof': proof, 'recovery_sha256': digest}


def verify_endpoint_generation(runner, route, receipt, endpoint, day, record, *, read_receipt):
    """Compare the current source and exact generation with the archived successful recovery."""
    key = route.identity.stream_id
    _require(record.get('endpoint') == endpoint.isoformat() and record.get('trading_day') == day.isoformat(),
             'REFRESH_RECOVERY_READBACK_CHANGED')
    with runner.state.exclusive() as acquired:
        _require(acquired, 'SOURCE_BUSY')
        _require(key not in runner.state.read()['routes'], 'REFRESH_RECOVERY_READBACK_REQUIRED')
        with _verified(runner, key, receipt, read_receipt=read_receipt, lock=True,
                       now=receipt.finished_at) as current:
            _require(current == record, 'REFRESH_RECOVERY_READBACK_CHANGED')
            return current['generation']

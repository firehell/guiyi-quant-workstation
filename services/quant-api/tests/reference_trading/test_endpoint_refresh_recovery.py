from contextlib import contextmanager
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from app.market_data.market_archive import MarketArchiveReceipt
from app.reference_trading import endpoint_refresh_recovery as recovery
from app.reference_trading.historical_refresh import RefreshRoute, RefreshStateStore, canonical_newow_history_identity
from app.reference_trading.query import POLICY_VERSION, _encode

END = datetime(2026, 11, 30, 7, tzinfo=UTC)
START = date(2023, 1, 1)


def route(strategy, product='a', frequency='1d'):
    return RefreshRoute(canonical_newow_history_identity(product, strategy, frequency), START, END)


def dependency(base, seq):
    key = base.identity.stream_id
    gen = {'seq': seq, 'revision_id': f'revision-{seq}', 'manifest_sha256': 'a' * 64}
    token = {'kind': 'snapshot', 'stream': key, 'revision': gen['revision_id'], 'seq': seq,
             'dependency': gen['manifest_sha256'], 'policy': POLICY_VERSION,
             'since': START.isoformat(), 'through': END.date().isoformat(), 'cutoff': END.isoformat()}
    return gen, {'stream_id': key, 'revision_id': gen['revision_id'], 'seq': seq,
                 'dependency_digest': gen['manifest_sha256'], 'snapshot': _encode(token)}


@pytest.mark.parametrize('defect', [None, 'missing', 'duplicate', 'order', 'seq', 'revision',
                                     'dependency', 'snapshot', 'unplanned_base'])
def test_fusion_must_bind_both_current_base_generations_and_entire_snapshots(defect):
    bases = [route('trend'), route('oscillation')]
    generations = {}
    dependencies = []
    for index, base in enumerate(bases, 20):
        gen, dep = dependency(base, index)
        generations[base.identity.stream_id] = gen
        dependencies.append(dep)
    if defect == 'missing':
        dependencies.pop()
    elif defect == 'duplicate':
        dependencies[1] = dependencies[0]
    elif defect == 'order':
        dependencies.reverse()
    elif defect == 'seq':
        dependencies[0]['seq'] += 1
    elif defect == 'revision':
        dependencies[0]['revision_id'] = 'old'
    elif defect == 'dependency':
        dependencies[0]['dependency_digest'] = 'b' * 64
    elif defect == 'snapshot':
        token = recovery._decode(dependencies[0]['snapshot'], kind='snapshot')
        dependencies[0]['snapshot'] = _encode({**token, 'through': '2026-12-01'})
    elif defect == 'unplanned_base':
        bases = []
    check = lambda: recovery._dependencies({'source_dependencies': dependencies}, bases,
                                           generations, END, END.date())
    if defect is None:
        assert [x['generation']['seq'] for x in check()] == [20, 21]
    else:
        with pytest.raises(ValueError, match='SOURCE_CHANGED'):
            check()


@pytest.mark.parametrize('product,frequency,base_missing', [('rb', '1d', False), ('a', '1w', False),
                                                             ('a', '1d', True)])
def test_scope_does_not_expand_to_other_routes(product, frequency, base_missing):
    selected = route('dual_fusion', product, frequency)
    routes = [selected, route('trend', product, frequency)]
    if not base_missing:
        routes.append(route('oscillation', product, frequency))
    runner = SimpleNamespace(_eligible_routes=lambda: routes, _verify_publication=lambda _: None)
    with pytest.raises(ValueError, match='SCOPE_CONFLICT|SOURCE_CHANGED'):
        recovery._scope(runner, selected.identity.stream_id)


def test_duplicate_route_identity_is_not_silently_selected():
    item = route('trend')
    runner = SimpleNamespace(_eligible_routes=lambda: (item, item), _verify_publication=lambda _: None)
    with pytest.raises(ValueError, match='SCOPE_CONFLICT'):
        recovery._scope(runner, item.identity.stream_id)


@pytest.mark.parametrize('defect', ['wrong_proof', 'prior_plan', 'candidate', 'source_changed',
                                     'other_route_changed', 'success'])
def test_control_entry_cas_preserves_or_refuses_changes(tmp_path, monkeypatch, defect):
    store = RefreshStateStore(tmp_path / 'refresh.json')
    key = route('trend').identity.stream_id
    state = store.read()
    prior = dict(recovery._PRIOR)
    if defect == 'prior_plan':
        prior['resume'] = {}
    state['routes'] = {key: prior, 'other': {'status': 'pending', 'reason': 'INTERRUPTED'}}
    store.write(state)
    runner = SimpleNamespace(state=store)
    observed_locks = []
    proof = {'stream_id': key, 'prior': prior, 'generation': {'seq': 20}}
    receipt = MarketArchiveReceipt('formal', END.date(), END, {'a': 'revision'})

    @contextmanager
    def verified(*args, **kwargs):
        observed_locks.append(kwargs['lock'])
        if defect == 'source_changed':
            raise ValueError('SOURCE_CHANGED')
        if defect == 'candidate':
            raise ValueError('REFRESH_RECOVERY_READBACK_REQUIRED')
        if defect == 'other_route_changed':
            changed = store.read()
            changed['routes']['other']['reason'] = 'CONCURRENT_CHANGE'
            store.write(changed)
        yield proof

    monkeypatch.setattr(recovery, '_verified', verified)
    options = {'now': END, 'read_receipt': lambda: receipt}
    if defect == 'success':
        before = store.path.read_bytes()
        dry = recovery.reconcile_endpoint_refresh(runner, key, **options)
        assert store.path.read_bytes() == before
        result = recovery.reconcile_endpoint_refresh(runner, key, **options, apply=True,
                                                    expected_proof=dry['recovery_sha256'])
        assert observed_locks == [False, True] and result['status'] == 'reconciled'
        assert store.read()['routes'] == {'other': state['routes']['other']}
        assert len(list(tmp_path.glob('*.recovery-*.json'))) == 1
    else:
        with pytest.raises(ValueError):
            recovery.reconcile_endpoint_refresh(runner, key, **options, apply=True,
                                                expected_proof='f' * 64 if defect == 'wrong_proof'
                                                else recovery.canonical_sha256(proof))
        assert store.read()['routes'][key] == prior
        if defect == 'other_route_changed':
            assert store.read()['routes']['other']['reason'] == 'CONCURRENT_CHANGE'
        assert not list(tmp_path.glob('*.recovery-*.json'))

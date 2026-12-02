"""The completed-route control change must survive neither source nor generation drift."""

from contextlib import nullcontext
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from app.market_data.market_archive import MarketArchiveReceipt
from app.reference_trading import completed_refresh_recovery as recovery
from tests.reference_trading.test_historical_refresh import END, route, setup


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    item = route(watermark=END)
    runner, _, service = setup(tmp_path, [], (item,))
    receipt = MarketArchiveReceipt('formal', END.date(), END, {'rb': 'catalog-revision'})
    runner._verify_publication = lambda _product: None
    service._repository = object()
    service._reader = SimpleNamespace(_newow_for=lambda _identity: object())
    runner.state.write({
        'version': 'newow_historical_refresh_v1', 'cursor': 'other',
        'routes': {item.identity.stream_id: {
            'status': 'blocked', 'reason': 'REFRESH_FAILED_READBACK_REQUIRED',
        }, 'other': {'status': 'pending', 'reason': 'SOURCE_BUSY'}},
    })
    monkeypatch.setattr(recovery, '_lock_generation', lambda *_: nullcontext())
    monkeypatch.setattr(recovery, '_archive_matches', lambda *_: None)
    monkeypatch.setattr(recovery, '_completed_generation', lambda *_: {'seq': 103, 'source': {}})
    monkeypatch.setattr(recovery, 'verify_source_integrity', lambda *_: True)
    return runner, item, receipt, service


@pytest.mark.parametrize('change,reason', [
    ('source', 'SOURCE_CHANGED'), ('generation', 'READBACK_CHANGED'),
    ('archive', 'ARCHIVE_SOURCE_CHANGED'), ('archive_product', 'ARCHIVE_SOURCE_CHANGED'),
    ('watermark', 'ENDPOINT_CONFLICT'), ('plan', 'NOT_ELIGIBLE'), ('hash', 'HASH_CONFLICT'),
])
def test_drift_or_unresolved_work_refused_before_control_change(prepared, monkeypatch, change, reason):
    runner, item, receipt, service = prepared
    read_receipt = lambda: receipt
    if change == 'source':
        monkeypatch.setattr(recovery, 'verify_source_integrity', lambda *_: False)
    if change == 'generation':
        generations = iter([{'source': {}, 'seq': seq} for seq in (103, 104)])
        monkeypatch.setattr(recovery, '_completed_generation', lambda *_: next(generations))
    if change == 'archive':
        read_receipt = iter((receipt, replace(receipt, identity='next'))).__next__
    if change == 'archive_product':
        read_receipt = lambda: replace(receipt, revisions={'cu': 'other'})
    if change == 'watermark':
        runner._routes = lambda: (route(),)
    if change == 'plan':
        state = runner.state.read()
        state['routes'][item.identity.stream_id]['resume'] = {}
        runner.state.write(state)
    original = runner.state.path.read_bytes()
    with pytest.raises(ValueError, match=reason):
        recovery.reconcile_completed_refresh(runner, item.identity.stream_id, now=END,
            read_receipt=read_receipt, apply=True, expected_proof='a' * 64)
    assert runner.state.path.read_bytes() == original
    assert not list(runner.state.path.parent.glob('*.recovery-*.json'))
    assert not service.calls


def test_exclusive_hash_bound_completion_preserves_other_routes(prepared):
    runner, item, receipt, service = prepared
    key = item.identity.stream_id
    read_receipt = lambda: receipt
    with runner.state.exclusive() as acquired:
        assert acquired
        with pytest.raises(ValueError, match='SOURCE_BUSY'):
            recovery.reconcile_completed_refresh(runner, key, now=END, read_receipt=read_receipt)
    dry = recovery.reconcile_completed_refresh(runner, key, now=END, read_receipt=read_receipt)
    assert key in runner.state.read()['routes']
    done = recovery.reconcile_completed_refresh(runner, key, now=END, read_receipt=read_receipt,
                                                apply=True, expected_proof=dry['recovery_sha256'])
    assert done['proof'] == dry['proof'] and done['status'] == 'reconciled'
    assert runner.state.read() == {'version': 'newow_historical_refresh_v1', 'cursor': 'other',
                                  'routes': {'other': {'status': 'pending', 'reason': 'SOURCE_BUSY'}}}
    assert len(list(runner.state.path.parent.glob('*.recovery-*.json'))) == 1
    assert not service.calls


@pytest.mark.parametrize('defect', [
    None, 'missing_middle', 'missing_last', 'bad_seed', 'unexpected_kind',
    'wrong_pre_hash', 'wrong_payload', 'wrong_expected_seq', 'wrong_terminal_hash',
])
def test_published_generation_chain_is_complete_and_connected(defect):
    rows = []
    previous = None
    for seq in (1, 2, 3):
        checkpoint = str(seq)
        digest = sha256(checkpoint.encode()).hexdigest()
        rows.append(SimpleNamespace(
            seq=seq, expected_seq=seq - 1, kind='seed_seal' if seq == 1 else 'calculation',
            outcome='committed', pre_state_hash=previous, post_state_hash=digest,
            checkpoint_text=checkpoint,
        ))
        previous = digest
    if defect == 'missing_middle':
        del rows[1]
    elif defect == 'missing_last':
        rows.pop()
    elif defect == 'bad_seed':
        rows[0].pre_state_hash = '0' * 64
    elif defect == 'unexpected_kind':
        rows[1].kind = 'seed_seal'
    elif defect == 'wrong_pre_hash':
        rows[2].pre_state_hash = rows[0].post_state_hash
    elif defect == 'wrong_payload':
        rows[1].checkpoint_text = 'other'
    elif defect == 'wrong_expected_seq':
        rows[2].expected_seq = 1
    elif defect == 'wrong_terminal_hash':
        previous = '0' * 64
    if defect is None:
        recovery._verify_generation_chain(rows, 3, previous)
    else:
        with pytest.raises(ValueError, match='READBACK_REQUIRED'):
            recovery._verify_generation_chain(rows, 3, previous)

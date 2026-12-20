"""Pure scope/readback checks: no production DB, drain or service calls."""
from hashlib import sha256
from types import SimpleNamespace as NS

import pytest
from scripts import newow_formula_prepare as prepare


def sid(value):
    return 'reference-stream:' + sha256(value.encode()).hexdigest()


def test_prepare_receipt_rejects_cross_scope_before_db():
    def forbidden():
        raise AssertionError('must reject before connecting')
    with pytest.raises(ValueError, match='FORMULA_PREPARE_RECEIPT_INVALID'):
        prepare.committed_readback(forbidden, dict(status='COMMITTED', stream_id=sid('a')), expected_stream_id=sid('b'))


def test_prepare_receipt_revalidates_published_snapshot(monkeypatch):
    from app.reference_trading.newow_bootstrap import NewowForwardBootstrap
    snapshot = dict(stream_id=sid('a'), revision_id='rev', seq=3)
    record = dict(status='COMMITTED', stream_id=snapshot['stream_id'], result=dict(streams=[dict(stream_id=snapshot['stream_id'], status='completed', snapshot=snapshot)]))
    class Database:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def get_bind(self): return NS(dialect=NS(name='sqlite'))
    monkeypatch.setattr(NewowForwardBootstrap, '_source', lambda *_: (None, dict(snapshot)))
    prepare.committed_readback(Database, record, expected_stream_id=snapshot['stream_id'])
    monkeypatch.setattr(NewowForwardBootstrap, '_source', lambda *_: (None, {**snapshot, 'seq':4}))
    with pytest.raises(ValueError, match='FORMULA_PREPARE_READBACK_DRIFT'):
        prepare.committed_readback(Database, record, expected_stream_id=snapshot['stream_id'])

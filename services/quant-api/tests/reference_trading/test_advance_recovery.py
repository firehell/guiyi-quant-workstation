"""A cancelled advance must prove its original checkpoint and frozen tail."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.market_data.newow.product_release import candidate_input_quality_policy
from app.reference_trading.advance_recovery import recover_cancelled_advance
from app.reference_trading.historical_refresh import (
    RefreshStateStore, canonical_newow_history_identity,
)
from app.reference_trading.models import ReferenceBatch, ReferenceRevision, ReferenceStream
from app.reference_trading.plan_bundle import read_plan
from app.reference_trading.planning import plan_to_dict
from app.reference_trading.service import HistoricalReferenceService
from guiyi_quant.newow.product_adapters import build_product_identity
from guiyi_quant.newow.product_contracts import ProductFrequency, ProductStrategy
from tests.newow.product_fixtures import ProductCases
from tests.reference_trading.test_bootstrap import _repository
from tests.reference_trading.test_rebuild_active_prefix import _FormatReader, _plan


class RecoveryReader(_FormatReader):
    def source_guard(self, request, *, expected_source_token):
        if not self.revalidate(request, expected_source_token=expected_source_token):
            raise ValueError('SOURCE_CHANGED')
        return nullcontext()


@pytest.fixture
def rehearsal(tmp_path, request):
    reader = RecoveryReader()
    reader.reader_version = 5
    reader.stream = canonical_newow_history_identity('rb', 'oscillation', '60m')
    reader.identity = build_product_identity(
        'rb', ProductStrategy.OSCILLATION, ProductFrequency.HOURLY,
        input_quality_policy=candidate_input_quality_policy('rb', '60m', candidate_weekly=False),
    )
    complete = ProductCases().closed(strategy='oscillation', frequency='60m')
    tail_count = getattr(request, 'param', 1)
    last = complete.bars[-1]
    extra = tuple(replace(last, bar=replace(last.bar, bar_end=last.bar.bar_end + timedelta(hours=i)))
                  for i in range(1, tail_count))
    complete = replace(complete, bars=(*complete.bars, *extra))
    reader.case = replace(complete, bars=complete.bars[:-tail_count])
    service = HistoricalReferenceService(_repository(), reader)
    initial = _plan(reader, 'build')
    assert service.execute(initial, initial.plan_hash).status == 'completed'
    reader.case = complete
    plan = _plan(reader, 'advance')
    key = reader.stream.stream_id
    store = RefreshStateStore(tmp_path / 'state.json')
    state = store.read()
    state['routes'][key] = dict(status='blocked', reason='NEWOW_READ_CANCELLED',
                                plan=plan_to_dict(plan))
    state['routes']['other'] = dict(status='blocked', reason='UNRELATED')
    store.write(state)
    return service, plan, store, key


def test_exact_reattachment_then_native_append(rehearsal):
    service, plan, store, key = rehearsal
    before = store.read()
    proof = recover_cancelled_advance(store, key, plan.plan_hash, service=service)
    assert before == store.read()
    recover_cancelled_advance(store, key, plan.plan_hash, service=service,
                              apply=True, expected_proof=proof)
    digest = store.read()['routes'][key]['recovery_archive_sha256']
    archived = read_plan(store.path.with_name(store.path.name + '.recovery-' + digest + '.json'),
                         trusted_root=store.path.parent)
    assert archived['prior'] == before['routes'][key] and archived['readback'] == proof
    expected = before['routes'][key] | dict(status='pending', reason='INTERRUPTED', recovery_archive_sha256=digest)
    assert store.read()['routes'] == {key: expected, 'other': before['routes']['other']}
    assert service.advance(plan, plan.plan_hash).status == 'completed'
    current = service._repository.read_state(key)
    assert current.revision_id == proof['revision_id']
    assert current.source_evidence['start_input_index'] == proof['consumed_inputs']
    assert current.source_evidence['end_input_index'] == proof['frozen_inputs']


@pytest.mark.parametrize('failure', [
    'source_changed', 'proof_drift', 'different_plan', 'earlier_commit',
    'forged_receipt', 'forged_watermark', 'other_frozen_receipt', 'candidate', 'other_reason', 'locked',
])
def test_unproven_boundaries_remain_blocked(rehearsal, failure):
    service, plan, store, key = rehearsal
    factory = service._repository._session_factory
    before = store.read()
    proof = recover_cancelled_advance(store, key, plan.plan_hash, service=service)
    lock = nullcontext()
    if failure == 'source_changed':
        service._reader.changed_price = True
    elif failure == 'proof_drift':
        with factory.begin() as session:
            session.get(ReferenceStream, key).row_version += 1
    elif failure == 'earlier_commit':
        assert service.advance(plan, plan.plan_hash).status == 'completed'
    elif failure == 'forged_receipt':
        with factory.begin() as session:
            batch = session.get(ReferenceBatch, proof['batch_id'])
            batch.source_evidence = {**batch.source_evidence, 'last_fingerprint': 'f' * 64}
    elif failure == 'forged_watermark':
        with factory.begin() as session:
            session.get(ReferenceBatch, proof['batch_id']).computed_through -= timedelta(days=1)
    elif failure == 'other_frozen_receipt':
        with factory.begin() as session:
            row = session.scalars(select(ReferenceBatch).where(
                ReferenceBatch.stream_id == key, ReferenceBatch.seq == proof['seq'] - 1,
            )).one()
            row.source_evidence = {**row.source_evidence, 'source_token': proof['frozen_digest']}
    elif failure == 'candidate':
        with factory.begin() as session:
            session.add(ReferenceRevision(stream_id=key, revision_id='other',
                        status='candidate', dependency_digest='c' * 64))
    elif failure == 'other_reason':
        before['routes'][key]['reason'] = 'COMMIT_OUTCOME_UNKNOWN'
        store.write(before)
    elif failure == 'locked':
        lock = store.exclusive()
    with lock, pytest.raises(ValueError):
        recover_cancelled_advance(store, key, '0' * 64 if failure == 'different_plan' else plan.plan_hash,
                                  service=service, apply=True, expected_proof=proof)
    assert store.read() == before


def test_publication_guard_and_other_route_drift_before_install(rehearsal):
    service, plan, store, key = rehearsal
    proof = recover_cancelled_advance(store, key, plan.plan_hash, service=service)
    original = store.read()['routes'][key]
    def check(frozen):
        assert frozen == plan.streams[0]
        current = store.read()
        current['routes']['other']['reason'] = 'EXTERNAL_CHANGE'
        store.write(current)
    with pytest.raises(ValueError, match='ROUTE_CHANGED'):
        recover_cancelled_advance(store, key, plan.plan_hash, service=service,
                                  apply=True, expected_proof=proof, verify_publication=check)
    assert store.read()['routes'][key] == original
    assert store.read()['routes']['other']['reason'] == 'EXTERNAL_CHANGE'


@pytest.mark.parametrize('change', ['none', 'candidate_after_prepare', 'publication_after_prepare', 'rebuild_required',
                                    'candidate_after_last', 'replacement_after_last', 'other_route_after_last'])
def test_approved_dispatch_rechecks_inside_commit_and_never_rebuilds(rehearsal, monkeypatch, change):
    from contextlib import contextmanager
    from app.reference_trading.historical_refresh import HistoricalRefresh, RefreshRoute
    from app.reference_trading.service import StreamBatchReport

    service, plan, store, key = rehearsal
    frozen = plan.streams[0]
    repository = service._repository
    proof = recover_cancelled_advance(store, key, plan.plan_hash, service=service)
    recover_cancelled_advance(store, key, plan.plan_hash, service=service, apply=True,
                              expected_proof=proof, hold_for_verified_advance=True)
    assert store.read()['routes'][key]['status'] == 'blocked'
    assert store.read()['routes'][key]['reason'] == 'VERIFIED_ADVANCE_PREPARED'
    baseline = repository.read_state(key)
    stepped = []
    def step(count):
        stepped.append(count)
        if change == 'candidate_after_prepare':
            with repository._session_factory.begin() as session:
                session.add(ReferenceRevision(stream_id=key, revision_id='competing',
                            status='candidate', dependency_digest='7' * 64))
    service._step_counter = step
    def after_last(_stage, _context):
        if change == 'candidate_after_last':
            saved = repository.read_state(key)
            repository.create_revision(key, saved.stream.row_version, 'd' * 64)
        elif change == 'replacement_after_last':
            replacement = _plan(service._reader, 'build')
            other = HistoricalReferenceService(repository, service._reader)
            assert other.execute(replacement, replacement.plan_hash).status == 'completed'
        elif change == 'other_route_after_last':
            current = store.read()
            current['routes']['other']['reason'] = 'EXTERNAL_CHANGE'
            store.write(current)
    service._after_batch = after_last
    def verify(product):
        assert product == frozen.request.identity.product
        if change == 'publication_after_prepare' and stepped:
            raise ValueError('MARKET_ARCHIVE_SOURCE_CHANGED')
    if change == 'rebuild_required':
        monkeypatch.setattr(service, '_advance_stream_loaded', lambda *args:
            StreamBatchReport(key, 'blocked', 'REBUILD_REQUIRED', 0,
                              baseline.revision_id, baseline.revision_id, None, None))
    monkeypatch.setattr(service, 'rebuild', lambda *_: pytest.fail('unexpected rebuild'))
    @contextmanager
    def components(**_):
        yield None, service
    route = RefreshRoute(frozen.request.identity, frozen.request.since, None)
    runner = HistoricalRefresh(routes=lambda: [route], endpoint=None, components=components,
                               state=store, verify_publication=verify)
    held = store.read()['routes'][key]
    runner.tick(now=frozen.request.as_of)
    assert store.read()['routes'][key] == held
    state = store.read()
    completed = runner._execute(route, frozen.target_completed_through, frozen.request.through,
                                state['routes'][key], state, frozen.request.as_of, lambda: False, None,
                                verified_advance=(plan.plan_hash, proof))
    assert completed == (change == 'none')
    if change == 'none':
        assert repository.read_state(key).checkpoint.seq > baseline.checkpoint.seq
        assert key not in store.read()['routes']
    else:
        if change.endswith('_after_last'):
            origin = repository.read_state(key, baseline.revision_id)
            assert origin.checkpoint.seq == baseline.checkpoint.seq + 1
            if change == 'replacement_after_last':
                assert repository.read_state(key).revision_id != baseline.revision_id
            if change == 'other_route_after_last':
                assert store.read()['routes']['other']['reason'] == 'EXTERNAL_CHANGE'
        else:
            assert repository.read_state(key) == baseline
        assert store.read()['routes'][key]['status'] == 'blocked'
        expected = {'candidate_after_prepare': 'REFRESH_RECOVERY_READBACK_REQUIRED',
                    'publication_after_prepare': 'MARKET_ARCHIVE_SOURCE_CHANGED',
                    'rebuild_required': 'REBUILD_REQUIRED',
                    'candidate_after_last': 'REFRESH_RECOVERY_READBACK_CHANGED',
                    'replacement_after_last': 'REFRESH_RECOVERY_READBACK_CHANGED',
                    'other_route_after_last': 'REFRESH_RECOVERY_STATE_CHANGED'}
        assert runner.last_progress['reason'] == expected[change]


@pytest.mark.parametrize('rehearsal', [3], indirect=True)
@pytest.mark.parametrize('drift', [None, 'row_version', 'candidate'])
def test_verified_successors_only_consume_own_previous_receipt(rehearsal, drift):
    from app.reference_trading.advance_recovery import VerifiedAdvance

    service, plan, store, key = rehearsal
    proof = recover_cancelled_advance(store, key, plan.plan_hash, service=service)
    verified = VerifiedAdvance(plan.streams[0], proof, lambda _: None)
    commits = []
    def after_batch(_, context):
        commits.append(context['batch_key'])
        if len(commits) == 1:
            if drift == 'row_version':
                with service._repository._session_factory.begin() as session:
                    session.get(ReferenceStream, key).row_version += 1
            elif drift == 'candidate':
                current = service._repository.read_state(key)
                service._repository.create_revision(key, current.stream.row_version, 'c' * 64)
    service._after_batch = after_batch
    report = service.advance_verified(plan, plan.plan_hash, verified)
    assert len(commits) == (1 if drift else 3)
    assert report.streams[0].reason == ('REFRESH_RECOVERY_READBACK_CHANGED' if drift else None)
    assert service._repository.read_state(key).checkpoint.seq == proof['seq'] + len(commits)

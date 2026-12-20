from dataclasses import asdict
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from app.reference_trading.bounded_recovery import BoundedForwardRecovery
from app.reference_trading.recovery_campaign import (
    AttemptProgress, RecoveryCampaignError, apply_campaign, canonical, digest,
    validate_campaign, write_once,
)
from tests.reference_trading.test_newow_worker_recovery import _setup


def frozen_one():
    factory, repo, identity, _, start, observed, _ = _setup(frequency='60m')
    endpoints = (start+timedelta(seconds=1),)
    recovery = BoundedForwardRecovery(factory, verify_gap=lambda *_:endpoints)
    plan = recovery.plan(identity.stream_id, endpoints=endpoints, trading_day=start.date(),
        observed_at=observed, expires_at=observed+timedelta(minutes=5), journal_proof={'cursor':'0-0'})
    content = json.loads(canonical({'schema_version':1,'identity':{'code':'exact'},'day':start.date().isoformat(),
        'reference_cursor':'0-0','tail_id':'1-0','groups':[{'product':identity.product,
        'routes':[identity.stream_id], 'proof':{'replay_envelopes':[],'replay_sha256':digest([])},
        'plans':[asdict(plan)]}]}))
    content['plan_hash'] = digest(content)
    return content, repo, recovery, plan, observed


def test_frozen_plan_and_attempt_are_exclusive_and_tamper_evident(tmp_path):
    frozen, _, _, _, _ = frozen_one()
    path = tmp_path/'fresh-plan.json'
    write_once(path, frozen)
    with pytest.raises(FileExistsError):
        write_once(path, frozen)
    assert len(validate_campaign(json.loads(path.read_text()), expected_hash=frozen['plan_hash'])) == 1
    altered = json.loads(path.read_text())
    altered['tail_id'] = '2-0'
    with pytest.raises(RecoveryCampaignError, match='RECOVERY_CAMPAIGN_HASH_CONFLICT'):
        validate_campaign(altered, expected_hash=frozen['plan_hash'])
    progress = AttemptProgress(tmp_path/'attempt-001', plan_hash=frozen['plan_hash'])
    progress.close()
    with pytest.raises(FileExistsError):
        AttemptProgress(tmp_path/'attempt-001', plan_hash=frozen['plan_hash'])


def test_commit_unknown_records_terminal_stop_and_does_not_process_gap_or_ack(tmp_path):
    frozen, repo, recovery, _, observed = frozen_one()
    from app.reference_trading.repository import RepositoryConflict
    calls = []
    def unknown(*args, **kwargs):
        calls.append('mutation')
        raise RepositoryConflict('RECOVERY_COMMIT_OUTCOME_UNKNOWN')
    recovery.apply = unknown
    worker = SimpleNamespace(_service_for=lambda _:calls.append('gap'), _repository=repo)
    wake = SimpleNamespace(poll=lambda:calls.append('ack'))
    progress = AttemptProgress(tmp_path/'attempt-001', plan_hash=frozen['plan_hash'])
    try:
        with pytest.raises(RepositoryConflict, match='RECOVERY_COMMIT_OUTCOME_UNKNOWN'):
            apply_campaign(frozen, recovery=recovery, worker=worker, wake=wake, progress=progress,
                now=lambda:observed, assert_guard=lambda:None)
    finally:
        progress.close()
    assert calls == ['mutation']
    events = [json.loads(line) for line in (progress.path/'progress.jsonl').read_text().splitlines()]
    assert [item['stage'] for item in events] == ['started','activation_started','stopped_no_retry']
    assert repo.forward_source_context(frozen['groups'][0]['routes'][0])[2] == 1


def test_campaign_retains_known_activation_prefix_before_later_failure(tmp_path):
    frozen, repo, recovery, plan, observed = frozen_one()
    # A failed gap stops after the real atomic activation commit; exact IDs stay readable.
    class Service:
        def process_pending(self, route):
            raise RuntimeError('gap verification failed')
    worker = SimpleNamespace(_service_for=lambda _:Service(), _repository=repo)
    progress = AttemptProgress(tmp_path/'attempt-001', plan_hash=frozen['plan_hash'])
    try:
        with pytest.raises(RuntimeError, match='gap verification failed'):
            apply_campaign(frozen, recovery=recovery, worker=worker,
                wake=SimpleNamespace(poll=lambda:pytest.fail('ack after failure')),
                progress=progress, now=lambda:observed, assert_guard=lambda:None)
    finally:
        progress.close()
    events = [json.loads(line) for line in (progress.path/'progress.jsonl').read_text().splitlines()]
    committed = [item for item in events if item['stage']=='activation_committed']
    assert len(committed) == 1
    assert recovery.readback(plan) == (committed[0]['receipt_id'], committed[0]['capture_id'])
    assert events[-1]['stage'] == 'stopped_no_retry'


def test_attempt_directory_entries_are_durable_before_return(tmp_path, monkeypatch):
    import os
    import stat
    import app.reference_trading.recovery_campaign as campaign
    original = os.fsync
    kinds = []
    def fsync(fd):
        kinds.append('directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
        original(fd)
    monkeypatch.setattr(campaign.os, 'fsync', fsync)
    progress = AttemptProgress(tmp_path/'attempt', plan_hash='a'*64)
    try:
        assert kinds == ['directory', 'file', 'directory']
        progress.record('mutation_intent')
        assert kinds[-1] == 'file'
    finally:
        progress.close()

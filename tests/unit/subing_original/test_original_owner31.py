from hashlib import sha256
import json

import pytest

from scripts.research import subing_original_owner31 as owner
from scripts.research import subing_original_combined31 as combined


def test_final_routine_sheet_is_separate_from_the_sealed_answer():
    record = owner.report()
    assert record['pending'] == [] and record['intent'] is None and record['calibration_only'] == ['15']
    assert tuple(record['answers']) == ('P17', 'P18', 'B19', 'A32', 'A33', 'A34')
    assert record['answers']['P18'] == '图一开多，图二等'
    assert '之前都是70多了' in record['answers']['A33']
    assert record['answers']['A34'] == '算近零'
    *prefix, answer = owner.verified_answers()
    assert len(prefix) == 2 and prefix[-1].recorded_at < answer.recorded_at
    assert answer.action == 'HOLD' and not answer.seen and not answer.quantity
    assert answer.transcript != owner.RULE_SHA
    with pytest.raises(ValueError, match='INVALID_OPERATION'):
        owner.independent(capture=True, render=owner.NEXT_SEAL)
    with pytest.raises(ValueError, match='INVALID_OPERATION'):
        owner.independent(render=answer.seal)


def test_exact_next_bar_follows_verified_answer_and_public_receipt():
    root = owner.follow.OUTPUT / owner.opening.digest
    body = (root / 'answer-0003.json').read_bytes()
    answer = json.loads(body)
    assert (answer['step_sha256'], answer['transcript']) == (owner.THIRD.seal, owner.THIRD.transcript)
    sealed = json.loads(owner.intake.read(root / 'step-0004.json', owner.NEXT_SEAL))
    assert sealed['parent'] == sha256(body).hexdigest()
    proof = json.loads(owner.intake.read(root / 'public/0004.receipt.json', owner.NEXT_RECEIPT))
    assert owner.RECORDED < owner.follow._time(sealed['locked_at']) < owner.follow._time(proof['rendered_at'])
    public = owner.intake.read(root / 'public/0004.html', proof['page']).decode()
    assert '2026-04-15 11:15' in public and '15m 管理' in public
    assert all(key not in public for key in ('forecast', 'given_owner_position', 'autonomous_model_decision',
                                             '2026-04-15 11:30'))


def test_real_crosses_use_only_prior_periods_and_never_open_from_range_evidence():
    report = combined.joined_signals()
    assert report['intent'] is None and report['independent_score'] is None
    assert report['sides'] == {'LONG': 35, 'SHORT': 36}
    assert report['days'] == 43 and report['crosses'] == 71
    for row in report['signals']:
        assert all(combined.facts.DT(t) < combined.facts.DT(row['at']) for t in row['upper'].values())
        assert not row['range_at_time']['witnesses']
        for key in ('point_in_time', 'calibrated_comparison'):
            assert row[key] in (row['signal']['action'], 'WAIT_OPENING_RANGE')
            if row[key] == 'WAIT_OPENING_RANGE':
                assert row['signal']['action'] in ('OPEN_SHORT', 'OPEN_LONG')
    assert report['at_time']['WAIT_OPENING_RANGE'] == 2


def test_missing_upper_cannot_validate_itself_as_latest():
    from types import SimpleNamespace

    clocks = {1: {'30m': SimpleNamespace(management_ends=(1, 2, 3))}}
    with pytest.raises(ValueError, match='SESSION_ENDPOINTS'):
        combined._schedule(clocks, {'30m': {1: {}, 3: {}}}, '30m')

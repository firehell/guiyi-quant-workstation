from hashlib import sha256
import json

import pytest

from scripts.research import subing_original_owner32 as owner


def test_only_the_fourth_hold_answer_admits_the_fifth_bar():
    answers = owner.verified_answers()
    assert len(answers) == 4 and answers[:-1] == owner.previous.verified_answers()
    fourth = answers[-1]
    assert fourth.action == 'HOLD' and not fourth.seen and fourth.quantity is None and fourth.handover_to is None
    root = owner.follow.OUTPUT / owner.opening.digest
    body = (root / 'answer-0004.json').read_bytes()
    answer = json.loads(body)
    assert (answer['step_sha256'], answer['transcript']) == (fourth.seal, fourth.transcript)
    sealed = json.loads(owner.intake.read(root / 'step-0005.json', owner.NEXT_SEAL))
    assert sealed['parent'] == sha256(body).hexdigest()
    receipt = json.loads(owner.intake.read(root / 'public/0005.receipt.json', owner.NEXT_RECEIPT))
    assert owner.RECORDED < owner.follow._time(sealed['locked_at']) < owner.follow._time(receipt['rendered_at'])
    public = owner.intake.read(root / 'public/0005.html', receipt['page']).decode()
    assert '2026-04-15 11:30' in public and '15m 管理' in public and '多仓 4 手' in public
    assert all(key not in public for key in ('forecast', 'given_owner_position', 'autonomous_model_decision',
                                             '2026-04-15 13:45'))
    with pytest.raises(ValueError, match='INVALID_OPERATION'):
        owner.independent(capture=True, render=owner.NEXT_SEAL)
    with pytest.raises(ValueError, match='INVALID_OPERATION'):
        owner.independent(render=fourth.seal)

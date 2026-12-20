import json

import pytest

from scripts.research import subing_original_examples29 as examples
from scripts.research import subing_original_owner29 as owner
from scripts.research import subing_original_review14 as review
from tests.unit.subing_original.test_original_follow import old, receipt  # noqa: F401


def test_review13_keeps_independent_answer_separate():
    result = owner.report()
    assert result['calibration_only'] == ['13'] and result['intent'] is None
    assert list(result['answers']) == ['S8', 'S9', 'B16', 'A26', 'A27', 'P14', 'T6', 'P15', 'P16']
    assert result['answers']['A27'].endswith('15分钟可以看30分钟，30看60，60看日线')
    assert owner.FIRST.action == 'HOLD' and owner.FIRST.quantity is None and not owner.FIRST.seen
    folder = owner.follow.OUTPUT / owner.previous.OPENING.digest
    raw = (folder / 'answer-0001.json').read_bytes()
    answer = json.loads(raw)
    assert answer['step_sha256'] == owner.FIRST.seal
    assert answer['recorded_at'] == result['recorded_at']
    assert answer['transcript'] == owner.FIRST.transcript
    second = json.loads(owner.previous.entries._pinned(folder / 'step-0002.json', review.SEAL))
    assert second['parent'] == owner.follow.h.digest(raw)
    assert owner.follow._time(second['locked_at']) > owner.RECORDED


def test_prior_snapshot_reads_only_anchored_steps_and_never_captures(old):  # noqa: F811
    source, args = old
    walk = owner.follow._walk
    initial = walk(*args, (), source.source, write=True)
    show = walk(*args, (), None, publish_seal=initial['sha256'])
    reply = receipt(show, 1)
    source.limit = list(sorted(source.contexts))[1]
    walk(*args, (reply,), source.source, write=True)
    with pytest.raises(ValueError, match='MISSING_REGISTERED_ANSWER'):
        walk(*args, (), None)
    assert walk(*args, (), None, snapshot_seal=initial['sha256']) == initial
    with pytest.raises(ValueError, match='WRONG_SNAPSHOT'):
        walk(*args, (), None, snapshot_seal='0'*64)
    with pytest.raises(ValueError, match='READ_ONLY'):
        walk(*args, (), source.source, snapshot_seal=initial['sha256'], write=True)
    with pytest.raises(ValueError, match='CONTINUATION_ANSWER_IDENTITY'):
        owner.follow._run(continuation_answers=(('unbound', (reply,)),))


def test_observe_vs_reject_vs_open_on_the_same_contract():
    report = examples.short_examples()
    assert report['independent_score'] is report['intent'] is None
    for key, row in report['rows'].items():
        assert row['high']['confirmed_at'] < row['market']['bar_end']
        assert row['verdict']['near_donors'] == ['K2']
        assert row['wrong_side'] != 'OPEN_SHORT'
        if key.startswith('FLAT'):
            assert examples.D(row['slope']) == 0
            assert row['verdict']['action'] == 'OBSERVE'
    assert report['rows']['RISING']['verdict']['action'] == 'DO_NOT_OPEN'
    assert report['rows']['K3']['verdict']['action'] == 'OPEN_SHORT'


def test_public_batch_uses_only_the_new_sealed_holding_and_no_draft_choices():
    raw = review.PAGE.read_text()
    assert review.prior._blind(2, review.SEAL, review.RECEIPT) in raw
    assert '2026-04-15 10:45' in raw and '持仓 02' in raw
    assert raw.count('<img ') == 8 and raw.count('<article data-id=') == 11
    assert all(term not in raw for term in ('given_owner_position', 'autonomous_model_decision', ' selected>',
                                             '2026-04-15 11:00', 'forecast'))
    assert '21:20' in raw and '22:30' in raw
    with pytest.raises(ValueError, match='REVIEW13_SEAL'):
        review.prior._blind(2, owner.FIRST.seal, review.RECEIPT)

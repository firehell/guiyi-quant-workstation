from hashlib import sha256
import json
import re

import pytest

from scripts.research import subing_original_owner30 as owner
from scripts.research import subing_original_review15 as page


def test_returned_items_are_explicit_and_not_inferred_from_the_unanswered_cards():
    reply = owner.report()
    assert reply['intent'] is None and reply['calibration_only'] == ['14']
    assert tuple(reply['answers']) == ('B17', 'B18', 'B20', 'A28', 'A29', 'A30', 'A31')
    assert reply['answers']['B17'].endswith('其实只要持仓多头，出现死叉就可以减1手')
    assert reply['pending'] == ['P17', 'P18', 'A32', 'B19']
    assert set(reply['pending']).isdisjoint(reply['answers'])


def test_only_the_answered_prefix_precedes_the_new_seal():
    first, second = owner.verified_answers()
    assert first.action == second.action == 'HOLD' and not second.seen
    assert second.quantity is None and first.recorded_at < second.recorded_at
    folder = owner.follow.OUTPUT / owner.opening.digest
    answer = (folder / 'answer-0002.json').read_bytes()
    receipt = json.loads(answer)
    assert receipt['step_sha256'] == second.seal and receipt['transcript'] == second.transcript
    assert receipt['recorded_at'] == second.recorded_at.isoformat()
    packet = json.loads(owner.intake.read(folder / 'step-0003.json', page.SEAL))
    assert packet['parent'] == sha256(answer).hexdigest()
    assert owner.follow._time(packet['locked_at']) > second.recorded_at
    with pytest.raises(ValueError, match='INVALID_OPERATION'):
        owner.independent(capture=True, render=page.SEAL)
    with pytest.raises(ValueError, match='INVALID_OPERATION'):
        owner.independent(render='invalid')


def test_review15_page_matches_the_visible_answer_boundary():
    text = page.PAGE.read_text()
    assert sha256(text.encode()).hexdigest() == '92d27d748bc2e52218e2f3fa9da995ef1cbff950f38cc12e6a5135570b45a6e7'
    assert page.form._blind(3, page.SEAL, page.RECEIPT) in text
    assert re.findall(r'<article data-id="(\w+)"', text) == ['P17', 'P18', 'B19', 'A32', 'A33', 'A34']
    assert '2026-04-15 11:00' in text and '持仓 03' in text and text.count('<img ') == 6
    assert not any(k in text for k in ('2026-04-15 11:15', 'forecast', 'autonomous_model_decision',
                                       'given_owner_position', ' selected>', ' checked>'))
    assert '165 个交易分钟' in text and '240 个交易分钟' in text
    assert '5a027f87d093' in text and page.previous_image() in text
    cards = page.boundary_cards()
    assert [row['day'] for row in cards] == ['2023-08-23', '2025-07-25']
    assert all(row['image'] in text and row['code'] not in owner.report()['answers'] for row in cards)


def test_a32_has_two_distinct_strictly_earlier_average_cases():
    a, b = page.five_comparison()
    assert a['previous'] < a['end'] < b['previous'] < b['end']
    assert a['ema'] < a['close'] < a['sma']
    assert max(b['ema'], b['sma']) < b['close']

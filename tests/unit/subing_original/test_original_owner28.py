from contextlib import contextmanager
from datetime import date
import json

import pytest

from scripts.research import subing_original_owner28 as owner
from scripts.research.subing_original_follow import _walk
from tests.unit.subing_original.test_original_follow import old  # noqa: F401


def test_replies_are_pinned_and_not_in_the_blind_entry_score(monkeypatch):
    results = owner.report()
    answers = results['answers']
    assert len(answers) == 20
    assert answers['A24'].splitlines() == ['可以沿用', '等待']
    assert '不用考虑缩量' in answers['A23'] and '距离0轴远' in answers['S7']
    assert all(answers[f'K{i}'] == '近零｜开空｜' for i in range(1, 9))
    assert 'K01' not in answers and results['intent'] is None
    monkeypatch.setattr(owner, 'RULE_SHA', owner.SHORT_SHA)
    with pytest.raises(ValueError, match='ORIGINAL27_SHEET'):
        owner.report()


def test_owner_opening_was_after_publication_and_matches_the_original_text():
    e, receipt = owner.entries, owner.OPENING
    reply = e._answer(receipt, receipt)
    original = (e.ANSWERS / (reply['owner_source_sha256'] + '.txt')).read_text()
    assert original.splitlines() == [f'苏冰 Original · 独立图 02 · {receipt.case_sha256[:12]}',
                                    '[N1] 算近零', '[N2] 开多', '[N3] 开多']
    assert reply['choices'] == dict(near='算近零', actual='开多', equal='开多') and not reply['seen']
    assert receipt.day == date(2026, 4, 15)
    folder = e.continuation.OUT / owner.review.PARENT
    question = json.loads(e._pinned(folder / 'blind/2026-04-15.json', receipt.case_sha256))
    view = json.loads(e._pinned(folder / 'public/02.receipt.json', receipt.public_receipt_sha256))
    assert e._time(question['sealed_at']) < e._time(view['rendered_at']) < receipt.recorded_at
    assert view['seal_sha256'] == receipt.case_sha256
    assert e._pinned(folder / 'public/02.png', view['image_sha256'])
    scored = e._assess(question, view, receipt, reply)
    assert [scored[k]['columns']['primary']['outcome'] for k in ('near', 'actual', 'equal')] == [
        'AGREE', 'DISAGREE', 'DISAGREE']
    with pytest.raises(ValueError, match='CAPTURE_BEFORE_RENDER'):
        owner.independent(capture=True, render=receipt.case_sha256)


def test_catalog_reconnect_retains_the_entire_failed_attempt(old):  # noqa: F811
    from app.market_data.research_inputs import ResearchInputError

    @contextmanager
    def offline():
        raise ResearchInputError('FULL_BLIND_HOLDING_CATALOG_UNREACHABLE')
        yield

    source, args = old
    failed = _walk(*args, (), offline, write=True)
    path = args[0] / 'opening.json'
    raw = path.read_bytes()
    assert failed['status'] == 'DATA_INSUFFICIENT'
    assert _walk(*args, (), None) == failed
    with pytest.raises(ValueError, match='STILL_UNREACHABLE'):
        _walk(*args, (), offline, write=True)
    ready = _walk(*args, (), source.source, write=True)
    assert ready['status'] == 'AWAITING_ANSWER'
    assert path.read_bytes() == raw and source.opens == 1
    assert json.loads((path.parent / 'opening-reconnected.json').read_bytes())['prior'] == failed['sha256']
    assert ready == _walk(*args, (), None)
    assert not (path.parent / 'step-0002.json').exists()
    path.write_bytes(raw + b' ')
    with pytest.raises(ValueError, match='QUESTION_DRIFT'):
        _walk(*args, (), None)


def test_drifted_failed_packet_cannot_trigger_a_new_market_lookup(old):  # noqa: F811
    from app.market_data.research_inputs import ResearchInputError

    @contextmanager
    def offline():
        raise ResearchInputError('FULL_BLIND_HOLDING_CATALOG_UNREACHABLE')
        yield

    source, args = old
    _walk(*args, (), offline, write=True)
    path = args[0] / 'opening.json'
    data = json.loads(path.read_bytes())
    data['packet']['model_commit'] = 'earlier'
    path.write_bytes(owner.follow.h.encoded(data))
    with pytest.raises(ValueError, match='FOLLOW_FIRST_DRIFT'):
        _walk(*args, (), source.source, write=True)
    assert not source.opens and not (path.parent / 'opening-reconnected.json').exists()


def test_post_answer_uses_strictly_prior_bars_and_never_supplants_seals():
    from scripts.research import subing_original_recheck28 as recheck

    result = recheck.replay()
    assert result['independent_score'] is result['intent'] is None
    first, second = result['after_answers'].values()
    assert first['upper'] == ['-0.214346', '-0.967613']
    assert second['upper'] == ['0.366798', '0.448551']
    for row in (first, second):
        for lane, value in row['scenarios'].items():
            assert value['action'] == 'OPEN_LONG' and value['near_donors']
            assert value['counterfactual'] == (lane == 'equal')
            assert value['intent'] is None


def test_review13_uses_only_the_sealed_public_chart_and_blank_fields():
    from scripts.research import subing_original_review13 as page

    raw = page.PAGE.read_text()
    assert page._blind() in raw
    assert raw.count('<img ') == 3 and raw.count('<article data-id=') == 9
    assert page.SEAL[:12] in raw and '2026-04-15 10:15' in raw
    assert all(name not in raw for name in ('autonomous_model_decision', 'given_owner_position', 'forecast',
                                             '10:30 北京时间', ' selected>'))

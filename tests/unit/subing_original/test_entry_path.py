"""Exercise future-capable entry plumbing on old open development tapes and synthetic receipts."""
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
import json

import pytest

from scripts.research import subing_original_entry_path as path


def _forbidden(*args, **kwargs):
    pytest.fail('market data or unanswered archive accessed')


def _answer(leg, case_hash, *, choices=None, seen=False, time=None, day=date(2026, 3, 25)):
    stamp = datetime.now(UTC) if time is None else time
    image_receipt = path.h.digest(leg.image.with_suffix('.receipt.json').read_bytes())
    original = b'synthetic test transcript'
    origin = path.h.digest(original)
    result = {'number': leg.number, 'day': day.isoformat(), 'case_sha256': case_hash,
              'public_receipt_sha256': image_receipt, 'recorded_at': stamp.isoformat(),
              'owner_source_sha256': origin, 'seen': seen, 'choices': choices or {}}
    content = path.h.encoded(result)
    identity = path.h.digest(content)
    path.ANSWERS.mkdir(exist_ok=True)
    (path.ANSWERS / f'{origin}.txt').write_bytes(original)
    (path.ANSWERS / f'{identity}.json').write_bytes(content)
    return path.EntryReceipt(leg.number, day, case_hash, image_receipt, identity, stamp)


@pytest.fixture
def old_tape(tmp_path, monkeypatch):
    opened = path.w.OUTPUT / 'development'
    assert path.owner.first.check.verify('development', path.owner.first.check.DEVELOPMENT_LAST)
    monkeypatch.setattr(path.continuation, 'END', date(2026, 3, 27))
    monkeypatch.setattr(path.continuation, 'OUT', tmp_path / 'continuation')
    monkeypatch.setattr(path, 'ANSWERS', tmp_path / 'answers')
    monkeypatch.setattr(path, 'RECEIPTS', ())
    monkeypatch.setattr(path, '_draft_image', lambda b, n: path.h.encoded(dict(day=b['case'], number=n)))
    start = datetime.now(UTC) - timedelta(hours=1)
    leg = path._leg(2, date(2026, 3, 18), 'a' * 64, start, {'old_open_fixture': True})
    assert leg is not None
    first_question = dict(number=1, day='2026-03-18', case_sha256='d' * 64, assessment={
        'near': {'status': 'PENDING'}, 'equal': {'status': 'PENDING'},
        'actual': {'status': 'SCORED', 'human': 'OBSERVE',
                   'columns': {'primary': {'prediction': 'ABSTAIN', 'outcome': 'ABSTAIN'}}},
    })
    monkeypatch.setattr(path, '_first', lambda: path._State('NEXT_ENTRY', (first_question,), leg))
    calls = []

    def source(key, **kwargs):
        calls.append(key)
        assert kwargs['cases'] == {key: date.fromisoformat(key)} and key <= '2026-03-27'
        return json.loads((opened / f'{key}.json').read_bytes())['input']

    monkeypatch.setattr(path.w.blind, 'read_case', source)
    return leg, calls, source


def test_unanswered_cannot_read_or_progress(monkeypatch, tmp_path):
    monkeypatch.setattr(path.owner, 'RECEIPTS', ())
    monkeypatch.setattr(path, 'RECEIPTS', ())
    monkeypatch.setattr(path.owner, '_archive', _forbidden)
    monkeypatch.setattr(path.continuation, 'OUT', tmp_path / 'no-side-effects')
    monkeypatch.setattr(path.w.blind, 'read_case', _forbidden)
    assert path.report()['route'] == 'WAIT_FOR_INDEPENDENT_N2'
    assert path.report()['questions'] == []
    assert path.next_entry() is None
    assert path.capture() == {'status': 'WAIT_FOR_INDEPENDENT_N2', 'sha256': None}
    with pytest.raises(ValueError, match='OPENING_STILL_SEALED'):
        path.verified_opening()
    with pytest.raises(ValueError, match='RENDER_LOCK'):
        path.render('a' * 64)
    assert not path.continuation.OUT.exists()


def test_old_tape_everyday_chain_and_two_real_volume_routes(old_tape, monkeypatch):
    leg, calls, source = old_tape
    assert path.next_entry()['days'][0] == '2026-03-19'
    assert not leg.root.is_dir() and not calls
    first = path.capture()
    assert first['status'] == 'ENTRY' and calls == [d.isoformat() for d in leg.days[:7]]
    assert calls[-1] == '2026-03-25'
    monkeypatch.setattr(path.w.blind, 'read_case', _forbidden)
    assert path.capture() == first
    assert len(path.report()['questions']) == 1
    with pytest.raises(ValueError, match='RENDER_LOCK'):
        path.render('b' * 64)
    assert not leg.image.exists()
    assert path.render(first['sha256']) == leg.image
    second_receipt = _answer(leg, first['sha256'], choices={'actual': '先观察', 'equal': '开多'})
    monkeypatch.setattr(path, 'RECEIPTS', (second_receipt,))
    second_scored = path.report()
    assert second_scored['route'] == 'NEXT_ENTRY'
    assert second_scored['human_actual'] == {'open_long': 0, 'no_position': 2}
    assert second_scored['metrics']['primary']['actual']['eligible'] == 2
    assert second_scored['metrics']['primary']['actual']['abstain'] >= 1
    assert second_scored['metrics']['primary']['equal']['eligible'] == 1
    assert second_scored['questions'][-1]['assessment']['near'] == {'status': 'PENDING'}
    next_ = path.next_entry()
    assert next_['number'] == 3 and next_['directory'].name == second_receipt.digest
    assert next_['days'] == ('2026-03-26', '2026-03-27')
    monkeypatch.setattr(path.w.blind, 'read_case', source)
    third = path.capture()
    assert third['status'] == 'ENTRY' and calls[-1] == '2026-03-26'
    assert '2026-03-27' not in calls
    monkeypatch.setattr(path.w.blind, 'read_case', _forbidden)
    assert path.render(third['sha256']).name == '03.png'
    third_leg = path._walk().next_leg
    third_receipt = _answer(third_leg, third['sha256'], choices={'actual': '开多'}, day=date(2026, 3, 26))
    monkeypatch.setattr(path, 'RECEIPTS', (second_receipt, third_receipt))
    terminal = path.report()
    assert terminal['route'] == 'PREPARE_FOUR_LOT_REPLAY'
    assert terminal['human_actual'] == {'open_long': 1, 'no_position': 2}
    assert sum(terminal['metrics']['primary']['actual'][k] for k in ('agree', 'abstain', 'disagree')) == 3
    assert path.next_entry() is None
    assert path.capture() == {'status': 'PREPARE_FOUR_LOT_REPLAY', 'sha256': None}
    chart, model, identity, forecast = path.verified_opening()
    assert chart['case'] == '2026-03-26' and chart['cutoff'] == chart['context'][-1]['bar_end']
    assert identity['entry_recorded_at'] == third_receipt.recorded_at.isoformat() and identity['question_number'] == 3
    assert identity['entry_model_freeze_sha256'] == path.owner.first.check.LOCK
    assert identity['case_sha256'] == third['sha256'] and identity['entry_owner_sha256'] == third_receipt.digest
    assert forecast['status'] == model['status']
    assert model['intent'] is None or model['intent']['bar_end'] == chart['cutoff']
    monkeypatch.setattr(path, 'RECEIPTS', (second_receipt, third_receipt, third_receipt))
    with pytest.raises(ValueError, match='REGISTRATION_ORDER'):
        path.report()


def test_seen_uncertain_and_equal_open_do_not_advance(old_tape, monkeypatch):
    leg, _, _ = old_tape
    first = path.capture()
    path.render(first['sha256'])
    monkeypatch.setattr(path.w.blind, 'read_case', _forbidden)
    for choices, seen, disposition in [({'actual': '不确定', 'equal': '开多'}, False, 'UNCERTAIN'),
                                       ({'actual': '开多'}, True, 'SEEN'),
                                       ({'equal': '开多'}, False, 'PENDING')]:
        answer = _answer(leg, first['sha256'], choices=choices, seen=seen)
        monkeypatch.setattr(path, 'RECEIPTS', (answer,))
        review = path.report()
        assert review['questions'][-1]['assessment']['actual'] == {'status': disposition}
        assert review['route'] == 'WAIT_FOR_INDEPENDENT_ENTRY'
        assert review['human_actual'] == {'open_long': 0, 'no_position': 1}
        with pytest.raises(ValueError, match='OPENING_STILL_SEALED'):
            path.verified_opening()


def test_chain_cannot_skip_or_adopt_wrong_publication(old_tape, monkeypatch):
    leg, _, _ = old_tape
    result = path.capture()
    path.render(result['sha256'])
    monkeypatch.setattr(path.w.blind, 'read_case', _forbidden)
    answer = _answer(leg, result['sha256'], choices={'actual': '放弃这次机会'})
    skip_first = _answer(leg, result['sha256'], choices={'actual': '放弃这次机会'}, day=date(2026, 3, 26))
    monkeypatch.setattr(path, 'RECEIPTS', (skip_first,))
    with pytest.raises(ValueError, match='FIRST_COMPLETED_SIGNAL'):
        path.report()
    for wrong, reason in ((replace(answer, number=3), 'REGISTRATION_ORDER'),
                          (replace(answer, day=date(2026, 3, 26)), 'ANSWER_IDENTITY'),
                          (replace(answer, digest='a' * 10), 'REGISTRATION_ORDER')):
        monkeypatch.setattr(path, 'RECEIPTS', (wrong,))
        with pytest.raises(ValueError, match=reason):
            path.report()
    monkeypatch.setattr(path, 'RECEIPTS', (answer,))
    anchor = leg.root / 'source.json'
    original_anchor = anchor.read_bytes()
    anchor.write_bytes(original_anchor + b'\n')
    with pytest.raises(ValueError, match='EXISTING_CONFLICT'):
        path.report()
    anchor.write_bytes(original_anchor)
    original = leg.image.with_suffix('.receipt.json').read_bytes()
    leg.image.with_suffix('.receipt.json').write_bytes(original + b'\n')
    with pytest.raises(ValueError, match='DIGEST'):
        path.report()
    leg.image.with_suffix('.receipt.json').write_bytes(original)
    leg.image.write_bytes(b'synthetic substituted image')
    with pytest.raises(ValueError, match='DIGEST'):
        path.report()


def test_publication_must_precede_the_answer(old_tape, monkeypatch):
    leg, _, _ = old_tape
    result = path.capture()
    path.render(result['sha256'])
    public = json.loads(leg.image.with_suffix('.receipt.json').read_bytes())
    answer = _answer(leg, result['sha256'], choices={'actual': '开多'}, time=datetime.fromisoformat(public['rendered_at']))
    monkeypatch.setattr(path, 'RECEIPTS', (answer,))
    with pytest.raises(ValueError, match='PUBLICATION_ORDER'):
        path.report()
    later = datetime.now(UTC)
    answer = _answer(leg, result['sha256'], choices={'actual': '开多'}, time=later)
    monkeypatch.setattr(path, 'RECEIPTS', (answer,))
    monkeypatch.setattr(path, '_draft_image', lambda *_: b'wrong chart even with digest-verified publication')
    with pytest.raises(ValueError, match='WRONG_QUESTION_IMAGE'):
        path.report()


def test_first_opening_delegates_without_visiting_market_or_holding_files(monkeypatch, tmp_path):
    owner_chart = b'authorized first case'
    author_reply = path.h.encoded({'recorded_at': '2026-12-12T01:00:00+00:00'})
    public = tmp_path / '01.json'
    public.write_bytes(b'authorized public receipt')
    monkeypatch.setattr(path.owner.first, 'PUBLIC', tmp_path)
    monkeypatch.setattr(path, '_walk', lambda: path._State('PREPARE_FOUR_LOT_REPLAY'))
    monkeypatch.setattr(path.owner, 'verified_opening', lambda: (owner_chart, author_reply))
    monkeypatch.setattr(path.bridge.holding, 'readonly_source', _forbidden)

    def verify(c, a, ah, r):
        assert (c, a, ah, r) == (owner_chart, author_reply, path.h.digest(author_reply), public.read_bytes())
        return {'case': path.bridge.CASE}, {'status': 'WAIT_EVIDENCE', 'intent': None}, {'case_sha256': '1' * 64}, {'status': 'WAIT_EVIDENCE'}

    monkeypatch.setattr(path.bridge, '_sealed_opening', verify)
    chart, _, identity, _ = path.verified_opening()
    assert chart['case'] == path.bridge.CASE
    assert identity['question_number'] == 1 and identity['entry_recorded_at'] == '2026-12-12T01:00:00+00:00'


def test_only_signals_strictly_after_research_exit_can_resume(old_tape, monkeypatch):
    from scripts.research import subing_original_follow as follow

    _, calls, _ = old_tape
    previous = path._first()
    clock = datetime.now(UTC) - timedelta(minutes=5)
    projection = dict(position=dict(quantity=0, pending=None), pending_open=False,
                      fills=[dict(action="CLEAR", contract="JM2605", fill_at="2026-03-25T15:00:00+08:00")])
    terminal = dict(status="FLAT", complete_chain=True, sha256="e"*64, locked_at=clock.isoformat(),
                    final={"2026-03-18-holding-owner": projection})
    state = follow._resume_entry(previous, terminal, clock - timedelta(seconds=1))
    result = path._capture(state)
    assert result["status"] == "ENTRY" and calls[-1] == "2026-03-26" and "2026-03-27" not in calls
    leg = state.next_leg
    assert (leg.root / "blind/2026-03-25.json").is_file()
    monkeypatch.setattr(path.w.blind, "read_case", _forbidden)
    assert path._render(state, result["sha256"]) == leg.image
    projection["position"]["quantity"] = 1
    with pytest.raises(ValueError, match="EXIT_NOT_FILLED"):
        follow._resume_entry(previous, terminal, clock - timedelta(seconds=1))

"""Synthetic form checks are isolated from signed archives and human scores."""
from datetime import UTC, datetime, timedelta
import json

import pytest

from scripts.research import subing_original_review10 as page


def _sample():
    now = datetime.now(UTC)
    result = {name: {case: dict(intent=None, status=status, geometry='UNPROVEN' if name == 'strict' else 'NEAR',
                                counterfactual=case == 'equal') for case in ('actual', 'equal')}
              for name, status in (('strict', 'WAIT_EVIDENCE'), ('research', 'OPEN_SHORT'))}
    return page.score._Paper('e' * 64, now - timedelta(seconds=3), now - timedelta(seconds=2),
                             {key: page._fields(dict(intent=None, **result)) for key in ('U01', 'U02', 'U03')})


def _answers(paper, lines, *, at=None):
    raw = (page.HEADER + paper.seal[:12] + '\n' + lines).encode()
    return page._evaluate(paper, raw, at or datetime.now(UTC))


def test_never_reveal_unanswered_or_seen_cells_and_keep_abstentions():
    paper = _sample()
    assert 'prediction' not in json.dumps(page._evaluate(paper))
    first = _answers(paper, '[U01] 近零 / 观察 / 开空 ｜图例\n[U02] 偏远 / 放弃 / 放弃 · 已见')
    assert first['metrics']['strict']['actual'] == dict(eligible=1, agree=0, disagree=0, abstain=1)
    assert first['metrics']['research']['actual']['disagree'] == 1
    assert first['metrics']['research']['equal']['agree'] == 1
    assert first['items']['U02']['near'] == {'status': 'SEEN'}
    assert first['items']['U03']['actual'] == {'status': 'PENDING'}
    other = _answers(paper, '[U01] 未审\n[U02] 不确定 / 不确定 / 不确定')
    assert other['state'] == 'NO_ELIGIBLE_JUDGMENT'
    assert 'prediction' not in json.dumps(other)


@pytest.mark.parametrize('lines', ['[K01] 未审', '[U02] 未审', '[U01] 未审\n[U01] 未审',
                                   '[U01] 近零 / 开多 / 观察', '[U01] 近零 / 开空'])
def test_wrong_order_scope_or_label_rejected(lines):
    with pytest.raises(ValueError):
        _answers(_sample(), lines)


def test_receipt_and_answer_clocks_are_strict(tmp_path, monkeypatch):
    monkeypatch.setattr(page, 'OUT', tmp_path)
    paper = _sample()
    with pytest.raises(ValueError, match='ANSWER_ORDER'):
        _answers(paper, '[U01] 未审', at=paper.rendered_at)
    with pytest.raises(ValueError, match='HEADER'):
        page._evaluate(paper, (page.HEADER + 'a'*12 + '\n[U01] 未审').encode(), datetime.now(UTC))
    lock, at = page._stage('p.json', {'id': 1}, write=True)
    assert page._stage('p.json', {'id': 1}, write=True) == (lock, at)
    with pytest.raises(ValueError, match='DRIFT'):
        page._stage('p.json', {'id': 1}, write=False, after=at)
    with pytest.raises(ValueError, match='DRIFT'):
        page._stage('p.json', {'id': 2}, write=True)
    assert page.old.digest((tmp_path / 'p.json').read_bytes()) == lock


def test_order_intent_or_swapped_actual_must_be_rejected():
    with pytest.raises(ValueError, match='INTENT'):
        page._fields({'intent': 'OPEN_SHORT'})
    with pytest.raises(ValueError, match='FORECAST'):
        page._fields({'intent': None, 'strict': {'actual': {'intent': None, 'counterfactual': True}}})


def test_archived_paper_rebuilds_with_no_training_days_or_embedded_predictions():
    proof, paper = page.run()
    assert proof['count'] == 6
    assert proof['seal'] == '5926b413df313632b2c8e2cba939dcbb63f14fe942b9f30486b2d395151fbde7'
    assert proof['receipt'] == '419117047243480372649a66bbb171220cc08f06e319c4deb080ea734d5d959a'
    assert page._evaluate(paper)['cell_status_counts'] == {'PENDING': 18}
    html = (page.OUT / 'public/review-10.html').read_text()
    assert not any(s in html for s in ('OPEN_SHORT', 'WAIT_EVIDENCE', 'DO_NOT_OPEN', 'geometry_donors',
                                       'forecasts', 'short05_seal_sha256', 'eligible_donors'))
    cards = json.JSONDecoder().raw_decode(html.split('const cards=', 1)[1])[0]
    assert len(cards) == 6
    assert all(set(row) == {'title', 'end', 'day', 'backgrounds', 'cross', 'ratio', 'image'} for row in cards)
    assert all(all(item['time'] < row['end'] for item in row['backgrounds']) for row in cards)
    scope = {(r['title'].split()[0], r['title'].split()[-2]) for r in cards}
    assert scope == {('焦煤', '30'), ('焦煤', '60'), ('纯碱', '30')}
    training = json.loads((page.OUT / 'private/rules.json').read_bytes())['data']['model']['examples']
    origins = {e['event_id'] for e in training}
    events = page.market.load(expected_sha256=page.old.ARCHIVE)['events']
    seen = set()
    for key in origins:
        event = events[key]
        for bars in (event['context'], *event['higher'].values()):
            seen.update((event['product'], r['trading_day']) for r in bars)
    for row in cards:
        key = ('jm' if row['title'].startswith('焦煤') else 'sa', row['day'])
        assert key not in seen
        seen.add(key)


def test_registered_scores_only_extend_original_transcripts(tmp_path):
    from scripts.research import subing_original_owner23 as owner

    paper = _sample()

    def register(lines, milliseconds):
        raw = (page.HEADER + paper.seal[:12] + '\n' + lines).encode()
        digest = page.old.digest(raw)
        (tmp_path / (digest + '.txt')).write_bytes(raw)
        return owner.Receipt(digest, paper.rendered_at + timedelta(milliseconds=milliseconds))

    first = register('[U01] 近零 / 观察 / 开空', 10)
    second = register('[U01] 近零 / 观察 / 开空\n[U02] 未审', 20)
    changed = register('[U01] 近零 / 开空 / 开空\n[U02] 未审', 20)
    assert owner._reconcile(paper, tmp_path, ())['state'] == 'PENDING'
    result = owner._reconcile(paper, tmp_path, (first, second))
    assert result['sources']['U01']['digest'] == first.sha256
    assert result['sources']['U02']['digest'] == second.sha256
    assert result['pending'] == ['U03'] and result['intent'] is None
    with pytest.raises(ValueError, match='CHANGED_OR_REPEATED'):
        owner._reconcile(paper, tmp_path, (first, changed))
    with pytest.raises(ValueError, match='RECEIPT'):
        owner._reconcile(paper, tmp_path, (second, first))
    (tmp_path / (first.sha256 + '.txt')).write_bytes(b'invalid')
    with pytest.raises(ValueError, match='SEAL_DRIFT'):
        owner._reconcile(paper, tmp_path, (first,))

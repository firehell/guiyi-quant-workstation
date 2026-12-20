"""Read-only Original source concordance. No labels returned to the decision kernel."""

from __future__ import annotations

import base64
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from scripts.research import subing_original_review02_answers as second
from scripts.research import subing_original_review03_answers as third

ARCHIVE = Path('/Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined')
RULES = 'f9a030b0a423744b7118aaf7c1422a2f4f479bd7136664e1060d78b1ee6ab243'
MATRIX = '15446cfc3b9520109fb0454ffe8a2aacaf21b6317f5291926d5c3a4aa248664d'
FIRST = '29238d4138f7d81d39dc8389636533552ed9269df0bdb93a43b68b37b5a1eb3b'
CHART_REPLAYS = {
    '02/replay/entry-v6.json': '3d763ded292c292b958236ee85ff0cd9cb574627041d582eb8141391c283c936',
    'holding-v4.json': '98c14a97b5d371028f6a90ab92ce201721532fceb8c1beaf0dce866c73894822',
    '03/replay.json': '9b7a060b44b9ea04d075284b8768b570a427fb16a852c5e70a8fdb0b7fb4b93b',
}


def _load(base, path, digest):
    return json.loads(second._checked_bytes(base, Path(path), digest))


def course_index(base=ARCHIVE):
    rules = _load(base, 'rules.json', RULES)
    matrix = _load(base, 'research/strategy-stage-a-20261108/rule-code-matrix.json', MATRIX)
    index = {}
    for rule, row in zip(rules, matrix, strict=True):
        key = rule['id']
        ids = set(rule['evidence_ids'])
        card = base / 'rules' / f'{key}.md'
        text = card.read_text(encoding='utf-8')
        if (key in index or key != row['rule_id'] or row['course'] != rule['course']
                or rule['claim'] != row['archived_claim'] or rule['claim'] not in text
                or not ids or ids != set(row['evidence_ids']) or ids != {i['id'] for i in rule['evidence']}
                or not all(item in text for item in ids) or rule['audio_heard'] is not False):
            raise ValueError(f'COURSE_MISMATCH {key}')
        index[key] = dict(course=rule['course'], title=rule['title'], evidence=sorted(ids),
                          card=str(card), source=rule['source_basis'], audio_verified=False,
                          speaker=rule['speaker_attribution'], limits=rule['semantic_decision'],
                          legacy_scope=row['implementation_disposition'])
    if len(index) != 132 or {item['course'] for item in index.values()} != set(range(1, 24)):
        raise ValueError('COURSE_SCOPE')
    return index


def _first(root):
    receipt = _load(root, second.DIRECTORY / 'owner-review-01.json', FIRST)
    for filename, digest in receipt['source_sha256'].items():
        second._checked_bytes(root, Path(filename), digest)
    html = (root / second.DIRECTORY / 'review-01.html').read_text(encoding='utf-8')
    images, _ = json.JSONDecoder().raw_decode(html.split('images=', 1)[1])
    actual = {name: sha256(base64.b64decode(uri.split(',', 1)[1], validate=True)).hexdigest()
              for name, uri in images.items()}
    if actual != receipt['images_sha256']:
        raise ValueError('REVIEW01_IMAGES')
    return receipt


def _merge(index, receipt, groups, number):
    if (receipt['original_blind_scoring'] is not False or receipt['mode'] != 'OWNER_APPROVED_AFTER_DRAFT'
            or datetime.fromisoformat(receipt['recorded_at']).utcoffset() is None):
        raise ValueError('REVIEW_IDENTITY')
    seen = set()
    for _, _, rows in groups:
        for key, title, scenario, draft, pictures, *_ in rows:
            answer = receipt['answers'][key]
            if (key in seen or not draft or title != answer['title']
                    or scenario != answer.get('scenario', scenario)):
                raise ValueError(f'QUESTION_MISMATCH {key}')
            seen.add(key)
            if key in receipt.get('unreviewed', ()):
                if answer['status'] != 'UNREVIEWED' or 'response' in answer:
                    raise ValueError('UNREVIEWED_WITH_ANSWER')
                continue
            if key in index or answer['status'] != 'APPROVED' or answer['response'] != draft:
                raise ValueError(f'ANSWER_MISMATCH {key}')
            index[key] = dict(title=title, input=scenario, pictures=pictures,
                              owner=answer['response'], recorded_at=receipt['recorded_at'],
                              sheet=f'review-{number}.html', answer=f'owner-review-{number}.json',
                              comparison='APPROVED_AFTER_DRAFT', blind_score=None, replays=[])
    if seen != set(receipt['answers']):
        raise ValueError('REVIEW_INCOMPLETE')


def _attach_charts(index, root):
    entries, holding, last = [_load(root, second.DIRECTORY / path, digest)
                              for path, digest in CHART_REPLAYS.items()]
    for file, group, rows in (
        ('02/replay/entry-v6.json', 'earlier_opened_calibration', entries['earlier_opened_calibration']),
        ('02/replay/entry-v6.json', 'review02', entries['review02']),
        ('03/replay.json', 'entry/cases', last['entry']['cases']),
    ):
        for name, case in rows.items():
            key = name.split('_')[0].rstrip('abc')
            if key not in index:
                continue
            modes = case.get('forecasts', {})
            decisions = {mode: {scenario: (result['status'], result.get('conditional_action'))
                                for scenario, result in forecasts.items()}
                         for mode, forecasts in modes.items()}
            index[key]['replays'].append(dict(path=f'{file}#/{group}/{name}', cutoff=case['cutoff'],
                                               decisions=decisions, geometry=case.get('evidence')))
    for key, case in holding['review02'].items():
        index[key]['replays'].append(dict(path=f'holding-v4.json#/review02/{key}',
                                           cutoff=case['market_cutoffs'], position=case['position_mode'],
                                           previous=case['prior_review02_draft_replay'], current=case['v4']))
    for group in ('position', 'profiles'):
        for key in last[group]['cases']:
            index[key]['replays'].append(dict(path=f'03/replay.json#/{group}/cases/{key}',
                                               comparison='SCOPED_POST_ANSWER_ONLY'))


def calibration_index(root=second.ROOT):
    index = {}
    for number, receipt in zip(('01', '02', '03'), (_first(root), second.read_answers(root=root),
                                                      third.read_answers(root=root)), strict=True):
        html = (root / second.DIRECTORY / f'review-{number}.html').read_text(encoding='utf-8')
        groups, _ = json.JSONDecoder().raw_decode(html.split('const groups=', 1)[1])
        _merge(index, receipt, groups, number)
    if len(index) != 38 or any(index[i]['sheet'] != 'review-03.html' for i in second.UNREVIEWED_IDS):
        raise ValueError('REVIEW_COVERAGE')
    _attach_charts(index, root)
    return index


def build():
    courses = course_index()
    notes = calibration_index()
    ids = [key for card in courses.values() for key in card['evidence']]
    return dict(summary=dict(cards=len(courses), lessons=len({row['course'] for row in courses.values()}),
                             references=len(ids), unique_references=len(set(ids)),
                             approvals=Counter(row['sheet'] for row in notes.values()),
                             independent_cases_from_reviews=0),
                sources=dict(rules=RULES, matrix=MATRIX,
                             reviews=[FIRST, second.ANSWERS_SHA256, third.ANSWERS_SHA256],
                             replays=CHART_REPLAYS), courses=courses, calibration=notes)


if __name__ == '__main__':
    print(json.dumps(build(), ensure_ascii=False, sort_keys=True, indent=2))

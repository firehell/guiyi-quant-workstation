"""Score the six locked Original 35 charts against the received batch reply."""

from collections import Counter
from datetime import datetime
from decimal import Decimal as D
import json
import re

from scripts.research import subing_original_blind_score18 as score
from scripts.research import subing_original_owner18 as owner
from scripts.research import subing_original_short35 as frozen


SEAL = '69fa6734ffa773cae21ed737f7fc94906548c5e1252acbd8e812247c0656e807'
RULES = 'ac299a02a4fa03a810e74c9ab75f03e6a2ab06d2708acfa379457e2ab132ed0d'
PUBLIC = 'ec6629fcfe9d78e32ccba964c1ff0bac61dacf9203215479ac44a3feaacc742a'
RAW = '24f1b6bb3cf19db735322514e1da89ef12a572a663b1905c895b745baec53e05'
RECORDED_AT = datetime.fromisoformat('2026-12-13T12:13:50+00:00')
ANSWER = frozen.ROOT / f'output/subing-original-owner-review/{RAW}.txt'
OUTPUT = frozen.ROOT / 'output/subing-original-evidence-39/short/report.json'
HEADER = '苏冰 Original · 空头独立对照 35 · '
FIELDS = {'near': score.NEAR_CHOICE, 'actual': score.SHORT_CHOICE, 'equal': score.SHORT_CHOICE}
KEYS = tuple(f'V{i:02d}' for i in range(1, 7))


def parse_answer(raw, seal):
    lines = raw.decode().strip().splitlines()
    matches = [index for index, line in enumerate(lines) if line == HEADER + seal[:12]]
    if len(matches) != 1 or any(line.startswith(('[V', HEADER)) for line in lines[:matches[0]]):
        raise ValueError('SHORT39_TRANSCRIPT_HEADER_OR_SCOPE')
    start = matches[0]
    answers = {}
    for line in lines[start + 1:]:
        match = re.fullmatch(r'\[(V\d{2})\] (.+)', line)
        if match is None or len(answers) >= len(KEYS) or match[1] != KEYS[len(answers)]:
            raise ValueError('SHORT39_TRANSCRIPT_ITEM_ORDER_OR_SCOPE')
        answers[match[1]] = owner._short_choice(*match.groups())
    return answers, start


def _cells(record):
    actual, equal = (record['forecasts'][field] for field in ('actual', 'equal'))
    if (actual['geometry'] != equal['geometry'] or actual['counterfactual'] is not False
            or equal['counterfactual'] is not True or equal['volume_ratio'] != '1'
            or any(row['intent'] is not None or row['near_donors'] or row['far_donors'] for row in (actual, equal))):
        raise ValueError('SHORT39_FROZEN_FORECAST_SCOPE')
    return dict(near=dict(prediction='ABSTAIN' if actual['geometry'] == 'UNPROVEN' else actual['geometry'],
                          reason='NO_INDEPENDENT_NEAR_ZERO_RULE' if actual['geometry'] == 'UNPROVEN' else None),
                **{key: dict(prediction='ABSTAIN' if row['action'] == 'WAIT_EVIDENCE' else row['action'],
                             reason=row['reason']) for key, row in (('actual', actual), ('equal', equal))})


def grade(answers, predictions):
    if tuple(predictions) != KEYS or tuple(answers) != KEYS[:len(answers)]:
        raise ValueError('SHORT39_PAPER_IDENTITIES')
    result = {}
    metrics = {field: dict(expected=len(KEYS), eligible=0, agree=0, disagree=0, abstain=0, excluded={})
               for field in FIELDS}
    for key in KEYS:
        row = answers.get(key)
        result[key] = {}
        for name, allowed in FIELDS.items():
            if row is None:
                status, human = 'PENDING', None
            elif row.get('seen'):
                status, human = 'SEEN', None
            elif row.get('skipped'):
                status, human = 'SKIPPED', None
            else:
                status, human = score._human(row.get(name), allowed)
            saved = predictions[key].get(name)
            if status == 'ANSWERED' and saved is None:
                status = 'MISSING_EVIDENCE'
            if status != 'ANSWERED':
                excluded = metrics[name]['excluded']
                excluded[status] = excluded.get(status, 0) + 1
                result[key][name] = dict(status=status)
                continue
            guess = saved['prediction']
            if guess != 'ABSTAIN' and guess not in allowed.values():
                raise ValueError('SHORT39_FROZEN_LABEL')
            outcome = 'abstain' if guess == 'ABSTAIN' else 'agree' if guess == human else 'disagree'
            metrics[name]['eligible'] += 1
            metrics[name][outcome] += 1
            result[key][name] = dict(status='SCORED', human=human, outcome=outcome.upper(), **saved)
    return result, metrics


def report():
    verified = frozen.run('verify')
    pinned = frozen.old.checked
    frozen_rules = json.loads(pinned(str((frozen.OUT / 'private/rules.json').relative_to(frozen.ROOT)), RULES))
    lock = json.loads(pinned(str((frozen.OUT / 'private/predictions.json').relative_to(frozen.ROOT)), SEAL))
    receipt = json.loads(pinned(str((frozen.OUT / 'public/receipt.json').relative_to(frozen.ROOT)), PUBLIC))
    if (verified['seal'] != SEAL or verified['receipt'] != PUBLIC or verified['count'] != len(KEYS)
            or lock['data']['rules'] != RULES or lock['data']['independent_score'] is not None
            or receipt['data']['seal'] != SEAL or receipt['data']['count'] != len(KEYS)
            or not frozen.old.DT(frozen_rules['at']) < frozen.old.DT(lock['at']) < frozen.old.DT(receipt['at'])):
        raise ValueError('SHORT39_QUESTION_IDENTITY_OR_CLOCK')
    rows = lock['data']['records']
    predictions = {key: _cells(row) for key, row in rows.items()}
    answer_bytes = score._pinned(ANSWER, RAW)
    replies, other_lines = parse_answer(answer_bytes, SEAL)
    paper = score._Paper(SEAL, frozen.old.DT(lock['at']), frozen.old.DT(receipt['at']), predictions)
    score._validate_clock(paper, SEAL[:12], RECORDED_AT, replies)
    items, metrics = grade(replies, predictions)
    body, events = frozen._paper()
    if frozen.old.encoded(body) != frozen.old.encoded({k: v for k, v in lock['data'].items() if k != 'rules'}):
        raise ValueError('SHORT39_REBUILT_INPUT_DRIFT')
    annotated = {}
    for key, event in zip(KEYS, events, strict=True):
        row = rows[key]
        if event['event_id'] != row['event'] or frozen.old.digest(frozen.old.encoded(event)) != row['input_sha256']:
            raise ValueError('SHORT39_EVENT_IDENTITY')
        previous, current = event['context'][-2:]
        freq = '60m' if event['frequency'] == '30m' else '1d'
        upper = event['higher'][freq][-1]
        annotated[key] = dict(product=event['product'], frequency=event['frequency'], contract=event['contract'],
                              trading_day=row['trading_day'], at=row['at'], input_sha256=row['input_sha256'],
                              volume_ratio=row['forecasts']['actual']['volume_ratio'],
                              local_ema_delta=str(D(current['ema21']) - D(previous['ema21'])),
                              upper=dict(frequency=freq, closed_at=upper['bar_end'], confirmed_at=upper['confirmed_at'],
                                         close=upper['close'], ema21=upper['ema21']),
                              answers=items[key])
    return dict(batch=39, paper=35, model=frozen_rules['data']['policy'], seal_sha256=SEAL, receipt_sha256=PUBLIC,
                source_sha256=RAW, sealed_at=lock['at'], published_at=receipt['at'], recorded_at=RECORDED_AT.isoformat(),
                receipt_clock='LOCAL_ORIGINAL_FILE_CREATION_PROXY', separate_non_question_lines=other_lines,
                metrics=metrics, field_status=Counter(cell['status'] for row in items.values() for cell in row.values()),
                items=annotated, d8_metric='actual', intent=None)


if __name__ == '__main__':
    result = report()
    raw = frozen.old.encoded(result) + b'\n'
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    if not OUTPUT.exists():
        frozen.old.publish(OUTPUT, raw)
    if OUTPUT.read_bytes() != raw:
        raise ValueError('SHORT39_REPORT_DRIFT')
    print(json.dumps(result['metrics'], ensure_ascii=False, sort_keys=True))

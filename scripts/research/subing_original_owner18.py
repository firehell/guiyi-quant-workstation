"""Reconcile the four existing offline exports without changing any model or opening the next window."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
import re

from scripts.research import subing_original_owner17 as page
from scripts.research import subing_original_review04 as first

PAGE = '613e51b16c053c28d70ed6d44cd0185d85155a28bf4a5fbc80967779e81e4d75'
LONG = first.check.BLIND_FIRST
SHORT = '112b1bbe1ba246b8120354adcfecef7d4f6139f0bec0788e951243286ca584ec'
HEADERS = {
    '苏冰 Original · 独立图 01 / 批注 04 · ' + LONG[:12]: '04',
    '苏冰 Original · 空头历史对照 05 · ' + SHORT[:12]: '05',
    '苏冰 Original · 批注 06 · 规则校准': '06',
    '苏冰 Original · 批注 07 · 历史校准 · ' + page.new.SHA[:12]: '07',
}
TITLES = dict(re.findall(r"^\['([A-Z]\d+)','([^']+)'", first.HTML, re.M))
NOTES = ('A16', 'A17', 'B14', 'A18')
OPTIONS = {'N1': ('算近零', '偏远', '不确定'),
           'N2': ('开多', '先观察', '放弃这次机会', '不确定'),
           'N3': ('开多', '先观察', '放弃这次机会', '不确定')}


@dataclass(frozen=True)
class Receipt:
    """Pin the actual transcript externally. A hash alone does not authenticate its author."""
    digest: str
    recorded_at: datetime
    seen: tuple[str, ...] = ()
    # A text box can include corrections or qualifications. Review it before scoring the choice.
    reviewed_notes: tuple[str, ...] = ()


# No browser draft, directory scan, arbitrary command-line input, or example can register a response.
RECEIPTS: tuple[Receipt, ...] = (
    Receipt('f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071',
            datetime.fromisoformat('2026-12-13T02:14:08.182393+00:00')),
)


def _sections(text):
    groups = {}
    previous = ''
    current = ''
    for line in text.replace('\r\n', '\n').strip().split('\n'):
        if line in HEADERS:
            key = HEADERS[line]
            if key <= previous:
                raise ValueError('OWNER18_DUPLICATE_OR_UNORDERED_SECTION')
            previous = key
            groups[key] = {}
            current = ''
        elif not previous or line.startswith('苏冰 Original') or '\r' in line or '\x00' in line:
            raise ValueError('OWNER18_WRONG_HEADER')
        elif line.startswith('['):
            match = re.fullmatch(r'\[([^\]]+)\] (.+)', line)
            if not match or match[1] in groups[previous]:
                raise ValueError('OWNER18_ROW')
            current = match[1]
            groups[previous][current] = match[2]
        elif line.startswith('未审 '):
            if previous != '04' or '_missing' in groups[previous]:
                raise ValueError('OWNER18_PENDING')
            groups[previous]['_missing'] = line[3:]
            current = ''
        elif current:
            groups[previous][current] += '\n' + line
        elif line.strip():
            raise ValueError('OWNER18_ORPHAN_TEXT')
    if any(not rows for rows in groups.values()):
        raise ValueError('OWNER18_EMPTY_SECTION')
    return {key: {i: value.strip() for i, value in rows.items()} for key, rows in groups.items()}


def parse(raw: bytes):
    """Parse only. The result has neither authority to score nor authority to read future data."""
    groups = _sections(raw.decode('utf-8'))
    result = {}
    for section, items in groups.items():
        if section == '04':
            pending = items.pop('_missing', '')
            if (not items or tuple(items) != tuple(i for i in TITLES if i in items)
                    or pending != '、'.join(i for i in TITLES if i not in items)):
                raise ValueError('OWNER18_INCOMPLETE_PARTITION')
            for key, value in items.items():
                title = TITLES[key] + '　'
                if not value.startswith(title) or not (answer := value[len(title):].strip()):
                    raise ValueError('OWNER18_TITLE_OR_ANSWER')
                result[key] = answer
        elif section == '05':
            if len(items) > 8 or tuple(items) != tuple(f'K{i+1:02d}' for i in range(len(items))):
                raise ValueError('OWNER18_SHORT_PREFIX')
            for key, value in items.items():
                _short_choice(key, value)
                result[key] = value
        elif section == '06':
            if tuple(items) != tuple(i for i in NOTES if i in items):
                raise ValueError('OWNER18_RULE_ID')
            result.update(items)
        else:
            from scripts.research import subing_original_calibration18 as calibration

            questions = calibration.questions()
            for key_with_time, value in items.items():
                key, _, stamp = key_with_time.partition(' ')
                if key not in questions or stamp != questions[key]['stamp'] or key in result:
                    raise ValueError('OWNER18_CALIBRATION_ID')
                options = questions[key]['options']
                if options and value not in options:
                    raise ValueError('OWNER18_CALIBRATION_CHOICE')
                result[key] = value
    if not result or not all(result.values()):
        raise ValueError('OWNER18_EMPTY_ANSWER')
    return result


def _short_choice(key, text):
    choice = text.partition(' ｜')[0]
    seen = choice.endswith(' · 已见')
    choice = choice.removesuffix(' · 已见')
    if choice == '未审':
        return dict(id=key, skipped=True, seen=seen)
    parts = choice.split(' / ')
    if (len(parts) != 3 or parts[0] not in ('近零', '偏远', '不确定')
            or any(option not in ('开空', '观察', '放弃', '不确定') for option in parts[1:])):
        raise ValueError('OWNER18_SHORT_CHOICE')
    return dict(id=key, near=parts[0], actual=parts[1], equal=parts[2], seen=seen)


def _merge(records):
    """First answer wins. A correction requires its own calibration review, never an overwrite."""
    answers = {}
    last = None
    for receipt, raw in records:
        stamp = receipt.recorded_at
        if (sha256(raw).hexdigest() != receipt.digest or stamp.utcoffset() is None
                or stamp > datetime.now(UTC) or last is not None and stamp <= last):
            raise ValueError('OWNER18_SOURCE_OR_CLOCK')
        last = stamp
        entries = parse(raw)
        for flags in (receipt.seen, receipt.reviewed_notes):
            if (not set(flags) <= entries.keys() or len(set(flags)) != len(flags)
                    or any(key not in OPTIONS and not key.startswith('K') for key in flags)):
                raise ValueError('OWNER18_ANNOTATION_ID')
        for key, value in entries.items():
            if key not in answers:
                answers[key] = (value, receipt)
                continue
            original, source = answers[key]
            if original != value or (key in receipt.seen and key not in source.seen):
                raise ValueError('OWNER18_ORIGINAL_ANSWER_CONFLICT')
    return answers


def _choices(answers):
    long, short, pending_review = [], [], []
    seen_chart = any(k in r.seen for k, (_, r) in answers.items() if k in OPTIONS)
    for key in OPTIONS:
        if key not in answers:
            continue
        value, receipt = answers[key]
        choice, _, note = value.partition('，')
        if choice not in OPTIONS[key] or note and key not in receipt.reviewed_notes:
            pending_review.append(key)
            if seen_chart:
                long.append(dict(id=key, seen=True))
            continue
        long.append(dict(id=key, choice=choice, seen=seen_chart))
    for key in sorted(k for k in answers if k.startswith('K')):
        value, receipt = answers[key]
        row = _short_choice(key, value)
        row['seen'] |= key in receipt.seen
        if ' ｜' in value and not row['seen'] and not row.get('skipped') and key not in receipt.reviewed_notes:
            pending_review.append(key)
            break
        short.append(row)
    return long, short, pending_review


def _archive():
    if page.build() != page.new.run.read(page.PAGE, PAGE):
        raise ValueError('OWNER18_QUESTION_SET')
    directory = first.window.ROOT / 'output/subing-original-owner-review'
    records = []
    for receipt in RECEIPTS:
        if not re.fullmatch('[a-f0-9]{64}', receipt.digest):
            raise ValueError('OWNER18_DIGEST')
        raw = page.new.run.read(directory / (receipt.digest + '.txt'), receipt.digest)
        records.append((receipt, raw))
    return _merge(records)


def _route(actual, assessment):
    if (actual is None or actual.get('id') != 'N2' or actual.get('seen') is not False
            or actual.get('choice') not in OPTIONS['N2'][:-1]):
        return 'WAIT_FOR_INDEPENDENT_N2'
    if assessment['status'] != 'SCORED':
        return 'CHECK_N2_EVIDENCE'
    return 'PREPARE_FOUR_LOT_REPLAY' if actual['choice'] == '开多' else 'NO_POSITION'


def _evaluate(answers):
    from scripts.research import subing_original_blind_score18 as score
    from scripts.research import subing_original_calibration18 as calibration

    longs, shorts, manual = _choices(answers)

    def check(rows, routine, identity):
        earliest = min((answers[r['id']][1].recorded_at for r in rows), default=None)
        return routine(rows, lock_prefix=identity[:12] if rows else None, received_at=earliest)

    first_result = check(longs, score._score04, LONG)
    other = check(shorts, score._score05, SHORT)
    actual = next((row for row in longs if row['id'] == 'N2'), None)
    route = _route(actual, first_result['items']['N2']['actual'])
    fields = {k: v for k, (v, _) in answers.items() if k.startswith('J')}
    rules = {k: v for k, (v, _) in answers.items() if k in NOTES or k in TITLES and k not in OPTIONS}
    return dict(page_sha256=PAGE, answer_sources={k: r.digest for k, (_, r) in answers.items()},
                first=first_result, short=other, next_step=route, notes_for_review=manual,
                rule_notes_for_review=rules, calibration_only=calibration._compare(fields),
                rule_updates=[], new_orders=[], further_market_read=False)


def report():
    return _evaluate(_archive())


def verified_opening():
    """Return exactly the opening attested by the original owner response, or stop before market access."""
    answers = _archive()
    if _evaluate(answers)['next_step'] != 'PREPARE_FOUR_LOT_REPLAY':
        raise ValueError('OWNER18_HOLDING_STILL_SEALED')
    _, receipt = answers['N2']
    case = page.new.run.read(first.window.OUTPUT / 'blind/2026-04-14.json', LONG)
    payload = dict(case_sha256=LONG, public_image_sha256=first.IMAGE, n2='OPEN_LONG', response='开多',
                   recorded_at=receipt.recorded_at.isoformat(), source_sha256=receipt.digest)
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return case, raw


def prepare_holding(source_factory):
    """No caller-provided answer, no future reads for an equal-volume choice, no automatic publication."""
    from scripts.research import subing_original_blind_holding18 as holding

    case, raw = verified_opening()
    return holding.prepare_first_holding(case, raw, source_factory, answer_sha256=sha256(raw).hexdigest())


if __name__ == '__main__':
    print(json.dumps(report(), ensure_ascii=False, indent=2))

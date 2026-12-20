"""Read-only scoring for the two frozen Original review sheets.

The intake supplies the trusted receipt time and preserves the original ordered
submission. A score is an offline comparison, with no trade or acceptance effect.
"""
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json


SEAL05 = '112b1bbe1ba246b8120354adcfecef7d4f6139f0bec0788e951243286ca584ec'
RECEIPT04 = '131535ea6c5d945cff49a44a6fe4dc1ebdc7cea643a9b3db786e6d0df3ab3971'
PAGE04 = '85a0ad0a4d97b93aec09ff33db1ad9c54ae8e6f70132131856cd4fc3c6268626'
RECEIPT05 = 'f14243913f1867ea72c215f17abfc07d91ffa6856a3c2e49b2bc8d3e356bfd38'
N_FIELDS = {'N1': 'near', 'N2': 'actual', 'N3': 'equal'}
K_IDS = tuple(f'K{i:02d}' for i in range(1, 9))
DIMENSIONS = ('near', 'actual', 'equal')
COLUMNS04 = ('primary',)
COLUMNS05 = ('confirmed', 'research', 'mirror')
NEAR_CHOICE = {'算近零': 'NEAR', '近零': 'NEAR', '偏远': 'FAR'}
LONG_CHOICE = {'开多': 'OPEN_LONG', '先观察': 'OBSERVE', '放弃这次机会': 'DO_NOT_OPEN'}
SHORT_CHOICE = {'开空': 'OPEN_SHORT', '观察': 'OBSERVE', '放弃': 'DO_NOT_OPEN'}


@dataclass(frozen=True, slots=True)
class _Paper:
    seal: str
    sealed_at: datetime
    rendered_at: datetime
    # An absent field means missing market evidence, unlike a model abstention.
    predictions: Mapping[str, Mapping[str, Mapping[str, str]]]


def _pinned(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError('BLIND_SCORE_SEAL_DRIFT')
    return raw


def _has_volume(body):
    try:
        p, c = body[-2:]
        previous, actual = Decimal(str(p['volume'])), Decimal(str(c['volume']))
        return actual.is_finite() and actual >= 0 and previous.is_finite() and previous > 0
    except (TypeError, ValueError, KeyError, InvalidOperation):
        return False


def _status(raw, mapping):
    result = mapping.get(raw)
    if result is None:
        raise ValueError('BLIND_SCORE_FROZEN_LABEL_UNKNOWN')
    return result


def _load04():
    from scripts.research import subing_original_review04 as page

    check, window = page.check, page.window
    public = page.PUBLIC
    receipt = json.loads(_pinned(public / '01.json', RECEIPT04))
    _pinned(public / '01.png', page.IMAGE)
    _pinned(public / 'review-04.html', PAGE04)
    if check.verify('blind', check.BLIND_FIRST) != {'SEALED': 1, 'NO_COMPLETED_GOLDEN_CROSS': 1}:
        raise ValueError('BLIND_SCORE_04_REPLAY_REQUIRED')
    key = datetime.fromisoformat(receipt['cutoff']).astimezone(window.blind.TZ).date().isoformat()
    archive = json.loads(_pinned(window.OUTPUT / 'blind' / f'{key}.json', check.BLIND_FIRST))
    subject = archive['input']
    if (receipt['seal_sha256'] != check.BLIND_FIRST or receipt['image_sha256'] != page.IMAGE
            or archive['sealed_at'] != receipt['sealed_at'] or subject['cutoff'] != receipt['cutoff']
            or subject['case'] != key or subject['status'] != window.seal.HAS_CASE):
        raise ValueError('BLIND_SCORE_04_QUESTION_IDENTITY')
    actual, equal = (archive['forecasts'][part] for part in ('actual', 'equal'))
    if (actual['counterfactual'] is not False or equal['counterfactual'] is not True
            or equal['intent'] is not None or actual['near_zero'] != equal['near_zero']
            or actual['model_sha256'] != equal['model_sha256']):
        raise ValueError('BLIND_SCORE_04_SCENARIO_DRIFT')
    geometry = {'NEAR': 'NEAR', 'FAR': 'FAR', 'UNCONFIRMED': 'ABSTAIN'}
    actions = {'OPEN': 'OPEN_LONG', 'OBSERVE': 'OBSERVE', 'DO_NOT_OPEN': 'DO_NOT_OPEN', 'WAIT_EVIDENCE': 'ABSTAIN'}
    decisions = {'N1': {'near': {'primary': _status(actual['near_zero'], geometry)}}, 'N2': {}, 'N3': {}}
    if _has_volume(subject['context']):
        decisions['N2']['actual'] = {'primary': _status(actual['status'], actions)}
        decisions['N3']['equal'] = {'primary': _status(equal['status'], actions)}
    return _Paper(check.BLIND_FIRST, datetime.fromisoformat(receipt['sealed_at']),
                  datetime.fromisoformat(receipt['rendered_at']), decisions)


def _load05():
    from scripts.research import subing_original_short_comparison as run
    from scripts.research import subing_original_short_review as page

    receipt = json.loads(_pinned(page.RECEIPT, RECEIPT05))
    archive = json.loads(_pinned(run.LOCK, SEAL05))
    identity, sealed, events = run.verify()
    keys = tuple(event['event_id'] for event in events)
    if (identity != SEAL05 or receipt != dict(lock=SEAL05, page=receipt['page'], count=len(K_IDS),
                                            sealed_at=sealed.isoformat(), rendered_at=receipt['rendered_at'])
            or len(keys) != len(K_IDS) or len(set(keys)) != len(keys)
            or tuple(archive['body']['selected']) != keys or archive['sealed_at'] != receipt['sealed_at']
            or _pinned(page.PAGE, receipt['page']) != page.build(identity, events)):
        raise ValueError('BLIND_SCORE_05_QUESTION_IDENTITY')
    modes = dict(zip(COLUMNS05, ('ORIGINAL_EVIDENCE', 'POST_REVIEW_EXPLORATION',
                                  'POST_REVIEW_DIRECTION_MIRROR_PROBE'), strict=True))
    geometry = {'NEAR': 'NEAR', 'FAR': 'FAR', 'UNPROVEN': 'ABSTAIN'}
    actions = {'OPEN_SHORT': 'OPEN_SHORT', 'OBSERVE': 'OBSERVE', 'NO_OPEN_SHORT': 'DO_NOT_OPEN', 'WAIT_EVIDENCE': 'ABSTAIN'}
    decisions = {}
    for item_id, event in zip(K_IDS, events, strict=True):
        source = archive['body']['events'][event['event_id']]
        if source['input_sha256'] != run.digest(run.encoded(event)):
            raise ValueError('BLIND_SCORE_05_PREFREEZE_INPUT_DRIFT')
        raw = source['predictions']
        result = {name: {} for name in DIMENSIONS}
        has_volume = _has_volume(event['context'])
        has_geometry = event['qualification']['cross_rebuilt'] is True and not event['qualification']['gaps']
        for column in COLUMNS05:
            actual, equal = (raw[f'{column}_{part}'] for part in ('actual', 'equal'))
            if (actual['mode'] != modes[column] or equal['mode'] != modes[column]
                    or actual.get('intent') is not None or equal.get('intent') is not None
                    or actual['geometry'] != equal['geometry']
                    or actual['evidence']['volume_scenario'] != 'ACTUAL'
                    or equal['evidence']['volume_scenario'] != 'EQUAL_PREVIOUS'):
                raise ValueError('BLIND_SCORE_05_SCENARIO_DRIFT')
            if has_geometry:
                result['near'][column] = _status(actual['geometry'], geometry)
            if has_geometry and has_volume:
                result['actual'][column] = _status(actual['status'], actions)
                result['equal'][column] = _status(equal['status'], actions)
        decisions[item_id] = {name: values for name, values in result.items() if values}
    return _Paper(identity, sealed, datetime.fromisoformat(receipt['rendered_at']), decisions)


def _aware(at):
    return isinstance(at, datetime) and at.utcoffset() is not None


def _validate_clock(paper, lock_prefix, received_at, rows):
    now = datetime.now(UTC)
    if (not _aware(paper.sealed_at) or not _aware(paper.rendered_at)
            or not paper.sealed_at < paper.rendered_at <= now):
        raise ValueError('BLIND_SCORE_PUBLICATION_ORDER')
    if lock_prefix is not None and lock_prefix not in (paper.seal, paper.seal[:12]):
        raise ValueError('BLIND_SCORE_SUBMISSION_SEAL')
    if rows and (lock_prefix is None or not _aware(received_at) or not paper.rendered_at < received_at <= now):
        raise ValueError('BLIND_SCORE_ANSWER_ORDER')


def _answers(paper_id, rows, *, count=0):
    if paper_id == '10':
        if not 1 <= count <= 9:
            raise ValueError('BLIND_SCORE_PAPER_SCOPE')
        keys = tuple(f'U{i:02d}' for i in range(1, count + 1))
    elif paper_id in ('04', '05'):
        keys = tuple(N_FIELDS) if paper_id == '04' else K_IDS
    else:
        raise ValueError('BLIND_SCORE_PAPER_SCOPE')
    submitted = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError('BLIND_SCORE_ANSWER_FORMAT')
        item = row.get('id')
        fields = (('choice',) if paper_id == '04' else DIMENSIONS)
        if (not isinstance(item, str) or item not in keys or item in submitted
                or paper_id != '04' and item != keys[len(submitted)]
                or row.keys() - {'id', 'seen', 'skipped', *fields}
                or any(type(row.get(flag, False)) is not bool for flag in ('seen', 'skipped'))
                or row.get('skipped') and any(row.get(field) not in ('', None) for field in fields)):
            raise ValueError('BLIND_SCORE_QUESTION_ORDER_OR_SCOPE')
        submitted[item] = row
    return submitted, keys


def _human(raw, allowed):
    if raw is None or raw == '':
        return 'UNREVIEWED', None
    if not isinstance(raw, str):
        raise ValueError('BLIND_SCORE_HUMAN_CHOICE')
    if raw == '不确定':
        return 'UNCERTAIN', None
    if raw not in allowed:
        raise ValueError('BLIND_SCORE_HUMAN_CHOICE')
    return 'ANSWERED', allowed[raw]


def _score(paper_id, paper, rows, lock_prefix, received_at):
    submitted, keys = _answers(paper_id, rows, count=len(paper.predictions))
    _validate_clock(paper, lock_prefix, received_at, submitted)
    columns = {'04': COLUMNS04, '05': COLUMNS05, '10': ('strict', 'research')}[paper_id]
    if tuple(paper.predictions) != keys:
        raise ValueError('BLIND_SCORE_PAPER_SCOPE')
    totals = {column: {field: dict(eligible=0, agree=0, disagree=0, abstain=0) for field in DIMENSIONS}
              for column in columns}
    items = {}
    same_chart_seen = paper_id == '04' and any(row.get('seen') for row in submitted.values())
    for item in keys:
        row = submitted.get(item)
        result = {}
        for field in ((N_FIELDS[item],) if paper_id == '04' else DIMENSIONS):
            choice = NEAR_CHOICE if field == 'near' else LONG_CHOICE if paper_id == '04' else SHORT_CHOICE
            if same_chart_seen or (row and row.get('seen')):
                status, human = 'SEEN', None
            elif row is None:
                status, human = 'PENDING', None
            else:
                status, human = _human(row.get('choice' if paper_id == '04' else field), choice)
            if status != 'ANSWERED':
                result[field] = {'status': status}
                continue
            predictions = paper.predictions[item].get(field)
            if predictions is None:
                result[field] = {'status': 'MISSING_EVIDENCE'}
                continue
            if set(predictions) != set(columns):
                raise ValueError('BLIND_SCORE_COLUMN_SCOPE')
            compared = {}
            for column in columns:
                forecast = predictions[column]
                if forecast != 'ABSTAIN' and forecast not in choice.values():
                    raise ValueError('BLIND_SCORE_COLUMN_VALUE')
                outcome = 'abstain' if forecast == 'ABSTAIN' else 'agree' if forecast == human else 'disagree'
                compared[column] = {'prediction': forecast, 'outcome': outcome.upper()}
                totals[column][field]['eligible'] += 1
                totals[column][field][outcome] += 1
            result[field] = {'status': 'SCORED', 'human': human, 'columns': compared}
        items[item] = result
    cell_status = Counter(cell['status'] for fields in items.values() for cell in fields.values())
    pending = [item for item, fields in items.items() if any(cell['status'] == 'PENDING' for cell in fields.values())]
    disposition = 'PENDING' if not submitted else 'IN_PROGRESS' if pending else 'COMPLETE'
    if not submitted:
        state = 'PENDING'
    elif cell_status['SCORED'] == 0:
        state = 'NO_ELIGIBLE_JUDGMENT'
    else:
        state = 'REVIEWED' if len(cell_status) == 1 else 'PARTIAL'
    return {'paper': paper_id, 'seal_sha256': paper.seal, 'rendered_at': paper.rendered_at.isoformat(),
            'state': state, 'disposition': disposition, 'cell_status_counts': dict(cell_status),
            'pending': pending, 'items': items, 'metrics': totals}


def _score04(rows=(), *, lock_prefix=None, received_at=None):
    """Owner intake only. Rule-review items cannot enter the independent JM15m score."""
    return _score('04', _load04(), rows, lock_prefix, received_at)


def _score05(rows=(), *, lock_prefix=None, received_at=None):
    """Owner intake only. The original and two hypotheses stay in fixed columns."""
    return _score('05', _load05(), rows, lock_prefix, received_at)

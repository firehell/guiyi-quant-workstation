"""Continue the preregistered entry questions from pinned owner replies only."""
from __future__ import annotations

from collections import Counter
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from scripts.research import subing_original_blind_score18 as score
from scripts.research import subing_original_continue18 as continuation

owner, w, h, bridge = continuation.owner, continuation.w, continuation.h, continuation.bridge
ANSWERS = w.ROOT / 'output/subing-original-owner-review/entry-path'
LEARNED_ACTIONS = {'OPEN': 'OPEN_LONG', 'OBSERVE': 'OBSERVE', 'DO_NOT_OPEN': 'DO_NOT_OPEN', 'WAIT_EVIDENCE': 'ABSTAIN'}
LEARNED_GEOMETRY = {'NEAR': 'NEAR', 'FAR': 'FAR', 'UNCONFIRMED': 'ABSTAIN'}


@dataclass(frozen=True, slots=True)
class EntryReceipt:
    number: int
    day: date
    case_sha256: str
    public_receipt_sha256: str
    digest: str
    recorded_at: datetime


# A verified owner transcript is registered here with its checked normalization.
# The envelope is <digest>.json and its original text is <owner_source_sha256>.txt.
# No CLI arguments, directories or browser drafts register a response.
RECEIPTS: tuple[EntryReceipt, ...] = ()


@dataclass(frozen=True, slots=True)
class _Leg:
    number: int
    root: Path
    days: tuple[date, ...]
    source: bytes
    prior_received_at: datetime
    skip_through: datetime | None = None

    @property
    def image(self):
        return self.root / 'public' / f'{self.number:02d}.png'


@dataclass(frozen=True, slots=True)
class _State:
    route: str
    questions: tuple[dict, ...] = ()
    next_leg: _Leg | None = None
    opening: tuple[dict, dict, dict, dict] | None = None


def _time(value):
    at = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(at, datetime) or at.utcoffset() is None:
        raise ValueError('ENTRY_PATH_CLOCK')
    return at


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def _pinned(path, digest):
    if not _digest(digest):
        raise ValueError('ENTRY_PATH_DIGEST')
    raw = path.read_bytes()
    if h.digest(raw) != digest:
        raise ValueError('ENTRY_PATH_DIGEST')
    return raw


def _json(raw):
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError('ENTRY_PATH_DUPLICATE_FIELD')
        return value
    result = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(result, dict):
        raise ValueError('ENTRY_PATH_RECORD')
    return result


def _leg(number, after, transcript, recorded_at, source):
    days = tuple(after + timedelta(days=i) for i in range(1, (continuation.END - after).days + 1))
    if not days:
        return None
    if not _digest(transcript):
        raise ValueError('ENTRY_PATH_PARENT_IDENTITY')
    return _Leg(number, continuation.OUT / transcript, days, h.encoded(source), recorded_at)


def _first():
    if not owner.RECEIPTS:
        return _State('WAIT_FOR_INDEPENDENT_N2')
    answers = owner._archive()
    rows, _, _ = owner._choices(answers)
    if not rows:
        return _State('WAIT_FOR_INDEPENDENT_N2')
    received_at = min(answers[row['id']][1].recorded_at for row in rows)
    scored = score._score04(rows, lock_prefix=owner.LONG[:12], received_at=received_at)
    actual = next((row for row in rows if row['id'] == 'N2'), None)
    route = owner._route(actual, scored['items']['N2']['actual'])
    question = dict(number=1, day=bridge.CASE, case_sha256=owner.LONG,
                    assessment={field: scored['items'][item][field] for item, field in score.N_FIELDS.items()})
    questions = (question,)
    if route not in ('PREPARE_FOUR_LOT_REPLAY', 'NO_POSITION'):
        return _State(route, questions)
    response, receipt = answers['N2']
    question['owner_source_sha256'] = receipt.digest
    if route == 'PREPARE_FOUR_LOT_REPLAY':
        return _State(route, questions)
    source = dict(original=owner.LONG, owner_sha256=receipt.digest, recorded_at=receipt.recorded_at.isoformat(),
                  n2=response, route=route)
    leg = _leg(2, date.fromisoformat(bridge.CASE), receipt.digest, receipt.recorded_at, source)
    return _State('NEXT_ENTRY' if leg else 'WINDOW_EXHAUSTED', questions, leg)


def _refuse_fetch(*args, **kwargs):
    raise ValueError('ENTRY_PATH_UNSEALED_MARKET_READ')


def _signal(leg, *, replay_only, through=None):
    parent = continuation._once(leg.root / 'source.json', leg.source, replay_only=replay_only)
    directory = leg.root / 'blind'
    if not replay_only:
        directory.mkdir(exist_ok=True)
    model, _ = owner.first.check._model(w.OUTPUT)
    days = tuple(day for day in leg.days if through is None or day <= through)
    fetch = _refuse_fetch if replay_only else w.blind.read_case
    stamp = leg.prior_received_at
    for day in days:
        status, parent, body = continuation._next_signal(directory, (day,), model, parent, stamp, fetch,
                                                          replay_only=replay_only)
        stamp = _time(_record(leg, day, parent)['sealed_at'])
        if status == 'ENTRY' and (leg.skip_through is None or _time(body['cutoff']) > leg.skip_through):
            return status, parent, body
    return 'NO_FURTHER_SIGNAL', parent, None


def _record(leg, day, case_sha):
    return _json(_pinned(leg.root / 'blind' / f'{day.isoformat()}.json', case_sha))


def _draft_image(body, number):
    case = body['case']
    with TemporaryDirectory(prefix='subing-entry-path-') as scratch:
        target = Path(scratch)
        h.publish(target / f'case-{case}.json', h.encoded(body))
        with redirect_stdout(StringIO()):
            w.blind.render(case, target, title='独立对照 · ', number=number)
        return (target / f'case-{case}.png').read_bytes()


def _published(leg, envelope, receipt):
    raw = _pinned(leg.image.with_suffix('.receipt.json'), receipt.public_receipt_sha256)
    publication = _json(raw)
    rendered = _time(publication.get('rendered_at'))
    if (set(publication) != {'seal_sha256', 'image_sha256', 'rendered_at'}
            or publication['seal_sha256'] != receipt.case_sha256
            or not _time(envelope['sealed_at']) < rendered < _time(receipt.recorded_at) <= datetime.now(UTC)):
        raise ValueError('ENTRY_PATH_PUBLICATION_ORDER')
    image = _pinned(leg.image, publication['image_sha256'])
    if image != _draft_image(envelope['input'], leg.number):
        raise ValueError('ENTRY_PATH_WRONG_QUESTION_IMAGE')
    return publication


def _answer(leg, receipt):
    record = _json(_pinned(ANSWERS / (receipt.digest + '.json'), receipt.digest))
    if (set(record) != {'number', 'day', 'case_sha256', 'public_receipt_sha256', 'recorded_at',
                        'owner_source_sha256', 'choices', 'seen'}
            or (record['number'], record['day'], record['case_sha256'], record['public_receipt_sha256'],
                _time(record['recorded_at'])) != (
                leg.number, receipt.day.isoformat(), receipt.case_sha256, receipt.public_receipt_sha256,
                _time(receipt.recorded_at))
            or type(record['number']) is not int or type(record['seen']) is not bool
            or not isinstance(record['choices'], dict) or not set(record['choices']) <= set(score.DIMENSIONS)
            or not _digest(record['owner_source_sha256'])):
        raise ValueError('ENTRY_PATH_ANSWER_IDENTITY')
    original = _pinned(ANSWERS / (record['owner_source_sha256'] + '.txt'), record['owner_source_sha256'])
    if not original.decode('utf-8').strip():
        raise ValueError('ENTRY_PATH_EMPTY_OWNER_SOURCE')
    return record


def _answers(record):
    rows = []
    for item, field in score.N_FIELDS.items():
        if record['seen'] or field in record['choices']:
            rows.append(dict(id=item, choice=record['choices'].get(field), seen=record['seen']))
    return rows


def _assess(envelope, publication, receipt, record):
    actual, equal = (envelope['forecasts'][scenario] for scenario in ('actual', 'equal'))
    if (actual['counterfactual'] is not False or equal['counterfactual'] is not True
            or actual['intent'] is not None or equal['intent'] is not None
            or actual['model_sha256'] != equal['model_sha256'] or actual['near_zero'] != equal['near_zero']):
        raise ValueError('ENTRY_PATH_FORECAST_SCENARIO')
    predictions = {'N1': {'near': {'primary': score._status(actual['near_zero'], LEARNED_GEOMETRY)}},
                   'N2': {}, 'N3': {}}
    if score._has_volume(envelope['input']['context']):
        predictions['N2']['actual'] = {'primary': score._status(actual['status'], LEARNED_ACTIONS)}
        predictions['N3']['equal'] = {'primary': score._status(equal['status'], LEARNED_ACTIONS)}
    sheet = score._Paper(receipt.case_sha256, _time(envelope['sealed_at']), _time(publication['rendered_at']), predictions)
    result = score._score('04', sheet, _answers(record), receipt.case_sha256, receipt.recorded_at)
    return {field: result['items'][item][field] for item, field in score.N_FIELDS.items()}


def _opening(envelope, publication, receipt, record):
    chart, actual = envelope['input'], envelope['forecasts']['actual']
    model = {'status': actual['status'], 'intent': None}
    if actual['status'] == 'OPEN':
        model['intent'] = dict(decision_id=f'entry-path:{receipt.case_sha256}:independent-simulation',
            product=h.PRODUCT, contract=h.CONTRACT, frequency='15m', side='LONG', trading_day=chart['trading_day'],
            confirmed_at=chart['cutoff'], bar_end=chart['cutoff'])
    identity = dict(case_sha256=receipt.case_sha256, entry_owner_sha256=receipt.digest,
        entry_model_sha256=h.digest(h.encoded(actual)), protocol_sha256=w.PROTOCOL_SHA,
        entry_model_freeze_sha256=envelope['freeze_sha256'], public_image_sha256=publication['image_sha256'],
        public_receipt_sha256=receipt.public_receipt_sha256, owner_source_sha256=record['owner_source_sha256'],
        question_number=receipt.number, entry_recorded_at=receipt.recorded_at.isoformat())
    return chart, model, identity, {'status': actual['status'], 'reasons': actual['reasons']}


def _advance(state, receipt):
    leg = state.next_leg
    if (state.route != 'NEXT_ENTRY' or leg is None or type(receipt.number) is not int or receipt.number != leg.number
            or type(receipt.day) is not date or receipt.day not in leg.days or not all(_digest(value) for value in (
                receipt.case_sha256, receipt.public_receipt_sha256, receipt.digest))
            or not leg.prior_received_at < _time(receipt.recorded_at) <= datetime.now(UTC)):
        raise ValueError('ENTRY_PATH_REGISTRATION_ORDER')
    record = _answer(leg, receipt)
    status, digest, body = _signal(leg, replay_only=True, through=receipt.day)
    if status != 'ENTRY' or digest != receipt.case_sha256 or body['case'] != receipt.day.isoformat():
        raise ValueError('ENTRY_PATH_FIRST_COMPLETED_SIGNAL')
    envelope = _record(leg, receipt.day, receipt.case_sha256)
    if envelope['input'] != body:
        raise ValueError('ENTRY_PATH_SIGNAL_DRIFT')
    publication = _published(leg, envelope, receipt)
    assessment = _assess(envelope, publication, receipt, record)
    questions = (*state.questions, dict(number=leg.number, day=receipt.day.isoformat(), case_sha256=receipt.case_sha256,
                                       owner_source_sha256=record['owner_source_sha256'], assessment=assessment))
    actual = assessment['actual']
    if actual['status'] != 'SCORED':
        return _State('WAIT_FOR_INDEPENDENT_ENTRY', questions)
    if actual['human'] == 'OPEN_LONG':
        return _State('PREPARE_FOUR_LOT_REPLAY', questions, opening=_opening(envelope, publication, receipt, record))
    source = dict(original=owner.LONG, previous_case_sha256=receipt.case_sha256, owner_sha256=receipt.digest,
                  owner_source_sha256=record['owner_source_sha256'], recorded_at=receipt.recorded_at.isoformat(),
                  question_number=leg.number, n2=actual['human'], route='NO_POSITION')
    next_ = _leg(leg.number + 1, receipt.day, receipt.digest, receipt.recorded_at, source)
    return _State('NEXT_ENTRY' if next_ else 'WINDOW_EXHAUSTED', questions, next_)


def _walk():
    state = _first()
    for receipt in RECEIPTS:
        state = _advance(state, receipt)
    return state


def _report(state):
    counters = {field: Counter(eligible=0, agree=0, disagree=0, abstain=0) for field in score.DIMENSIONS}
    human = Counter(open_long=0, no_position=0)
    for question in state.questions:
        for field, cell in question['assessment'].items():
            if cell['status'] != 'SCORED':
                continue
            totals = counters[field]
            totals['eligible'] += 1
            totals[cell['columns']['primary']['outcome'].lower()] += 1
            if field == 'actual':
                human['open_long' if cell['human'] == 'OPEN_LONG' else 'no_position'] += 1
    return dict(route=state.route, questions=list(state.questions), metrics={'primary': counters},
                human_actual=dict(human), acceptance=None)


def report():
    """Compare registered entries only. A live/unanswered successor is never opened here."""
    return _report(_walk())


def opening_for(state):
    """Return opening parameters from a state already verified by the internal path."""
    if state.route != 'PREPARE_FOUR_LOT_REPLAY':
        raise ValueError('ENTRY_PATH_OPENING_STILL_SEALED')
    if state.opening is not None:
        return state.opening
    case, answer = owner.verified_opening()
    chart, model, identity, forecast = bridge._sealed_opening(
        case, answer, h.digest(answer), (owner.first.PUBLIC / '01.json').read_bytes())
    return chart, model, dict(identity, question_number=1, entry_recorded_at=_json(answer)['recorded_at']), forecast


def verified_opening():
    """Return the four authorized arguments for blind_holding18._first_point."""
    return opening_for(_walk())


def next_entry():
    """Describe the authorized scope without reading any prospective question."""
    leg = _walk().next_leg
    if leg is None:
        return None
    return dict(number=leg.number, days=tuple(day.isoformat() for day in leg.days),
                directory=leg.root, source=leg.source, source_sha256=h.digest(leg.source))


def _capture(state):
    if state.next_leg is None:
        return dict(status=state.route, sha256=None)
    status, digest, _ = _signal(state.next_leg, replay_only=False)
    return dict(status=status, sha256=digest)


def capture():
    return _capture(_walk())


def _render(state, expected):
    leg = state.next_leg
    if leg is None or not _digest(expected):
        raise ValueError('ENTRY_PATH_RENDER_LOCK')
    status, digest, body = _signal(leg, replay_only=True)
    if status != 'ENTRY' or digest != expected:
        raise ValueError('ENTRY_PATH_RENDER_LOCK')
    envelope = _record(leg, date.fromisoformat(body['case']), expected)
    png_sha = continuation._once(leg.image, _draft_image(body, leg.number))
    path = leg.image.with_suffix('.receipt.json')
    if not path.exists():
        h.publish(path, h.encoded(dict(seal_sha256=digest, image_sha256=png_sha, rendered_at=datetime.now(UTC).isoformat())))
    receipt = _json(path.read_bytes())
    if (set(receipt) != {'seal_sha256', 'image_sha256', 'rendered_at'} or receipt['seal_sha256'] != digest
            or receipt['image_sha256'] != png_sha
            or not _time(envelope['sealed_at']) < _time(receipt['rendered_at']) <= datetime.now(UTC)):
        raise ValueError('ENTRY_PATH_RENDER_RECEIPT')
    return leg.image


def render(expected):
    return _render(_walk(), expected)

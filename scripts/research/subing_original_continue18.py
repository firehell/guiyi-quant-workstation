"""After a registered N2 only, seal exactly the next question. Rendering requires re-reading its digest."""
from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.research import subing_original_owner18 as owner
from scripts.research import subing_original_blind_holding18 as bridge

w = owner.first.window
h = bridge.holding
OUT = w.OUTPUT / 'continuation'
END = w.WINDOWS['blind'][1]


def _once(path, raw, *, replay_only=False):
    if replay_only:
        if not path.is_file():
            raise ValueError('CONTINUE18_NOT_SEALED')
    elif not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        h.publish(path, raw)
    if path.read_bytes() != raw:
        raise ValueError('CONTINUE18_EXISTING_CONFLICT')
    return h.digest(raw)


def _next_signal(directory, days, model, prior, received, fetch, *, replay_only):
    """Preserve all empty days. Never read a second signal after finding the first."""
    if directory.name != 'blind':
        raise ValueError('CONTINUE18_LANE')

    def refuse_fetch(*args, **kwargs):
        raise ValueError('CONTINUE18_NOT_SEALED')

    for day in days:
        key = day.isoformat()
        path = directory / f'{key}.json'
        if replay_only and not path.is_file():
            raise ValueError('CONTINUE18_NOT_SEALED')
        body, prior = w._record(directory, key, owner.first.check.LOCK, model, prior, refuse_fetch if replay_only else fetch)
        record = json.loads(owner.page.new.run.read(path, prior))
        stamp = datetime.fromisoformat(record['sealed_at'])
        if not received < stamp <= datetime.now(UTC):
            raise ValueError('CONTINUE18_SEAL_ORDER')
        received = stamp
        if body['status'] == w.seal.HAS_CASE:
            return 'ENTRY', prior, body
    return 'NO_FURTHER_SIGNAL', prior, None


def _store_holding(directory, packet, *, replay_only=False):
    # The whole response is pinned before writing the two legacy replay inputs.
    identity, step = packet['identity'], packet['first_management']
    opened = dict(packet['opening'], identity=identity, model_commit=packet['model_commit'],
                  research_execution_version=packet['execution_version'],
                  risk_budget_probe_points=packet['risk_probe_points'], automatic_price_stop=False)
    parent = _once(directory / 'open.json', h.encoded(opened), replay_only=replay_only)
    if packet['status'] != 'AWAITING_ANSWER':
        return packet['status'], parent
    if opened['status'] != 'OPEN_FILLED' or step['status'] != 'AWAITING_ANSWER':
        raise ValueError('CONTINUE18_UNPROVEN_POSITION')
    path = directory / 'step-0001.json'
    if not path.exists():
        if replay_only:
            raise ValueError('CONTINUE18_NOT_SEALED')
        h.publish(path, h.lock_bytes(1, step, parent=parent))
    saved, digest = h.read_json(path)
    if (saved != dict(step, parent_sha256=parent, number=1, model_commit=h.MODEL, locked_at=saved['locked_at'])
            or datetime.fromisoformat(saved['locked_at']) > datetime.now(UTC)):
        raise ValueError('CONTINUE18_STEP_DRIFT')
    locks = directory / 'locks'
    if replay_only:
        _once(locks / 'step-0001.sha256', (digest + '\n').encode(), replay_only=True)
    else:
        locks.mkdir(exist_ok=True)
        h.publish_commitment(locks, 1, digest)
    return 'HOLDING', digest


def _holding(directory, *, replay_only):
    if (directory / 'answer-0001.json').exists():
        raise ValueError('CONTINUE18_FIRST_HOLDING_ALREADY_ANSWERED')
    case, response = owner.verified_opening()
    answer_sha = h.digest(response)
    chart, decision, identity, _ = bridge._sealed_opening(
        case, response, answer_sha, (owner.first.PUBLIC / '01.json').read_bytes())
    h.verify_core()
    file = directory / 'first.json'
    if not file.exists():
        if replay_only:
            raise ValueError('CONTINUE18_NOT_SEALED')
        packet = bridge.prepare_first_holding(case, response, lambda: h.readonly_source(h.ARCHIVE),
                                              answer_sha256=answer_sha)
        _once(file, h.encoded(packet))
    packet, digest = h.read_json(file)
    if packet['identity'] != identity or packet['model_commit'] != h.MODEL:
        raise ValueError('CONTINUE18_HOLDING_IDENTITY')
    status, lock = _store_holding(directory, packet, replay_only=replay_only)
    if status == 'HOLDING':
        # Rebuild just the first decision. Never traverse later answers through restore().
        opening, anchor_hash = h.read_json(directory / 'open.json')
        step = json.loads(owner.page.new.run.read(directory / 'step-0001.json', lock))
        study = h.Study(chart, decision, identity)
        study.open_requests(h.recorded_minute(opening['anchor']))
        for row in opening['minutes']:
            study.apply_minute(h.recorded_minute(row))
        if opening['projection'] != study.projection() or h.opening_status(study) != 'OPEN_FILLED':
            raise ValueError('CONTINUE18_OPEN_REPLAY')
        for row in step['minutes']:
            study.apply_minute(h.recorded_minute(row))
        cutoff = datetime.fromisoformat(step['cutoff'])
        if (step['parent_sha256'] != anchor_hash or step['status'] != 'AWAITING_ANSWER'
                or study.owner.last_at != cutoff or step['projection'] != study.projection()
                or step['forecast'] != study.question(step['contexts'], cutoff)):
            raise ValueError('CONTINUE18_HOLDING_REPLAY')
        if datetime.fromisoformat(step['locked_at']) <= datetime.fromisoformat(json.loads(response)['recorded_at']):
            raise ValueError('CONTINUE18_HOLDING_ORDER')
    return status, lock if status == 'HOLDING' else digest, None


def _next(*, replay_only):
    answers = owner._archive()
    route = owner._evaluate(answers)['next_step']
    if route not in ('PREPARE_FOUR_LOT_REPLAY', 'NO_POSITION'):
        return route, None, None
    response, receipt = answers['N2']
    # Both branches depend on the first real-volume choice. Scope the successor to that exact transcript.
    root = OUT / receipt.digest
    if replay_only and not (root / 'source.json').is_file():
        raise ValueError('CONTINUE18_NOT_SEALED')
    previous = _once(root / 'source.json', h.encoded(dict(original=owner.LONG, owner_sha256=receipt.digest,
                     recorded_at=receipt.recorded_at.isoformat(), n2=response, route=route)), replay_only=replay_only)
    if route == 'PREPARE_FOUR_LOT_REPLAY':
        return _holding(root / 'holding', replay_only=replay_only)
    model, _ = owner.first.check._model(w.OUTPUT)
    day = date.fromisoformat(bridge.CASE)
    days = [day + timedelta(days=i) for i in range(1, (END - day).days + 1)]
    directory = root / 'blind'
    if not replay_only:
        directory.mkdir(exist_ok=True)
    return _next_signal(directory, days, model, previous, receipt.recorded_at, w.blind.read_case,
                        replay_only=replay_only)


def capture():
    status, digest, _ = _next(replay_only=False)
    return dict(status=status, sha256=digest)


def render(expected):
    """No fetches on render. Accept only the digest returned by the prior capture."""
    status, digest, body = _next(replay_only=True)
    if status not in ('ENTRY', 'HOLDING') or not expected or digest != expected:
        raise ValueError('CONTINUE18_RENDER_LOCK')
    directory = OUT / owner._archive()['N2'][1].digest
    sealed = directory / (f"blind/{body['case']}.json" if status == 'ENTRY' else 'holding/step-0001.json')
    raw = owner.page.new.run.read(sealed, expected)
    locked_at = datetime.fromisoformat(json.loads(raw)['sealed_at' if status == 'ENTRY' else 'locked_at'])
    with TemporaryDirectory(dir=directory) as scratch:
        target = Path(scratch)
        if status == 'ENTRY':
            key = body['case']
            h.publish(target / f'case-{key}.json', h.encoded(body))
            w.blind.render(key, target, title='独立对照 · ', number=2)
            image = target / f'case-{key}.png'
        else:
            h.publish(target / 'step-0001.json', raw)
            h.render(target, 1, expected=expected)
            image = target / 'step-0001.png'
        path = directory / ('holding/step-0001.png' if status == 'HOLDING' else 'public/02.png')
        sha = _once(path, image.read_bytes())
    receipt = path.with_suffix('.receipt.json')
    if not receipt.exists():
        h.publish(receipt, h.encoded(dict(seal_sha256=digest, image_sha256=sha, rendered_at=datetime.now(UTC).isoformat())))
    proof, _ = h.read_json(receipt)
    if (proof['seal_sha256'] != expected or proof['image_sha256'] != sha
            or not locked_at < datetime.fromisoformat(proof['rendered_at']) <= datetime.now(UTC)):
        raise ValueError('CONTINUE18_RENDER_RECEIPT')
    return path

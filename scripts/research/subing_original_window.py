"""Precommit an offline model, capture cutoff-only JM cases, then render without model annotations."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from scripts.research import subing_original_batch6 as seal
from scripts.research import subing_original_blind as blind

ROOT = blind.ROOT
OUTPUT = ROOT / 'output/subing-original-independent-07'
PROTOCOL = 'docs/research/subing-original-independent-window.md'
PROTOCOL_SHA = '5570b6e4c192950ec4341240f0a060572e779347fd8ba0bf0e3b0102c687e173'
WINDOWS = {'blind': (date(2026, 4, 13), date(2026, 4, 16)),
           'development': (date(2026, 3, 16), date(2026, 4, 10))}
EMPTY = seal.EMPTY | {'DATA_INSUFFICIENT', 'INELIGIBLE_OTHER_RANK1'}
FILES = (PROTOCOL, 'scripts/research/subing_original_window.py', 'scripts/research/subing_original_entry_study.py',
         'scripts/research/subing_original_blind.py', 'scripts/research/subing_original_batch6.py',
         'scripts/research/subing_original_jm_entry_v4.py', 'scripts/research/subing_original_jm_entry_v5.py',
         'scripts/research/subing_original_review03_entry.py', 'packages/quant-core/guiyi_quant/subing_original',
         'packages/quant-core/guiyi_quant/indicators', 'services/quant-api/app/market_data',
         *(f'packages/quant-core/guiyi_quant/subing_original_{module}.py' for module in
           ('entry_v4', 'entry_v5', 'entry_v6', 'entry_v7', 'learned_entry', 'feature_review_v2')))


def _wire(data):
    return json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False, default=str))


def _git(*args):
    return subprocess.check_output(['git', '-c', 'core.fsmonitor=false', *args], cwd=ROOT).decode().strip()


def _sources(commit):
    if (seal.digest((ROOT / PROTOCOL).read_bytes()) != PROTOCOL_SHA
            or _git('diff', '--name-only', commit, '--', *FILES)):
        raise ValueError('PRECOMMIT_SOURCE_DRIFT')
    names = _git('ls-tree', '-r', '--name-only', commit, '--', *FILES).splitlines()
    names = [name for name in names if name.endswith(('.md', '.py'))]
    for required in (PROTOCOL, FILES[1], FILES[2], 'packages/quant-core/guiyi_quant/subing_original_learned_entry.py'):
        if required not in names:
            raise ValueError('PRECOMMIT_MISSING_SOURCE')
    return {name: seal.digest((ROOT / name).read_bytes()) for name in names}


def freeze(output=OUTPUT):
    from guiyi_quant.subing_original_learned_entry import entry_model_payload
    from scripts.research import subing_original_entry_study as study

    commit = _git('rev-parse', 'HEAD')
    sources = _sources(commit)
    cases = study.training_cases()
    if any(row.factors.cross.bar_end.astimezone(blind.TZ).date() >= WINDOWS['development'][0]
           for row in cases.values()):
        raise ValueError('TRAINING_WINDOW_OVERLAP')
    model, report = study.study(cases)
    body = dict(protocol=PROTOCOL_SHA, commit=commit, sources=sources, model=entry_model_payload(model),
                training_rows=len(cases), summary=report['summary'], frozen_at=datetime.now(UTC).isoformat())
    output.mkdir(parents=True, exist_ok=True)
    payload = seal.encoded(_wire(body))
    seal.publish(output / 'freeze.json', payload)
    print('PRECOMMITTED', seal.digest(payload))


def verified_model(output, expected):
    from guiyi_quant.subing_original_learned_entry import load_entry_model

    raw = (output / 'freeze.json').read_bytes()
    if seal.digest(raw) != expected:
        raise ValueError('FROZEN_INPUT_MISMATCH')
    lock = json.loads(raw)
    if lock['protocol'] != PROTOCOL_SHA or lock['sources'] != _sources(lock['commit']):
        raise ValueError('FROZEN_SOURCE_MISMATCH')
    return load_entry_model(lock['model'])


def predict(model, body):
    from guiyi_quant.subing_original_learned_entry import evaluate_learned_entry
    from scripts.research.subing_original_entry_study import _to_market

    clock = body['cutoff']
    source = body['provenance']
    if (body['status'] != seal.HAS_CASE or body['contract'] != blind.CONTRACT or body['frequency'] != '15m'
            or body['exchange'] != 'DCE' or source['rank1'] != blind.CONTRACT
            or clock != body['day_scan'][-1] or body['context'][-1]['trading_day'] != body['trading_day']
            or body['daily_context'][-1] != body['prior_daily']):
        raise ValueError('WINDOW_CASE_IDENTITY')
    facts = _to_market(body, {'15m.json': source['m15_prefix_source_sha256'],
                              '1d.json': source['daily_prefix_source_sha256']})
    at = datetime.fromisoformat(clock)
    actual = evaluate_learned_entry(model, facts, as_of=at)
    equal = evaluate_learned_entry(model, facts, as_of=at, counterfactual_volume=facts.previous_volume)
    if equal.intent is not None or not equal.counterfactual:
        raise ValueError('COUNTERFACTUAL_INTENT')
    reference = seal.model_outputs(body)
    return _wire(dict(facts=asdict(facts), actual=asdict(actual), equal=asdict(equal),
                      reference_only={k: row['decision'] for k, row in reference.items()}))


def _record(directory, key, expected, model, prior, fetch):
    path = directory / f'{key}.json'
    if path.exists():
        record = json.loads(path.read_bytes())
        body = record['input']
    else:
        body = fetch(key, cases={key: date.fromisoformat(key)}, protocol_hash=PROTOCOL_SHA,
                     recognize_closed=True, recognize_other_rank1=True, daily_context_size=3)
    if (body['protocol_sha256'] != PROTOCOL_SHA or body['trading_day'] != key or body['case'] != key
            or body['status'] not in EMPTY | {seal.HAS_CASE}):
        raise ValueError('WINDOW_SELECTION_MISMATCH')
    if body['status'] == seal.HAS_CASE and (
        datetime.fromisoformat(body['cutoff']).astimezone(blind.TZ).date().isoformat() != key
    ):
        raise ValueError('WINDOW_DAY_MISMATCH')
    forecasts = predict(model, body) if body['status'] == seal.HAS_CASE else None
    envelope = dict(input=body, input_sha256=seal.digest(seal.encoded(body)), freeze_sha256=expected,
                    previous=prior, forecasts=forecasts, lane=directory.name)
    if path.exists():
        if record != dict(envelope, sealed_at=record['sealed_at']):
            raise ValueError('WINDOW_SEAL_DRIFT')
    else:
        record = dict(envelope, sealed_at=datetime.now(UTC).isoformat())
        seal.publish(path, seal.encoded(record))
    return body, seal.digest(path.read_bytes())


def capture(lane, expected, *, output=OUTPUT, fetch=blind.read_case):
    model = verified_model(output, expected)
    directory = output / lane
    start, end = WINDOWS[lane]
    directory.mkdir(parents=True, exist_ok=True)
    prior = expected
    for offset in range((end - start).days + 1):
        key = (start + timedelta(days=offset)).isoformat()
        body, prior = _record(directory, key, expected, model, prior, fetch)
        print(key, body['status'], prior, flush=True)
        if lane == 'blind' and body['status'] == seal.HAS_CASE:
            return


def render(expected, *, output=OUTPUT):
    # The renderer uses only the public prefix. Its input is checked against the externally pinned seal.
    directory = output / 'blind'
    first, last = WINDOWS['blind']
    for offset in range((last - first).days + 1):
        key = (first + timedelta(days=offset)).isoformat()
        data = (directory / f'{key}.json').read_bytes()
        record = json.loads(data)
        body = record['input']
        if body['status'] in EMPTY:
            continue
        if (record['lane'] != 'blind' or record['forecasts'] is None
                or body['case'] != key or body['protocol_sha256'] != PROTOCOL_SHA
                or seal.digest(data) != expected or record['input_sha256'] != seal.digest(seal.encoded(body))):
            raise ValueError('PUBLIC_PREVIEW_WITHOUT_MATCHED_SEAL')
        public = output / 'public'
        public.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=output) as scratch:
            path = Path(scratch)
            seal.publish(path / f'case-{key}.json', seal.encoded(body))
            blind.render(key, path, title='独立对照 · ', number=1)
            png = (path / f'case-{key}.png').read_bytes()
            seal.publish(public / '01.png', png)
            seal.publish(public / '01.json', seal.encoded(dict(seal_sha256=expected,
                         image_sha256=seal.digest(png), cutoff=body['cutoff'], sealed_at=record['sealed_at'],
                         rendered_at=datetime.now(UTC).isoformat())))
        return
    raise ValueError('NO_QUESTION_IN_WINDOW')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('freeze', 'development', 'blind', 'render'))
    parser.add_argument('--sha256')
    args = parser.parse_args()
    if args.operation == 'freeze':
        freeze()
    elif not args.sha256:
        parser.error('Supply a precommitted digest.')
    elif args.operation == 'render':
        render(args.sha256)
    else:
        capture(args.operation, args.sha256)

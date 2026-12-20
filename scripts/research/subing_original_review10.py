"""Historical paper 10. Freeze model, seal new forecasts, then project only the reviewed market fields."""
from datetime import UTC, datetime
from decimal import Decimal
import json
from pathlib import Path
import re
import sys

from scripts.research import subing_original_blind_score18 as score
from scripts.research import subing_original_owner18 as owner
from scripts.research import subing_original_short_comparison as old
from scripts.research import subing_original_short_inputs as market
from scripts.research import subing_original_short_review as ui

ROOT = old.ROOT
OUT = ROOT / 'output/subing-original-evidence-23/short'
PLAN = '4b432143ff84840f9c6187ebb1a45851d21dbb93cf9c8b7ce36eab7076fcb415'
HEADER = '苏冰 Original · 空头历史对照 10 · '
COLUMNS = ('strict', 'research')


def _freeze():
    from scripts.research import subing_original_entry23 as entry

    old.checked('docs/research/subing-original-short23-protocol.md', PLAN)
    old.checked('scripts/research/subing_original_short_review.py',
                'd8df3b8151dc65969343b0e45efa7a125714220d6a2c63eba8865a4b7076b1ee')
    score._pinned(old.LOCK, owner.SHORT)
    sources = old.source_files()
    for path in map(Path, (__file__, entry.__file__, ui.__file__, score.__file__, owner.__file__)):
        sources[str(path.resolve().relative_to(ROOT))] = old.digest(path.read_bytes())
    return dict(model=entry.freeze_model(), protocol=PLAN, files=sources, historical_input=old.ARCHIVE,
                previous_paper=owner.SHORT, executable=False, oos=False)


def _stage(name, data, *, write, after=None):
    file = OUT / name
    if write and not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC)
        if after is not None and stamp <= after:
            raise ValueError('SHORT23_ORDER')
        old.publish(file, old.encoded(dict(at=stamp.isoformat(), data=data)))
    raw = file.read_bytes()
    saved = json.loads(raw)
    stamp = datetime.fromisoformat(saved['at'])
    if (stamp.utcoffset() is None or stamp > datetime.now(UTC) or after is not None and stamp <= after
            or old.encoded(dict(at=saved['at'], data=data)) != raw):
        raise ValueError('SHORT23_DRIFT_' + name)
    return old.digest(raw), stamp


def _selection(events, previous):
    anchors, excluded = old.original_anchors(events)
    source = json.loads(old.checked('output/subing-original-owner-review/03/replay.json', old.REVIEW))
    panels = [source['profiles']['cases'][code]['panels'][letter] for code in ('C3', 'C4', 'C5') for letter in 'AB']
    shown = [events[p['facts']['signal_source']] for p in panels] + list(previous)
    for event in shown:
        for bars in (event['context'], *event['higher'].values()):
            excluded.update((event['product'], r['trading_day']) for r in bars)
    extra = {'jm': ('05-26', '11-21', '11-24'), 'sa': ('08-30', '10-27', '10-30', '10-31', '11-23', '11-24')}
    for product, days in extra.items():
        excluded.update((product, '2023-' + day) for day in days)
    eligible = {}
    for key, event in events.items():
        day, product = event['trading_day'], event['product']
        if not day.startswith('2023-'):
            raise ValueError('SHORT23_YEAR')
        if day.startswith(dict(jm='2023-12-', sa='2023-07-')[product]):
            excluded.add((product, day))
        if not event['qualification']['gaps'] and score._has_volume(event['context']):
            eligible[key] = old.observation(event)
    selected, missing = old.select(events, eligible, anchors, excluded)
    days = {(events[k]['product'], events[k]['trading_day']) for k in selected}
    if not selected or days & excluded or len(days) != len(selected) or len(selected) + len(missing) != 9:
        raise ValueError('SHORT23_SAMPLE')
    return selected, missing, sorted(excluded)


def _fields(result):
    if result['intent'] is not None:
        raise ValueError('SHORT23_INTENT')
    fields = {k: {} for k in score.DIMENSIONS}
    for column in COLUMNS:
        pair = result[column]
        for name in ('actual', 'equal'):
            cell = pair[name]
            if (cell['intent'] is not None or cell['counterfactual'] is not (name == 'equal')
                    or cell['status'] not in (*score.SHORT_CHOICE.values(), 'WAIT_EVIDENCE')
                    or cell['geometry'] not in ('NEAR', 'FAR', 'UNPROVEN')
                    or cell['geometry'] != pair['actual']['geometry']):
                raise ValueError('SHORT23_FORECAST')
            fields[name][column] = 'ABSTAIN' if cell['status'] == 'WAIT_EVIDENCE' else cell['status']
        label = pair['actual']['geometry']
        fields['near'][column] = 'ABSTAIN' if label == 'UNPROVEN' else label
    return fields


def _forecasts(model):
    from scripts.research import subing_original_entry23 as entry

    identity, _, previous = old.verify()
    if identity != owner.SHORT or len(previous) != 8:
        raise ValueError('SHORT23_PREVIOUS')
    events = market.load(expected_sha256=old.ARCHIVE)['events']
    selected, missing, excluded = _selection(events, previous)
    records, cards = {}, []
    for number, key in enumerate(selected, 1):
        event = events[key]
        before = old.digest(old.encoded(event))
        forecast = entry.predict(event, model=model)
        _fields(forecast)
        if (forecast['event_id'] != key or forecast['input_sha256'] != before
                or forecast['model_sha256'] != model['model_sha256']
                or any(forecast[col][lane]['evaluated_volume'] != Decimal(str(event['context'][i]['volume']))
                       for col in COLUMNS for lane, i in (('actual', -1), ('equal', -2)))):
            raise ValueError('SHORT23_BINDING')
        if before != old.digest(old.encoded(event)):
            raise ValueError('SHORT23_MUTATED')
        records[f'U{number:02d}'] = dict(event=key, market_sha256=before, forecasts=forecast)
        cards.append(event)
    return dict(excluded=excluded, missing=missing, records=records), cards


def _page(identity, events):
    # Reuse the signed 05 template, never substitute inside chart or answer data.
    template = ui.HTML
    for source, replacement in (
        ('空头图例 05', '空头图例 10'), ('空头历史对照 05', '空头历史对照 10'),
        ('subing05-', 'subing10-'), ("answers.push('[K'", "answers.push('[U'"),
        ('之前已判断过这张图', '此前已见过这张图'),
    ):
        if source not in template:
            raise ValueError('SHORT23_TEMPLATE')
        template = template.replace(source, replacement)
    data = json.dumps([ui.card(event) for event in events], ensure_ascii=False, allow_nan=False)
    return template.replace('@LOCK@', identity).replace('@CARDS@', data.replace('<', r'\u003c')).encode()


def run(mode='verify'):
    if mode not in ('freeze', 'seal', 'render', 'verify'):
        raise ValueError('SHORT23_MODE')
    frozen = _freeze()
    first, started = _stage('private/rules.json', frozen, write=mode == 'freeze')
    if mode == 'freeze':
        return dict(rule_sha256=first, frozen_at=started.isoformat())
    body, events = _forecasts(frozen['model'])
    if old.encoded(frozen) != old.encoded(_freeze()):
        raise ValueError('SHORT23_MODEL_CHANGED')
    seal, locked = _stage('private/answers.json', dict(rules=first, **body), write=mode == 'seal', after=started)
    summary = dict(seal=seal, locked_at=locked.isoformat(), count=len(events))
    if mode == 'seal':
        return summary
    public = OUT / 'public/review-10.html'
    page = _page(seal, events)
    if mode == 'render' and not public.exists() and not (OUT / 'public/receipt.json').exists():
        public.parent.mkdir(parents=True, exist_ok=True)
        old.publish(public, page)
    if public.read_bytes() != page:
        raise ValueError('SHORT23_PAGE')
    receipt, shown = _stage('public/receipt.json', dict(**summary, page=old.digest(page)),
                            write=mode == 'render', after=locked)
    paper = score._Paper(seal, locked, shown, {key: _fields(row['forecasts']) for key, row in body['records'].items()})
    return dict(**summary, receipt=receipt, rendered_at=shown.isoformat(), path=str(public)), paper


def _evaluate(paper, transcript=None, received_at=None):
    rows = []
    prefix = None
    if transcript is not None:
        lines = transcript.decode().strip().splitlines()
        if len(lines) < 2 or lines[0] != HEADER + paper.seal[:12]:
            raise ValueError('SHORT23_HEADER')
        prefix = paper.seal[:12]
        for line in lines[1:]:
            match = re.fullmatch(r'\[(U\d\d)\] (.+)', line)
            if not match:
                raise ValueError('SHORT23_FORMAT')
            rows.append(owner._short_choice(*match.groups()))
    return score._score('10', paper, rows, prefix, received_at)


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in ('--freeze', '--seal', '--render', '--verify'):
        raise SystemExit('use --freeze, --seal, --render, then --verify')
    outcome = run(sys.argv[1][2:])
    print(old.encoded(outcome[0] if isinstance(outcome, tuple) else outcome).decode())

"""Seal short-side comparisons on the opened 2023 first fold before rendering any question."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

from guiyi_quant.subing_original.entry import DailyBackground, EntryObservation
from guiyi_quant.subing_original_feature_review_v2 import cross_chart_facts
from scripts.research.subing_original_batch6 import publish

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/subing-original-short-09'
PRIVATE = OUT / 'private'
LOCK = PRIVATE / 'predictions.json'
PROTOCOL = 'b7b21d621a841e4f6b437db61bbc180c86381612a00cfe73e056d34be0094ea8'
MODES = '567e82267b69abc63f69436f02ed4eead206dd6d1b3f24488c48a60c3e9ac3ea'
REVIEW = '9b7a060b44b9ea04d075284b8768b570a427fb16a852c5e70a8fdb0b7fb4b93b'
TRAIN = '41d19c6b395b5a4bab084e9d1b5516d81c3f9c09291104e2896f2d5ba84f1178'
ARCHIVE = 'a8042c174fa856214ba5007cbef3a9a0f406b6ec359148537caaa26a04fafee2'
BOOK = '6e4d58dadde8a77bcb5fcd46df44167c9b58c26ccb9f9231a209d50311a6902e'
COHORTS = {('jm', '30m'): 108, ('jm', '60m'): 58, ('sa', '30m'): 99}
DT = datetime.fromisoformat
D = Decimal


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, default=str, sort_keys=True,
                      separators=(',', ':')).encode()


def digest(data):
    return sha256(data).hexdigest()


def checked(relative, expected):
    raw = (ROOT / relative).read_bytes()
    if digest(raw) != expected:
        raise ValueError('SHORT09_ARCHIVE_DRIFT ' + relative)
    return raw


def numeric(row, key):
    return None if row[key] is None else D(str(row[key]))


def _series(rows, event, frequency):
    last = None
    cutoff = DT(event['observed_at'])
    for row in rows:
        at, known = DT(row['bar_end']), DT(row['confirmed_at'])
        if (at.utcoffset() is None or known.utcoffset() is None or at > known or known > cutoff
                or row['contract'] != event['contract'] or not row['source_identity']
                or row.get('frequency', frequency) != frequency
                or row['trading_day'] > event['trading_day']
                or (frequency != event['frequency'] and known >= cutoff)
                or (frequency == '1d' and row['trading_day'] >= event['trading_day'])
                or (last and (last[0] >= at or last[1] >= known or last[2] > row['trading_day']))):
            raise ValueError('SHORT09_PREFIX_CLOCK_OR_CONTRACT')
        last = (at, known, row['trading_day'])


def observation(event):
    context = event['context']
    if (event['side'] != 'SHORT' or (event['product'], event['frequency']) not in COHORTS
            or not 2 <= len(context) <= 28):
        raise ValueError('SHORT09_INPUT_SCOPE')
    _series(context, event, event['frequency'])
    for freq, rows in event['higher'].items():
        if freq not in ({'60m', '1d'} if event['frequency'] == '30m' else {'1d'}):
            raise ValueError('SHORT09_UPPER_SCOPE')
        _series(rows, event, freq)
    p, r = context[-2:]
    prior = event['prior_trading_day']
    daily = event['higher'].get('1d', [])
    background = None
    if daily and prior and daily[-1]['trading_day'] == prior:
        b = daily[-1]
        background = DailyBackground(b['contract'], date.fromisoformat(prior), DT(b['bar_end']),
                                     DT(b['confirmed_at']), numeric(b, 'close'), numeric(b, 'ema21'),
                                     b['source_identity'])
    at = DT(event['observed_at'])
    if (DT(r['bar_end']) != at or DT(r['confirmed_at']) != at or r['trading_day'] != event['trading_day']
            or not event['qualification']['cross_rebuilt']):
        raise ValueError('SHORT09_CURRENT_BAR')
    item = EntryObservation(
        event['product'], event['contract'], event['frequency'], date.fromisoformat(event['trading_day']),
        at, at, event['event_id'], cross='DEATH', previous_source_identity=p['source_identity'],
        previous_bar_end=DT(p['bar_end']), previous_confirmed_at=DT(p['confirmed_at']),
        previous_dif=numeric(p, 'dif'), previous_dea=numeric(p, 'dea'),
        dif=numeric(r, 'dif'), dea=numeric(r, 'dea'), volume=numeric(r, 'volume'),
        previous_volume=numeric(p, 'volume'), close=numeric(r, 'close'), ema21=numeric(r, 'ema21'),
        prior_trading_day=date.fromisoformat(prior) if prior else None, daily=background,
    )
    facts = cross_chart_facts(item, as_of=at)
    if (facts is None or facts.scope.side != 'SHORT'
            or facts.height_points != numeric(event['facts'], 'height_points')
            or facts.volume_ratio != numeric(event['facts'], 'volume_ratio')):
        raise ValueError('SHORT09_FACT_DIFFERENCE')
    return item


def original_anchors(events):
    from guiyi_quant.subing_original_short_entry import ANCHORS

    source = json.loads(checked('output/subing-original-owner-review/03/replay.json', REVIEW))
    book = json.loads(checked('output/subing-original-casebook/v2/casebook.json', BOOK))
    cases = source['profiles']['cases']
    pairs = {(scope.product, scope.frequency): pair for scope, pair in ANCHORS if scope.side == 'SHORT'}
    anchors = {}
    excluded = set()
    for code in ('C3', 'C4', 'C5'):
        for panel, label in [('A', 'NEAR'), ('B', 'FAR')]:
            row = cases[code]['panels'][panel]
            fact = row['facts']
            key = fact['signal_source']
            event = events[key]
            pair = pairs[event['product'], event['frequency']]
            height, close, ref = ((pair.near_points, pair.near_close, pair.review_source_ids[0]) if panel == 'A'
                                  else (pair.far_points, pair.far_close, pair.review_source_ids[1]))
            if (row['intersection_label'] != label or event['contract'] != fact['contract']
                    or ref != row['review_source_id'] or height != numeric(fact, 'height_points')
                    or close != numeric(fact, 'close') or close != numeric(event['facts'], 'close')
                    or DT(event['observed_at']) != DT(fact['bar_end'])
                    or numeric(event['facts'], 'height_points') != numeric(fact, 'height_points')
                    or fact['scope'] != {k: event[k] for k in ('product', 'frequency', 'side')}):
                raise ValueError('SHORT09_CHART_IDENTITY')
            anchors.setdefault((event['product'], event['frequency']), {})[label] = numeric(fact, 'height_points')
            excluded.add((event['product'], event['trading_day']))
    # The v2 book has six 2023 charts (also represented as training links). Reject any silent extension.
    for key, row in book['cases'].items():
        if '2023-' in json.dumps(row) and not key.startswith(('training/C3', 'training/C4', 'training/C5',
                                                              'approval/C3', 'approval/C4', 'approval/C5')):
            raise ValueError('SHORT09_CHECK_OVERLAP ' + key)
    if set(anchors) != set(COHORTS) or any(len(a) != 2 or a['NEAR'] * a['FAR'] <= 0
                                         or abs(a['NEAR']) >= abs(a['FAR']) for a in anchors.values()):
        raise ValueError('SHORT09_ANCHOR_SCOPE')
    return anchors, excluded


def select(events, observations, anchors, excluded):
    """Use only market facts and old anchors. Nothing here receives a prediction or a return."""
    used = set(excluded)
    choices, missing = [], []
    for scope in COHORTS:
        for group in ('NEAR_LOWER', 'NEAR_OTHER', 'FAR'):
            limit = anchors[scope][group.split('_')[0]]
            eligible = []
            for key, o in observations.items():
                e = events[key]
                if ((o.product, o.frequency) != scope or (o.product, e['trading_day']) in used
                        or not o.daily or len(e['context']) < 26
                        or None in (o.daily.close, o.daily.ema21, o.close, o.ema21, o.volume, o.previous_volume)
                        or not o.previous_volume):
                    continue
                h = numeric(e['facts'], 'height_points')
                if h * limit <= 0:
                    continue
                if group == 'FAR':
                    if abs(h) <= abs(limit):
                        continue
                elif abs(h) >= abs(limit) or (o.volume < o.previous_volume) != (group == 'NEAR_LOWER'):
                    continue
                eligible.append((o.daily.close >= o.daily.ema21, o.close >= o.ema21,
                                 abs(h - limit), o.bar_end, key))
            if not eligible:
                missing.append([*scope, group])
                continue
            key = min(eligible)[-1]
            choices.append(key)
            used.add((scope[0], events[key]['trading_day']))
    return sorted(choices, key=lambda k: (observations[k].product, observations[k].bar_end, k)), missing


def source_files():
    from guiyi_quant import subing_original_short_entry, subing_original_feature_review_v2, subing_original_feature_review_v3
    from guiyi_quant.indicators import subing_macd
    from guiyi_quant.subing_original import entry
    from scripts.research import subing_original_short_inputs

    paths = [Path(module.__file__).resolve() for module in (subing_original_short_entry, subing_original_short_inputs,
             entry, subing_macd, subing_original_feature_review_v2, subing_original_feature_review_v3)]
    paths.append(Path(__file__).resolve())
    return {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in paths}


def build():
    from scripts.research import subing_original_short_inputs as market
    from guiyi_quant.subing_original_short_entry import evaluate_short_entry, evaluate_short_direction_mirror

    checked('docs/research/subing-original-short-protocol.md', PROTOCOL)
    checked('docs/research/subing-original-short-predictions.md', MODES)
    files = source_files()
    data = market.load(expected_sha256=ARCHIVE)
    events = data['events']
    if (Counter((e['product'], e['frequency']) for e in events.values()) != COHORTS
            or any(k != e['event_id'] for k, e in events.items()) or data['training_sha256'] != TRAIN
            or data['shortfalls']):
        raise ValueError('SHORT09_COHORT_CHANGED')
    observations = {key: observation(event) for key, event in events.items()}
    anchors, excluded = original_anchors(events)
    selected, missing = select(events, observations, anchors, excluded)
    predictions = {}
    for key, o in observations.items():
        outputs = {}
        for mode in ('confirmed', 'research', 'mirror'):
            for scenario in ('actual', 'equal'):
                if mode == 'mirror':
                    decision = evaluate_short_direction_mirror(o, as_of=o.confirmed_at, equal_volume=scenario == 'equal')
                else:
                    decision = evaluate_short_entry(o, as_of=o.confirmed_at, research=mode == 'research',
                                                    equal_volume=scenario == 'equal')
                if decision.intent is not None:
                    raise ValueError('SHORT09_NON_EXECUTABLE')
                outputs[mode + '_' + scenario] = asdict(decision)
        predictions[key] = dict(input_sha256=digest(encoded(events[key])), predictions=outputs)
    if files != source_files():
        raise ValueError('SHORT09_CODE_DRIFT')
    body = dict(usage='RETROSPECTIVE_ONLY_NO_ORDERS', files=files, protocol=PROTOCOL, modes=MODES,
                training=TRAIN, archive=ARCHIVE, input_sha256=digest(encoded(data)), prior_review=REVIEW,
                casebook=BOOK, selected=selected, missing=missing, events=predictions)
    return body, events


def verify():
    raw = LOCK.read_bytes()
    lock = json.loads(raw)
    stamp = DT(lock['sealed_at'])
    if stamp.utcoffset() is None or stamp > datetime.now(UTC):
        raise ValueError('SHORT09_SEAL_TIME')
    body, events = build()
    if encoded(body) != encoded(lock['body']):
        raise ValueError('SHORT09_REPLAY_DIFFERENCE')
    return digest(raw), stamp, [events[k] for k in body['selected']]


def main():
    if sys.argv[1:] == ['--seal']:
        body, _ = build()
        PRIVATE.mkdir(exist_ok=True, parents=True)
        publish(LOCK, encoded(dict(sealed_at=datetime.now(UTC).isoformat(), body=body)))
    elif sys.argv[1:] != ['--verify']:
        raise SystemExit('use --seal once, then --verify')
    identity, stamp, items = verify()
    print(identity, stamp.isoformat(), 'questions', len(items), 'events', sum(COHORTS.values()))


if __name__ == '__main__':
    main()

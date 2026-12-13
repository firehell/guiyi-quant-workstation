"""Seal a new short-side questionnaire from the opened 2023 physical prefix archive."""

from collections import Counter
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
import json
from pathlib import Path
import re
import sys

from guiyi_quant import subing_original_entry31 as policy
from guiyi_quant.subing_original_entry27 import ShortFacts
from guiyi_quant.subing_original_entry28 import EntryFacts, PriorAverage
from guiyi_quant.subing_original_entry29 import AdjacentAverage
from guiyi_quant.subing_original_period_review import PeriodFact
from scripts.research import subing_original_short_comparison as old
from scripts.research import subing_original_short_inputs as market
from scripts.research import subing_original_short_review as ui


ROOT = old.ROOT
OUT = ROOT / 'output/subing-original-evidence-35/short'
PLAN = 'docs/research/subing-original-short35-protocol.md'
FOLD = ('2023-01-01', '2023-12-31')
SCOPES = (('jm', '30m'), ('jm', '60m'), ('sa', '30m'))
PROFILES = 'output/subing-original-owner-review/03/replay.json'
OLD_K = 'output/subing-original-short-09/private/predictions.json'
OLD_U = 'output/subing-original-evidence-23/short/private/answers.json'
OLD_K_PAGE = 'output/subing-original-evidence-21/protection/public/review-08.html'
OLD_L_PAGE = 'output/subing-original-evidence-22/public/review-09.html'
OLD = {
    PROFILES: old.REVIEW,
    OLD_K: '112b1bbe1ba246b8120354adcfecef7d4f6139f0bec0788e951243286ca584ec',
    OLD_U: '5926b413df313632b2c8e2cba939dcbb63f14fe942b9f30486b2d395151fbde7',
    'output/subing-original-evidence-23/short/public/receipt.json': '419117047243480372649a66bbb171220cc08f06e319c4deb080ea734d5d959a',
    OLD_K_PAGE: '606b85af35e93b253446cd7f01a0eb191c804f105419470dadb394d2cc740c19',
    OLD_L_PAGE: '6a1e16529d9c6eb076088f6c1ea1970cd808f0c0d525c8dcbfea4c70ae1f5839',
}
COURSE_DAYS = {'jm': ('2023-05-26', '2023-11-20', '2023-11-21', '2023-11-24'),
               'sa': ('2023-08-30', '2023-10-27', '2023-10-30', '2023-10-31', '2023-11-23', '2023-11-24')}
# A33 is in the published batch 15 and belongs to this fold. Its public
# historical metadata is in review15.boundary_cards, apart from the April page.
EXTRA_SHOWN = (('jm', '2023-08-23'),)


def _rule_identity():
    sources = old.source_files()
    for path in (Path(__file__), Path(ui.__file__), *(Path(policy.__file__).with_name(f'subing_original_entry{n}.py')
                                                     for n in range(27, 32))):
        sources[str(path.resolve().relative_to(ROOT))] = old.digest(path.read_bytes())
    return dict(protocol=old.digest((ROOT / PLAN).read_bytes()), archive=old.ARCHIVE, window=FOLD,
                previous_display_records=OLD, sources=sources, policy=policy.POLICY,
                calibration_mode='POINT_IN_TIME', executable=False, oos=False)


def _stage(name, data, *, write=False, after=None):
    path = OUT / name
    if write and not path.exists():
        stamp = datetime.now(UTC)
        if after is not None and stamp <= after:
            raise ValueError('SHORT35_STAGE_CLOCK')
        path.parent.mkdir(parents=True, exist_ok=True)
        old.publish(path, old.encoded(dict(at=stamp.isoformat(), data=data)))
    raw = path.read_bytes()
    meta = json.loads(raw)
    stamp = old.DT(meta['at'])
    if (stamp.utcoffset() is None or stamp > datetime.now(UTC) or after is not None and stamp <= after
            or old.encoded(dict(at=meta['at'], data=data)) != raw):
        raise ValueError('SHORT35_STAGE_DRIFT:' + name)
    return old.digest(raw), stamp


def _visible_days(event):
    return {(event['product'], row['trading_day']) for rows in (event['context'], *event['higher'].values())
            for row in rows}


def _months(day):
    current = date.fromisoformat(day).replace(day=1)
    previous = (current - timedelta(days=1)).replace(day=1)
    return {str(previous)[:7], str(current)[:7]}


def _already_seen(events):
    panels = json.loads(old.checked(PROFILES, OLD[PROFILES]))['profiles']['cases']
    profile_ids = tuple(panels[case]['panels'][part]['facts']['signal_source']
                        for case in ('C3', 'C4', 'C5') for part in ('A', 'B'))
    k_data = json.loads(old.checked(OLD_K, OLD[OLD_K]))['body']
    k_ids = tuple(k_data['selected'])
    u_data = json.loads(old.checked(OLD_U, OLD[OLD_U]))['data']
    u_ids = tuple(entry['event'] for entry in u_data['records'].values())
    u_receipt = json.loads(old.checked('output/subing-original-evidence-23/short/public/receipt.json',
                                      OLD['output/subing-original-evidence-23/short/public/receipt.json']))['data']
    if (len(profile_ids) != 6 or len(k_ids) != 8 or len(u_ids) != u_receipt['count']
            or len(u_ids) != 6 or u_receipt['seal'] != OLD[OLD_U]):
        raise ValueError('SHORT35_PREVIOUS_DISPLAY_COUNT')
    old.checked('output/subing-original-evidence-23/short/public/review-10.html', u_receipt['page'])
    pinned_inputs = {key: k_data['events'][key]['input_sha256'] for key in k_ids}
    pinned_inputs.update((row['event'], row['market_sha256']) for row in u_data['records'].values())
    if any(old.digest(old.encoded(events[key])) != digest for key, digest in pinned_inputs.items()):
        raise ValueError('SHORT35_PREVIOUS_DISPLAY_INPUT')
    excluded = set(map(tuple, u_data['excluded']))
    source_days = {(product, day) for product, days in COURSE_DAYS.items() for day in days}
    excluded |= source_days
    month_bounds = {('jm', '2023-12'), ('sa', '2023-07')}
    for product, day in source_days | set(EXTRA_SHOWN):
        month_bounds.update((product, month) for month in _months(day))
    for file, expected in ((OLD_K_PAGE, 8), (OLD_L_PAGE, 11)):
        markers = re.findall(r'data-id="[KL]\d+  (JM|SA)\d+  \d+m  (\d{4}-\d{2}-\d{2}) \d\d:\d\d"',
                             old.checked(file, OLD[file]).decode())
        if len(markers) != expected:
            raise ValueError('SHORT35_PREVIOUS_PUBLIC_MARKERS')
        for prefix, day in markers:
            month_bounds.update((prefix.lower(), month) for month in _months(day))
    seen_ids = set(profile_ids + k_ids + u_ids)
    for identity in seen_ids:
        excluded.update(_visible_days(events[identity]))
    dates = {value for event in events.values() for value in _visible_days(event)}
    excluded.update((product, day) for product, day in dates if (product, day[:7]) in month_bounds)
    return seen_ids, excluded, month_bounds


def _eligible(event):
    rows = event['context']
    higher = event['higher']
    return (len(rows) == 28 and all(len(history) == 3 for history in higher.values())
            and not event['qualification']['gaps'] and all(row['ema21'] is not None for row in rows[-2:])
            and all(row['volume'] is not None and D(row['volume']).is_finite() and D(row['volume']) >= 0
                    for row in rows[-2:])
            and D(rows[-2]['volume']) > 0)


def _select(events, seen_ids, excluded):
    choices, missing = [], []
    occupied = set(excluded)
    eligible = [(key, event, _visible_days(event)) for key, event in events.items() if key not in seen_ids
                and _eligible(event) and not (_visible_days(event) & excluded)]
    for product, frequency in SCOPES:
        for lower in (True, False):
            rows = [(old.DT(event['observed_at']), key, days) for key, event, days in eligible
                    if (event['product'], event['frequency']) == (product, frequency) and not (days & occupied)
                    and (D(event['context'][-1]['volume']) < D(event['context'][-2]['volume'])) == lower]
            if not rows:
                missing.append((product, frequency, 'SHRINKING' if lower else 'NON_SHRINKING'))
                continue
            when, key, days = min(rows)
            occupied.update(days)
            choices.append((product, when, key))
    return tuple(key for _, _, key in sorted(choices)), missing


def _forecast(event):
    view = old.observation(event)
    p, r = event['context'][-2:]
    at = view.confirmed_at
    facts = ShortFacts(view.product, view.contract, view.frequency, view.trading_day, view.bar_end, at,
                       view.previous_bar_end, view.previous_confirmed_at, r['source_identity'], p['source_identity'],
                       D(event['facts']['height_points']), view.close, view.ema21, D(p['ema21']), 'UNPROVEN',
                       view.volume, view.previous_volume)
    freq = '60m' if view.frequency == '30m' else '1d'
    prior, latest = event['higher'][freq][-2:]
    bar = PeriodFact(view.product, view.contract, freq, old.DT(latest['bar_end']), old.DT(latest['confirmed_at']),
                     latest['source_identity'], None, 'EMA_SIDE')
    adjacent = AdjacentAverage(bar.bar_end, PriorAverage(bar, D(latest['ema21']) - D(prior['ema21']),
                                                        D(latest['close']) - D(latest['ema21'])))
    forecasts = {}
    for lane, qty in (('actual', None), ('equal', view.previous_volume)):
        answer = policy.evaluate_entry(EntryFacts(facts, 'SHORT', 'EMA21'), (), as_of=at,
                                       adjacent=adjacent, hypothetical_volume=qty)
        if (answer.intent is not None or answer.counterfactual != (lane == 'equal') or answer.near_donors
                or answer.far_donors):
            raise ValueError('SHORT35_FORECAST_SCOPE')
        forecasts[lane] = asdict(answer)
    return forecasts


def _paper():
    data = market.load(expected_sha256=old.ARCHIVE)
    events = data['events']
    if (tuple(data['window']) != FOLD or data['training_sha256'] != old.TRAIN or data['shortfalls']
            or Counter((e['product'], e['frequency']) for e in events.values()) != old.COHORTS):
        raise ValueError('SHORT35_INPUT_SCOPE')
    seen_ids, excluded, months = _already_seen(events)
    chosen, missing = _select(events, seen_ids, excluded)
    cards = [events[key] for key in chosen]
    records = {}
    for number, event in enumerate(cards, 1):
        records[f'V{number:02}'] = dict(event=event['event_id'], product=event['product'], frequency=event['frequency'],
                                      at=event['observed_at'], trading_day=event['trading_day'],
                                      input_sha256=old.digest(old.encoded(event)), visible_days=sorted(_visible_days(event)),
                                      forecasts=_forecast(event))
    return dict(records=records, missing=missing, excluded=sorted(excluded), conservative_months=sorted(months),
                previous_event_count=len(seen_ids), executable=False, independent_score=None), cards


def _build_page(seal, cards):
    page = ui.build(seal, cards).decode()
    for old_text, new_text in (
        ('空头图例 05', '空头独立对照 35'), ('空头历史对照 05', '空头独立对照 35'),
        ('subing05-', 'subing35-'), ("answers.push('[K'", "answers.push('[V'"),
        ('之前已判断过这张图', '以前见过这张图、这根之后的走势或模型判断'),
        ('　 ·　 量比 ', '　 ·　 相邻总量比 '),
    ):
        if old_text not in page:
            raise ValueError('SHORT35_PUBLIC_TEMPLATE')
        page = page.replace(old_text, new_text)
    return page.encode()


def run(mode):
    if mode not in ('freeze', 'seal', 'render', 'verify'):
        raise ValueError('SHORT35_MODE')
    frozen = _rule_identity()
    rules, started = _stage('private/rules.json', frozen, write=mode == 'freeze')
    if mode == 'freeze':
        return dict(rules=rules, frozen_at=started.isoformat())
    body, cards = _paper()
    if frozen != _rule_identity():
        raise ValueError('SHORT35_RULES_CHANGED')
    seal, locked = _stage('private/predictions.json', dict(rules=rules, **body), write=mode == 'seal', after=started)
    coverage = Counter(f"{event['product']}:{event['frequency']}" for event in cards)
    summary = dict(seal=seal, sealed_at=locked.isoformat(), count=len(cards), coverage=dict(coverage), missing=body['missing'])
    if mode == 'seal' or not cards:
        return summary
    page = OUT / 'public/review-35.html'
    content = _build_page(seal, cards)
    if mode == 'render' and not page.exists() and not (page.parent / 'receipt.json').exists():
        page.parent.mkdir(parents=True, exist_ok=True)
        old.publish(page, content)
    if page.read_bytes() != content:
        raise ValueError('SHORT35_PUBLIC_DRIFT')
    receipt, shown = _stage('public/receipt.json', dict(seal=seal, count=len(cards), page=old.digest(content)),
                            write=mode == 'render', after=locked)
    return dict(**summary, page=str(page), receipt=receipt, rendered_at=shown.isoformat())


if __name__ == '__main__':
    print(json.dumps(run(sys.argv[1]), ensure_ascii=False, sort_keys=True))

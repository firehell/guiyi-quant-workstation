"""Audit three zero-axis scales on already opened listing-to-signal JM tapes."""

from collections import Counter, deque
from dataclasses import asdict, replace
from decimal import Decimal as D
from fractions import Fraction
from itertools import product
from pathlib import Path
import json

from app.market_data.research_inputs import payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry31 import MarketCross
from guiyi_quant.subing_original_entry36 import (ATR_LENGTH, POLICY, SCALES, Geometry, VolatilityBar, estimate,
                                                finding, measured_distance)
from scripts.research import subing_original_entry32 as previous


DT, cmp = previous.DT, previous.cmp
OUT = Path('output/subing-original-evidence-36/entry/report.json')
LAST = '2026-03-17T01:45:00+00:00'
EARLIER_VOLUME = 'output/subing-original-evidence-34/entry/report.json'
VOLUME_SHA = 'd465810fc0b1c3cb6f23874faf4ba8db0d8d9ffbe2e7b150cc01b621fa7e83ae'


def _development_rows():
    # Stream the 15m price/indicator projection through the last already
    # answered historical chart. No separately sealed blind files are opened.
    capture = previous.entry24.clock
    path, digest = capture.inputs.PATH, capture.SOURCE
    previous.entry24._digest(path, digest)
    rows = tuple(previous.entry24._jq(path, '''fromstream(3|truncate_stream(inputs|
                    select(.[0][0:2]==["series","15m"])))
                    | select(type=="object" and .bar_end<=$stop)''', compressed=True, stop=LAST))
    if (not rows or rows[0]['trading_day'] != '2025-05-20' or DT(rows[-1]['bar_end']) != DT(LAST)
            or any(DT(row['bar_end']) > DT(LAST) for row in rows)):
        raise ValueError('ENTRY36_LISTING_OR_MARCH_STOP')
    _, verified, _, _, hashes, _, _ = capture.data('training')
    last_training = DT(verified['15m'][-1]['bar_end'])
    training_rows = tuple(row for row in rows if DT(row['bar_end']) <= last_training)

    def identity(row):
        fields = ('open', 'high', 'low', 'close', 'volume', 'dif', 'dea')
        return (DT(row['bar_end']), row['trading_day'],
                tuple(None if row[key] is None else D(str(row[key])) for key in fields))

    if tuple(map(identity, training_rows)) != tuple(map(identity, verified['15m'])):
        raise ValueError('ENTRY36_LISTING_PUBLISHED_TRAINING_PARITY')
    chart, _ = previous.entry24._j_charts()['J3']
    if tuple(map(identity, rows[-len(chart['context']):])) != tuple(map(identity, chart['context'])):
        raise ValueError('ENTRY36_MARCH_OPENED_CHART_DRIFT')
    return rows, payload_hash((digest, hashes['15m.json'], LAST)), len(training_rows)


def _cohort_rows(block, series, cutoff):
    raw = {DT(row[0]): row for row in series['rows'] if DT(row[0]) <= cutoff}
    for bar, _ in previous.tape._frames(block, series, through=cutoff):
        row = dict(zip(previous.tape.inputs.FIELDS, raw[bar.end], strict=True))
        yield dict(row, dif=bar.dif, dea=bar.dea)


def _measure(rows, contract, source, *, stop=None):
    recently = deque(maxlen=ATR_LENGTH + 1)
    previous_row, previous_end = None, None
    history = []
    for row in rows:
        end = DT(row['bar_end'])
        if stop is not None and end > stop:
            break
        if previous_end is not None and previous_end >= end:
            raise ValueError('ENTRY36_NON_MONOTONE_LISTING_TAPE')
        if previous_row is not None and all(r[k] is not None for r in (previous_row, row) for k in ('dif', 'dea')):
            intersect = cross_point((previous_row['dif'], previous_row['dea']), row['dif'], row['dea'])
            if intersect.cross in ('GOLDEN', 'DEATH'):
                cross = previous._cross_market(contract, previous_row, row, intersect, source)
                point = MarketCross(cross, 'LONG' if intersect.cross == 'GOLDEN' else 'SHORT')
                history.append(measured_distance(point, tuple(recently)))
        recently.append(VolatilityBar(contract, end, end, previous_end, D(row['high']), D(row['low']), D(row['close'])))
        previous_row, previous_end = row, end
    return tuple(history)


def _store_tapes(cases):
    published, source, overlap = _development_rows()
    result = {'JM2605': (published, source, 'CLOCK08_LISTING_PREFIX')}
    for block in previous.tape.load()['segments']:
        targets = tuple(facts.market.bar_end for facts in cases.values() if facts.market.contract == block['contract']
                        and str(facts.market.trading_day) in block['days'] and facts.market.contract != 'JM2605')
        if not targets:
            continue
        series, = (item for item in block['series'] if item['frequency'] == '15m')
        if series['status'] != 'VERIFIED' or block['contract'] in result:
            raise ValueError('ENTRY36_UNPROVEN_OR_DUPLICATE_LISTING_TAPE')
        result[block['contract']] = (tuple(_cohort_rows(block, series, max(targets))), series['rows_sha256'],
                                     'FIVE21_LISTING_PREFIX')
    return result, overlap


def _match(facts, target):
    bar, reference = facts.market, target.cross.market
    fields = ('product', 'contract', 'frequency', 'trading_day', 'bar_end', 'previous_end', 'height', 'close',
              'volume', 'previous_volume')
    return (facts.side == target.cross.side and all(getattr(bar, k) == getattr(reference, k) for k in fields))


def _contrast(cases):
    """Ex post only: label pairs where a smaller-is-nearer ordering fails."""
    near = tuple((k, r) for k, r in cases.items() if r['human_geometry'] == 'NEAR' and r['values'])
    far = tuple((k, r) for k, r in cases.items() if r['human_geometry'] == 'FAR' and r['values'])
    counts, reversals = Counter(), []
    for (a, left), (b, right) in product(near, far):
        group = left['group']
        if group != right['group']:
            continue
        compared = {scale: Fraction(p) >= Fraction(q) for scale, p, q in zip(SCALES, left['values'], right['values'])
                    if p is not None and q is not None}
        for scale, reversed_ in compared.items():
            counts[f'{group}:{scale}:pairs'] += 1
            counts[f'{group}:{scale}:reversed_or_tied'] += reversed_
        conflict = len(compared) == len(SCALES) and all(compared.values())
        if len(compared) == len(SCALES):
            counts[f'{group}:all_scales:pairs'] += 1
            counts[f'{group}:all_scales:reversed_or_tied'] += conflict
        if any(compared.values()):
            reversals.append(dict(group=group, human_near=a, human_far=b, reversed_or_tied=compared,
                                  joint_conflict=conflict))
    return counts, reversals


def _grade(answer, predicted):
    return 'ABSTAIN' if predicted == 'UNPROVEN' else 'MATCH' if answer == predicted else 'DIFFERENCE'


def replay():
    before = previous.replay()['cases']
    old_volume = json.loads(cmp.checked(EARLIER_VOLUME, VOLUME_SHA))
    facts = {key: previous.entry29._restore(row) for key, row in before.items()}
    tapes, overlap = _store_tapes(facts)
    streams = {contract: _measure(rows, contract, source) for contract, (rows, source, _) in tapes.items()}
    cases, counts, volume_counts = {}, Counter(), Counter()
    for key, local in facts.items():
        m = local.market
        if m.bar_end > DT(LAST):
            raise ValueError('ENTRY36_CASE_OUTSIDE_OPENED_HISTORY')
        tape, source, kind = tapes.get(m.contract, ((), None, None))
        stream = streams.get(m.contract, ())
        subject = next((point for point in stream if point.cross.market.bar_end == m.bar_end), None)
        usable_target = subject is not None and _match(local, subject)
        evidence = Geometry('UNPROVEN', 'LISTING_TARGET_IDENTITY_UNPROVEN')
        if usable_target:
            at = m.confirmed_at
            target = replace(subject, cross=MarketCross(m, local.side))
            evidence = estimate(target, stream, as_of=at)
            cropped = _measure(tape, m.contract, source, stop=m.bar_end)
            if (not cropped or cropped[-1] != subject or estimate(target, cropped, as_of=at) != evidence
                    or any(end >= m.bar_end for end in evidence.references)):
                raise ValueError('ENTRY36_CLIPPED_PREFIX_RECOMPUTATION')
        sign = 'positive' if m.height > 0 else 'negative' if m.height < 0 else 'zero'
        group = f'{m.product}:{m.frequency}:{local.side}:{sign}'
        human = before[key]['human_geometry']
        if human is not None:
            for scale, value in zip(SCALES, evidence.scales or ('UNPROVEN',) * 3, strict=True):
                counts[f'{group}:{scale}:{_grade(human, value)}'] += 1
            counts[f'{group}:aggregate:{_grade(human, evidence.status)}'] += 1
        volume = {}
        anchor = old_volume['cases'][key]
        adjacent = previous.entry30._adjacent(before[key]['adjacent'])
        for lane, older in anchor['evaluations'].items():
            qty = None if lane == 'actual' else m.previous_volume if lane == 'equal' else D(lane)
            result = finding(local, evidence, as_of=m.confirmed_at, adjacent=adjacent, hypothetical_volume=qty)
            if result.intent is not None or result.counterfactual != (lane != 'actual'):
                raise ValueError('ENTRY36_NO_EXECUTABLE_INTENT')
            old_answer = older['original_action']
            if old_answer:
                grade = _grade(old_answer, 'UNPROVEN' if result.action == 'WAIT_EVIDENCE' else result.action)
                volume_counts[f'{older["volume"]["relation"]}:{grade}'] += 1
            volume[lane] = dict(volume=older['volume'], historical_action=old_answer, finding=asdict(result))
        if len({lane['finding']['action'] for lane in volume.values()}) != 1:
            raise ValueError('ENTRY36_A23_VOLUME_DEPENDENT_ACTION')
        cases[key] = dict(group=group, market=asdict(m), human_geometry=human, prefix=kind, prefix_sha256=source,
                          geometry=asdict(evidence), values=tuple(None if val is None else str(val)
                          for val in subject.values) if usable_target else None,
                          mean_tr=str(subject.mean_tr) if usable_target and subject.mean_tr is not None else None,
                          volatility_at=subject.volatility_at if usable_target else None,
                          volatility_known_at=subject.volatility_known_at if usable_target else None, volume=volume)
    order_counts, reversals = _contrast(cases)
    listing_tapes = {contract: dict(first_day=rows[0]['trading_day'], through=rows[-1]['bar_end'], bars=len(rows),
                                    source_sha256=source, proof=proof)
                     for contract, (rows, source, proof) in tapes.items()}
    return json.loads(cmp.encoded(dict(policy=POLICY, cases=cases, counts=counts, volume_counts=volume_counts,
                                       order_counts=order_counts, reversals=reversals, checked_training_bars=overlap,
                                       listing_tapes=listing_tapes,
                                       volume_witness_sha256=VOLUME_SHA, a23=old_volume['a23'], independent_score=None, intent=None)))


if __name__ == '__main__':
    result = replay()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    if not OUT.exists():
        with OUT.open('xb') as stream:
            stream.write(raw)
    if OUT.read_bytes() != raw:
        raise ValueError('ENTRY36_EVIDENCE_DRIFT')
    print(json.dumps({key: result[key] for key in ('counts', 'order_counts', 'volume_counts', 'checked_training_bars')},
                     ensure_ascii=False, sort_keys=True))

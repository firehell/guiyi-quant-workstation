"""Audit the scope of the 66B flat-entry wait on frozen physical evidence."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_audit55 as answered
from scripts.research import subing_adaptive_box61 as physical61
from scripts.research import subing_adaptive_entry47 as entry
from scripts.research import subing_adaptive_use66 as use

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-adaptive-67/context'
PLAN = '5cc1985ac724d3d4660d5183e1a657a71b974840f71c6f2211ed1a40e4b1841e'
SOURCE = 'c1d14886241aa81c35affd506ae36dd9e38bf2e04774ecb250b35c780ba29fa8'
P18_ARCHIVE = 'f469c1db1a110ac9fe63c101ea091cab1bd158ccd44a86640af40251f5a63f42'
AT = datetime.fromisoformat
TICK, D = use.box.TICK, use.D
OPEN = frozenset(('OPEN_LONG', 'OPEN_SHORT'))
RANGE_EXIT = 'P17_RANGE_EXIT_CONFIRMED'


def require(ok, reason):
    if not ok:
        raise ValueError('CONTEXT67_' + reason)


def validate_clock(row, at):
    view = row['view']
    if view['known'] is not None:
        require(AT(view['at']) + TICK == AT(view['known']) < at, 'STRICT_30M')
    support = view['support']
    if support is None:
        require(row['stage'] == 'UNCHANGED_NONWAIT', 'MISSING_SUPPORT')
        return
    known = AT(support['known_at'])
    require(AT(support['box_known_at']) <= known <= AT(view['known']) < at
            and support['range_id'] == view['range_id'], 'SUPPORT_CLOCK')
    require((row['stage'] == 'WAIT_KEPT') == bool(support['dual'])
            and (row['stage'] == 'WAIT_KEPT') == (view['after'] in use.WAITS), 'SUPPORT_ACTION')
    if support['dual']:
        require(support['covered'] and set(support['first']) == {'UP', 'DOWN'}, 'DUAL_SUPPORT')
    for direction, move in support['first'].items():
        first, second = move['before'], move['after']
        require(move['direction'] == direction
                and AT(support['start']) <= AT(first['end']) < AT(second['end']) <= AT(support['end'])
                and AT(first['end']) + TICK == AT(first['known']) < AT(second['known']) <= known
                and AT(second['end']) + TICK == AT(second['known'])
                and first['source'] and second['source'] and first['valid'] and second['valid']
                and first['epoch'] == second['epoch'], 'FLIP_CLOCK')
        sign = 1 if direction == 'UP' else -1
        require(sign * (D(first['close']) - D(first['ema'])) < 0
                < sign * (D(second['close']) - D(second['ema'])), 'FLIP_SIGNS')


def decisions(use66_report):
    """Return a datetime-keyed diagnostic of the complete frozen 66B decisions."""
    require(payload_hash(use66_report) == SOURCE, 'SOURCE')
    result = {}
    for row in use66_report['targets']:
        at = AT(row['at'])
        require(at.utcoffset() is not None and at < use.box.STOP and at not in result, 'TARGET')
        validate_clock(row, at)
        cluster = row['stage'] if row['original'] in OPEN else 'OTHER_TECHNICAL_ACTION'
        result[at] = dict(row, technical_group=cluster)
    require(len(result) == 1379, 'TARGET_COVERAGE')
    return result


def opening_proof(tape, raw, side, expected):
    day, at = raw['trading_day'], AT(raw['bar_end'])
    known = AT(raw['confirmed_at'])
    require(at + TICK == known, 'TARGET_CONFIRMATION')
    day_rows = [x for x in tape.days[day] if AT(x['bar_end']) <= at]
    require(bool(day_rows) and tuple(AT(x['bar_end']) for x in day_rows) == expected
            and day_rows[-1] == raw and all(x['completed'] is True and x['quality'] == 'VERIFIED'
                                            and x['source'] and AT(x['bar_end']) + TICK ==
                                            AT(x['confirmed_at']) <= known for x in day_rows), 'P17_PREFIX')
    first = day_rows[0]
    low, high = D(first['low']), D(first['high'])
    outside = next((x for x in day_rows[1:] if not low <= D(x['close']) <= high), None)
    decision = tape.opening(dict(trading_day=day, bar_end=raw['bar_end'], confirmed_at=raw['confirmed_at'],
                                 direction=side, frequency='15m'))
    exit_at = AT(outside['bar_end']) if outside else None
    require(decision.first_exit_at == exit_at and (decision.reason == RANGE_EXIT) == (outside is not None),
            'P17_RECALC')
    return dict(reason=decision.reason, anchor={k:first[k] for k in ('bar_end','confirmed_at','low','high','source')},
                first_exit={**{k:outside[k] for k in ('bar_end','confirmed_at','close','source')},
                            'side':'UP' if D(outside['close']) > high else 'DOWN'} if outside else None,
                completed_15m=len(day_rows), known_at=known, input_sha256=payload_hash(day_rows))


def owner_context(row, label):
    if row['stage'] == 'WAIT_KEPT':
        if label['human'] == 'OPEN':
            return 'CONFLICT_WITH_CONFIRMED_OPEN'
        if label['human'] == 'WAIT':
            return 'SAME_ACTION_CAUSE_UNPROVEN'
        return 'DISTINCT_ABANDON_ACTION'
    if label['human'] == 'OPEN':
        return 'NO_R5_WAIT_ON_CONFIRMED_OPEN'
    return 'KEEP_ORIGINAL_WAIT_OR_ABANDON'


def p18_figures(targets):
    archive = ROOT / 'output/subing-adaptive-49/discipline' / (P18_ARCHIVE + '.json')
    data = archive.read_bytes()
    require(sha256(data).hexdigest() == P18_ARCHIVE, 'P18_ARCHIVE')
    result = []
    for figure in json.loads(data)['calibration']['figures']:
        at = AT(figure['at'])
        row = targets.get(at)
        if row is not None:
            require((row['contract'],row['side'],row['trading_day']) ==
                    (figure['contract'],'LONG',str(at.date())), 'P18_IDENTITY')
        result.append(dict(figure, frequency='15m', frozen_target=row))
    require([x['answer'] for x in result] == ['OPEN_LONG','WAIT']
            and all(x['p17_reason'] == 'P18_UNPROVEN' for x in result), 'P18_ANSWERS')
    return result


def report(prepared, *, source=None):
    fixed, marker, _ = (ROOT / 'docs/research/subing-adaptive-context67.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest() == PLAN, 'PROTOCOL')
    source = use.report(prepared) if source is None else source
    rows = decisions(source)
    expected = physical61._coverage(prepared)
    _, tapes, seam = prepared
    targets, counts = {}, Counter()
    for contract, physical in tapes.items():
        physical61._rows(physical, contract, expected)
        tape = entry.Tape(physical.item)
        for at, raw, side in physical61._targets(physical):
            row = rows[at]
            require((row['contract'], row['side'], D(row['price'])) == (contract, side, D(raw['close']))
                    and at not in targets, 'PHYSICAL_TARGET')
            target = dict(row, trading_day=raw['trading_day'], source=raw['source'],
                          confirmed_at=raw['confirmed_at'], early=at < seam)
            group = row['technical_group']
            counts[group, side] += 1
            if group in ('WAIT_KEPT','WAIT_TO_BACKGROUND'):
                endpoints = tuple(end for end, day in expected[contract,'15m']
                                  if day == raw['trading_day'] and end <= at)
                proof = opening_proof(tape, raw, side, endpoints)
                require(proof['reason'] == row['p17'] == RANGE_EXIT, 'ORIGINAL_ADMISSION')
                out = proof['first_exit']
                proof['exit_with_signal'] = (side == 'LONG') == (out['side'] == 'UP')
                proof['exit_on_target'] = AT(out['bar_end']) == at
                target['opening_range'] = proof
            targets[at] = target
    require(targets.keys() == rows.keys(), 'PHYSICAL_COVERAGE')
    cases = []
    for label in answered.cases()['rows']:
        product, contract, frequency, day, text_at, side = label['key']
        row = targets[AT(text_at)]
        require((product, contract, frequency, day, side) ==
                ('jm', row['contract'],'15m',row['trading_day'],row['side']), 'OWNER_IDENTITY')
        cases.append(dict(label=label, verdict=owner_context(row,label), target=row))
    require(len(cases) == 14, 'OWNER_COVERAGE')
    return _wire(dict(protocol=PLAN, source=SOURCE, p18_source=P18_ARCHIVE, charts=source['cases'],
                      targets=[targets[at] for at in sorted(targets)], cases=cases,
                      p18=p18_figures(targets),
                      counts=[dict(group=g,side=s,count=n) for (g,s),n in sorted(counts.items())],
                      original='GENERAL_R5_WAIT_UNPROVEN'))


if __name__ == '__main__':
    result = report(use.history.prepare(market_only=True))
    print(entry.store(OUTPUT, result))

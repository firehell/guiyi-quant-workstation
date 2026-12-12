"""Diagnose time shifts from EMA seeding on prior opens. Does not rescore trades."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack

from guiyi_quant.indicators.macd import initial_macd_state, step_macd
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_original_shared_inputs as shared
from scripts.research.subing_original_course14_inputs import EXIT_INPUT, OUT, publish, source
from scripts.research.subing_original_factor_audit import holding

OUTPUT = OUT / 'macd.json'
EXIT_SHA = '24b386f7089563cb14ae5de667806e90662e40cf2c60b8adacc6f95bfe3e42d1'
# Teaching screen, first camp 009, video seconds 2096 and 2105. Never used by the recursions.
SCREEN = {'2023-10-10': ('-11587.19', '-11335.68', '-503.02'),
          '2023-10-11': ('-10856.44', '-11239.83', '766.79')}


def _single(x):
    return unpack('!f', pack('!f', x))[0]


def _ema(old, current, n):
    return _single(_single(_single(old * (n - 1)) + _single(2 * current)) / (n + 1))


def _screen_lines(closes):
    """Independent arithmetic probe, first observation plus binary32 intermediate operations."""
    for i, x in enumerate(closes):
        if i == 0:
            fast = slow = _single(x)
            dea = 0.0
        else:
            fast = _ema(fast, x, 12)
            slow = _ema(slow, x, 26)
            dea = _ema(dea, _single(fast - slow), 9)
        dif = _single(fast - slow)
        yield dif, dea, _single(2 * (dif - dea))


def _lines(rows, seed):
    if seed == 'screen_probe':
        yield from _screen_lines(float(r['close']) for r in rows)
        return
    state = initial_macd_state(12, 26, 9, ema_seed_policy=seed, histogram_scale=2)
    for r in rows:
        state, points = step_macd(state, float(r['close']), bar_end=r['bar_end'])
        yield tuple(p.value for p in points)


def events(rows, seed):
    previous = None
    for row, current in zip(rows, _lines(rows, seed), strict=True):
        event = None
        if previous is not None and None not in (*previous[:2], *current[:2]):
            event = cross_point(previous[:2], *current[:2])
        yield row, current, event
        previous = current


def classroom(rows):
    outputs = {}
    for seed in ('sma_window', 'first_value', 'screen_probe'):
        samples = {}
        for i, (row, lines, event) in enumerate(events(rows, seed)):
            day = row['trading_day']
            if day not in SCREEN:
                continue
            shown = tuple(f'{x:.2f}' for x in lines)
            samples[day] = dict(lines=lines, displayed=shown, observed=SCREEN[day], matches=shown == SCREEN[day],
                                cross=event.cross, cross_points=event.height,
                                close=row['close'], previous_high=rows[i-1]['high'],
                                above_previous_high=D(row['close']) > D(rows[i-1]['high']),
                                sma21=sum(D(r['close']) for r in rows[i-20:i+1]) / 21)
        outputs[seed] = samples
    return outputs


def compare(rows, start):
    """Same bars, same warm-up mask. Count changed crossing clocks separately from level changes."""
    counts = Counter()
    changes = []
    pair = zip(events(rows, 'sma_window'), events(rows, 'first_value'), events(rows, 'screen_probe'), strict=True)
    for (row, lines, base), (_, _, first), (_, _, probe) in pair:
        if 'dif' in row and (row['dif'], row['dea']) != lines[:2]:
            raise ValueError('SEED14_ARCHIVED_INDICATOR_CHANGED')
        if row['trading_day'] < start:
            continue
        counts['bars'] += 1
        if base is None:
            counts['warming'] += 1
            continue
        if base.cross != 'NONE':
            counts['baseline_crosses'] += 1
        if (base.cross, base.height) != (first.cross, first.height):
            counts['first_event_or_height'] += 1
        if (base.cross, base.height) != (probe.cross, probe.height):
            counts['screen_event_or_height'] += 1
        if base.cross != first.cross or base.cross != probe.cross:
            changes.append(dict(end=row['bar_end'], baseline=base.cross, first=first.cross, probe=probe.cross))
            counts['first_changed_clock'] += int(base.cross != first.cross)
            counts['screen_changed_clock'] += int(base.cross != probe.cross)
    return dict(counts=dict(counts), changed=changes)


def replay():
    raw = gzip.decompress(EXIT_INPUT.read_bytes())
    if sha256(raw).hexdigest() != EXIT_SHA:
        raise ValueError('SEED14_LC_SOURCE_MISMATCH')
    record, = json.loads(raw)
    if record['contract'] != 'LC2401' or record['frequency'] != '1d':
        raise ValueError('SEED14_LC_SCOPE')
    rows = [dict(bar_end=r[0], trading_day=r[1], close=r[5], high=r[3]) for r in record['rows']]
    sample = classroom(rows)
    for seed, cases in sample.items():
        if (list(cases) != list(SCREEN) or classroom(rows[:-1])[seed]['2023-10-10'] != cases['2023-10-10']
                or (seed == 'screen_probe' and not all(case['matches'] for case in cases.values()))):
            raise ValueError('SEED14_SCREEN_WITNESS')
    tapes, jm_source = holding.read_archive()
    training = {freq: compare(values, '0001-01-01') for freq, values in tapes.items()}
    dominant = {freq: compare(values, '2025-12-05') for freq, values in tapes.items()}
    market = shared.load()
    shared_tape = {f'{p}/{freq}': compare(bars, market['window'][0]) for p, series in market['rows'].items()
                   for freq, bars in series.items()}
    return source._wire(dict(policy='classroom_seed_audit_14', input_sha256=EXIT_SHA,
                             code_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                             jm_input=jm_source, shared_input=shared.MARKET_SHA, lc2401=sample,
                             jm_full=training, jm_from_rank1=dominant, shared=shared_tape,
                             orders=[], independent_score=None))


if __name__ == '__main__':
    summary = replay()
    data = json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode() + b'\n'
    if not OUTPUT.exists():
        publish(OUTPUT, data)
    if OUTPUT.read_bytes() != data:
        raise ValueError('SEED14_CHANGE')
    print(sha256(data).hexdigest())
    for group in ('jm_full', 'jm_from_rank1', 'shared'):
        print(group, sum((Counter(item['counts']) for item in summary[group].values()), Counter()))

"""Seal and render Review 02 JM2605 15m entry calibration from the opened physical archive."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry_v5 import INNER_SUPPORT, POLICY, evaluate_jm_15m_long_v5
from scripts.research import subing_original_batch6 as sealed
from scripts.research import subing_original_jm_calibration as archive
from scripts.research.subing_original_jm_entry_v4 import LAST_CALIBRATION_DAY, _prefix, render_question
from scripts.research.subing_original_jm_entry_v5 import entry_options

DEFAULT_OUTPUT = archive.ROOT / 'output/subing-original-owner-review/02/a'
ARCHIVE_NOTE = '已开放的 JM2605 同物理合约校准档，K 线只显示至该根完成时。'
POINTS = {
    'A7a': '2025-12-26 14:00', 'A7b': '2026-01-21 10:00', 'A8': '2026-01-12 14:30',
    'A9': '2026-01-30 21:30', 'A10a': '2025-12-17 21:15', 'A10b': '2025-12-23 15:00',
    'A11': '2025-12-19 21:15',
}
MARKET_SCENARIOS = {
    'A9': ('ACTUAL', 'EQUAL_PREVIOUS', 'NINETY_PERCENT_PREVIOUS', 'NINETY_FIVE_PERCENT_PREVIOUS',
           'NINETY_NINE_PERCENT_PREVIOUS'),
    'A10a': ('ACTUAL', 'EQUAL_PREVIOUS'), 'A10b': ('ACTUAL', 'EQUAL_PREVIOUS'),
    'A11': ('ACTUAL', 'EQUAL_PREVIOUS'),
}
VOLUME_FRACTIONS = {'NINETY_FIVE_PERCENT_PREVIOUS': Decimal('.95'), 'NINETY_NINE_PERCENT_PREVIOUS': Decimal('.99')}
RESEARCH = {'use_inner_support_assumption': True, 'use_ema_shape_assumption': True,
            'use_lower_volume_observe_assumption': True}


def _end(row):
    return datetime.fromisoformat(row['bar_end'])


def _single_forecast(options, name, settings):
    if name in VOLUME_FRACTIONS:
        observation = options['observation']
        alternate = (observation.previous_volume * VOLUME_FRACTIONS[name]).to_integral_value(rounding=ROUND_HALF_UP)
        decision = evaluate_jm_15m_long_v5(**(options | {'observation': replace(observation, volume=alternate)}), **settings)
        if decision.intent is not None:
            raise ValueError('REVIEW02_HYPOTHETICAL_VOLUME_UNEXPECTED_INTENT')
        body = asdict(decision)
        body['evidence']['volume_scenario'] = name
        body['evidence']['actual_volume'] = observation.volume
        return {'scenario': name, 'counterfactual': True, 'decision': body}
    decision = evaluate_jm_15m_long_v5(**options, **settings, volume_scenario=name)
    if name != 'ACTUAL' and decision.intent is not None:
        raise ValueError('REVIEW02_COUNTERFACTUAL_UNEXPECTED_INTENT')
    return {'scenario': name, 'counterfactual': name != 'ACTUAL', 'decision': asdict(decision)}


def window_fact(label, at, rows, rank1, source):
    context, daily = _prefix(rows, rank1, at)
    last = context[-1]
    cutoff = _end(last)
    ends = tuple(map(_end, context))
    day_ends = tuple(map(_end, daily))
    if (len(context) != 28 or len(daily) != 3 or cutoff != archive.local(last)
            or archive.local(last).strftime('%Y-%m-%d %H:%M') != at
            or any(not rank1['selected_since'] <= row['trading_day'] <= LAST_CALIBRATION_DAY for row in context)
            or any(end.utcoffset() is None for end in (*ends, *day_ends))
            or any(a >= b for a, b in zip(ends, ends[1:]))
            or any(a >= b for a, b in zip(day_ends, day_ends[1:]))
            or any(end >= cutoff or row['trading_day'] >= last['trading_day'] for row, end in zip(daily, day_ends, strict=True))):
        raise ValueError('REVIEW02_CALIBRATION_COMPLETED_PREFIX_UNPROVEN')
    o = entry_options(context, daily, source)
    previous = context[-2]
    point = cross_point((previous['dif'], previous['dea']), last['dif'], last['dea'])
    if point.cross != 'GOLDEN' or min(Decimal(previous['volume']), Decimal(last['volume'])) <= 0:
        raise ValueError('REVIEW02_CALIBRATION_GOLDEN_CROSS_UNPROVEN')
    scenarios = MARKET_SCENARIOS.get(label, ('ACTUAL',))
    forecasts = {mode: {name: _single_forecast(o, name, settings) for name in scenarios}
                 for mode, settings in (('strict_market_only', {}), ('opt_in_research_assumptions', RESEARCH))}
    strict = forecasts['strict_market_only']['ACTUAL']['decision']
    if strict['evidence']['cross_height'] != Decimal(str(point.height)):
        raise ValueError('REVIEW02_CALIBRATION_CROSS_MISMATCH')
    return {
        'id': label, 'cutoff': cutoff.isoformat(), 'trading_day': last['trading_day'], 'context': context,
        'daily_context': daily, 'cross_height': point.height, 'cross_fraction': point.fraction,
        'cross_distance_from_zero': abs(point.height), 'volume_ratio': Decimal(last['volume']) / Decimal(previous['volume']),
        'forecast': forecasts,
    }


def _image(label):
    return f'{label.lower()}.png'


def _scenario(fact, name='ACTUAL'):
    return fact['forecast']['opt_in_research_assumptions'][name]['decision']['evidence']


def _checked_items(facts, scope):
    a7a, a7b, a8, a9, a10a, a10b, a11 = (facts[key] for key in POINTS)
    a7_h, a7b_h, a8_h = (sample['cross_height'] for sample in (a7a, a7b, a8))
    vol = _scenario(a9)
    a10_left, a10_right, conflict = map(_scenario, (a10a, a10b, a11))
    if (not -16.6 < a7b_h < a7_h < -5.113 or not 0 < a8_h < 12.836
            or not Decimal(1) < vol['volume_ratio'] < Decimal('1.03')
            or any(fact['daily_background'] != 'WEAK' for fact in (a10_left, a10_right, conflict))
            or (a10_left['ema_shape'], a10_right['ema_shape'], conflict['ema_shape'])
            != ('JUST_RECLAIMED', 'STANDING_ABOVE_RISING', None)
            or not a10_left['local_close_minus_ema21'] > a10_right['local_close_minus_ema21'] > 0
            or not conflict['previous_close_minus_ema21'] > 0 > conflict['local_low_minus_ema21']):
        raise ValueError('REVIEW02_SELECTED_FACTS_DO_NOT_MATCH_QUESTIONS')

    def item(key, title, scenario, draft, samples, kind='真实图例', source=ARCHIVE_NOTE):
        return {'id': key, 'title': title, 'scenario': scenario, 'draft': draft,
                'images': [_image(sample) for sample in samples], 'kind': kind, 'source': source}

    v99 = _scenario(a9, 'NINETY_NINE_PERCENT_PREVIOUS')['evaluated_volume']
    v95 = _scenario(a9, 'NINETY_FIVE_PERCENT_PREVIOUS')['evaluated_volume']
    if scope['higher_positive_beyond_reviewed_anchor'] != 0:
        raise ValueError('REVIEW02_POSITIVE_OUTSIDE_CHART_AVAILABLE')
    return [
        item('A7', '负侧近零的外侧例子',
             f'两图分别为 12 月 26 日 14:00 和 1 月 21 日 10:00，交点为 {a7_h:+.3f}、{a7b_h:+.3f}。只判断交点。',
             '−7.902 算近零，−11.178 离零轴偏远。两个判断只针对这两张图。', ('A7a', 'A7b')),
        item('A8', '正侧交点单独判断',
             f'1 月 12 日 14:30，交点 {a8_h:+.3f}。旧题在假设近零的前提下问开不开，本题只判断交点。',
             '这个正侧交点算近零。', ('A8',),
             source=f'{ARCHIVE_NOTE} 现有已开放范围没有高于已答 +12.836 的正侧金叉图。'),
        item('A9', '少一点量是否仍开',
             f'1 月 30 日 21:30，交点 {a9["cross_height"]:+.3f}，实量 {vol["actual_volume"]:,.0f} 手，前量 '
             f'{vol["previous_volume"]:,.0f} 手。等量及约 99%（{v99:,.0f} 手）、约 95%（{v95:,.0f} 手）只改本根量。',
             '交点算近零。实量、等量和约 99% 时开多，约 95% 时先观察。',
             ('A9',), '实图与单改量反事实',
             source=f'{ARCHIVE_NOTE} 约 99% 仍开属于待审推断，当前可选研究代理将两档缩量都留作观察。'),
        item('A10', '日线弱时高收与站稳的区别',
             f'左图 12 月 17 日 21:15 收盘高于 15m EMA21 {a10_left["local_close_minus_ema21"]:.2f} 点，但前根收盘和本根低点在各自均线下。'
             f'右图 12 月 23 日 15:00 只高 {a10_right["local_close_minus_ema21"]:.2f} 点，前根收盘及本根低点都在各自均线上。两图日线偏弱，实际量均高于前量。',
             '左图属于刚收回均线，实际量和等量都先观察。右图已经站稳上行均线，实际量和等量都开多。',
             ('A10a', 'A10b'), '两张实图及各自等量反事实'),
        item('A11', '前收已站上但本根深踩再收回',
             f'12 月 19 日 21:15，交点 {a11["cross_height"]:+.3f}。日线偏弱，前根收盘比其 15m EMA21 高 '
             f'{conflict["previous_close_minus_ema21"]:.2f} 点，当前最低低于本根均线 {abs(conflict["local_low_minus_ema21"]):.2f} 点，收盘重新高出 '
             f'{conflict["local_close_minus_ema21"]:.2f} 点，且本根 EMA21 比前根上行。',
             '这根归为盘中深踩后收回，尚未站稳。实际量和等量都先观察，待后续完成线确认。',
             ('A11',), '实图与等量反事实'),
    ]


def positive_scope(rows, rank1):
    """Record which side can be probed with unopened labels inside the already opened market archive."""
    heights = []
    for previous, current in zip(rows['15m'], rows['15m'][1:]):
        if not rank1['selected_since'] <= current['trading_day'] <= LAST_CALIBRATION_DAY:
            continue
        if any(row[key] is None for row in (previous, current) for key in ('dif', 'dea')):
            continue
        cross = cross_point((previous['dif'], previous['dea']), current['dif'], current['dea'])
        if cross.cross == 'GOLDEN' and cross.height > 0:
            heights.append(cross.height)
    if not heights:
        raise ValueError('REVIEW02_POSITIVE_CROSS_COVERAGE_EMPTY')
    confirmed = float(INNER_SUPPORT[1])
    return {'positive_crosses': len(heights), 'highest_positive_intersection': max(heights),
            'higher_positive_beyond_reviewed_anchor': sum(height > confirmed for height in heights)}


def build():
    rows, rank1, source = archive.load_source()
    facts = {key: window_fact(key, at, rows, rank1, source) for key, at in POINTS.items()}
    scope = positive_scope(rows, rank1)
    items = _checked_items(facts, scope)
    code_paths = (
        'packages/quant-core/guiyi_quant/subing_original_entry_v5.py',
        'scripts/research/subing_original_review02_entry.py',
        'scripts/research/subing_original_jm_entry_v4.py',
        'scripts/research/subing_original_jm_entry_v5.py',
    )
    return {
        'contract': archive.CONTRACT, 'frequency': '15m', 'policy': POLICY, 'mode': 'OPENED_CALIBRATION_ONLY',
        'original_blind_scoring': False, 'last_eligible_trading_day': LAST_CALIBRATION_DAY,
        'historical_clock': 'COMPLETED_BAR_ENDPOINT_PROXY', 'positive_scope': scope,
        'source_sha256': {**source, 'rank1_mapping': archive.MAPPING_SHA},
        'code_sha256': {path: archive.digest(archive.ROOT / path) for path in code_paths},
        'items': items, 'facts': facts,
    }


def capture(output):
    data = build()
    content = json.dumps({**data, 'locked_at': datetime.now(UTC).isoformat()},
                         ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n'
    output.mkdir(parents=True, exist_ok=False)
    lock = output / 'question-lock.json'
    sealed.publish(lock, content.encode())
    received = json.loads(lock.read_bytes())
    image_hashes = {}
    for key, fact in received['facts'].items():
        target = output / _image(key)
        render_question(fact, target)
        image_hashes[target.name] = archive.digest(target)
    sealed.publish(output / 'items.json', sealed.encoded(received['items']))
    sealed.publish(output / 'integrity.json', sealed.encoded({
        'question_lock_sha256': archive.digest(lock), 'items_sha256': archive.digest(output / 'items.json'),
        'image_sha256': image_hashes,
    }))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    capture(args.output)
    print(args.output)


if __name__ == '__main__':
    main()

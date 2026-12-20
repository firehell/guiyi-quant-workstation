"""Summarize the registered first-fold SuBing features from the offline event archive."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_price import price_point
from guiyi_quant.trading_universe import TRADING_PRODUCTS, TRADING_SCOPE_VERSION

from scripts.research.subing_jm_zero_axis import quantiles
from scripts.research.subing_phase2_signals import FREQUENCIES, HIGHER, SCALES, VARIANTS, VERSION as SIGNAL_VERSION

ROOT = Path(__file__).resolve().parents[2]
QUALIFICATION = ROOT / 'docs/research/subing-phase2-market-qualification.csv'
TRAIN = ('2023-01-01', '2023-12-31')
VERSION = 'subing_original_feature_profiles_v1'
PREFIX_VERSION = 'subing_original_prefix_facts_v1'
SIDES = {'LONG': 'GOLDEN', 'SHORT': 'DEATH'}
EXPECTED_CELLS = {(product, frequency) for product in TRADING_PRODUCTS for frequency in FREQUENCIES}


def read_qualification(path):
    content = path.read_bytes()
    rows = list(csv.DictReader(content.decode().splitlines()))
    cells = {(row['product'].lower(), row['frequency']): row for row in rows}
    if len(rows) != len(cells) or cells.keys() != EXPECTED_CELLS:
        raise ValueError('PROFILE_MARKET_SCOPE_MISMATCH')
    return cells, sha256(content).hexdigest()


def read_training(directory):
    training = json.loads((directory / 'training.json').read_bytes())
    identity = training['training_hash']
    body = {key: value for key, value in training.items() if key != 'training_hash'}
    if (identity != payload_hash(body) or tuple(training['window']) != TRAIN
            or training['scope'] != TRADING_SCOPE_VERSION or training['study_version'] != SIGNAL_VERSION
            or set(training['training_source']) != set(TRADING_PRODUCTS)
            or set(training['event_hashes']) != set(TRADING_PRODUCTS)):
        raise ValueError('PROFILE_TRAINING_IDENTITY_MISMATCH')
    cells = {(cell['product'], cell['frequency']): cell for cell in training['cells']}
    if cells.keys() != EXPECTED_CELLS or len(cells) != len(training['cells']):
        raise ValueError('PROFILE_TRAINING_SCOPE_MISMATCH')
    return training, cells


def read_events(directory, product, expected_hash, segments):
    path = directory / f'{product}-training-events.jsonl.gz'
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        events = [json.loads(line) for line in stream]
    if payload_hash(events) != expected_hash:
        raise ValueError(f'PROFILE_EVENT_HASH_MISMATCH {product}')
    sources = {(row['segment_id'], row['frequency']): row for row in segments}
    seen = set()
    for event in events:
        key = event['segment_id'], event['frequency']
        source = sources.get(key)
        frame = event['factor_frame']
        event_id = event['event_id']
        at = datetime.fromisoformat(event['observed_at'])
        if (source is None or event['product'] != product or at.utcoffset() is None
                or not TRAIN[0] <= event['trading_day'] <= TRAIN[1]
                or not source['since'] <= event['trading_day'] <= source['through']
                or not 0 <= event['bar_index'] < source['owned_bars']
                or source['contract'] != event['contract']
                or event_id in seen or event_id != f'{key[0]}:{key[1]}:{frame["bar_end"]}'
                or not frame['owned'] or SIDES.get(event['side']) != frame['cross']
                or any(event[field] != frame[field] for field in (
                    'product', 'contract', 'segment_id', 'frequency', 'trading_day', 'bar_index',
                ))
                or event['observed_at'] != frame['confirmed_at'] or frame['confirmed_at'] != frame['bar_end']
                or event['confirmed_close'] != frame['close'] or set(event['decisions']) != set(VARIANTS)):
            raise ValueError(f'PROFILE_EVENT_SCOPE_MISMATCH {product}')
        seen.add(event_id)
        contexts = set()
        for higher in event['higher_context']:
            frequency = higher['frequency']
            if (frequency not in HIGHER[event['frequency']] or frequency in contexts
                    or any(event[field] != higher[field] for field in ('product', 'contract', 'segment_id'))
                    or not datetime.fromisoformat(higher['bar_end']) <= datetime.fromisoformat(higher['confirmed_at']) < at
                    or higher['trading_day'] > event['trading_day']):
                raise ValueError(f'PROFILE_HIGHER_CONTEXT_MISMATCH {product}')
            contexts.add(frequency)
    return sorted(events, key=lambda row: (row['observed_at'], row['event_id']))


def status_counts(rows):
    return dict(sorted(Counter(rows).items()))


def decimal(value):
    return Decimal(value) if value is not None else None


def volume_bucket(frame):
    if frame['volume_effective'] is None:
        return 'PREVIOUS_UNAVAILABLE'
    ratio = decimal(frame['volume_ratio'])
    if ratio is None:
        return 'ZERO_BASELINE_INCREASED' if frame['volume_effective'] else 'ZERO_BASELINE_UNCHANGED'
    if ratio > 1:
        return 'INCREASED'
    return 'EQUAL' if ratio == 1 else 'DECREASED'


def higher_alignment(frequency, context, direction):
    required = HIGHER[frequency]
    if not required:
        return 'NO_HIGHER_FREQUENCY'
    if context.keys() != set(required) or any(frame['trend_direction'] == 'UNKNOWN' for frame in context.values()):
        return 'SOURCE_UNAVAILABLE'
    return 'ALIGNED' if all(frame['trend_direction'] == direction for frame in context.values()) else 'NOT_ALIGNED'


def observe_event(event):
    frame = event['factor_frame']
    context = {higher['frequency']: higher for higher in event['higher_context']}
    direction = 'UP' if event['side'] == 'LONG' else 'DOWN'
    height, atr, close = map(decimal, (frame['crossing_height'], frame['atr14'], frame['close']))
    price = price_point(close, decimal(frame['ema21']))
    daily = context.get('1d')
    daily_price = price_point(decimal(daily['close']), decimal(daily['ema21'])).relation if daily else 'UNKNOWN'
    prior_high, prior_low = map(decimal, (frame['previous_high'], frame['previous_low']))
    if prior_high is None or prior_low is None:
        previous_range = 'UNKNOWN'
    elif close > prior_high:
        previous_range = 'ABOVE'
    else:
        previous_range = 'BELOW' if close < prior_low else 'WITHIN_OR_BOUNDARY'
    return {
        'height_points': height,
        'height_atr14': height / atr if atr else None,
        'height_sign': 'NEGATIVE' if height < 0 else 'POSITIVE' if height > 0 else 'ZERO',
        'volume_ratio': decimal(frame['volume_ratio']),
        'volume': volume_bucket(frame),
        'volume_tier': frame['volume_tier'] or ('UNKNOWN' if event['frequency'] == '30m' else 'NOT_DEFINED'),
        'price_ema21': price.relation,
        'daily_price_ema21': daily_price,
        'local_trend': frame['trend_direction'],
        'higher_trend': higher_alignment(event['frequency'], context, direction),
        'higher_trend_by_frequency': {freq: context.get(freq, {}).get('trend_direction', 'UNKNOWN')
                                      for freq in HIGHER[event['frequency']]},
        'range_regime': frame['range_regime'],
        'range_phase': frame['range_phase'],
        'range_box_present': frame['range_confirmed_at'] is not None,
        'previous_bar_range': previous_range,
    }


def summarize_direction(events, expected_counts, prefix_events=None):
    features = [observe_event(event) for event in events]
    joint = {scale: defaultdict(Counter) for scale in SCALES}
    anchors = {}
    for event, factor in zip(events, features):
        condition = tuple(factor[name] for name in ('volume', 'price_ema21', 'local_trend',
                                                   'higher_trend', 'range_regime'))
        for scale in SCALES:
            near = event['decisions'][f'B_{scale}']['status']
            joint[scale][near][condition] += 1
        category = event['decisions']['B_FIXED_4']['status'], factor['volume']
        if category not in anchors:
            anchors[category] = {'event_id': event['event_id'], 'contract': event['contract'],
                                 'trading_day': event['trading_day'], 'observed_at': event['observed_at'],
                                 'fixed_4': category[0], **factor}

    decision_counts = {}
    for variant in VARIANTS:
        decisions = [event['decisions'][variant] for event in events]
        statuses = status_counts(item['status'] for item in decisions)
        if statuses != expected_counts[variant]:
            raise ValueError(f'PROFILE_VARIANT_COUNTS_MISMATCH {variant}')
        decision_counts[variant] = {
            'status': statuses,
            'reason': status_counts(item['reason'] for item in decisions if item['reason']),
        }

    dimensions = ('height_sign', 'volume', 'volume_tier', 'price_ema21', 'daily_price_ema21',
                  'local_trend', 'higher_trend', 'range_regime', 'range_phase', 'previous_bar_range')
    marginal = {dimension: status_counts(row[dimension] for row in features) for dimension in dimensions}
    for freq in (features[0]['higher_trend_by_frequency'] if features else {}):
        marginal[f'higher_trend_{freq}'] = status_counts(row['higher_trend_by_frequency'][freq] for row in features)

    distributions = {}
    for dimension in ('height_points', 'height_atr14', 'volume_ratio'):
        values = [row[dimension] for row in features if row[dimension] is not None]
        distributions[dimension] = {'valid': len(values), 'missing': len(events) - len(values),
                                    **quantiles(values, (10, 25, 50, 75, 90))}
        if dimension.startswith('height'):
            distributions[f'absolute_{dimension}'] = {
                'valid': len(values), 'missing': len(events) - len(values),
                **quantiles([abs(value) for value in values], (10, 25, 50, 75, 90)),
            }
    result = {
        'crosses': len(events),
        'distribution': distributions,
        'marginal': marginal,
        'range_box_present': sum(row['range_box_present'] for row in features),
        'joint_near_volume_price_environment': {scale: {
            'columns': ['near_status', 'volume', 'price_ema21', 'local_trend',
                        'higher_trend', 'range_regime', 'count'],
            'rows': [[near, *factors, count] for near, groups in sorted(cohorts.items())
                     for factors, count in sorted(groups.items())],
        } for scale, cohorts in joint.items()},
        'variant_decisions': decision_counts,
        'unlabelled_chart_anchors': [sample for _, sample in sorted(anchors.items())],
    }
    if prefix_events is not None:
        prefixes = [prefix_events[event['event_id']] for event in events]
        result['continuous_prefix'] = {
            'pullback_or_rebound': {
                feature: status_counts(
                    {True: 'OBSERVED', False: 'ABSENT', None: 'UNKNOWN'}[row['pullback_or_rebound'][feature]]
                    for row in prefixes
                ) for feature in ('touch', 'qualified_hold', 'breakout')
            },
            'structure': {feature: status_counts(row['structure'][feature] for row in prefixes)
                          for feature in ('phase', 'structure_direction')},
            'pivot_confirmed_now': sum(row['structure']['pivot_confirmed_now'] for row in prefixes),
        }
        for anchor in result['unlabelled_chart_anchors']:
            anchor['continuous_prefix'] = prefix_events[anchor['event_id']]
    return result


def read_prefix_archive(path, training):
    prefix = json.loads(path.read_bytes())
    body = {key: value for key, value in prefix.items() if key != 'prefix_hash'}
    if (prefix['prefix_hash'] != payload_hash(body) or prefix['version'] != PREFIX_VERSION
            or tuple(prefix['frequencies']) != FREQUENCIES or prefix['training_hash'] != training['training_hash']
            or set(prefix['products']) != set(TRADING_PRODUCTS)):
        raise ValueError('PROFILE_PREFIX_IDENTITY_MISMATCH')
    for product, row in prefix['products'].items():
        if (row['source_hash'] != payload_hash(training['training_source'][product])
                or row['event_hash'] != training['event_hashes'][product]):
            raise ValueError(f'PROFILE_PREFIX_PROVENANCE_MISMATCH {product}')
    return prefix


def build_profile(directory, *, qualification_path=QUALIFICATION, prefix_path=None):
    training, cells = read_training(directory)
    qualification, qualification_hash = read_qualification(qualification_path)
    prefix = read_prefix_archive(prefix_path, training) if prefix_path else None
    rows = []
    for product in TRADING_PRODUCTS:
        segments = training['training_source'][product]
        events = read_events(directory, product, training['event_hashes'][product], segments)
        prefix_events = prefix['products'][product]['events'] if prefix else None
        if prefix_events is not None and prefix_events.keys() != {item['event_id'] for item in events}:
            raise ValueError(f'PROFILE_PREFIX_EVENT_KEYS_MISMATCH {product}')
        for frequency in FREQUENCIES:
            cell = cells[product, frequency]
            market = qualification[product, frequency]
            source = [item for item in segments if item['frequency'] == frequency]
            boundaries = '|'.join(':'.join(item[key] for key in ('contract', 'since', 'through')) for item in source)
            if (cell['data_status'] != 'VERIFIED' or market['training_market_status'] != 'VERIFIED'
                    or not source or any(item['status'] != 'VERIFIED' for item in source)
                    or boundaries != market['training_segments']
                    or sum(item['owned_bars'] for item in source) != cell['owned_bars']
                    or int(market['training_price_bars']) != cell['owned_bars']
                    or sum(cell['macd_bars'].values()) != cell['owned_bars']):
                raise ValueError(f'PROFILE_SEGMENT_COVERAGE_MISMATCH {product} {frequency}')
            sides = {}
            for side, cross in SIDES.items():
                cohort = [item for item in events if item['frequency'] == frequency and item['side'] == side]
                if len(cohort) != cell['macd_bars'].get(cross, 0):
                    raise ValueError(f'PROFILE_CROSS_COUNTS_MISMATCH {product} {frequency} {side}')
                sides[side] = summarize_direction(cohort, cell['event_availability'][side], prefix_events)
            if prefix_events is not None:
                pullback = structure = ('VERIFIED_CONTINUOUS_M30_RESEARCH_FACTS' if frequency == '30m'
                                        else 'VERIFIED_CONTINUOUS_CROSS_FREQUENCY_RESEARCH_ONLY')
            else:
                pullback = 'CONTINUOUS_STATE_UNAVAILABLE_IN_EVENT_ARCHIVE'
                structure = 'PREVIOUS_BAR_ONLY_PIVOT_STATE_UNAVAILABLE_IN_EVENT_ARCHIVE'
            rows.append({
                'product': product, 'frequency': frequency, 'market_qualification': market,
                'macd_bars': cell['macd_bars'], 'thresholds': cell['thresholds'], 'segments': source,
                'manual_entry_evidence': 'ORIGINAL_ENTRY_EXAMPLES_UNAVAILABLE',
                'factor_evidence': {'pullback_rebound': pullback, 'recent_structure': structure},
                'directions': sides,
            })
    profile = {
        'profile_version': VERSION, 'study_version': training['study_version'], 'scope': training['scope'],
        'window': training['window'], 'training_hash': training['training_hash'],
        'qualification_sha256': qualification_hash, 'event_hashes': training['event_hashes'],
        'candidate_code': training['candidate_code'], 'fit_rule': training['fit_rule'], 'cells': rows,
        'original_manual_entry_coverage': MANUAL_EVIDENCE,
        'profile_code_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    if prefix:
        profile['continuous_prefix_source'] = {
            **{key: value for key, value in prefix.items() if key != 'products'},
            'products': {product: {key: value for key, value in item.items() if key != 'events'}
                         for product, item in prefix['products'].items()},
        }
    return {**profile, 'profile_hash': payload_hash(profile)}


MANUAL_EVIDENCE = {
    'product': 'jm', 'frequency': '15m', 'side': 'LONG', 'contract': 'JM2605',
    'qualification': 'EXAMPLE_ONLY', 'source': 'docs/research/subing-original-owner-calibration.md',
    'examples': [
        ['2025-12-08 13:45', '−16.5968', '非近零', '未询问', '未询问', '第六批 A1'],
        ['2025-12-18 14:30', '+9.6773', '近零', '未询问', '未询问', '四图 A'],
        ['2026-01-07 11:15', '+12.8355', '近零', '未询问', '未询问', '四图 B'],
        ['2026-01-12 14:30', '未随答复独立标注', '近零为题设', '开多，量比 4.08', '开多', 'JM15-01'],
        ['2026-01-13 11:15', '+1.3407', '近零', '观察，量 35,502／63,632', '开多', '第六批 A2'],
        ['2026-02-03 21:15', '未随答复独立标注', '未询问', '开多，量比 3.95', '未询问', '10 月 C01，见全图后的答复'],
        ['2026-02-10 10:00', '−4.4844', '近零', '观察，量 11,021／22,080', '开多', '第五批已公示答复'],
        ['2026-02-12 10:00', '−0.7184', '近零', '观察，量 24,675／37,711', '开多', '第六批已公示答复一'],
        ['2026-02-13 09:45', '−1.9141', '近零', '观察，量 17,847／12,151', '不开多', '第六批已公示答复二'],
        ['2026-03-02 11:30', '−3.5680', '近零', '开多，量 54,934／38,205', '开多', '完整跟踪的已公示入场答复'],
    ],
    'other_evidence': {
        'jm_30m': 'CALIBRATION_CHARTS_UNLABELLED_AND_LEGACY_REVIEW_ONLY',
        'sa': 'COURSE_PRICE_DISTANCE_AND_SHORT_HANDOVER_CONTEXT_ONLY',
        'i': 'COURSE_PRICE_DISTANCE_ONLY',
    },
}


def format_band(band):
    counts = (band['eligible_by_side'], band['inside_at_q25_by_side'])
    bases = '／'.join(str(value) for bucket in counts for value in (bucket['GOLDEN'], bucket['DEATH']))
    q25 = decimal(band['plotted_q25'])
    value = f'{q25:.4f}' if q25 is not None else '—'
    return f'{value} {"合格" if band["interval"] else "不足"} ({bases})'


def render_markdown(profile):
    links = '../../docs/research/'
    rows = profile['cells']
    prefix = profile.get('continuous_prefix_source')
    count = sum(side['crosses'] for cell in rows for side in cell['directions'].values())
    prefix_blurb = []
    if prefix:
        compiled_frames = sum(sum(item['continuous_frames'].values()) for item in prefix['products'].values())
        prefix_blurb = [
            f'- 连续原型使用 {compiled_frames:,} 根同合约前缀与实际主力完成 K 线。逐品种输入与 '
            f'首折训练段哈希、全部交叉哈希一致。连续档身份 `{prefix["prefix_hash"]}`。',
        ]
    result = [
        '# 苏冰 Original · 15 品种分方向特征档案',
        '',
        f'2023 年首折 45 格行情资格通过，{count:,} 个交叉保留金叉多向、死叉空向的独立分母。两种 Q25 '
        '各 18 格达到训练门槛，30m 12 格、60m 6 格、日线 0 格。行情合格仅证明覆盖与物理输入，'
        '下表用于识别可问证的价量和环境组合。人工入场证据集中在焦煤 15m 多头。',
        '',
        f'- 训练身份 `{profile["training_hash"]}`，档案身份 `{profile["profile_hash"]}`。',
        *prefix_blurb,
        '- 几何分布来自 2023 年已归档的 rank1 完成 K 线交叉事件。换月按实月分段，同合约前缀用于暖机。'
        '高周期按同一物理段严格早于当前完成端点取最近帧，D1 无预登记上级。历史完成端点代理最早可知时间。',
        '- 旧 ±4、原始点数 Q25、ATR14 标准化 Q25 分别呈现。Q25 半宽两侧共享，'
        '原始门槛为总数 ≥100、金死叉各 ≥25、半宽内各 ≥15，且半宽大于零。训练观察量未含交易与收益。',
        f'- 2024Q1 与历史回顾只引用已登记的行情资格，原始行情、标签及保留样本未读。'
        f' [样本登记]({links}subing-phase2-sample-split.md) · [行情资格]({links}subing-phase2-market-qualification.md)'
        f' · [既有因子与尺度]({links}subing-phase2-entry-factors.md)',
        '',
        '## 七类因子的可用证据',
        '',
        '| 因子 | 档案证据 | 证据缺口 |',
        '| --- | --- | --- |',
        '| MACD | 12/26/9 金死叉、插值高度、ATR14 标准化、交点所在正负侧 | Original 近零边界按品种和周期另证 |',
        '| 趋势 | 本周期 EMA21 方向，同合约严格较早的 60m／日线方向 | 日线无约定上级，±5° 属现有研究定义 |',
        '| 量能 | 同合约前根量比及放量、等量、缩量、零基数、未知。30m 保留原档位 | 人工量能问题按具体场景保留 |',
        '| 价格位置 | 当根及严格较早日线的收盘相对各自 EMA21 的位置 | 高周期关系缺证单列，Original 动作门待证 |',
        ('| 回调／反弹 | 连续多空原型的触线、有效回踩／反弹与先前武装线突破 | 60m 和日线按同公式独立诊断 |'
         if prefix else '| 回调／反弹 | 30m 有既有原型 | 稀疏事件档未保存连续回调状态 |'),
        '| 震荡区间 | `bounded_confirmed` 的区间分类、阶段和箱体确认可用度 | Original 区间的形成、失守及持仓动作需核证 |',
        ('| 近期结构 | 连续原型的结构状态、确认根和枢轴。各周期都有紧邻前根高低关系 | '
         '60m 和日线按同公式独立诊断 |' if prefix else
         '| 近期结构 | 交叉收盘与紧邻前根高低点的关系 | 枢轴和结构确认根需连续前缀 |'),
        '',
        '## 多空分布和量价环境',
        '',
        '各列为观察事件数。“零轴”依次列负／零／正。“近零”依次列固定 ±4／原始 Q25／ATR Q25 的通过数，'
        '样本不足记“—”。“放等缩”依次列放量／等量／缩量，零基数及未知见 JSON。'
        '“均线”依次列本周期收盘在 EMA21 上／等／下。“同向”依次列本周期趋势／严格较早上级趋势全部同向，'
        '日线无上级记“—”。“区间分类”依次列 RANGE／TREND_UP／TREND_DOWN／未知。',
        '',
        '| 品种 | 周期 | 方向 | 交叉 | 零轴 −/0/+ | 近零 4/点/ATR | 放等缩 | 均线上等下 | 同向 本/上 | 区间分类 |',
        '| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |',
    ]
    for cell in rows:
        frequency = cell['frequency']
        for side, data in cell['directions'].items():
            marginal = data['marginal']
            decision = data['variant_decisions']
            qualify = '／'.join(
                str(decision[f'B_{scale}']['status'].get('QUALIFIED', 0))
                if scale == 'FIXED_4' or cell['thresholds'][scale]['interval'] else '—'
                for scale in ('FIXED_4', 'RAW_Q25', 'ATR_Q25')
            )
            higher = marginal['higher_trend'].get('ALIGNED', 0) if HIGHER[frequency] else '—'
            same_direction = ('UP' if side == 'LONG' else 'DOWN')
            aligned = marginal['local_trend'].get(same_direction, 0)
            counts = ['／'.join(str(marginal[feature].get(key, 0)) for key in categories)
                      for feature, categories in (
                          ('height_sign', ('NEGATIVE', 'ZERO', 'POSITIVE')),
                          ('volume', ('INCREASED', 'EQUAL', 'DECREASED')),
                          ('price_ema21', ('ABOVE', 'ON', 'BELOW')),
                          ('range_regime', ('RANGE', 'TREND_UP', 'TREND_DOWN', 'UNKNOWN')),
                      )]
            direction = '多' if side == 'LONG' else '空'
            result.append(f'| {cell["product"].upper()} | {frequency} | {direction} | {data["crosses"]} | '
                          f'{counts[0]} | {qualify} | {counts[1]} | {counts[2]} | {aligned}／{higher} | {counts[3]} |')
    if prefix:
        result += [
            '',
            '### 连续前缀证据',
            '',
            '各列为多／空方向交叉数。“突破”指原型引用此前已武装的高低点。“结构已知”统计原型'
            '方向为上、下或混合的交叉。各物理段与周期用自身连续完成 K 线独立递推。'
            '60m 和日线为同原型的跨周期研究诊断，适用性及 Original 动作仍待人工核准。',
            '',
            '| 品种 | 周期 | 有效回踩／反弹 | 突破 | 结构已知 | 当根确认枢轴 |',
            '| --- | --- | ---: | ---: | ---: | ---: |',
        ]
        for cell in rows:
            features = [row['continuous_prefix'] for row in cell['directions'].values()]
            price = ['／'.join(str(row['pullback_or_rebound'][feature].get('OBSERVED', 0)) for row in features)
                     for feature in ('qualified_hold', 'breakout')]
            structure = '／'.join(str(sum(count for state, count in row['structure']['structure_direction'].items()
                                         if state != 'UNKNOWN')) for row in features)
            pivots = '／'.join(str(row['pivot_confirmed_now']) for row in features)
            result.append(f'| {cell["product"].upper()} | {cell["frequency"]} | {price[0]} | {price[1]} | '
                          f'{structure} | {pivots} |')
    result += [
        '',
        '## 分品种周期的统计资格',
        '',
        '原始点数和 ATR14 列分别给出已归档半宽、训练门槛及括号内的“有效金／有效死／半宽内金／半宽内死”。'
        '“不足”的半宽仅是几何描述。行情列按 2023／2024Q1／历史回顾顺序列通过资格。',
        '',
        '| 品种 | 周期 | 行情资格 | 2023 完成根 | 物理段 | 原始点数 Q25 | ATR14 Q25 |',
        '| --- | --- | --- | ---: | ---: | --- | --- |',
    ]
    for cell in rows:
        market = cell['market_qualification']
        states = [market[key] for key in ('training_market_status', 'test_2024q1_market_status', 'historical_market_status')]
        status = '均通过' if all(state == 'VERIFIED' for state in states) else '／'.join(states)
        result.append(
            f'| {cell["product"].upper()} | {cell["frequency"]} | {status} | {market["training_price_bars"]} | '
            f'{len(cell["segments"])} | {format_band(cell["thresholds"]["RAW_Q25"])} | '
            f'{format_band(cell["thresholds"]["ATR_Q25"])} |'
        )
    result += [
        '',
        'JSON 逐格保存完整分位数与分母、三尺度“近零状态 × 量能 × 均线位置 × 本周期趋势 × 上级趋势 × 区间”'
        '联合计数、A–G 各变体的通过／拒绝／缺证原因、前根位置和区间阶段。'
        'G 与同尺度 B 共用入场，仅在退出研究中具有独立含义。'
        '每个固定 ±4 与量能组合取时间最早的交叉作为未标注图例定位，含交易日、物理腿和事件 ID。'
        'JSON 同时保留三窗口行情资格指纹、逐段 Bar 与分区哈希及 15 份首折逐事件哈希。',
        '',
        '## Original 人工入场正反例和缺口',
        '',
        '下列只复述已披露的 JM2605 15m 多头案例。北京时间。实际量与等量题是同一价格现场的两次人工判断。'
        '“开多”在本表表示答复。非近零、近零但不开多、近零且会开多分别记载。',
        '',
        '| 完成时刻 | 交点 | 近零 | 实际量判断 | 等前根量判断 | 证据 |',
        '| --- | ---: | --- | --- | --- | --- |',
    ]
    result += ['| ' + ' | '.join(example) + ' |' for example in MANUAL_EVIDENCE['examples']]
    result += [
        '',
        '2 月 13 日同时给出放量与不开多的反例，人工提及日线处于 EMA21 下且均线走低。'
        '该 15m 收盘略高于本周期 EMA21，位置、斜率、大周期背景须分别取证。'
        '四图 A/B 仅确认位置；−16.5968 的非近零也仅确认位置。'
        '当前样本缺少双边临界定位、量的中间点和焦煤 15m 空头。'
        '2 月 11 日在已公开答复中记为无金叉。'
        f' [人工原话与已披露题面]({links}subing-original-owner-calibration.md)'
        f' · [JM 日线与成交量案例]({links}subing-original-jm-calibration.md)',
        '',
        '45 个训练格的多空两向均待补同品种、同周期的独立近零与 Original 入场配对标注。'
        'JM 30m 三张校准图待独立标注，旧 30m 开仓问答属已见候选语义对照。'
        'JM 从 15m 交接到 30m 的 EMA21 清仓答复属于持仓。'
        '铁矿“五点内”和纯碱“二十点内”为课程举例，缺具体周期、交点和可对照开仓。'
        'SA2405 空头是课内假设持仓及多周期顺序案例。保留这些来源后，仍缺逐格正反例、'
        '缩量和等量边界、同向与反向环境，尤其缺空头独立判据。'
        f' [七类因子与早期人工证据]({links}subing-original-baseline-inventory.md)'
        f' · [SA2405 持仓材料]({links}subing-original-handover.md)',
        '',
        '## 离线复算',
        '',
        '从仓库根运行，使用新的、位于 `output/` 下的输出目录。',
        '',
        '```sh',
        'PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core \\',
        '  services/quant-api/.venv/bin/python -B -m scripts.research.subing_original_feature_profiles \\',
        '  --training output/subing-phase2-s03-fold01-training \\',
        *(['  --continuous output/subing-original-feature-prefix-facts.json \\'] if prefix else []),
        '  --output output/subing-original-feature-profiles-replay',
        '```',
        '',
    ]
    return '\n'.join(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--training', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--continuous', type=Path, help='saved first-fold continuous feature facts')
    args = parser.parse_args()
    profile = build_profile(args.training, prefix_path=args.continuous)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'profiles.json').write_text(json.dumps(_wire(profile), ensure_ascii=False, indent=2,
                                                          allow_nan=False) + '\n', encoding='utf-8')
    (args.output / 'profiles.md').write_text(render_markdown(profile), encoding='utf-8')
    print(f'FEATURE_PROFILES_READY {len(profile["cells"])} {profile["profile_hash"]}')


if __name__ == '__main__':
    main()

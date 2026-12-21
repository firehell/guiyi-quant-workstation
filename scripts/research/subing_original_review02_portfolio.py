"""Build cutoff-only second-review cases for SuBing Original portfolio research."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
import json
from zoneinfo import ZoneInfo

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.entry import EntryObservation
from guiyi_quant.subing_original.exits import ExitObservation
from guiyi_quant.subing_original_feature_review_v2 import (
    ChartScope, CrossChartFacts, cross_chart_facts, previous_extreme_broken, seen_labels,
)
from guiyi_quant.subing_original_position_v2 import first_reduction_quantity, size_from_stop_risk
from guiyi_quant.subing_original_priority_v2 import Funding, HigherDirection, Opportunity, ReviewedOrder, evaluate_priority

from scripts.research import subing_phase2_signals as signals
from scripts.research.subing_jm_zero_axis import quantiles
from scripts.research.subing_original_feature_profiles import ROOT, read_events, read_training
from scripts.research.subing_phase2_signal_study import candidate_identity, load_tape, threshold_cells

TZ = ZoneInfo('Asia/Shanghai')
CONTEXT_BARS = 26
SPECS = (
    ('C3', 'jm', '30m', '焦煤 30 分钟死叉的近零边界', '焦煤'),
    ('C4', 'jm', '60m', '焦煤 60 分钟死叉的独立边界', '焦煤'),
    ('C5', 'sa', '30m', '纯碱 30 分钟死叉如何看近零', '纯碱'),
)


def _sign(value):
    return (value > 0) - (value < 0)


def select_pair(events, *, product, frequency):
    """Take a local lower/upper quartile contrast while matching visible context."""
    observations = []
    for event in events:
        if (event['product'], event['frequency'], event['side']) != (product, frequency, 'SHORT'):
            continue
        frame = event['factor_frame']
        height = Decimal(frame['crossing_height'])
        volume = Decimal(frame['volume_ratio']) if frame['volume_ratio'] is not None else None
        ema = Decimal(frame['ema21']) if frame['ema21'] is not None else None
        close = Decimal(frame['close'])
        observations.append((event, height, volume, ema, close))
    limits = quantiles([abs(height) for _, height, *_ in observations], (25, 75))
    low, high = limits['p25'], limits['p75']
    if low is None or low == high:
        raise ValueError(f'REVIEW02_CONTRAST_UNAVAILABLE {product} {frequency}')

    eligible = [row for row in observations if row[0]['bar_index'] >= CONTEXT_BARS - 1
                and row[2] is not None and row[3] is not None]

    def match(row):
        event, height, volume, ema, close = row
        return event['segment_id'], _sign(height), _sign(close - ema), _sign(volume - 1)

    pairs = [(near, far) for near in eligible if abs(near[1]) <= low
             for far in eligible if abs(far[1]) >= high and match(near) == match(far)]
    if not pairs:
        raise ValueError(f'REVIEW02_MATCHED_CONTRAST_UNAVAILABLE {product} {frequency}')
    near, far = min(pairs, key=lambda pair: (
        abs(pair[0][2] - pair[1][2]),
        abs(pair[0][4] - pair[1][4]) / pair[0][4],
        pair[0][0]['event_id'], pair[1][0]['event_id'],
    ))
    return (near[0], far[0]), {
        'complete_cohort_crosses': len(observations), 'matching_pairs': len(pairs), 'quartiles': limits,
        'selection': 'LOCAL_ABS_HEIGHT_Q25_Q75_MATCH_SEGMENT_SIGN_EMA_AND_VOLUME_RELATIONS',
    }


def cutoff_chart(event, frames):
    """Recompute the visible cross and reject an unavailable or later predecessor."""
    anchor = datetime.fromisoformat(event['observed_at'])
    selected = [frame for frame in frames if
                (frame.segment_id, frame.frequency) == (event['segment_id'], event['frequency'])
                and frame.owned and frame.confirmed_at <= anchor][-CONTEXT_BARS:]
    if (len(selected) != CONTEXT_BARS or selected[-1].bar_end != anchor
            or any(b.bar_end <= a.bar_end or b.confirmed_at <= a.confirmed_at for a, b in zip(selected, selected[1:]))):
        raise ValueError('REVIEW02_CUTOFF_CONTEXT_UNPROVEN')
    previous, current = selected[-2:]
    values = (previous.dif, previous.dea, current.dif, current.dea)
    if any(value is None for value in values):
        raise ValueError('REVIEW02_CROSS_INPUTS_UNPROVEN')
    prior_dif, prior_dea, dif, dea = (Decimal(str(value)) for value in values)
    observation = EntryObservation(
        current.product, current.contract, current.frequency, current.trading_day, current.bar_end,
        current.confirmed_at, event['event_id'], cross=current.cross,
        dif=dif, dea=dea, previous_dif=prior_dif, previous_dea=prior_dea,
        close=current.close, ema21=current.ema21, volume=current.volume, previous_volume=previous.volume,
        previous_bar_end=previous.bar_end, previous_confirmed_at=previous.confirmed_at,
        previous_source_identity=f'{previous.segment_id}:{previous.frequency}:{previous.bar_end.isoformat()}',
    )
    chart = cross_chart_facts(observation, as_of=anchor)
    if (chart is None or chart.scope.side != 'SHORT'
            or chart.height_points != Decimal(event['factor_frame']['crossing_height'])
            or chart.volume_ratio != Decimal(event['factor_frame']['volume_ratio'])
            or (current.previous_high, current.previous_low) != (previous.high, previous.low)):
        raise ValueError('REVIEW02_CHART_ARCHIVE_FACT_MISMATCH')
    exit_fact = ExitObservation(current.product, current.contract, current.frequency, current.bar_end,
                                current.confirmed_at, current.close, previous.bar_end, previous.low,
                                previous.high, current.ema21)
    return {
        'facts': asdict(chart), 'trading_day': current.trading_day,
        'previous_high': previous.high, 'previous_low': previous.low,
        'short_previous_high_broken': previous_extreme_broken(exit_fact, 'SHORT', as_of=anchor),
        'reviewed_labels': sorted(seen_labels(chart.scope, (), as_of=anchor)), 'answer': None,
        'context': [{name: getattr(frame, name) for name in
                     ('bar_end', 'trading_day', 'open', 'high', 'low', 'close', 'volume',
                      'ema21', 'dif', 'dea', 'histogram')} for frame in selected],
    }


def capture(training_dir):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    training, _ = read_training(training_dir)
    if candidate_identity() != training['candidate_code']:
        raise ValueError('REVIEW02_TRAINING_CODE_CHANGED')
    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    cases = {}
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=120):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            for product in dict.fromkeys(spec[1] for spec in SPECS):
                events = read_events(training_dir, product, training['event_hashes'][product],
                                     training['training_source'][product])
                tape = load_tape(market, product)
                source_hash = payload_hash(tape.evidence)
                event_hash = payload_hash([asdict(event) for event in
                                           signals.classify_events(tape.frames, threshold_cells(training))])
                if (source_hash != payload_hash(training['training_source'][product])
                        or event_hash != training['event_hashes'][product]):
                    raise ValueError(f'REVIEW02_FIRST_FOLD_IDENTITY_CHANGED {product}')
                for tag, selected_product, frequency, *_ in SPECS:
                    if selected_product == product:
                        pair, selection = select_pair(events, product=product, frequency=frequency)
                        cases[tag] = {
                            'selection': selection, 'chart_a_b': [cutoff_chart(event, tape.frames) for event in pair],
                            'source_hash': source_hash, 'event_hash': event_hash,
                        }
                market.release_decoded_read_caches()
    finally:
        engine.dispose()
    return {'training_hash': training['training_hash'], 'window': training['window'], 'charts': cases}


def position_examples():
    """Illustrate choices for a first reduction from explicitly assumed budgets."""
    numbers = []
    for budget in map(Decimal, ('500', '1000', '1500', '2500', '3000', '4000')):
        size = size_from_stop_risk(risk_budget=budget, stop_distance=Decimal(5), multiplier=Decimal(100))
        holding = size.quantity
        quarter = Decimal(holding) / 4
        numbers.append({
            'risk_sizing': asdict(size),
            'current_exact_quarter': first_reduction_quantity(holding),
            'draft_floor': holding // 4,
            'alternative_nearest_half_up': int(quarter.to_integral_value(rounding=ROUND_HALF_UP)),
        })
    return {
        'mode': 'HYPOTHETICAL_ONLY', 'stop_distance_points': '5', 'hypothetical_multiplier': '100',
        'numbers': numbers,
    }


def priority_examples():
    """Reuse the funding allocator under two explicitly different reviewed priorities."""
    at = datetime(2023, 10, 16, 2, tzinfo=UTC)
    previous = at - timedelta(minutes=60)

    def funds(capital, risk):
        return Funding(Decimal(capital), Decimal(risk), 'CNY', at, 'hypothetical-funding')

    def candidate(name, product, contract, height, volume, capital, risk):
        close, cross = Decimal(1000), Decimal(height)
        chart = CrossChartFacts(ChartScope(product, '30m', 'SHORT'), contract, at, at,
                                'hypothetical-signal', 'hypothetical-predecessor',
                                cross, close, cross / close, Decimal(volume), 'HIGHER', Decimal(-4))
        return Opportunity(name, chart, HigherDirection(contract, '60m', previous, previous,
                           'hypothetical-upper', 'DOWN'), funds(capital, risk))

    a = candidate('甲', 'jm', 'JM2401', '0.8', '1.25', '70000', '4000')
    b = candidate('乙', 'sa', 'SA2401', '1.6', '2.00', '50000', '2000')
    alternatives = {
        'nearer_first': ReviewedOrder(('甲', '乙'), at, 'hypothetical-owner-order', 'assumed-price-relative-comparison'),
        'volume_and_risk_first': ReviewedOrder(('乙', '甲'), at, 'hypothetical-owner-order', 'assumed-volume-risk-comparison'),
    }

    def compare(capacity, order=None):
        return [asdict(result) for result in evaluate_priority((a, b), capacity, as_of=at, reviewed_order=order)]

    conflict = funds('100000', '5000')
    constrained = funds('65000', '5000')
    return {
        'mode': 'HYPOTHETICAL_ONLY', 'candidates': [asdict(a), asdict(b)],
        'conflict_capacity': asdict(conflict), 'without_peer_order': compare(conflict),
        'peer_order_alternatives': {name: compare(conflict, order) for name, order in alternatives.items()},
        'unaffordable_first_capacity': asdict(constrained),
        'unaffordable_first_with_nearer_priority': compare(constrained, alternatives['nearer_first']),
    }


def draw_pair(tag, title, charts, target):
    import matplotlib

    matplotlib.use('Agg')
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.patches import Rectangle

    font_path = Path('/System/Library/Fonts/Hiragino Sans GB.ttc')
    font = font_manager.FontProperties(fname=font_path) if font_path.is_file() else font_manager.FontProperties()
    fig, axes = plt.subplots(3, 2, figsize=(13.6, 7.7), sharex='col', facecolor='white',
                             gridspec_kw={'height_ratios': (2.3, 1.7, 1)}, layout='constrained')
    fig.suptitle(f'{tag}　{title}', x=.045, ha='left', fontproperties=font, fontsize=17)
    common_macd_limit = max(abs(float(row[name])) for chart in charts for row in chart['context']
                            for name in ('dif', 'dea', 'histogram') if row[name] is not None)
    for label, (price, macd, volume), chart in zip('AB', axes.T, charts, strict=True):
        fact, rows = chart['facts'], chart['context']
        last = len(rows) - 1
        at = fact['bar_end'].astimezone(TZ)
        price.set_title(f"{label}　{fact['contract']}　{fact['scope']['frequency']}　{at:%m-%d %H:%M}\n"
                        f"交易日 {chart['trading_day']}　收盘 {fact['close']:.1f}　EMA21 {rows[-1]['ema21']:.1f}",
                        loc='left', fontproperties=font, fontsize=11)
        for index, row in enumerate(rows):
            opening, high, low, close, traded = map(float, (row['open'], row['high'], row['low'],
                                                            row['close'], row['volume']))
            color = '#b23c52' if close >= opening else '#157d73'
            price.vlines(index, low, high, color=color, linewidth=1)
            price.add_patch(Rectangle((index - .29, min(opening, close)), .58, max(abs(close - opening), .04),
                                      color=color))
            volume.bar(index, traded / 1000, color=color, width=.60)
        price.plot([row['ema21'] for row in rows], color='#4c56a0', linewidth=1.3, label='EMA21')
        price.hlines(float(chart['previous_high']), last - 1.45, last + .48,
                     color='#a66122', linewidth=1, linestyle='--', label='紧邻前高')
        price.legend(loc='upper left', frameon=False, prop=font)

        x = range(len(rows))
        macd.bar(x, [row['histogram'] for row in rows], color='#b8c7c8', width=.6)
        macd.plot([row['dif'] for row in rows], color='#075984', label='DIF', linewidth=1.25)
        macd.plot([row['dea'] for row in rows], color='#9d591f', label='DEA', linewidth=1.25)
        macd.axhline(0, color='#88949d', linewidth=.75)
        macd.set_ylim(-1.09 * common_macd_limit, 1.09 * common_macd_limit)
        macd.legend(loc='upper left', ncol=2, frameon=False, fontsize=9)
        macd.set_title(f"死叉交点 {fact['height_points']:+.3f} 点　交点／收盘 {fact['height_over_close']:+.3%}",
                       loc='right', fontproperties=font, fontsize=10)
        volume.set_title(f"本根／前根 {rows[-1]['volume']:,.0f}／{rows[-2]['volume']:,.0f} 手"
                         f"　{fact['volume_ratio']:.3f} 倍", loc='right', fontproperties=font, fontsize=10)
        for ax, ylabel in zip((price, macd, volume), ('价格', 'MACD', '成交量／千手'), strict=True):
            ax.axvspan(last - .48, last + .48, color='#d19c45', alpha=.16)
            ax.set_xlim(-.6, last + .6)
            ax.set_ylabel(ylabel, fontproperties=font, fontsize=10)
            ax.grid(axis='y', linewidth=.55, alpha=.4)
            ax.set_axisbelow(True)
            ax.spines[['top', 'right']].set_visible(False)
        tick_indices = (0, 8, 16, last)
        volume.set_xticks(tick_indices, [rows[i]['bar_end'].astimezone(TZ).strftime('%m-%d\n%H:%M')
                                         for i in tick_indices], fontsize=9)
    fig.savefig(target, dpi=145, facecolor='white')
    plt.close(fig)


def make_items(charts):
    prompts = {
        'C3': ('A 的死叉算近零，B 的死叉偏远。假设同一实月的大周期支持空头、其他开仓条件满足，'
               'A 按图中缩量先观察，若仅将本根量改为与前根持平，我会开空。B 即使改成等量也不开空。'),
        'C4': ('单独按焦煤 60 分钟图判断，A 的死叉算近零，B 的死叉偏远。实际量比单列，'
               '这两图的判断只标注交点，不据此固定 60 分钟的通用点数边界。'),
        'C5': ('按纯碱 30 分钟的价位和图上位置判断，A 的死叉算近零，B 的死叉偏远。'
               '两根量分别独立核对，不改变本题对交点的分类。'),
    }
    result = []
    for tag, _, frequency, title, name in SPECS:
        case = charts[tag]
        a, b = (chart['facts'] for chart in case['chart_a_b'])
        scenario = (
            f"{name} {a['contract']} 同一实月的两根完成死叉。A 交点 {a['height_points']:+.2f} 点，"
            f"量为前根 {a['volume_ratio']:.3f} 倍。B 交点 {b['height_points']:+.2f} 点，"
            f"量为前根 {b['volume_ratio']:.3f} 倍。"
        )
        if tag == 'C5':
            scenario += 'B 的量比前根略增。'
        scenario += f'两图各只展示截至当根的 {frequency} K 线。'
        result.append({
            'id': tag, 'title': title, 'scenario': scenario, 'draft': prompts[tag],
            'images': [f'{tag}.png'], 'kind': '真实图例',
            'source': f"2023 首折 {a['contract']} {frequency} 已校验完成线。档案事件 {case['event_hash'][:12]}。",
        })
    return result + [
        {'id': 'P3', 'title': '首减不到整手时怎样处理',
         'scenario': '假设每手名义止损损失 500 元。预算 500／1,000／1,500／2,500／3,000／4,000 元分别对应持仓 1／2／3／5／6／8 手。',
         'draft': '普通首减按四分之一向下取整。5 手和 6 手均减 1 手，8 手减 2 手。1、2、3 手只记录首减触发，保持原手数，后续达到独立全平条件时再平余仓。',
         'images': [], 'kind': '情境假设', 'source': '止损距离、乘数、预算和仓位均为假设。已用 P1 手数入口复算。'},
        {'id': 'P4', 'title': '大周期同向时先看哪个差异',
         'scenario': '甲、乙的上级都支持开空。假设两者交点尺度已明确可比，甲的交点距零轴 0.08%，量比 1.25，需资金 7 万元、占风险 4,000 元。乙为 0.16%、2.00、5 万元、2,000 元。池中有 10 万元、风险额度 5,000 元，只能选一笔。',
         'draft': '两笔均达到各自的入场门槛且交点尺度已证可比时，优先选交点更近的甲。乙的量比更高且风险占用更少，这一组仍按同刻优先顺序放弃乙。',
         'images': [], 'kind': '情境假设', 'source': '金额与比较尺度均为假设。P2 对两种顺序分别复算，缺排序证据时保留待定。'},
        {'id': 'P5', 'title': '第一顺位超过可用资金时是否顺延',
         'scenario': '沿用 P4 的两笔机会，假设已确认甲优先。当时可用资金降至 6.5 万元，风险额度仍为 5,000 元。甲原计划需 7 万元，乙原计划需 5 万元。',
         'draft': '甲按原手数因资金不足跳过。顺延核对乙的原手数，乙满足资金和风险约束时选乙。甲只有在重新确认定仓后才重新参加排序。',
         'images': [], 'kind': '情境假设', 'source': '资金、风险和排序均为假设。P2 入口验证按原手数顺延的结果。'},
    ]


def _write_json(path, data):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(_wire(data), stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def run(training_dir, output):
    if output.exists():
        raise ValueError('REVIEW02_OUTPUT_ALREADY_EXISTS')
    evidence = capture(training_dir)
    evidence['position'] = position_examples()
    evidence['priority'] = priority_examples()
    evidence['evidence_hash'] = payload_hash(evidence)
    items = make_items(evidence['charts'])
    output.mkdir(parents=True)
    for item in items:
        if item['images']:
            draw_pair(item['id'], item['title'], evidence['charts'][item['id']]['chart_a_b'],
                      output / item['images'][0])
    _write_json(output / 'evidence.json', evidence)
    _write_json(output / 'items.json', items)
    print('REVIEW02_PORTFOLIO_READY', len(items), evidence['evidence_hash'], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--training', type=Path, default=ROOT / 'output/subing-phase2-s03-fold01-training')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        run(args.training, args.output)
    except Exception as exc:
        print('REVIEW02_PORTFOLIO_FAILED', type(exc).__name__, getattr(exc, 'code', ''), flush=True)
        raise SystemExit(2) from None


if __name__ == '__main__':
    main()

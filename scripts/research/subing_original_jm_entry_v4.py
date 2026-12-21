"""Replay Original JM entry v4, or lock three real calibration questions before rendering."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
import json

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.entry import DailyBackground, EntryObservation
from guiyi_quant.subing_original_entry_v4 import POLICY, NearZeroReview, evaluate_jm_15m_long
from scripts.research import subing_original_batch6 as sealed
from scripts.research import subing_original_jm_calibration as archive

D = Decimal
OUTPUT = archive.ROOT / 'output/subing-original-jm-entry-v4'
LAST_CALIBRATION_DAY = '2026-02-05'
QUESTIONS = (
    ('A3', '2026-01-14 10:45', '这个负侧交点算零轴附近吗？'),
    ('A4', '2026-01-09 10:45', '这个交点算零轴附近吗？实际量、等量和仅改为前根约九成时，你分别会开多或观察？'),
    ('A5', '2025-12-17 11:00', '这个交点算零轴附近吗？实际量和仅改成等量时，你会开多或观察？两条均线怎么取舍？'),
)


def _datetime(row):
    return datetime.fromisoformat(row['bar_end'])


def _decimal(row, key):
    value = row.get(key)
    return D(str(value)) if value is not None else None


def _ema(row):
    return _decimal(row, 'ema' if 'ema' in row else 'ema21')


def observation_from_rows(previous, row, daily_rows, source):
    """Adapt a validated completed archive or sealed case's rows to the v4 entry API."""
    now, former = _datetime(row), _datetime(previous)
    trading_day = date.fromisoformat(row['trading_day'])
    daily = tuple(
        DailyBackground(archive.CONTRACT, date.fromisoformat(d['trading_day']), _datetime(d), _datetime(d),
                        _decimal(d, 'close'), _ema(d), f"{source['1d.json']}:{d['bar_end']}")
        for d in daily_rows
    )
    o = EntryObservation(
        'jm', archive.CONTRACT, '15m', trading_day, now, now, f"{source['15m.json']}:{row['bar_end']}",
        dif=_decimal(row, 'dif'), dea=_decimal(row, 'dea'), volume=_decimal(row, 'volume'),
        previous_volume=_decimal(previous, 'volume'), previous_bar_end=former, previous_confirmed_at=former,
        previous_source_identity=f"{source['15m.json']}:{previous['bar_end']}",
        prior_trading_day=daily[-1].trading_day if daily else None, daily=daily[-1] if daily else None,
        close=_decimal(row, 'close'), ema21=_ema(row), previous_dif=_decimal(previous, 'dif'),
        previous_dea=_decimal(previous, 'dea'),
    )
    return {'observation': o, 'prior_local_ema21': _ema(previous), 'daily_context': daily}


def _closed_days(rows, current):
    return [r for r in rows if r['trading_day'] < current['trading_day'] and _datetime(r) < _datetime(current)][-3:]


def _prefix(rows, rank1, at):
    bars = rows['15m']
    index = next(i for i, row in enumerate(bars) if archive.local(row).strftime('%Y-%m-%d %H:%M') == at)
    current = bars[index]
    if (index < 27 or not rank1['selected_since'] <= current['trading_day'] <= LAST_CALIBRATION_DAY
            or any(row[field] is None for row in bars[index - 27:index + 1] for field in ('ema', 'dif', 'dea'))):
        raise ValueError('JM_ENTRY_V4_CALIBRATION_PREFIX_UNPROVEN')
    daily = _closed_days(rows['1d'], current)
    if len(daily) != 3 or any(_ema(row) is None for row in daily):
        raise ValueError('JM_ENTRY_V4_CALIBRATION_DAILY_PREFIX_UNPROVEN')
    return bars[index - 27:index + 1], daily


def _forecasts(kwargs, scenarios=('ACTUAL', 'EQUAL_PREVIOUS')):
    return {
        mode: {scenario: asdict(evaluate_jm_15m_long(**kwargs, volume_scenario=scenario,
                                                     use_inner_support_assumption=assumption))
               for scenario in scenarios}
        for mode, assumption in (('market_only', False), ('signed_inner_support_assumption', True))
    }


def _write(path, payload):
    content = (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True, default=str) + '\n').encode()
    sealed.publish(path, content)
    return archive.digest(path)


def _archive_review(rows, rank1, source):
    batch6_path = archive.ROOT / 'output/subing-original-batch6/entry/facts.json'
    batch6 = json.loads(batch6_path.read_bytes())
    if (batch6['contract'] != archive.CONTRACT or batch6['frequency'] != '15m' or
            batch6['source_sha256'] != {**source, 'rank1_mapping': archive.MAPPING_SHA}):
        raise ValueError('JM_ENTRY_V4_BATCH6_SOURCE_MISMATCH')
    owner_source = archive.ROOT / 'docs/research/subing-original-owner-calibration.md'
    owner_review_ingested_at = datetime.now(UTC)
    records = {}
    case_specs = (
        ('JM15-01', '2026-01-12 14:30', None, 'OPEN_LONG', 'OPEN_LONG', True),
        ('ZERO-A', '2025-12-18 14:30', 'NEAR', None, None, False),
        ('ZERO-B', '2026-01-07 11:15', 'NEAR', None, None, False),
        ('S6-A1', archive.local({'bar_end': batch6['cases'][0]['cutoff']}).strftime('%Y-%m-%d %H:%M'), 'FAR', None, None, False),
        ('S6-A2', archive.local({'bar_end': batch6['cases'][1]['cutoff']}).strftime('%Y-%m-%d %H:%M'),
         'NEAR', 'OBSERVE', 'OPEN_LONG', False),
    )
    for case_id, at, near_zero, actual, equal, hypothetical in case_specs:
        prefix, daily = _prefix(rows, rank1, at)
        kwargs = observation_from_rows(prefix[-2], prefix[-1], daily, source)
        record = _compare(kwargs, near_zero, actual, equal, source_identity=f'{archive.digest(owner_source)}:{case_id}',
                          reviewed_at=owner_review_ingested_at)
        if hypothetical:
            record['owner_comparison']['qualification'] = 'ENTRY_QUESTION_ASSUMED_NEAR_ZERO_WITHOUT_SEPARATE_CLASSIFICATION'
        records[case_id] = record
    return records


def _sealed_review():
    output = archive.ROOT / 'output'
    paths_and_actions = (
        ('FIFTH-BLIND-01', 'subing-original-blind-v1/case-01', 'NEAR', 'OBSERVE', 'OPEN_LONG'),
        ('SIXTH-BLIND-01', 'subing-original-batch6/blind/case-01', 'NEAR', 'OBSERVE', 'OPEN_LONG'),
        ('SIXTH-BLIND-02', 'subing-original-batch6/blind/case-02', 'NEAR', 'OBSERVE', 'OBSERVE'),
        ('FULL-BLIND-2026-03-02', 'subing-original-full-blind/case-2026-03-02', 'NEAR', 'OPEN_LONG', 'OPEN_LONG'),
    )
    records = {}
    for case_id, rel, near_zero, actual, equal in paths_and_actions:
        case_path = output / f'{rel}.json'
        seal_path = output / f'{rel}-owner-seal.json'
        case, owner = (json.loads(path.read_bytes()) for path in (case_path, seal_path))
        case_sha = archive.digest(case_path)
        def sealed_action(action):
            return 'NO_OPEN_LONG' if action == 'OBSERVE' else action
        if (case['contract'] != archive.CONTRACT or case['frequency'] != '15m' or owner['case_sha256'] != case_sha
                or owner['near_zero'] != 'YES' or owner['actual_volume'] != sealed_action(actual)
                or owner['equal_volume'] != sealed_action(equal)):
            raise ValueError('JM_ENTRY_V4_OWNER_CASE_MISMATCH')
        # The original display record owns historical cutoff and data lineage.
        # A case with one frozen D1 cannot establish a D1 EMA slope.
        src = {'15m.json': case_sha, '1d.json': case_sha}
        kwargs = observation_from_rows(*case['context'][-2:], case.get('daily_context', [case['prior_daily']]), src)
        records[case_id] = _compare(kwargs, near_zero, actual, equal,
                                    source_identity=archive.digest(seal_path),
                                    reviewed_at=datetime.fromisoformat(owner['recorded_at']))
    return records


def _compare(kwargs, near_zero, actual, equal, *, source_identity, reviewed_at):
    forecasts = _forecasts(kwargs)
    o = kwargs['observation']
    review_comparison = None
    if near_zero:
        height = forecasts['market_only']['ACTUAL']['evidence']['cross_height']
        review = NearZeroReview(o.contract, o.bar_end, reviewed_at, source_identity, height, near_zero, 'POST_HOC')
        review_comparison = {
            scenario: asdict(evaluate_jm_15m_long(**kwargs, near_zero=review, volume_scenario=scenario))
            for scenario in ('ACTUAL', 'EQUAL_PREVIOUS')
        }
    return {
        'bar_end': o.bar_end, 'forecasts': forecasts,
        'owner_comparison': {'near_zero': near_zero, 'ACTUAL': actual, 'EQUAL_PREVIOUS': equal,
                             'answer_source_identity': source_identity,
                             'technical_review_ingested_or_sealed_at': reviewed_at},
        'retrospective_technical_review_only': review_comparison,
    }


def _question_record(question, rows, rank1, source):
    case_id, at, wording = question
    prefix, daily = _prefix(rows, rank1, at)
    kwargs = observation_from_rows(prefix[-2], prefix[-1], daily, source)
    o = kwargs['observation']
    point = cross_point((o.previous_dif, o.previous_dea), o.dif, o.dea)
    if point.cross != 'GOLDEN':
        raise ValueError('JM_ENTRY_V4_QUESTION_NOT_GOLDEN')
    scenarios = ('ACTUAL', 'EQUAL_PREVIOUS')
    if case_id == 'A4':
        scenarios += ('NINETY_PERCENT_PREVIOUS',)
    return {'id': case_id, 'cutoff': o.bar_end.isoformat(), 'question': wording, 'context': prefix,
            'trading_day': o.trading_day.isoformat(), 'daily_context': daily,
            'cross_height': point.height, 'cross_fraction': point.fraction,
            'cross_distance_from_zero': abs(point.height), 'volume_ratio': o.volume / o.previous_volume,
            'forecasts': _forecasts(kwargs, scenarios)}


def lock_charts(output, rows, rank1, source):
    path = output / 'questions-model-lock.json'
    cases = [_question_record(q, rows, rank1, source) for q in QUESTIONS]
    code = ('packages/quant-core/guiyi_quant/subing_original_entry_v4.py',
            'scripts/research/subing_original_jm_entry_v4.py')
    commitment = _write(path, {
        'policy': POLICY, 'contract': archive.CONTRACT, 'frequency': '15m',
        'historical_clock': 'COMPLETED_BAR_ENDPOINT_PROXY', 'last_eligible_trading_day': LAST_CALIBRATION_DAY,
        'source_sha256': {**source, 'rank1_mapping': archive.MAPPING_SHA},
        'rank1_window': [rank1['selected_since'], rank1['selected_through']],
        'code_sha256': {name: archive.digest(archive.ROOT / name) for name in code},
        'locked_at': datetime.now(UTC).isoformat(), 'cases': cases,
    })
    frozen = json.loads(path.read_bytes())
    for case in frozen['cases']:
        render_question(case, output / f"{case['id'].lower()}.png")
    _write(output / 'questions.json', {
        'question_lock_sha256': commitment,
        'questions': [{k: case[k] for k in ('id', 'cutoff', 'question')}
                      | {'image_sha256': archive.digest(output / f"{case['id'].lower()}.png")}
                      for case in frozen['cases']],
    })


def render_question(case, path):
    from matplotlib import font_manager, pyplot as plt
    from scripts.research.subing_original_batch6_entry import MAC_FONT

    font = font_manager.FontProperties(fname=MAC_FONT)
    fig, axes = plt.subplots(4, 1, figsize=(10.5, 9.6), layout='constrained',
                            gridspec_kw={'height_ratios': (2.4, 1.35, 1.05, 1.05)})
    price, macd, volume, day = axes
    prefix = case['context']
    prefix_x = range(len(prefix))
    previous, last = prefix[-2:]
    up, down, ema = '#ad2845', '#117965', '#4452a4'
    for i, row in enumerate(prefix):
        opening, high, low, close = (float(row[k]) for k in ('open', 'high', 'low', 'close'))
        color = up if close >= opening else down
        price.vlines(i, low, high, color=color, linewidth=1)
        price.vlines(i, opening, close if close != opening else close + .04, color=color, linewidth=6)
        volume.bar(i, float(row['volume']) / 1000, color=color, width=.62)
    price.plot(prefix_x, [row['ema'] for row in prefix], color=ema, label='15m EMA21', linewidth=1.5)
    price.legend(loc='upper left', frameon=False)
    price.set_title(f"{case['id']}  焦煤 JM2605 · 15 分钟    北京时间 {archive.local(last):%Y-%m-%d %H:%M}",
                    fontproperties=font, loc='left')
    macd.plot(prefix_x, [row['dif'] for row in prefix], color='#075984', label='DIF')
    macd.plot(prefix_x, [row['dea'] for row in prefix], color='#a55013', label='DEA')
    macd.axhline(0, color='#647081', linestyle='--', linewidth=.8)
    macd.scatter(len(prefix) - 2 + case['cross_fraction'], case['cross_height'], color='#111827', s=23, zorder=4)
    macd.legend(loc='upper left', frameon=False, ncol=2)
    macd.set_title(f"金叉交点 {case['cross_height']:+.4f}", fontproperties=font, loc='right', fontsize=10)
    volume.set_title(f"本根 {D(last['volume']):,.0f} 手 · 前根 {D(previous['volume']):,.0f} 手"
                     f" · {D(case['volume_ratio']):.3f} 倍", fontproperties=font, loc='right', fontsize=10)
    ticks = (0, 5, 10, 15, 20, 24, 27)
    volume.set_xticks(ticks, [archive.local(prefix[i]).strftime('%m-%d\n%H:%M') for i in ticks], fontsize=8)
    daily = case['daily_context']
    labels = [r['trading_day'][5:] for r in daily]
    day.plot(labels, [float(r['close']) for r in daily], color='#647081', marker='o', label='日线收盘')
    day.plot(labels, [r['ema'] for r in daily], color=ema, marker='o', label='日线 EMA21')
    day.legend(loc='lower left', frameon=False, prop=font, ncol=2)
    day.set_title('信号时点之前已完成的三根日线', fontproperties=font, loc='right', fontsize=10)
    for panel in (price, macd, volume):
        panel.set_xlim(-.55, len(prefix)-.42)
        panel.axvspan(len(prefix)-1.5, len(prefix)-.5, color='#f0b748', alpha=.2)
    for panel in (price, macd):
        panel.set_xticks([])
    for panel, label in zip(axes, ('价格', 'MACD', '千手', '价格'), strict=True):
        panel.grid(axis='y', color='#dfe4e8', linewidth=.65)
        panel.set_ylabel(label, fontproperties=font)
        panel.spines[['top', 'right']].set_visible(False)
    with path.open('xb') as stream:
        fig.savefig(stream, format='png', dpi=135, facecolor='white')
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, default=OUTPUT)
    p.add_argument('command', choices=('replay-reviewed', 'lock-charts'))
    args = p.parse_args()
    rows, rank1, source = archive.load_source()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.command == 'lock-charts':
        lock_charts(args.output, rows, rank1, source)
    else:
        path = args.output / 'entry-regression.json'
        _write(path, {'policy': POLICY, 'historical_clock': 'COMPLETED_BAR_ENDPOINT_PROXY',
                      'classification': 'POST_ANSWER_REGRESSION_WITH_PRIOR_ANSWERS_ALREADY_VISIBLE',
                      'cases': {**_archive_review(rows, rank1, source), **_sealed_review()}})
    print(args.output)


if __name__ == '__main__':
    main()

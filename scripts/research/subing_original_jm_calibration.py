"""Build cutoff-only Original calibration figures from the audited JM2605 archive."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.entry import (
    O5_JM_15M_LONG, ORIGINAL_JM_15M_NEAR_ZERO, ORIGINAL_REVIEWED, DailyBackground, EntryNearZero, EntryObservation,
)


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT/'output/subing-phase1-20261021'
MAPPING = ROOT/'output/subing-phase2-first-batch/coverage-historical-final.json'
MAPPING_SHA = '40c777cd5897b64bededc2d67429de35f30a9651a42ead723e3c4b07d6ab9b54'
TZ = ZoneInfo('Asia/Shanghai')
CONTRACT = 'JM2605'
OWNER_REVIEW = {
    'case_id': 'JM15-01',
    'recorded_on': '2026-12-11',
    'source': '本轮苏冰 Original 校准对话的 owner 答复',
    'question_assumption': '焦煤15分钟金叉在零轴附近',
    'independent_near_zero_answer': None,
    'actual_volume_answer': '会开多',
    'equal_volume_answer': '我也会开多',
    'equal_volume_changes_entry': False,
    'lower_volume_answer': None,
}
# Existing fact samples, boundary contrasts and the paired higher-period
# view. Selection is by geometry, volume or an archived question only.
GROUPS = {
    'near-zero': (
        ('JM15-01', '15m', '2026-01-12 14:30'),
        ('JM15-02', '15m', '2025-12-18 14:30'),
        ('JM15-03', '15m', '2026-01-07 11:15'),
    ),
    'volume': (
        ('JM15-04', '15m', '2026-02-03 21:15'),
        ('JM15-05', '15m', '2026-01-16 22:15'),
        ('JM15-06', '15m', '2026-01-15 09:15'),
    ),
    'thirty-minute': (
        ('JM30-01', '30m', '2025-12-24 10:15'),
        ('JM30-02', '30m', '2026-01-26 11:30'),
        ('JM30-03', '30m', '2026-01-16 22:30'),
    ),
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def local(row):
    return datetime.fromisoformat(row['bar_end']).astimezone(TZ)


def load_source():
    audit = json.loads((ARCHIVE/'phase-a-closeout-20261022/facts-audit.json').read_text())
    src = ARCHIVE/'jm-chart-01/lifecycle'
    declared = {key: audit['source_sha256'][key] for key in ('15m.json', '30m.json', '1d.json', 'indicator_rows.json')}
    if digest(MAPPING) != MAPPING_SHA or any(digest(src/name) != expected for name, expected in declared.items()):
        raise ValueError('JM_CALIBRATION_SOURCE_CHANGED')
    mapping = next(row for row in json.loads(MAPPING.read_text())['products'] if row['product'] == 'jm')
    rank1 = next(row for row in mapping['frequencies']['30m'] if row['contract'] == CONTRACT)
    if audit['physical_contract'] != CONTRACT or rank1['market_status'] != 'VERIFIED':
        raise ValueError('JM_CALIBRATION_IDENTITY_UNPROVEN')
    rows = json.loads((src/'indicator_rows.json').read_text())
    for frequency in ('15m', '30m', '1d'):
        raw = json.loads((src/f'{frequency}.json').read_text())
        keys = ('bar_end', 'trading_day', 'open', 'high', 'low', 'close', 'volume')
        if (raw['request_identity']['contract'] != CONTRACT or len(raw['bars']) != audit['validated_rows'][frequency]
                or any(any(a[k] != b[k] for k in keys) for a, b in zip(raw['bars'], rows[frequency], strict=True))):
            raise ValueError('JM_CALIBRATION_ARCHIVE_BAR_MISMATCH')
    return rows, rank1, declared


def snapshots(rows, rank1):
    result = {}
    for group, selections in GROUPS.items():
        for case_id, frequency, at in selections:
            bars = rows[frequency]
            i = next(i for i, b in enumerate(bars) if local(b).strftime('%Y-%m-%d %H:%M') == at)
            b, prev = bars[i], bars[i-1]
            prior_day = next(d for d in reversed(rows['1d']) if d['trading_day'] < b['trading_day'] and local(d) < local(b))
            cross = cross_point((prev['dif'], prev['dea']), b['dif'], b['dea'])
            if (cross.cross != 'GOLDEN' or i < 27 or min(Decimal(prev['volume']), Decimal(b['volume'])) <= 0
                    or not rank1['selected_since'] <= b['trading_day'] <= rank1['selected_through']):
                raise ValueError('JM_CALIBRATION_CASE_UNPROVEN')
            result[case_id] = dict(
                case_id=case_id, group=group, contract=CONTRACT, frequency=frequency,
                observed_at=local(b).isoformat(), bar_end=b['bar_end'], trading_day=b['trading_day'],
                close=b['close'], ema21=b['ema'], dif=b['dif'], dea=b['dea'], cross=cross.cross,
                crossing_height=cross.height, previous_bar_end=prev['bar_end'],
                volume=b['volume'], previous_volume=prev['volume'],
                volume_ratio=str(Decimal(b['volume'])/Decimal(prev['volume'])),
                prior_daily={k: prior_day[k] for k in ('bar_end', 'trading_day', 'close', 'ema')},
                context=bars[i-27:i+1],
                human=dict(near_zero=None, would_open='OPEN_LONG' if case_id == 'JM15-04' else None,
                           volume_changes_decision=None, status='RETROSPECTIVE_CHART_RESPONSE' if case_id == 'JM15-04' else 'UNANSWERED'),
            )
    return result


def calibrated_entry_observations():
    """Join the calibrated factors to proved archive identities without reading answers."""
    rows, rank1, source = load_source()
    for case_id, case in snapshots(rows, rank1).items():
        current_at = datetime.fromisoformat(case['bar_end'])
        previous_at = datetime.fromisoformat(case['previous_bar_end'])
        day = case['prior_daily']
        daily_at = datetime.fromisoformat(day['bar_end'])
        daily = DailyBackground(CONTRACT, date.fromisoformat(day['trading_day']), daily_at, daily_at, Decimal(day['close']),
                                Decimal(str(day['ema'])), f"{source['1d.json']}:{day['bar_end']}")
        source_id = source[f"{case['frequency']}.json"]
        previous = case['context'][-2]
        yield case_id, EntryObservation(
            product='jm', contract=CONTRACT, frequency=case['frequency'],
            trading_day=date.fromisoformat(case['trading_day']), bar_end=current_at, confirmed_at=current_at,
            source_identity=f'{source_id}:{current_at.isoformat()}', cross=case['cross'],
            dif=Decimal(str(case['dif'])), dea=Decimal(str(case['dea'])), volume=Decimal(case['volume']),
            previous_volume=Decimal(case['previous_volume']), previous_bar_end=previous_at,
            previous_confirmed_at=previous_at, previous_source_identity=f'{source_id}:{previous_at.isoformat()}',
            prior_trading_day=daily.trading_day, daily=daily, close=Decimal(case['close']), ema21=Decimal(str(case['ema21'])),
            previous_dif=Decimal(str(previous['dif'])), previous_dea=Decimal(str(previous['dea'])),
        )


def draw(cases, output: Path):
    from matplotlib import pyplot as plt
    from matplotlib.patches import Rectangle

    up, down, ema, dif, dea = '#b93445', '#14816b', '#35549e', '#0a638f', '#a8531b'
    figure, axes = plt.subplots(3, len(cases), figsize=(5.0*len(cases), 7.7), sharex='col',
                               gridspec_kw={'height_ratios': (2.2, 1.15, 0.9)}, layout='constrained')
    for (price_ax, macd_ax, volume_ax), case in zip(axes.T, cases, strict=True):
        rows = case['context']
        for index, row in enumerate(rows):
            opening, high, low, close, volume = (float(row[k]) for k in ('open', 'high', 'low', 'close', 'volume'))
            color = up if close >= opening else down
            price_ax.vlines(index, low, high, color=color, linewidth=0.9)
            price_ax.add_patch(Rectangle((index-.29, min(opening, close)), .58, max(abs(close-opening), .1), color=color))
            volume_ax.bar(index, volume/1000, color=color, width=.58)
        price_ax.plot([row['ema'] for row in rows], color=ema, label='EMA21', linewidth=1.1)
        price_ax.legend(loc='upper left', frameon=False, fontsize=9)
        at = datetime.fromisoformat(case['observed_at']).strftime('%Y-%m-%d %H:%M')
        daily = case['prior_daily']
        price_ax.set_title(f"{case['case_id']}   JM2605 / {case['frequency']}\n{at} CST  |  TD {case['trading_day']}\n"
                           f"Prior D1 {daily['trading_day']}   C {float(daily['close']):.1f}  EMA {daily['ema']:.2f}", fontsize=11)
        macd_ax.plot([row['dif'] for row in rows], color=dif, label='DIF', linewidth=1.2)
        macd_ax.plot([row['dea'] for row in rows], color=dea, label='DEA', linewidth=1.2)
        macd_ax.axhline(0, color='#85929d', linewidth=.7)
        macd_ax.legend(loc='upper left', frameon=False, ncols=2, fontsize=8)
        cross_note = '' if case['frequency'] == '15m' else f"   h {case['crossing_height']:+.3f}"
        macd_ax.set_title(f"DIF {case['dif']:+.3f}    DEA {case['dea']:+.3f}{cross_note}", fontsize=9, loc='right')
        volume_ax.set_title(f"V {float(case['volume']):,.0f} / prior {float(case['previous_volume']):,.0f}"
                            f"  =  {float(case['volume_ratio']):.3f}x", fontsize=9, loc='right')
        ids = (0, 9, 18, len(rows)-1)
        volume_ax.set_xticks(ids, [local(rows[i]).strftime('%m-%d\n%H:%M') for i in ids], fontsize=8)
        price_ax.set_ylabel('Price')
        macd_ax.set_ylabel('MACD')
        volume_ax.set_ylabel('Volume / 1k')
        for ax in (price_ax, macd_ax, volume_ax):
            ax.axvspan(len(rows)-1.5, len(rows)-.5, alpha=.11, color='#cf8920')
            ax.set_xlim(-.5, len(rows)-.5)
            ax.grid(axis='y', color='#e2e7ec', linewidth=.6)
            ax.spines[['right', 'top']].set_visible(False)
    figure.savefig(output, dpi=125, facecolor='white')
    plt.close(figure)


def run(output: Path):
    rows, rank1, source = load_source()
    cases = snapshots(rows, rank1)
    output.mkdir(parents=True, exist_ok=False)
    source_evidence = dict(archive_sha256=source, rank1_report_sha256=MAPPING_SHA,
                           rank1_window=[rank1['selected_since'], rank1['selected_through']])
    (output/'cases.json').write_text(json.dumps(dict(source=source_evidence, cases=list(cases.values())),
                                               ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    for group, picks in GROUPS.items():
        draw([cases[item[0]] for item in picks], output/f'{group}.png')
    print(f'{len(cases)} cutoff-only cases written')


def write_owner_review(output: Path):
    from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, advance

    def evaluate(observation, policy):
        step = advance(DecisionState(observation.product, observation.contract),
                       DecisionFrame(observation.confirmed_at, entry=observation, entry_policy=policy))
        return asdict(step.entry)

    observations = dict(calibrated_entry_observations())
    baseline = {key: {policy: evaluate(observation, policy) for policy in (ORIGINAL_REVIEWED, O5_JM_15M_LONG)}
                for key, observation in observations.items()}
    raw = observations[OWNER_REVIEW['case_id']]
    reviewed_context = EntryNearZero(
        raw.contract, raw.frequency, raw.bar_end, raw.confirmed_at, ORIGINAL_JM_15M_NEAR_ZERO,
        'owner-question-scenario:2026-12-11:JM15-01:near-zero-premise', 'POST_HOC_CONTEXT_ASSUMPTION',
    )
    observed = replace(raw, near_zero=reviewed_context)
    variations = {
        'as_recorded': observed,
        'equal_to_previous': replace(observed, volume=raw.previous_volume),
        'one_lot_below_previous_unanswered': replace(observed, volume=raw.previous_volume-1),
    }
    scenarios = {name: dict(volume=value.volume, previous_volume=value.previous_volume,
                            decisions={policy: evaluate(value, policy)
                                       for policy in (ORIGINAL_REVIEWED, O5_JM_15M_LONG)})
                 for name, value in variations.items()}
    previous = ROOT/'output/subing-original-jm-entry-calibration/cases.json'
    report = dict(version='jm_original_calibration_review_v2',
                  prior_unanswered_export_sha256=digest(previous) if previous.exists() else None,
                  comparison_only_human_response=OWNER_REVIEW, pure_market_observations=baseline,
                  replay_with_independent_near_zero_premise=scenarios)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False, default=str)
        stream.write('\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--output', type=Path)
    modes.add_argument('--owner-review-output', type=Path)
    args = parser.parse_args()
    if args.output:
        run(args.output)
    else:
        write_owner_review(args.owner_review_output)

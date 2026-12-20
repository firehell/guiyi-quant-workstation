"""Recheck D3 against isolated, previously answered physical charts."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from guiyi_quant import subing_original_boundary as boundary
from guiyi_quant import subing_original_learned_entry as learned
from scripts.research import subing_original_entry_study as prior
from scripts.research import subing_original_evidence as evidence


ROOT = prior.ROOT
OUTPUT = ROOT / 'output/subing-original-integrated-11/boundary'
BASE_MODEL = '7378c15825633d1e34b4a792ac3b4ff90d383c7024e6c08b7322104312b48938'
INTERVIEW = ROOT / 'output/subing-phase1-20261021/jm-chart-01'
INTERVIEWS = {
    '17': ('23751e55adc60758dd1b3059ab4204922978e32487baf929bfeb888156b42c79',
           '明显放量的当时说法，前根比较。并无 0.95–0.99 两侧交叉验证。'),
    '20': ('8944d312258199e5a6851cadab5998803db73571e2504480318026672cd018a2',
           '焦煤首轮暂用 ±10。'),
    '21': ('e7b78379cd263b7e1083ce9447e709cedbb06635c900edb28fc82df1afaefc1b',
           '续问采用完成根 DIF、DEA 双线。之后明确改以交点位置判近零，不能继续用双线试验替代。'),
}
COURSE_NOTES = {
    'c001_r02': '均线看方向，MACD 找点，成交量看力度。纯碱放量图无法标注 JM 的临界缩量。',
    'c002_r02': '明显放量对应突破力及持仓量背景。没有给出同条件下相邻量比接近 1 时的行动。',
    'c009_r05': '分日线与短线突破讨论放量，倍数只在具体语境，不能补成焦煤 15m 通用阈值。',
}


def _sources():
    courses = evidence.course_index()
    interviewed = {
        f'O5-{key}': {
            'path': str((INTERVIEW / f'owner-response-{key}.json').relative_to(ROOT)),
            'sha256': digest,
            'quote': prior._checked(INTERVIEW / f'owner-response-{key}.json', digest)['owner_quote_verbatim'],
            'scope': scope,
        }
        for key, (digest, scope) in INTERVIEWS.items()
    }
    documents = {key: {
        'path': courses[key]['card'], 'evidence_ids': courses[key]['evidence'],
        'audio_verified': courses[key]['audio_verified'], 'scope': note,
    } for key, note in COURSE_NOTES.items()}
    return {
        'courses': documents, 'old_interview': interviewed,
        'reviews': {'earlier': prior.EARLIER_OWNER_PREFIX_SHA, 'review01': evidence.FIRST,
                    'review02': prior.REVIEW02_ANSWERS, 'review03': prior.REVIEW03_ANSWERS,
                    'review02_replay': prior.V6_REPLAY_SHA, 'review03_replay': prior.REVIEW03_REPLAY_SHA},
        'applied_scope': {
            'geometry': '此前用户指定试验参数，后改看交点。允许按同侧远近顺序做研究推断。',
            'volume': 'A8 图上此前 4.08 倍与等量都开多，足以区分明显放量和该例的必要条件。',
            'A9_A15': '95%、97%、99%、等量及实量共用一张已答底图，不能互作独立证据。',
            'blank': '历史行情端点是完成时间代理，答卷后来获得，未形成历史当时已知的模型。',
        },
    }


def _signed_summary(cases):
    groups = defaultdict(list)
    for name, row in cases.items():
        height = row.factors.cross.height_points
        if row.near_zero and height:
            groups[f'{"negative" if height < 0 else "positive"}_{row.near_zero.lower()}'].append(
                {'chart': name, 'height': height, 'review': row.review_identity}
            )
    return {key: sorted(groups[key], key=lambda item: abs(item['height'])) for key in (
        'negative_near', 'negative_far', 'positive_near', 'positive_far',
    )}


def _comparison_rows(row, others):
    f = row.factors
    fitting = learned.fit_entry_model(others)
    presets = {
        'frozen_method_refit': lambda volume: learned.evaluate_learned_entry(
            fitting, f, as_of=f.cross.confirmed_at, counterfactual_volume=volume,
        ),
        'whole_chart_out': lambda volume: boundary.evaluate_boundary(
            f, others, as_of=f.cross.confirmed_at, counterfactual_volume=volume,
        ),
        'earlier_market_charts_only': lambda volume: boundary.evaluate_boundary(
            f, others, as_of=f.cross.confirmed_at, counterfactual_volume=volume, earlier_charts_only=True,
        ),
    }
    results = {}
    for key, predict in presets.items():
        first = predict(None)
        geometry = getattr(first, 'geometry', getattr(first, 'near_zero', 'UNCONFIRMED'))
        scenarios = []
        for label in row.actions:
            result = predict(label.evaluated_volume) if label.counterfactual else first
            scenarios.append({
                'observed_review': asdict(label), 'ratio': label.evaluated_volume / f.previous_volume,
                'proposal': asdict(result),
                'diagnostic': prior._score(label.action, result.status),
                'volume_only_diagnostic': (prior._score(label.action, result.volume_probe)
                                           if isinstance(result, boundary.BoundaryDecision) else None),
            })
        results[key] = {
            'geometry': {'owner': row.near_zero, 'proposal': geometry,
                         'diagnostic': prior._score(row.near_zero, geometry) if row.near_zero else None},
            'scenarios': scenarios, 'actual_market_prediction': asdict(first),
        }
    return results


def _tally(folds):
    summary = defaultdict(lambda: defaultdict(Counter))
    for fold in folds.values():
        for key, groups in fold['comparisons'].items():
            verdict = groups['geometry']['diagnostic']
            if verdict:
                summary[key]['geometry'][verdict] += 1
            for scenario in groups['scenarios']:
                kind = 'counterfactual' if scenario['observed_review']['counterfactual'] else 'actual'
                summary[key][kind][scenario['diagnostic']] += 1
                if scenario['volume_only_diagnostic']:
                    summary[key][f'{kind}_volume_only'][scenario['volume_only_diagnostic']] += 1
    return dict(summary)


def _shrinkage(cases):
    return [
        {'chart': key, 'chart_identity': asdict(boundary.chart_key(row.factors)), 'regime': row.factors.regime,
         'market_actual_volume': row.factors.actual_volume, 'previous_volume': row.factors.previous_volume,
         'review': row.review_identity, 'scenarios': [
             asdict(label) | {'ratio': label.evaluated_volume / row.factors.previous_volume}
             for label in row.actions if label.evaluated_volume < row.factors.previous_volume
         ]}
        for key, row in cases.items() if any(action.evaluated_volume < row.factors.previous_volume for action in row.actions)
    ]


def replay():
    all_cases = prior.training_cases()
    frozen = learned.fit_entry_model(tuple(all_cases.values()))
    if frozen.model_sha256 != BASE_MODEL:
        raise ValueError('D3_REFERENCE_TRAINING_DRIFT')
    cases = {name: row for name, row in all_cases.items() if row.factors.cross.scope == boundary.SCOPE}
    keys = {boundary.chart_key(row.factors) for row in cases.values()}
    if len(keys) != len(cases) or len(cases) != 21:
        raise ValueError('D3_PHYSICAL_CHART_DENOMINATOR')
    folds = {}
    for name, row in cases.items():
        key = boundary.chart_key(row.factors)
        others = tuple(source for source in cases.values() if boundary.chart_key(source.factors) != key)
        folds[name] = {
            'physical_chart': asdict(key), 'excluded_variants_including_actual': len(row.actions),
            'other_charts': len(others), 'earlier_market_charts': sum(
                boundary.chart_key(source.factors).bar_end < key.bar_end
                and source.factors.cross.confirmed_at < row.factors.cross.confirmed_at for source in others
            ),
            'factors': asdict(row.factors), 'label_source': row.review_identity,
            'comparisons': _comparison_rows(row, others),
        }
    return learned._json_ready({
        'policy': boundary.POLICY, 'classification': 'AFTER_ANSWER_TRAINING_DIAGNOSTIC_ONLY',
        'eligible_for_independent_scoring': False, 'independent_score': None, 'executable': False,
        'frozen_baseline': BASE_MODEL, 'frozen_baseline_training_sha256': frozen.training_sha256,
        'sources': _sources(),
        'code_sha256': {str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest()
                        for path in (Path(__file__), Path(boundary.__file__))},
        'reviewed_contracts': sorted({key.contract for key in keys}),
        'sample': {
            'independent_chart_endpoints': len(keys), 'geometry': sum(bool(r.near_zero) for r in cases.values()),
            'actual_actions': sum(not a.counterfactual for r in cases.values() for a in r.actions),
            'counterfactual_actions': sum(a.counterfactual for r in cases.values() for a in r.actions),
        },
        'assumptions': {
            'geometry': '同号交点须同时在绝对点数和相对当根收盘的距离上有两张不同原图支持，反向证据存在即弃权。',
            'volume': '同环境、同缩量关系。观察按更少量的保守偏序；开多支持须仍落在其他图已确认开多的最高量比以内。'
                      '两个不同原图均答观察且量比夹住目标时，也只在无相反证据的区间内判观察。'
                      '实量与改量证据逐条标记。',
            'whole_chart_out': '按物理合约、周期、方向和完成端点留出，整张图含实量及全部同图变体。',
            'earlier_market_charts_only': '额外要求市场端点及行情确认时点均早于留出图，仍非历史当时已知答卷。',
            'scope': 'JM 15m 多头。负侧与正侧几何不互换，弱日线与日线支持的量能不互换。',
        },
        'signed_geometry': _signed_summary(cases), 'observed_shrinkage': _shrinkage(cases),
        'diagnostics': _tally(folds), 'leave_out': folds,
        'minimum_missing_evidence': {
            'shrinkage': '同日线支持、15m 转升且站稳的另一个近零图，独立判断实际量、等量及约 95/97/99%。'
                         '一张新图可检验 A9 能否重复；按当前方法在完全留出 A9 后需要两张外部图同侧支持，'
                         '还要单独确认量少时的形态条件，不能从原图内插固定百分比。',
            'negative_geometry': '现有负侧最外近例与最内远例之间缺独立判断。优先复核 −8.188 到 −9.567 区间内'
                                 '具有相近价格尺度的两个不同完成交点，保留不能判定的结果。',
            'positive_geometry': '已答正侧远例为零。优先补 +12.835 附近的独立近例，以及更外侧可能偏远的独立图。'
                                 '至少两个不同的正侧远图才满足本研究的支持数。',
        },
    })


def main():
    result = replay()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / 'report-v2.json'
    report = json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n'
    with path.open('x', encoding='utf-8') as stream:
        stream.write(report)
    print(sha256(report.encode()).hexdigest())


if __name__ == '__main__':
    main()

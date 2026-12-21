"""Search the answered Original archive without opening a research or holdout window."""

from __future__ import annotations

import argparse
import base64
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from scripts.research import subing_original_evidence as concordance
from scripts.research import subing_original_review01_replay as march_replay

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-original-casebook/v2'
IDENTITY = 'ORIGINAL_ANSWERED_CASEBOOK_V2'
REVIEW = 'output/subing-original-owner-review'
CALIBRATION = 'docs/research/subing-original-owner-calibration.md'
LEGACY = 'output/subing-demand-review-20261103-final'
LEGACY_OWNER = 'output/subing-demand-owner-20261103-10e9f571'
LEARNED = 'output/subing-original-entry-study-v2'
MARCH = 'output/subing-original-full-blind'
OCTOBER = 'output/subing-phase1-20261021/jm-chart-01'
DRAFT = 'OWNER_APPROVED_AFTER_DRAFT'
POST_ANSWER = 'POST_ANSWER_REGRESSION'
FIXED = {
    f'{LEARNED}/model.json': '109a56300bea5b2123381d9c293a1233c94f2dcf3d252fdf0253973b1ff4e41b',
    f'{LEARNED}/report.json': '036fbda358af5680ca295d2ba6c67fa66487c83b38f7de1dba537db8af130bf0',
    f'{LEGACY}/cards.json': '9f7e693e4fe05cbc188ed3ce6508b13940f38ecefc5b3f2864e3263194e545b9',
    f'{LEGACY}/review-key.json': '3b86bc6bc21a674dda6e5041b28306fcd7070247999ad00657faa9915778d661',
    f'{LEGACY}/run.json': '791e47f0402d5e499d4ca0c61c251493942e75e09a5531f27720987d8221adff',
    f'{LEGACY}/verification.json': '3b1cfaffa18c5d7432fc581d9ff74995db236142496b8df181d2f6ed32572efd',
    f'{LEGACY_OWNER}/summary.json': '7f1189df31f306e5056079e9b5537e4c377b540d8d54b023f475af6b9d1ed51a',
    'docs/research/subing-trading-demands.md': 'e1253b46d1f9b98249e9f155e234dca52a2fe4a2558503844f32e404547d4c1d',
    f'{REVIEW}/02/replay/jm-replay-v4.json': '5582d4758f03d6c1c627d417cfdfaa12e3a01a5497ccde5d7b72bf3c1adb38e4',
    f'{OCTOBER}/chart-facts.json': 'e4133a7ba759a11f1e15f37ad364bd59ce711b28cf5cab00c963f7a7a090b19c',
    f'{OCTOBER}/owner-response-01.json': '57aabee7017cb438b307202a4e8a1bb71c06690d4dfbf050cbaf822cd4e48a57',
    f'{OCTOBER}/indicator_rows.json': '4ac9998ac594616f257b3c826b1f3d478e4b5866f04729f2d56cd15c8f6b4d98',
    'output/subing-original-batch6/holding/questions.md': '8e3be7f6b4d30f6f4ce5422e4997f01c2297cde4b0b91e5ea7ce74d59fcefbbf',
}
PREFIX_END = '## 2026-12-12 批注 02'.encode()
PREFIX_SHA = 'b36033db896d9750d4b83900c39197f582445d9997638a3985cf9fdccdeb6c2c'
CORRECTIONS = {
    'C02': ('习惯性“三天不盈利就走”拆为下一有效开盘毛浮亏或连续三日日终非正且下一开盘仍非正，原保护继续。',
            '2026-11-04'),
    'C03': ('向下破位待确认，原保护继续，新增等待三根确认后复核。', '2026-11-04'),
    'C04': ('取代原即时全清偏好。持有、暂停加仓，保留保护，日终记录及下一开盘分别复核。', '2026-11-04'),
    'C06': ('诊断保留人工震荡与模型的同向高低点差异。', None),
    'S01': ('按品种、交易所和账户的适用期限及缓冲建立锚，旧腿未退须分开管理。', None),
    'S02': ('暂停依赖缺失输入的判断及新增，保留已能证实的退出保护。', None),
}
LEGACY_DIFF = {
    'C01': '人工等待新增，原模型无动作。',
    'C02': '人工持有并暂停加仓，原模型当根无动作；后续退出条件另列。',
    'C03': '人工偏空，原模型标为震荡。两者当根都未退出。',
    'C04': '人工初答全清，原模型无退出；更正后人工为持有并暂停加仓。',
    'C05': '人工全清，原模型以 EMA_CLEAR 平空。',
    'C06': '人工等待，原模型开多。',
}


class Archive:
    def __init__(self, root):
        self.root = root
        self.sources = {}

    def raw(self, path, expected=None, *, prefix=None):
        raw = (self.root / path).read_bytes()
        if prefix is not None:
            raw, found, _ = raw.partition(prefix)
            if not found:
                raise ValueError(f'CASEBOOK_SOURCE_BOUNDARY {path}')
        digest = sha256(raw).hexdigest()
        expected = expected or FIXED.get(path)
        if not expected or digest != expected:
            raise ValueError(f'CASEBOOK_SOURCE_DRIFT {path}')
        self.sources[path] = {'sha256': digest, 'coverage': 'PREFIX' if prefix else 'FILE'}
        if prefix:
            self.sources[path]['ends_before'] = prefix.decode()
        return raw

    def load(self, path, expected=None):
        return json.loads(self.raw(path, expected))


def row(case_id, group, title, inputs, owner, models, differences, reasons, sources, *,
        contract=None, frequency=None, side=None, cutoff=None, related=()):
    return dict(id=case_id, label=case_id.split('/', 1)[1], group=group, title=title,
                contract=contract, frequency=frequency, side=side, cutoff=cutoff,
                input=inputs, human=owner, models=models, differences=differences,
                independent_score=None, unscorable_reasons=list(reasons), sources=sources,
                related=list(related))


def charts(archive):
    labels = concordance.calibration_index(archive.root)
    visuals = {}
    for key, item in labels.items():
        number = item['sheet'][7:9]
        answer_path = f"{REVIEW}/{item['answer']}"
        hashes = {'01': concordance.FIRST, '02': concordance.second.ANSWERS_SHA256,
                  '03': concordance.third.ANSWERS_SHA256}
        receipt = archive.load(answer_path, hashes[number])
        bindings = receipt.get('source_sha256')
        if bindings is None:
            items = f'{REVIEW}/03/items.json'
            sheet = archive.load(items, receipt['items_sha256'])
            bindings = {f"{REVIEW}/{item['sheet']}": sheet['html_sha256'],
                        f'{REVIEW}/03/question-lock.json': sheet['question_sha256']}
        for name, expected in bindings.items():
            archive.raw(name, expected)
        html = f"{REVIEW}/{item['sheet']}"
        if html not in visuals:
            page = archive.raw(html, bindings[html]).decode()
            images, _ = json.JSONDecoder().raw_decode(page.split('images=', 1)[1])
            visuals[html] = {title: sha256(base64.b64decode(value.split(',', 1)[1], validate=True)).hexdigest()
                             for title, value in images.items()}
        figures = [{'name': title, 'source': html, 'embedded_sha256': visuals[html][title]}
                   for title in item['pictures']]
        replays = item['replays']
        for case in replays:
            relative = case['path'].split('#')[0]
            archive.load(f'{REVIEW}/{relative}', concordance.CHART_REPLAYS[relative])
        comparisons = [
            {'source': f"{REVIEW}/{case['path']}", 'mode': POST_ANSWER, 'result': case}
            for case in replays
        ]
        if key == 'B11':
            comparison = '旧版对再次独立减仓弃权。新版在已成交首减的前提下提出再减 1 手。'
        elif comparisons:
            comparison = '按图例保留各模式状态和条件动作，可与人工原话逐情境核对。'
        else:
            comparison = None
        yield row(f'approval/{key}', 'approval', item['title'],
                  {'scenario': item['input'], 'figure_names': item['pictures'], 'figures': figures,
                   'market_cutoffs': []},
                  {'mode': DRAFT, 'response': item['owner'], 'recorded_at': item['recorded_at']},
                  comparisons, comparison,
                  (DRAFT, POST_ANSWER) if comparisons else (DRAFT, 'NO_COMPARABLE_MODEL_ARCHIVED'),
                  [f'{answer_path}#/answers/{key}', f"{REVIEW}/{item['sheet']}",
                   *(case['source'] for case in comparisons)],
                  related=[{'id': 'approval/B11', 'relation': 'SAME_MARKET_DIFFERENT_POSITION_PREMISE'}]
                  if key == 'B9' else ())


def market_chart(contract, frequency, side, bar_end, source, *, mode='COMPLETED_CHART', **facts):
    at = datetime.fromisoformat(bar_end)
    if at.utcoffset() is None:
        raise ValueError('CASEBOOK_MARKET_CHART_CLOCK')
    return dict(contract=contract, frequency=frequency, side=side, bar_end=bar_end,
                bar_end_beijing=at.astimezone(timezone(timedelta(hours=8))).isoformat(),
                source=source, mode=mode, **facts)


def _profile_charts(case, report, cases, source):
    key = case['label']
    approved = report['profiles']['cases'][key]
    if (approved['status'] != 'APPROVED' or approved['answer'] != case['human']['response']
            or set(approved['panels']) != {'A', 'B'}):
        raise ValueError(f'CASEBOOK_PROFILE_APPROVAL {key}')
    charts = []
    for panel, review in approved['panels'].items():
        facts = review['facts']
        scope = facts['scope']
        trained = cases[f'training/{key}:{panel}']['input']['cross']
        clocks = {clock: datetime.fromisoformat(facts[clock]) for clock in ('bar_end', 'confirmed_at')}
        trained_clocks = {clock: datetime.fromisoformat(trained[clock]) for clock in clocks}
        if ((facts | clocks) != (trained | trained_clocks) or review['label_at_signal_time'] is not None
                or scope['side'] != 'SHORT' or clocks['confirmed_at'] < clocks['bar_end']):
            raise ValueError(f'CASEBOOK_PROFILE_CHART {key}:{panel}')
        charts.append(market_chart(
            facts['contract'], scope['frequency'], scope['side'], facts['bar_end'],
            f'{source}/panels/{panel}', panel=panel, confirmed_at=facts['confirmed_at'],
            recorded_at=case['human']['recorded_at'], label_at_signal_time=review['label_at_signal_time'],
            review_source_id=review['review_source_id'], intersection_label=review['intersection_label'],
        ))
    case['models'] = [{'mode': 'SCOPED_POST_ANSWER_ONLY', 'source': source, 'result': approved['panels']}]
    return charts


def bind_approval_charts(archive, cases):
    path = f'{REVIEW}/03/replay.json'
    report = archive.load(path, concordance.CHART_REPLAYS['03/replay.json'])
    receipt = archive.load(f'{REVIEW}/owner-review-01.json', concordance.FIRST)
    prior = archive.load(f'{REVIEW}/holding-v4.json', concordance.CHART_REPLAYS['holding-v4.json'])
    for case in cases.values():
        if case['group'] != 'approval':
            continue
        key = case['label']
        charts = []
        if key in ('C3', 'C4', 'C5'):
            charts = _profile_charts(case, report, cases, f'{path}#/profiles/cases/{key}')
        elif key in ('B2', 'B6'):
            reference = 'B1' if key == 'B2' else 'H3'
            original = cases[f'given/{reference}']
            image = next(ref for ref in original['sources'] if ref.endswith('.png'))
            title, = case['input']['figure_names']
            archive.raw(image, receipt['images_sha256'][title])
            charts.append(market_chart(original['contract'], original['frequency'], original['side'],
                                       original['cutoff'], image, mode='REFERENCE_ONLY_HYPOTHETICAL_FOLLOWUP',
                                       figure=title))
            case['related'].append({'id': original['id'], 'relation': 'REFERENCE_CHART_ONLY'})
        elif key.startswith('A'):
            charts = [market_chart('JM2605', '15m', 'LONG', item['result']['cutoff'], item['source'])
                      for item in case['models'] if item['result'].get('cutoff')]
            if key == 'A14':
                for reference in ('A7b', 'A1'):
                    previous = cases[f'training/{reference}']
                    source = f'{path}#/prior_cases/A14_original_charts/{reference}'
                    fact = report['prior_cases']['A14_original_charts'][reference]
                    if fact['cross_height'] != previous['input']['cross']['height_points']:
                        raise ValueError('CASEBOOK_A14_REFERENCE')
                    charts.append(market_chart(previous['contract'], previous['frequency'], previous['side'],
                                               previous['cutoff'], source, mode='REVIEWED_COMPARISON_CHART'))
                    case['related'].append({'id': previous['id'], 'relation': 'REVIEWED_COMPARISON_CHART'})
        elif key in prior['review02']:
            frequency = '60m' if key == 'B12' else '30m'
            charts = [market_chart('JM2605', frequency, 'LONG', at, case['models'][0]['source'])
                      for at in prior['review02'][key]['market_cutoffs']]
        elif key == 'P3':
            original = cases['given/H2']
            source = f'{path}#/position/cases/P3/old_four_lot_h2'
            charts.append(market_chart(original['contract'], original['frequency'], original['side'],
                                       original['cutoff'], source, mode='REFERENCE_ONLY_GIVEN_SIZE_SCENARIOS'))
            case['related'].append({'id': original['id'], 'relation': 'REFERENCE_CHART_ONLY'})
        case['input']['market_charts'] = charts
        case['input']['market_cutoffs'] = list(dict.fromkeys(
            chart['bar_end'] for chart in charts if not chart['mode'].startswith('REFERENCE_ONLY')))
        if case['input']['figure_names'] and not charts:
            raise ValueError(f'CASEBOOK_UNINDEXED_APPROVAL_FIGURE {key}')
        case['sources'] = list(dict.fromkeys([*case['sources'], *(chart['source'] for chart in charts)]))
        for field in ('contract', 'frequency', 'side'):
            if len(values := {chart[field] for chart in charts}) == 1:
                case[field], = values
        if len(case['input']['market_cutoffs']) == 1:
            case['cutoff'], = case['input']['market_cutoffs']


def legacy(archive):
    run = archive.load(f'{LEGACY}/run.json')
    summary = archive.load(f'{LEGACY_OWNER}/summary.json')
    cards = archive.load(f'{LEGACY}/cards.json')['cards']
    answers_path = f'{LEGACY_OWNER}/owner-answers.json'
    answers = archive.load(answers_path, summary['answers_sha256'])
    key_path = f'{LEGACY}/review-key.json'
    model_key = {entry['id']: entry for entry in archive.load(key_path)}
    verify = archive.load(f'{LEGACY}/verification.json')
    corrections = 'docs/research/subing-trading-demands.md'
    archive.raw(corrections)
    if (run['dataset_id'] != answers['dataset_id'] or summary['dataset_id'] != answers['dataset_id']
            or set(answers['answers']) != {c['id'] for c in cards} or len(cards) != 8
            or len(model_key) != verify['historical_cases'] or not verify['rebuild_equal']):
        raise ValueError('CASEBOOK_LEGACY_DATASET')
    for index, card in enumerate(cards):
        key = card['id']
        model = model_key.get(key)
        if model:
            times = tuple(datetime.fromisoformat(b['time']) for b in card['bars'])
            if (len(times) != 64 or list(times) != sorted(set(times))
                    or times[-1] != datetime.fromisoformat(card['at'])
                    or card['facts']['event_id'] != model['event_id']
                    or model['source'] not in run['source_hashes']
                    or any(a['at'] != card['at'] for a in model['actions'])):
                raise ValueError(f'CASEBOOK_LEGACY_CUTOFF {key}')
        answer = dict(answers['answers'][key], exported_at=answers['exported_at'],
                      mode='DEVELOPMENT_CASE_OWNER_REVIEW')
        sources = [f'{LEGACY}/cards.json#/cards/{index}', f'{answers_path}#/answers/{key}']
        if model:
            sources.extend([f'{key_path}#/{list(model_key).index(key)}', f'{LEGACY}/run.json'])
        if key in CORRECTIONS:
            note, date = CORRECTIONS[key]
            answer['later_review'] = {'response': note, 'recorded_date': date, 'source': corrections}
            sources.append(corrections)
        yield row(f'nov-2026/{key}', 'legacy', card['title'], card, answer,
                  [{'mode': 'PREEXISTING_DEVELOPMENT_REPLAY', 'decision_at': card['at'],
                    'state': card['facts']['m30']['regime'], 'actions': model['actions'],
                    'run_source': model['source'], 'run_sha256': run['source_hashes'][model['source']]}] if model else [],
                  LEGACY_DIFF.get(key),
                  ('SEEN_DEVELOPMENT_SAMPLE', 'SIMULATED_POSITION_PREMISE') if model else ('POLICY_ONLY_NO_MARKET',),
                  sources, contract=card.get('contract'), frequency='30m' if model else None,
                  side=card.get('position', {}).get('side'), cutoff=card.get('at'),
                  related=[{'id': 'oct-2026/C01', 'relation': 'SAME_LEGACY_LABEL_DIFFERENT_CASE'}] if key == 'C01' else ())


def training(archive, approvals):
    path = f'{LEARNED}/report.json'
    report = archive.load(path)
    model = archive.load(f'{LEARNED}/model.json')
    if (report['original_blind_scoring'] or len(report['cases']) != 27
            or report['model_sha256'] != model['model_sha256'] or report['training_sha256'] != model['training_sha256']):
        raise ValueError('CASEBOOK_TRAINING_IDENTITY')
    added = {'A12a': 'early-blind/FEB10', 'A12b': 'early-blind/FEB12',
             'A12c': 'early-blind/FEB13', 'MAR02': 'mar-2026/JM2605'}
    training_cutoffs = set()
    for key, chart in report['cases'].items():
        label = chart['training_label']
        facts = label['factors']
        cross = facts['cross']
        scope = cross['scope']
        match = cross['contract'], scope['frequency'], scope['side'], datetime.fromisoformat(cross['bar_end'])
        if match in training_cutoffs:
            raise ValueError(f'CASEBOOK_DUPLICATED_TRAINING_CHART {key}')
        training_cutoffs.add(match)
        approval = re.sub(r'(?<=\d)[abc]$', '', key.split(':')[0])
        related = []
        if f'approval/{approval}' in approvals:
            related.append({'id': f'approval/{approval}', 'relation': 'APPROVAL_FOR_TRAINING_CHART'})
        if key in added:
            related.append({'id': added[key], 'relation': 'REUSES_ARCHIVED_MARKET_CHART'})
        if key == 'A9':
            related.append({'id': 'approval/A15', 'relation': 'SUPPLEMENTAL_VOLUME_SCENARIO_SAME_CHART'})
        yield row(f'training/{key}', 'training', key, facts,
                  {'mode': 'TRAINING_LABEL', 'near_zero': label['near_zero'], 'actions': label['actions'],
                   'review_identity': label['review_identity']},
                  chart['runs'], {mode: {'geometry': values['geometry'],
                                          'actions': [d['score'] for d in values['decisions']]}
                                  for mode, values in chart['runs'].items()},
                  ('TRAINING_OR_LEAVE_ONE_CHART_OUT', 'MODEL_FIT_AFTER_LABELS'),
                  [f'{path}#/cases/{key}', f'{LEARNED}/model.json'],
                  contract=match[0], frequency=match[1], side=match[2], cutoff=cross['bar_end'], related=related)


def early_blind(archive, decisions):
    for key, directory, name, replay_key in (
        ('FEB10', 'output/subing-original-blind-v1', 'case-01', 'FEB10_FIFTH_01'),
        ('FEB12', 'output/subing-original-batch6/blind', 'case-01', 'FEB12_SIXTH_01'),
        ('FEB13', 'output/subing-original-batch6/blind', 'case-02', 'A6_FEB13_SIXTH_02'),
    ):
        item = decisions[replay_key]
        seal_path, case_path = f'{directory}/{name}-owner-seal.json', f'{directory}/{name}.json'
        seal = archive.load(seal_path, item['owner_seal_sha256'])
        case = archive.load(case_path, seal['case_sha256'])
        forecast, lock_path = None, f'{directory}/model-locks/{name}.json'
        sources = [case_path, seal_path]
        if expected := seal.get('model_lock_sha256'):
            lock = archive.load(lock_path, expected)
            if (lock['case_sha256'] != seal['case_sha256']
                    or datetime.fromisoformat(lock['locked_at']) >= datetime.fromisoformat(seal['recorded_at'])):
                raise ValueError('CASEBOOK_EARLY_BLIND_CLOCK')
            forecast = {key: value['decision'] for key, value in lock['forecast'].items()}
            sources.append(lock_path)
        model = [{'mode': 'ORIGINAL_PREANSWER', 'locked_at': lock['locked_at'], 'result': forecast}] if forecast else []
        model.append({'mode': POST_ANSWER, 'result': item['forecasts']})
        reasons = ('PREANSWER_MODEL_ABSTAINED',) if forecast else ('NO_PREANSWER_MODEL',)
        yield row(f'early-blind/{key}', 'early-blind', f'JM2605 旧盲呈现 {key}',
                  {'question': case_path, 'final_bar': case['context'][-1], 'equal_volume_is_counterfactual': True},
                  seal, model, '原模型在实量和等量皆弃权。' if forecast else '原题无答前模型，答后严格复算弃权。',
                  reasons, sources, contract='JM2605', frequency='15m', side='LONG', cutoff=case['cutoff'])


def holding(archive, calibration, regression):
    directory = 'output/subing-original-batch6/holding'
    question_path = f'{directory}/questions.md'
    questions = archive.raw(question_path).decode()
    for key in ('H1', 'H2', 'H3', 'B1'):
        model = regression[key]
        sources = [f'{REVIEW}/holding-v4.json#/prior_archived_cases/{key}']
        models = [{'mode': POST_ANSWER, 'result': model}]
        reasons = ['GIVEN_POSITION', POST_ANSWER]
        related = ()
        if key == 'B1':
            directory_b1 = 'output/subing-original-jm-30m-previous-low/final'
            lock_path, owner_path = (f'{directory_b1}/{name}.json' for name in ('question-lock', 'owner-answer'))
            lock = archive.load(lock_path, model['question_lock'])
            owner = archive.load(owner_path, model['owner_answer'])
            image = f'{directory_b1}/question.png'
            archive.raw(image, owner['image_sha256'])
            if (owner['lock_sha256'] != model['question_lock']
                    or datetime.fromisoformat(lock['locked_at']) >= datetime.fromisoformat(owner['recorded_at'])):
                raise ValueError('CASEBOOK_B1_CLOCK')
            context = lock['question']
            models.insert(0, {'mode': 'ORIGINAL_PREANSWER', 'locked_at': lock['locked_at'],
                              'result': lock['model_decision']})
            reasons.append('PREANSWER_MODEL_ABSTAINED')
            difference = '答前弃权。答后按给定仓位提出减 1 手，成交才剩 3 手。'
            sources.extend([lock_path, owner_path, image])
            related = [{'id': 'approval/B2', 'relation': 'FOLLOWUP_GIVEN_POSITION'},
                       {'id': 'approval/B3', 'relation': 'FOLLOWUP_GIVEN_POSITION'}]
        else:
            snippet = questions.split(f'## {key} · ', 1)[1].split('\n## ', 1)[0]
            scope = calibration.split(f'持仓校准 {key}', 1)[1]
            match = re.search(r'（JM2605.*?）。(.*?)北京时间登记.*?\n\n> ([^\n]+)', scope, re.S)
            if match is None:
                raise ValueError(f'CASEBOOK_HOLDING_TRANSCRIPT {key}')
            image = f'{directory}/{key}.png'
            archive.raw(image, model['image_sha256'])
            owner = {'response': match[2], 'recorded_at': f'{match[1].strip()} 北京时间', 'clock_precision': 'MINUTE'}
            context = {'question': snippet.strip(), 'position_mode': 'GIVEN_POSITION'}
            reasons.append('NO_PREANSWER_MODEL')
            difference = '答后给定仓位回归与人工截点动作一致。'
            sources.extend([question_path, image, CALIBRATION])
        yield row(f'given/{key}', 'holding', f'焦煤持仓题 {key}', context, owner, models, difference, reasons, sources,
                  contract='JM2605', frequency='30m' if key == 'B1' else '15m', side='LONG', cutoff=model['cutoff'],
                  related=related)


def march(archive):
    root = archive.root / MARCH
    case, _, _, minutes, _, hashes = march_replay._read_tape(root)
    prior = march_replay.old_replay
    identity = {name: hashes[name] for name in
                ('case_sha256', 'entry_owner_sha256', 'entry_model_sha256', 'protocol_sha256')}
    old, _, public, handover, _, receipt, report = prior.read_holding(root, identity)
    result_path = f'{REVIEW}/02/replay/jm-replay-v4.json'
    replay = archive.load(result_path)
    if replay['source_sha256'] != hashes or replay['execution_minutes'] != len(minutes):
        raise ValueError('CASEBOOK_MARCH_REPLAY_BINDING')
    case_id = '2026-03-02'
    case_path = f'{MARCH}/case-{case_id}.json'
    answer_path = f'{MARCH}/case-{case_id}-owner-seal.json'
    entry_owner = archive.load(answer_path, identity['entry_owner_sha256'])
    archive.raw(case_path, identity['case_sha256'])
    commitment_path = f'{MARCH}/case-{case_id}-model.sha256.json'
    commitment = archive.load(commitment_path, entry_owner['model_commitment_sha256'])
    entry_locks = {scenario: f'{MARCH}/model-locks/case-{case_id}-{scenario}.json'
                   for scenario in ('actual_volume', 'equal_volume')}
    entry_models = {scenario: archive.load(path, commitment['lock_sha256'][scenario])
                    for scenario, path in entry_locks.items()}
    base = f'{MARCH}/holding/{case_id}'
    day = f'{base}/chart-review-through-1500'
    sources = [case_path, answer_path, commitment_path, *entry_locks.values(), f'{base}/open.json', f'{day}/public.json',
               f'{day}/owner-annotation.json', f'{day}/owner-handover.json', f'{day}/closeout/receipt.json',
               f'{day}/closeout/report.json', result_path]
    archive.raw(f'{base}/open.json', hashes['opening_sha256'])
    archive.raw(f'{day}/closeout/receipt.json', hashes['closeout_receipt_sha256'])
    archive.raw(f'{day}/closeout/report.json', 'bcf38864b12f1f37a9a3dfd45df90f9289b7d34b21dbd5bb45ddbb1db1a2f979')
    steps = []
    for i in range(1, 4):
        path = f'{base}/step-{i:04d}.json'
        step = archive.load(path, hashes[f'15m_step_{i}_sha256'])
        sources.append(path)
        snapshot = dict(cutoff=step['cutoff'], market=step['contexts']['15m'][-1],
                        locked_at=step['locked_at'], model=step['forecast'], source=path)
        if i == 3:
            reference = dict(snapshot, mode='REFERENCE_ONLY_NOT_INDIVIDUALLY_ANSWERED',
                             later_answer_source=f'{day}/owner-annotation.json')
            continue
        answer_path = f'{base}/answer-{i:04d}.json'
        answer_hash = archive.load(f'{base}/step-{i+1:04d}.json', hashes[f'15m_step_{i+1}_sha256'])['parent_sha256']
        answer = archive.load(answer_path, answer_hash)
        sources.append(answer_path)
        steps.append(dict(snapshot, human=answer))
    annotation_path = f'{day}/owner-annotation.json'
    annotation = archive.load(annotation_path, handover['owner_annotation_sha256'])
    end_day_lock = archive.load(f'{day}/model-lock.json', hashes['15m_review_model_sha256'])
    for i, name in enumerate(('next-30m', 'next-30m-0002', 'next-30m-0003'), 1):
        directory = f'{day}/{name}'
        question = archive.load(f'{directory}/public.json', hashes[f'30m_question_{i}_sha256'])
        locked = archive.load(f'{directory}/model-lock.json', hashes[f'30m_model_{i}_sha256'])
        expected = (archive.load(f'{day}/next-30m-000{i+1}/model-lock.json',
                                 hashes[f'30m_model_{i+1}_sha256'])['owner_answer_sha256']
                    if i < 3 else receipt['identity']['closing_owner_answer_sha256'])
        answer = archive.load(f'{directory}/owner-answer.json', expected)
        if answer['model_lock_sha256'] != hashes[f'30m_model_{i}_sha256'] or answer['cutoff'] != question['cutoff']:
            raise ValueError('CASEBOOK_MARCH_ANSWER_BINDING')
        sources.extend(f'{directory}/{name}.json' for name in ('public', 'model-lock', 'owner-answer'))
        steps.append(dict(cutoff=question['cutoff'], market=question['context'][-1], locked_at=locked['locked_at'],
                          model=locked['forecast'], human=answer))
    archive.raw(f'{day}/public.json', annotation['public_sha256'])
    archive.raw(f'{day}/owner-handover.json', old['source_sha256']['handover'])
    archive.raw(f'{day}/next-30m-0003/postcase-owner-ema21.json', old['source_sha256']['rule'])
    sources.extend([f'{day}/model-lock.json', f'{day}/next-30m-0003/postcase-owner-ema21.json'])
    return row('mar-2026/JM2605', 'chain', '3 月 2 日旧盲呈现及模拟成交链',
               {'entry': case['context'][-1], 'execution_minutes_verified': len(minutes),
                'day_review_cutoff': public['cutoff'], 'steps': steps,
                'preanswer_reference_only': [reference]},
               {'entry': entry_owner, 'day_review': annotation, 'handover': handover,
                'night': [step['human'] for step in steps[-3:]],
                'postcase_ema_only': f'{day}/next-30m-0003/postcase-owner-ema21.json'},
               {'frozen_entry': {scenario: {'locked_at': lock['locked_at'], 'decision': lock['decision']}
                                 for scenario, lock in entry_models.items()},
                'given_owner_15m_forecasts': end_day_lock['new_reference_only_predictions'],
                'given_owner_simulated_closeout': report,
                'post_answer_replay': {mode: {'run_id': replay[mode]['run_id'],
                                              'input_mode': replay[mode]['input_mode'],
                                              'actual_entry': replay[mode]['actual_entry']['status'],
                                              'fills': replay[mode]['simulated_fills'],
                                              'remaining_quantity': replay[mode]['remaining_quantity'],
                                              'net_equity_change': replay[mode]['net_equity_change'],
                                              'source': f'{result_path}#/{mode}'}
                                       for mode in ('strict', 'opt_in')}},
               '原冻结开仓弃权，持仓题依赖人工开仓。22:30 给定仓位的原模型仍弃权，人工全平。答后研究复算独立列示。',
               ('PREANSWER_MODEL_ABSTAINED', 'OWNER_SUPPLIED_OPEN_AND_HANDOVER', 'SIMULATED_FILLS',
                'DAY_REVIEW_INCLUDES_LATER_BARS', POST_ANSWER), sources,
               contract='JM2605', frequency='15m→30m', side='LONG', cutoff=case['cutoff'])


def october(archive):
    chart_path = f'{OCTOBER}/chart-facts.json'
    response_path = f'{OCTOBER}/owner-response-01.json'
    factors_path = f'{OCTOBER}/indicator_rows.json'
    chart = archive.load(chart_path)
    quote = archive.load(response_path)
    indicators = archive.load(factors_path)['15m']
    bar_path = f'{OCTOBER}/15m.json'
    archive.raw(bar_path, 'add75073629c273a6f43a328f51489eead2a8eba86d713654ad6e1433ccb9280')
    witness_path = 'output/subing-original-account/version3/witness.json'
    witness = archive.load(witness_path, '0fbaecc4dc0b848fcd773498094f99410d3e7cecff6064e2d8e9e0d21dd53afa')
    events = []
    for time in ('2026-02-03T21:45:00+08:00', '2026-02-04T09:15:00+08:00',
                 '2026-02-04T13:45:00+08:00', '2026-02-04T14:00:00+08:00'):
        index = next(i for i, bar in enumerate(indicators)
                     if datetime.fromisoformat(bar['bar_end']) == datetime.fromisoformat(time))
        events.append({'cutoff': time, 'bar': indicators[index], 'previous_low': indicators[index - 1]['low']})
    models = {name: {'status': witness[name]['status'], 'scope': witness[name]['scope'],
                     'decisions': witness[name]['decision_observations'], 'fills': witness[name]['result']['fills'],
                     'source': f'{witness_path}#/{name}'}
              for name in ('case', 'owner_confirmed_top')}
    exit_scope = '仍由 15m 管，13:45 是第一次'
    return row('oct-2026/C01', 'retrospective', '10 月 C01 旧图 D 的持仓段冲突',
               {'retrospective_chart': chart, 'completed_events': events},
               {'initial_retrospective_entry': quote,
                'later_13_45_first': {'response': exit_scope, 'source': f'{CALIBRATION}#DEC11-EXIT',
                                      'recorded_date': '2026-12-11'},
                'earlier_actions': None},
               models,
               '连续仓较早两根已经出现价格保护触发。人工认定下午 13:45 为首次有效收破，缺少较早减仓与全平答复，两个场景保留独立。',
               ('FULL_CHART_RETROSPECTIVE', 'MISSING_CONTEMPORARY_ORDERS_AND_FILLS',
                'CONTINUOUS_VS_GIVEN_POSITION_CONFLICT', 'NO_PREANSWER_MODEL'),
               [chart_path, bar_path, factors_path, response_path, CALIBRATION, witness_path],
               contract='JM2605', frequency='15m', side='LONG', cutoff=chart['points'][0]['bar_end_china'],
               related=[{'id': 'nov-2026/C01', 'relation': 'SAME_LEGACY_LABEL_DIFFERENT_CASE'}])


def build(root=ROOT):
    archive = Archive(root)
    calibration = archive.raw(CALIBRATION, PREFIX_SHA, prefix=PREFIX_END).decode()
    replay = archive.load(f'{REVIEW}/02/replay/entry-v6.json', concordance.CHART_REPLAYS['02/replay/entry-v6.json'])
    regression = archive.load(f'{REVIEW}/holding-v4.json', concordance.CHART_REPLAYS['holding-v4.json'])
    approvals = {item['id']: item for item in charts(archive)}
    cases = approvals | {item['id']: item for item in (
        *legacy(archive), *training(archive, approvals), *early_blind(archive, replay['earlier_opened_calibration']),
        *holding(archive, calibration, regression['prior_archived_cases']), march(archive), october(archive))}
    if Counter(c['group'] for c in cases.values()) != {
        'approval': 38, 'legacy': 8, 'training': 27, 'early-blind': 3, 'holding': 4, 'chain': 1, 'retrospective': 1,
    }:
        raise ValueError('CASEBOOK_COVERAGE')
    bind_approval_charts(archive, cases)
    for case in cases.values():
        for related in tuple(case['related']):
            if related['id'] not in cases:
                raise ValueError('CASEBOOK_RELATION_TARGET')
            backlink = {'id': case['id'], 'relation': 'REFERENCED_BY'}
            refs = cases[related['id']]['related']
            if not any(link['id'] == case['id'] for link in refs):
                refs.append(backlink)
    return {'identity': IDENTITY, 'scope': 'OPENED_ANSWERED_ARCHIVES_ONLY',
            'summary': dict(Counter(c['group'] for c in cases.values())),
            'independently_scoreable': 0, 'source_manifest': archive.sources, 'cases': cases}


def search(book, term):
    text = term.strip().casefold()
    cases = book['cases']
    exact = {key: value for key, value in cases.items() if key.casefold() == text}
    if exact:
        return exact
    matching_labels = {key: value for key, value in cases.items() if value['label'].casefold() == text}
    if matching_labels:
        return matching_labels
    return {key: value for key, value in cases.items()
            if text in json.dumps(value, ensure_ascii=False).casefold()}


def serialize(book):
    return (json.dumps(book, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n').encode()


def read_published(path, book):
    if path.read_bytes() != serialize(book):
        raise ValueError('CASEBOOK_PUBLISHED_DIFFERS_FROM_CHECKED_ARCHIVE')
    return book


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--query', help='Search this casebook by identifier, contract, date or text')
    options = parser.parse_args()
    target = OUTPUT / 'casebook.json'
    book = build()
    if options.query is not None:
        data = search(read_published(target, book), options.query)
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as stream:
        stream.write(serialize(book))
    print(target)


if __name__ == '__main__':
    main()

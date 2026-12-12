"""Recompute the opened Review 03 JM entry cases without adding general decision thresholds."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path

from guiyi_quant import subing_original_entry_v7 as entry
from guiyi_quant.subing_original_entry_v4 import NearZeroReview
from guiyi_quant.subing_original_entry_v5 import Ema21ShapeReview
from scripts.research import subing_original_review03 as questions
from scripts.research.subing_original_jm_entry_v5 import entry_options
from scripts.research.subing_original_review02_answers import read_answers as read_review02_answers
from scripts.research.subing_original_review03_answers import ANSWERS_SHA256, read_answers

RESEARCH = {'use_inner_support_assumption': True, 'use_ema_shape_assumption': True,
            'use_lower_volume_observe_assumption': True}
SCENARIOS = ('ACTUAL', 'EQUAL_PREVIOUS')


def _options(chart, source):
    context = chart['context']
    daily = chart['daily_context']
    cutoff = datetime.fromisoformat(chart['cutoff'])
    at = tuple(datetime.fromisoformat(row['bar_end']) for row in context)
    d_at = tuple(datetime.fromisoformat(row['bar_end']) for row in daily)
    if (len(context) != 28 or len(daily) != 3 or at[-1] != cutoff
            or any(value.utcoffset() is None for value in (*at, *d_at, cutoff))
            or any(a >= b for seq in (at, d_at) for a, b in zip(seq, seq[1:]))
            or d_at[-1] >= cutoff or daily[-1]['trading_day'] >= context[-1]['trading_day']):
        raise ValueError('REVIEW03_ENTRY_PREFIX_IDENTITY')
    options = entry_options(context, daily, source)
    o = options['observation']
    bars = tuple(entry.ChartBar(
        stamp, stamp, at[index - 1] if index else None, Decimal(row['low']), Decimal(row['close']),
        Decimal(str(row['ema'])), Decimal(row['volume']),
    ) for index, (row, stamp) in enumerate(zip(context, at, strict=True)))
    options['chart_prefix'] = entry.ChartPrefix(o.contract, o.frequency, o.source_identity, o.previous_source_identity, bars,
                                                (o.previous_dif, o.previous_dea, o.dif, o.dea), options['daily_context'])
    return options


def _bound_review(options, recorded_at, code, assessment, question_sha):
    prefix = options['chart_prefix']
    o = options['observation']
    expected = entry.APPROVED_EARLY_APPROACH if assessment == 'EARLY_EMA_APPROACH' else entry.APPROVED_97_VOLUME
    if ANSWERS_SHA256 != entry.REVIEW_APPROVAL_SHA256 or (question_sha, entry.chart_prefix_sha256(prefix)) != expected:
        raise ValueError('REVIEW03_ENTRY_APPROVED_CHART_FINGERPRINT')
    return entry.RetrospectiveChartReview(o.contract, o.bar_end, recorded_at, f'{ANSWERS_SHA256}:{code}',
                                          *expected, assessment)


def _near(options, chart, recorded_at, code, classification):
    o = options['observation']
    return NearZeroReview(o.contract, o.bar_end, recorded_at, f'{ANSWERS_SHA256}:{code}',
                          Decimal(str(chart['cross_height'])), classification, 'POST_HOC')


def _run(options, scenarios, *, supplied=None):
    modes = {'strict_market_only': {}, 'opt_in_market_research': RESEARCH}
    if supplied:
        modes['given_retrospective_chart_review'] = RESEARCH | supplied
    results = {}
    for mode, flags in modes.items():
        results[mode] = {}
        for scenario in scenarios:
            decision = entry.evaluate_jm_15m_long_v7(**options, **flags, volume_scenario=scenario)
            if decision.intent is not None and (mode == 'given_retrospective_chart_review' or scenario != 'ACTUAL'):
                raise ValueError('REVIEW03_ENTRY_NO_INTENT_CONTRACT')
            results[mode][scenario] = asdict(decision)
    return results


def _february(locked, recorded_at, approved):
    cases = {}
    for key in ('A12a', 'A12b', 'A12c'):
        chart = locked['charts'][key]
        options = _options(chart, {'15m.json': chart['question_sha256'], '1d.json': questions.LOCK_SHA})
        o = options['observation']
        supplied = {'near_zero': _near(options, chart, recorded_at, 'A12', 'NEAR')}
        if key == 'A12a':
            supplied['chart_review'] = _bound_review(options, recorded_at, 'A12', 'EARLY_EMA_APPROACH', chart['question_sha256'])
        else:
            shape = 'STANDING_ABOVE_RISING' if key == 'A12b' else 'JUST_RECLAIMED'
            supplied['ema_shape'] = Ema21ShapeReview(o.contract, o.bar_end, recorded_at, f'{ANSWERS_SHA256}:A12',
                                                     o.source_identity, o.previous_source_identity, shape, 'POST_HOC')
        forecasts = _run(options, SCENARIOS, supplied=supplied)
        facts = forecasts['strict_market_only']['ACTUAL']['evidence']
        if facts['cross_height'] != Decimal(str(chart['cross_height'])) or facts['completed_shape'] is None:
            raise ValueError('REVIEW03_ENTRY_A12_SHAPE_MISMATCH')
        cases[key] = {'cutoff': o.bar_end, 'scope': 'ORIGINAL_CHART_ONLY', 'approved_review': approved['A12']['response'],
                      'historical_answer': chart['original_answer'], 'source_question_sha256': chart['question_sha256'],
                      'original_owner_seal_sha256': chart['owner_seal_sha256'], 'forecasts': forecasts}
    return cases


def _negative_crosses(locked, recorded_at, approved):
    cases = {}
    for key, classification in (('A13a', 'NEAR'), ('A13b', 'FAR'), ('A14', 'FAR')):
        chart = locked['charts'][key]
        question = key.rstrip('ab')
        options = _options(chart, locked['archive'])
        supplied = {'near_zero': _near(options, chart, recorded_at, question, classification)}
        forecasts = _run(options, ('ACTUAL',), supplied=supplied)
        evidence = {mode: {field: entries['ACTUAL']['evidence'][field] for field in (
            'cross_height', 'cross_distance', 'near_zero', 'near_zero_basis', 'near_zero_review',
        )} for mode, entries in forecasts.items()}
        if (evidence['strict_market_only']['cross_height'] != Decimal(str(chart['cross_height']))
                or any(evidence[mode]['near_zero'] != 'UNCONFIRMED' for mode in ('strict_market_only', 'opt_in_market_research'))
                or evidence['given_retrospective_chart_review']['near_zero'] != classification):
            raise ValueError('REVIEW03_ENTRY_POINT_CLASSIFICATION_DRIFT')
        cases[key] = {'cutoff': chart['cutoff'], 'scope': 'INTERSECTION_ONLY',
                      'approved_review': approved[question]['response'], 'evidence': evidence}
    return cases


def _volume(locked, recorded_at, approved):
    review02 = read_review02_answers()
    name = 'output/subing-original-owner-review/02/a/question-lock.json'
    old_sha = review02['source_sha256'][name]
    old_lock = questions.checked(questions.prior.archive.ROOT / name, old_sha)
    chart = old_lock['facts']['A9']
    options = _options(chart, old_lock['source_sha256'])
    o = options['observation']
    quantity = (o.previous_volume * Decimal('.97')).to_integral_value(rounding=ROUND_HALF_UP)
    proof = locked['A15']
    if (proof['scenario'] != 'COUNTERFACTUAL_ONLY' or datetime.fromisoformat(proof['cutoff']) != o.bar_end
            or tuple(Decimal(proof[name]) for name in ('actual', 'previous', 'hypothetical'))
            != (o.volume, o.previous_volume, quantity)):
        raise ValueError('REVIEW03_ENTRY_A15_VOLUME_IDENTITY')
    review = _bound_review(options, recorded_at, 'A15', 'VOLUME_97_INSUFFICIENT', old_sha)
    forecasts = _run(options, (entry.NINETY_SEVEN,), supplied={'chart_review': review})
    return {'cutoff': o.bar_end, 'scope': 'ORIGINAL_CHART_COUNTERFACTUAL_ONLY', 'actual_volume': o.volume,
            'previous_volume': o.previous_volume, 'hypothetical_volume': quantity, 'original_chart_lock_sha256': old_sha,
            'approved_review': approved['A15']['response'], 'forecasts': forecasts}


def replay() -> dict:
    approval = read_answers()
    approved = approval['answers']
    at = datetime.fromisoformat(approval['recorded_at'])
    locked = questions.checked(questions.OUTPUT / 'question-lock.json', questions.LOCK_SHA)
    cases = {**_february(locked, at, approved), **_negative_crosses(locked, at, approved),
             'A15': _volume(locked, at, approved)}
    body = {'policy': entry.POLICY, 'mode': 'POST_ANSWER_ENTRY_REVIEW_03', 'original_blind_scoring': False,
            'owner_review_sha256': ANSWERS_SHA256, 'question_lock_sha256': questions.LOCK_SHA,
            'code_sha256': {path.name: questions.prior.archive.digest(path) for path in (Path(__file__), Path(entry.__file__))},
            'cases': cases}
    return json.loads(json.dumps(body, ensure_ascii=False, allow_nan=False, default=str))

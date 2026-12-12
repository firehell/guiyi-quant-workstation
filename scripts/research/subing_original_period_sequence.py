"""Run Original period-role evidence over the already-open JM2605 training replay."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitObligation, ExitState
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import JM_SCOPE, POLICY, SequenceFact, evaluate_period_sequence
from scripts.research import subing_original_clock_check as clock
from scripts.research import subing_original_evidence as evidence
from scripts.research import subing_original_period_review as previous
from scripts.research import subing_original_training_chain as training

ROOT = training.archive.ROOT
OUTPUT = ROOT / 'output/subing-original-discipline-10/period'
PRODUCT, CONTRACT = 'jm', 'JM2605'
FREQUENCIES = ('15m', '30m', '60m', '1d')
TICK = timedelta(microseconds=1)
OCTOBER = ROOT / 'output/subing-phase1-20261021/jm-chart-01'
ORIGINAL_SOURCES = {
    'c001_r02': '方向、交点、量能分属不同环节。纯碱举例不限于单一周期合同。',
    'c002_r01': '先确定所看周期，再看本周期均线之上或之下，MACD 另用于择时。',
    'c003_r01': '先明确可承受亏损和止损依据，由风险决定规模。',
    'c003_r03': '明确举例 5m 多与 15m 空而不做。更大周期的一致要求和优先级待证。',
    'c005_r05': '纯碱已盈利空仓教学情境才逐级复核，原图缺真实开仓回报和正式交接时点。',
    'c012_r03': '进场周期与初始保护尺度一致。',
    'c012_r05': '本系统的背离处理原仓，反向开仓另需独立依据。',
    'c016_r02': '豆粕例周线先给空头背景、日线只看均线侧、小周期择时，不强求各周期同步交叉。',
    'c016_r04': '大周期远离均线时另到小周期寻找短线共振，具体距离与例外边界待证。',
    'c016_r05': '放大持有周期不得取消原小周期已触发的减仓。',
}
OWNER_QUESTIONS = {
    '18': ('主要看日线', 'O5 首仓以日线为主要方向参考。',
           '756bd68f6c8fbbf7d2ed1c6db304e8cb77c0d5f287ac6f04c0c7a13b956698f0'),
    '19': ('上一交易日已收盘的日线位置', 'O5 使用上一交易日的完成日线。',
           'e6427ceca8ab263bd0ec698b773afe2b866d11e3a69f72c2f24ec723a27141bf'),
    '24': ('没有加仓', 'O6 首版不加回、不反手，整笔仓位保留实际退出回报约束。',
           '4c3ec82e793399875e2c9042b584c266330ad84243d86d0cc97f76afbe590d30'),
}


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _source_notes():
    course = evidence.course_index()
    notes = {}
    for key, meaning in ORIGINAL_SOURCES.items():
        scope = course[key]
        path = Path(scope['card'])
        notes[key] = {'path': str(path), 'sha256': _digest(path), 'excerpt_ids': scope['evidence'],
                      'reading': meaning, 'original_audio_verified': scope['audio_verified']}
    for number, (quote, meaning, expected) in OWNER_QUESTIONS.items():
        path = OCTOBER / f'owner-response-{number}.json'
        raw = path.read_bytes()
        data = json.loads(raw)
        if sha256(raw).hexdigest() != expected or quote not in data['owner_quote_verbatim']:
            raise ValueError(f'PERIOD_SEQUENCE_INTERVIEW_SCOPE {number}')
        notes[f'O5-{number}' if number != '24' else 'O6-24'] = {
            'path': str(path.relative_to(ROOT)), 'sha256': expected,
            'quote': data['owner_quote_verbatim'], 'reading': meaning,
        }
    receipt = evidence._first(ROOT)
    for key in ('A5', 'A6', 'B7', 'T3', 'T4'):
        notes[key] = {
            'path': 'output/subing-original-owner-review/owner-review-01.json',
            'sha256': evidence.FIRST, 'recorded_at': receipt['recorded_at'], 'mode': receipt['mode'],
            'quote': receipt['answers'][key]['response'],
        }
    return notes


def _read_inputs():
    _, rows, since, through, hashes, records, days = clock.data('training')
    _, report = clock.training_report()
    market_minutes = tuple(training.blind.recorded_minute(record) for record in records)
    _, valid_days, sessions = training._scope(rows, since, through, days)
    clock.frames(rows, since, records, days)
    if (since.isoformat(), through.isoformat(), len(valid_days)) != ('2025-12-05', '2026-02-05', 43):
        raise ValueError('PERIOD_SEQUENCE_SCOPE')
    periods = defaultdict(dict)
    warm = {}
    for frequency in FREQUENCIES:
        for prior, current in zip(rows[frequency], rows[frequency][1:]):
            if date.fromisoformat(current['trading_day']) < since:
                warm[frequency] = current
            else:
                periods[training.end(current)][frequency] = (prior, current)
    intraday = {at: {f: pair for f, pair in values.items() if f != '1d'} for at, values in periods.items()}
    counts = Counter(f for f, _ in training._validate_overlapping_bars(intraday, market_minutes, sessions))
    if len(warm) != len(FREQUENCIES) or counts != {'15m': 981, '30m': 512, '60m': 299}:
        raise ValueError('PERIOD_SEQUENCE_PERIOD_COVERAGE')
    return periods, warm, tuple(sorted(valid_days)), hashes, report, counts


def _fact(period, row, sources, side, role, *, source_ref=None):
    end = training.end(row)
    source_ref = source_ref or f'{sources[f"{period}.json"]}:{period}:{end.isoformat()}'
    fact = PeriodFact(PRODUCT, CONTRACT, period, end, end+TICK, source_ref, side, role)
    return SequenceFact(fact, date.fromisoformat(row['trading_day']))


def _ema(period, row, sources):
    close, ema = Decimal(str(row['close'])), Decimal(str(row['ema']))
    side = 'LONG' if close > ema else 'SHORT' if close < ema else None
    return _fact(period, row, sources, side, 'EMA_SIDE')


def _cross(period, prior, row, sources):
    a, b, c, d = (Decimal(str(item[key])) for item in (prior, row) for key in ('dif', 'dea'))
    result = cross_point((a, b), c, d)
    if result.cross in ('GOLDEN', 'DEATH'):
        return _fact(period, row, sources, 'LONG' if result.cross == 'GOLDEN' else 'SHORT', 'MACD_CROSS')
    return None


def _fill(state, row, now):
    if row['contract'] != CONTRACT or row['side'] != 'LONG' or row['quantity'] <= 0:
        raise ValueError('PERIOD_SEQUENCE_FILLED_SCOPE')
    quantity = row['quantity']
    if row['action'] == 'OPEN':
        if state.quantity:
            raise ValueError('PERIOD_SEQUENCE_FILLED_OPEN_OVERLAP')
        period = HoldingPeriod('15m', '15m', now)
        return replace(state, quantity=quantity, period=period,
                       exit_state=ExitState(row['decision_id'], PRODUCT, CONTRACT, 'LONG', '15m', now))
    pending = state.exit_state.pending if state.exit_state else None
    if (pending is None or row['decision_id'] != pending.intent_id or now <= pending.confirmed_at
            or not 0 < quantity <= min(pending.remaining, state.quantity)
            or row['action'] != pending.action):
        raise ValueError('PERIOD_SEQUENCE_EXIT_WITHOUT_CONFIRMED_OBLIGATION')
    left = state.quantity - quantity
    if not left:
        return replace(state, quantity=0, period=None, exit_state=None)
    remaining = pending.remaining - quantity
    return replace(state, quantity=left, exit_state=replace(
        state.exit_state, pending=replace(pending, remaining=remaining) if remaining else None,
    ))


def _obligation(state, row, as_of):
    if state.exit_state is None or state.quantity != row['quantity']:
        raise ValueError('PERIOD_SEQUENCE_EXIT_STATE')
    body = row['exit']
    result = ExitObligation(**(body | {'confirmed_at': datetime.fromisoformat(body['confirmed_at']),
                                      'reasons': tuple(body['reasons']), 'evidence_ids': tuple(body['evidence_ids'])}))
    if (result.confirmed_at != as_of or result.contract != CONTRACT
            or result.position_id != state.exit_state.position_id or row['frequency'] != state.period.active_frequency):
        raise ValueError('PERIOD_SEQUENCE_EXIT_CLOCK')
    return replace(state, exit_state=replace(state.exit_state, pending=result))


def _handover(state, row, as_of):
    proof = row['handover']['period']
    current = state.period
    new = HoldingPeriod(proof['entry_frequency'], proof['active_frequency'],
                        datetime.fromisoformat(proof['active_since']), proof['handover_evidence_id'])
    if (current is None or state.exit_state.pending is not None or
            (current.entry_frequency, current.active_frequency, new.active_frequency) != ('15m', '15m', '30m')
            or new.active_since != as_of or not new.handover_evidence_id or row['quantity'] != state.quantity):
        raise ValueError('PERIOD_SEQUENCE_HANDOVER_CLOCK')
    return replace(state, period=new, exit_state=replace(state.exit_state, basis_frequency=new.active_frequency,
                                                        basis_since=new.active_since))


def _trace(periods, warm, days, sources, report):
    prior_days = dict(zip(days[1:], days[:-1], strict=True))
    candidates = {datetime.fromisoformat(row['bar_end']): row for row in report['candidates']}
    management = {datetime.fromisoformat(row['bar_end']): row for row in report['holding_trace']}
    fills = iter(report['fills'])
    next_fill = next(fills, None)
    recent = {period: _ema(period, row, sources) for period, row in warm.items()}
    state = DecisionState(PRODUCT, CONTRACT)
    for at, by_period in sorted(periods.items()):
        as_of = at+TICK
        while next_fill is not None and (fill_clock := datetime.fromisoformat(next_fill['fill_at'])) <= at:
            state = _fill(state, next_fill, fill_clock)
            next_fill = next(fills, None)
        dates = {date.fromisoformat(row['trading_day']) for _, row in by_period.values()}
        day, = dates
        actual = tuple(_ema(f, row, sources) for f, (_, row) in by_period.items())
        crosses = tuple(value for f, (p, r) in by_period.items() if (value := _cross(f, p, r, sources)) is not None)
        candidate, managing = candidates.pop(at, None), management.pop(at, None)
        model = candidate['signal'] if candidate else None
        inputs = (*recent.values(), *actual, *crosses)
        if model is not None:
            if (model['counterfactual'] or not any(
                    c.fact.frequency == '15m' and c.fact.side == 'LONG' for c in crosses)):
                raise ValueError('PERIOD_SEQUENCE_ENTRY_ARCHIVE_SCOPE')
            if model['status'] == 'OPEN':
                inputs += (_fact('15m', by_period['15m'][1], sources, 'LONG', 'INDEPENDENT_ENTRY',
                                 source_ref=f'{report["model_sha256"]}:training:{at.isoformat()}'),)
        if managing is not None:
            if managing['quantity'] != state.quantity or managing['frequency'] != state.period.active_frequency:
                raise ValueError('PERIOD_SEQUENCE_MANAGEMENT_POSITION')
            if managing['status'] == 'EXIT_INTENT':
                state = _obligation(state, managing, as_of)
                period = managing['frequency']
                inputs += (_fact(period, by_period[period][1], sources, state.exit_state.side, 'EXIT_ONLY',
                                 source_ref=state.exit_state.pending.intent_id),)
        expected = tuple((at, frequency, recent[frequency].fact.bar_end)
                         for frequency in ('30m', '60m'))
        result = evaluate_period_sequence(state, inputs, as_of=as_of, trading_day=day,
                                          prior_trading_day=prior_days.get(day), scope=JM_SCOPE,
                                          prior_endpoints=expected)
        before_handover = state.exit_state
        handover = managing is not None and managing['status'] == 'HANDOVER'
        if handover:
            state = _handover(state, managing, as_of)
        if crosses or managing is not None:
            yield {'endpoint': at, 'historical_as_of': as_of, 'trading_day': day, 'quantity': state.quantity,
                   'position_id': before_handover.position_id if before_handover else None,
                   'existing_exit_id': (before_handover.pending.intent_id
                                        if before_handover and before_handover.pending else None),
                   'report_model': model, 'report_management': managing, 'period_after_recorded_handover': (
                       asdict(state.period) if handover else None), 'review': asdict(result)}
        recent.update({f.fact.frequency: f for f in actual})
        state = replace(state, as_of=as_of)
    if next_fill is not None or candidates or management or state.quantity != report['remaining_quantity']:
        raise ValueError('PERIOD_SEQUENCE_ARCHIVE_CONTINUITY')


def replay():
    notes = _source_notes()
    periods, warm, days, hashes, report, counts = _read_inputs()
    trace = tuple(_trace(periods, warm, days, hashes, report))
    return {
        'policy': POLICY, 'scope': 'ALREADY_OPEN_JM2605_TRAINING_ONLY',
        'since': days[0], 'through': days[-1], 'trading_days': len(days),
        'clock': 'HISTORICAL_COMPLETED_ENDPOINT_PLUS_ONE_MICROSECOND_PROXY',
        'source_sha256': {**hashes, 'account_report': previous.REPORT_SHA, 'account_tape': previous.TAPE_SHA},
        'code_sha256': {
            str(p.relative_to(ROOT)): _digest(p) for p in (
                Path(evaluate_period_sequence.__code__.co_filename), Path(__file__),
            )
        },
        'rule_sources': notes, 'endpoint_groups': len(periods),
        'role_sequence': (
            {'phase': 'SELECT_DIRECTION_BASIS', 'source_ids': ('c002_r01', 'c016_r02', 'O5-18', 'O5-19')},
            {'phase': 'CHECK_SIGNAL_PERIOD_POSITION_AND_MACD', 'source_ids': ('c001_r02', 'c002_r01')},
            {'phase': 'ASSESS_VOLUME_AS_STRENGTH_SEPARATELY', 'source_ids': ('c001_r02',)},
            {'phase': 'RISK_MUST_BE_EVIDENCED_BEFORE_EXECUTION', 'source_ids': ('c003_r01',)},
            {'phase': 'PROTECT_OWNED_POSITION_ON_ACTIVE_BASIS_UNTIL_FILL',
             'source_ids': ('c012_r03', 'c016_r05', 'B7', 'T3', 'T4')},
            {'phase': 'REVERSE_REQUIRES_A_NEW_INDEPENDENT_ENTRY', 'source_ids': ('c012_r05', 'O6-24')},
        ),
        'covered_bars': dict(counts) | {'1d': len(days)},
        'raw_cross_counts': Counter(f'{cross["frequency"]}:{cross["side"]}'
                                   for row in trace for cross in row['review']['crosses']),
        'reviewed_candidate_counts': Counter(row['report_model']['status'] for row in trace if row['report_model']),
        'conflict_group_counts': Counter(tag for row in trace for tag in row['review']['conflicts']),
        'prior_oppositions_by_period_pair': Counter(
            f'{check["signal"]["frequency"]}/{check["signal"]["side"]}->{check["frequency"]}'
            for row in trace for check in row['review']['comparisons'] if check['relation'] == 'OPPOSES'
        ),
        'existing_training_fills_by_action': Counter(fill['action'] for fill in report['fills']),
        'existing_training_handover_count': sum(row['period_after_recorded_handover'] is not None for row in trace),
        'entry_review_counts': Counter(row['review']['entry']['status'] for row in trace),
        'management_counts': Counter(row['review']['management'] for row in trace),
        'lower_warning_count': sum(len(row['review']['lower_period_warnings']) for row in trace),
        'known_gaps': ('GENERAL_15M_30M_60M_DAILY_INDEPENDENT_SIGNAL_PRIORITY',
                       'REVIEWED_SHORT_TERM_EXCEPTION_AND_STANDING_PROOF',
                       'INDEPENDENT_30M_60M_AND_DAILY_ENTRY_ELIGIBILITY',
                       'SIMULTANEOUS_OPPOSITE_INDEPENDENT_ACTION_EXAMPLES'),
        'case_scope': ('EMA_SIDE_IS_PRICE_POSITION_ONLY', 'MACD_CROSS_IS_ALERT_ONLY',
                       'FROZEN_TRAINING_MODEL_OPEN_IS_REVIEW_CANDIDATE_ONLY',
                       'EXISTING_TRAINING_SIMULATED_POSITIONS_AND_EXIT_OBLIGATIONS_RETAIN_OWN_IDENTITY'),
        'trace': trace,
    }


def main():
    result = replay()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with (OUTPUT / 'report-v2.json').open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False, default=str)
        stream.write('\n')


if __name__ == '__main__':
    main()

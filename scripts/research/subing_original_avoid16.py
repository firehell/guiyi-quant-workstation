"""Measure the opening-chase facts on the already opened JM2605 training tape."""
from collections import Counter
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
import gzip
from hashlib import sha256
import json

from guiyi_quant import subing_original_avoid16 as rule
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_avoid16_inputs as inputs
from scripts.research.subing_original_batch6 import encoded, publish

TURNOVER = '68ae5731ab201129cb05c1eb1cd462d3c153771125b396291c580640c5b92d05'
REPORT = inputs.OUT / 'report-v2.json'


def replay():
    by_session = _scan(False)
    by_day = _scan(True)
    def source_warnings(scan):
        return [{k: v for k, v in r.items() if k != 'status'} for r in scan['invalid']]

    if source_warnings(by_session) != source_warnings(by_day):
        # The offending minute must be identical even when preceding VWAP differs.
        raise ValueError('AVOID16_BAD_MINUTE_DRIFT')
    diff = []
    for own, whole in zip(by_session['comparisons'], by_day['comparisons'], strict=True):
        if (own['end'], own['applied']) != (whole['end'], whole['applied']):
            raise ValueError('AVOID16_EVENT_DRIFT')
        if own['status'] != whole['status']:
            diff.append(dict(end=own['end'], applied=own['applied'], session=own['status'], day=whole['status'],
                             session_hit=own['first_percent_hit'], day_hit=whole['first_percent_hit']))
    return dict(scope='DAY_OR_SESSION_AVERAGE_WITHIN_EACH_OPENING_WINDOW', by_session=by_session,
                by_day=by_day, differences=diff, signals_changed=False)


def _scan(carry):
    payload = gzip.decompress(inputs.PATH.read_bytes())
    if sha256(payload).hexdigest() != TURNOVER:
        raise ValueError('AVOID16_TURNOVER_DRIFT')
    _, _, _, _, _, tape, sessions = inputs.clock.data('training')
    _, original = inputs.clock.training_report()
    candidates = {datetime.fromisoformat(r['bar_end']): r['applied'] for r in original['candidates']}
    checks, warnings, crossings, comparison = [], [], [], []
    index = 0
    for daily, calendar in zip(json.loads(payload), sessions, strict=True):
        if ((daily['day'], daily['source'], len(daily['rows'])) !=
                (calendar['day'], calendar['source_sha256'], calendar['count'])):
            raise ValueError('AVOID16_CALENDAR_MISMATCH')
        rows = iter(daily['rows'])
        carry_state = None
        for session_number, session in enumerate(calendar['sessions']):
            start, end = (datetime.fromisoformat(session[k]) for k in ('start', 'end'))
            state = rule.Opening(start, 'JM2605')
            if carry and carry_state:
                # Carry prices only. Each session is a separate question, never a resumption decision.
                state = replace(state, turnover=carry_state.turnover, units=carry_state.units,
                                invalid_since=carry_state.invalid_since, multiplier=carry_state.multiplier,
                                trading_day=carry_state.trading_day, last_received=carry_state.last_received)
            first = None
            for n in range(1, (end - start) // rule.MINUTE + 1):
                at, raw = next(rows)
                minute, = journal._command(tape[index]).rows
                index += 1
                bar = minute.execution.bar
                if (bar.bar_end != datetime.fromisoformat(at) or bar.source_identity != daily['source'] + ':' + at
                        or str(bar.trading_day) != daily['day']):
                    raise ValueError('AVOID16_TURNOVER_ALIGNMENT')
                step = rule.check(state, minute, Decimal(raw) if raw is not None else None)
                state = step.state
                fact = dict(end=at, day=daily['day'], first_session=session_number == 0, minute=n,
                            close=str(bar.close), average=str(step.vwap) if step.vwap is not None else None,
                            gap_percent=str(step.gap_pct) if step.gap_pct is not None else None,
                            non_rising=step.non_rising, status=step.status)
                if not step.valid_turnover:
                    warnings.append(dict(**fact, low=str(bar.low), high=str(bar.high), turnover=raw,
                                         volume=str(bar.volume), multiplier=str(state.multiplier)))
                if n <= 15 and step.above_one_pct:
                    crossings.append(fact)
                    first = first or at
                if n == 15:
                    checks.append(dict(**fact, first_percent_hit=first))
                if bar.bar_end in candidates:
                    comparison.append(dict(**fact, first_percent_hit=first, applied=candidates.pop(bar.bar_end)))
            if state.last != end:
                raise ValueError('AVOID16_SESSION_COVERAGE')
            carry_state = state
        if next(rows, None) is not None:
            raise ValueError('AVOID16_UNCONSUMED_TURNOVER')
    if candidates or index != len(tape) or len(comparison) != len(original['candidates']):
        raise ValueError('AVOID16_INCOMPLETE')
    return dict(policy=rule.POLICY, archive_id=inputs.clock.inputs.old.INDEX, turnover=TURNOVER,
                sessions=len(checks), minutes=index, opening_windows=checks, first_15m_hits=crossings,
                impacts=Counter(r['status'] for r in comparison), invalid=warnings, comparisons=comparison,
                certified_weak_average=None, approved_stability=None, orders=[], additional_points=[])


if __name__ == '__main__':
    result = replay()
    data = encoded(result)
    if not REPORT.exists():
        publish(REPORT, data)
    if REPORT.read_bytes() != data:
        raise ValueError('AVOID16_REPORT_DRIFT')
    print(sha256(data).hexdigest(), result['by_session']['impacts'], result['by_day']['impacts'])

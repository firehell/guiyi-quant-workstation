"""Completed-bar evidence audit for the already answered A4/A9 and J1–J3 charts."""

from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from fractions import Fraction
from hashlib import file_digest, sha256
import json
from subprocess import PIPE, Popen, run

from app.market_data.aggregation import SessionWindow, bucket_window_for_bar, expected_intraday_ends
from guiyi_quant.subing_original_entry22 import UpperSlope22, screen_jm_long
from guiyi_quant.subing_original_period_review import PeriodFact
from scripts.research import subing_original_calibration18 as calibration
from scripts.research import subing_original_clock_check as clock
from scripts.research import subing_original_entry_study as study
from scripts.research import subing_original_jm_entry_v5 as review01
from scripts.research import subing_original_review03 as review03


TZ = calibration.TZ
DT = datetime.fromisoformat
PRODUCT, CONTRACT = 'jm', 'JM2605'
OPENED_J = {
    'J1': ('2026-01-26', '2026-01-26T06:30:00+00:00'),
    'J2': ('2026-03-10', '2026-03-10T06:45:00+00:00'),
    'J3': ('2026-03-17', '2026-03-17T01:45:00+00:00'),
}
OWNER07_SHA = 'f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071'
UPPERS = ('30m', '60m')
PRICE_VOLUME = ('open', 'high', 'low', 'close', 'volume')
INDICATORS = ('ema', 'dif', 'dea')


def _digest(path, expected):
    with path.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError(f'ENTRY24_SOURCE_DIGEST:{path.name}')


def _jq(path, program, *, compressed=False, **parameters):
    args = ['jq', '-nc', '--stream']
    for name, value in parameters.items():
        args.extend(('--argjson', name, json.dumps(value)))
    if not compressed:
        return [json.loads(line) for line in run((*args, program, str(path)), check=True, capture_output=True).stdout.splitlines()]
    with Popen(('gzip', '-cd', str(path)), stdout=PIPE) as process:
        raw = run((*args, program), stdin=process.stdout, check=True, capture_output=True).stdout
        if process.wait() != 0:
            raise ValueError('ENTRY24_ARCHIVE_DECOMPRESSION')
    return [json.loads(line) for line in raw.splitlines()]


def _j_charts():
    path = calibration.frozen.LOCK
    _digest(path, calibration.LOCK_SHA256)
    allowed = [at for _, at in OPENED_J.values()]
    selected, = _jq(path, '''reduce (inputs | select(length==2 and
        (.[0][1] as $k | $allowed | index($k)) != null and
        (.[0][0]=="visible" or (.[0][0]=="forecasts" and .[0][2]=="prefix_sha256")))) as $e
        ({}; setpath($e[0];$e[1]))''', allowed=allowed)
    result = {}
    for key, (day, end) in OPENED_J.items():
        chart = selected['visible'][end]
        digest = sha256(calibration.frozen.encoded(chart)).hexdigest()
        if (digest != selected['forecasts'][end]['prefix_sha256'] or chart['cutoff'] != end
                or chart['context'][-1]['trading_day'] != day):
            raise ValueError('ENTRY24_REVIEW07_CHART_DRIFT')
        result[key] = (chart, {'15m.json': digest, '1d.json': digest})
    return result


def _development():
    path = clock.inputs.PATH
    _digest(path, clock.SOURCE)
    selected = {day: end for key, (day, end) in OPENED_J.items() if key != 'J1'}
    lower = {day: (DT(end) - timedelta(hours=18)).isoformat() for day, end in selected.items()}
    indices = _jq(path, '''inputs | select(length==2) as $e
      | if ($e[0][0]=="days" and $e[0][2]=="day" and $selected[$e[1]]!=null) then $e[0][0:2]
        elif ($e[0][0]=="series" and ($e[0][1]=="15m" or $e[0][1]=="30m" or $e[0][1]=="60m") and $e[0][3]=="bar_end"
          and any($selected | keys[]; . as $day | $e[1] >= $lower[$day] and $e[1] <= $selected[$day])) then $e[0][0:3]
        else empty end''', compressed=True, selected=selected, lower=lower)
    index = {'/'.join(map(str, parts)): True for parts in indices}
    data, = _jq(path, '''reduce (inputs | select(length==2 and (.[0][0]=="days" or .[0][0]=="series"))
        | select((.[0] | .[0:(if .[0]=="days" then 2 else 3 end)] | map(tostring) | join("/")) as $key
          | $index[$key]==true)) as $e
        ({}; setpath($e[0]|map(tostring);$e[1]))''', compressed=True, index=index)
    days = {row['day']: dict(row, sessions=[value for _, value in sorted(row['sessions'].items(),
                                                                         key=lambda entry: int(entry[0]))])
            for row in data['days'].values()}
    if set(days) != set(selected):
        raise ValueError('ENTRY24_DEVELOPMENT_DAY_SCOPE')
    return {freq: tuple(sorted(rows.values(), key=lambda row: row['bar_end'])) for freq, rows in data['series'].items()}, days


def _original_charts():
    approved01 = study._checked(review01.APPROVAL, review01.APPROVAL_SHA256)
    p = review01.CHARTS / 'questions-model-lock.json'
    lock01 = study._checked(p, approved01['source_sha256'][str(p.relative_to(study.ROOT))])
    first, = (chart for chart in lock01['cases'] if chart['id'] == 'A4')
    approved02 = study._checked(study.OWNER / 'owner-review-02.json', study.REVIEW02_ANSWERS)
    path02 = 'output/subing-original-owner-review/02/a/question-lock.json'
    lock02 = study._checked(study.ROOT / path02, approved02['source_sha256'][path02])
    source03 = review03.checked(review03.OUTPUT / 'question-lock.json', review03.LOCK_SHA)
    if source03['A15']['scenario'] != 'COUNTERFACTUAL_ONLY':
        raise ValueError('ENTRY24_A15_SCENARIO_SCOPE')
    return {'A4': (first, lock01['source_sha256']), 'A9': (lock02['facts']['A9'], lock02['source_sha256'])}, source03['A15']


def _session_maps(days):
    result = {}
    for day, proof in days.items():
        if (day != proof['day'] or proof['product'] != PRODUCT or proof['contract'] != CONTRACT
                or proof['status'] != 'VERIFIED' or proof['rank1'] is not True or not proof['source_sha256']):
            raise ValueError('ENTRY24_TRADING_DAY_SCOPE')
        sessions = tuple(SessionWindow(DT(item['start']), DT(item['end'])) for item in proof['sessions'])
        if len(expected_intraday_ends(sessions, '1m')) != proof['count']:
            raise ValueError('ENTRY24_SESSION_COVERAGE')
        result[day] = sessions
    return result


def _bucket(row, sessions):
    at = DT(row['bar_end'])
    windows = sessions.get(row['trading_day'], ())
    matches = [window for window in windows if window.start < at <= window.end]
    if len(matches) != 1:
        raise ValueError('ENTRY24_BAR_SESSION_UNPROVEN')
    window, = matches
    bucket = bucket_window_for_bar(window, '15m', at)
    if bucket.end != at:
        raise ValueError('ENTRY24_BAR_NOT_AT_COMPLETED_ENDPOINT')
    minutes = (bucket.end - bucket.start).total_seconds() / 60
    if int(minutes) != minutes or not 1 <= minutes <= 15:
        raise ValueError('ENTRY24_BAR_EFFECTIVE_LENGTH')
    return {'start': bucket.start, 'end': bucket.end, 'minutes': int(minutes),
            'session_start': window.start, 'session_end': window.end,
            'first_complete_bar_of_session': bucket.start == window.start,
            'session_kind': 'NIGHT' if window.start.astimezone(TZ).date().isoformat() != row['trading_day'] else 'DAY'}


def _row_identity(row):
    return (DT(row['bar_end']), row['trading_day'], *(D(str(row[key])) for key in (*PRICE_VOLUME, *INDICATORS)))


def _upper(chart, rows, sessions, source):
    at = DT(chart['cutoff'])
    current_day = chart['context'][-1]['trading_day']
    session_days = tuple(sorted(day for day in sessions if day <= current_day))
    points, expected, same_end = [], [], {}
    for freq in UPPERS:
        before = [row for row in rows[freq] if DT(row['bar_end']) < at]
        if len(before) < 2:
            raise ValueError('ENTRY24_UPPER_PREFIX_SHORT')
        a, b = before[-2:]
        prior, now = DT(a['bar_end']), DT(b['bar_end'])
        available = tuple(end for day in session_days for end in expected_intraday_ends(sessions[day], freq) if end < at)
        if available[-2:] != (prior, now):
            raise ValueError('ENTRY24_UPPER_ADJACENCY_UNPROVEN')
        avg, avg_previous, close = D(str(b['ema'])), D(str(a['ema'])), D(str(b['close']))
        ref = f'{source[freq]}:{freq}'
        fact = PeriodFact(PRODUCT, CONTRACT, freq, now, now, f'{ref}:{now.isoformat()}',
                          'LONG' if close > avg else 'SHORT' if close < avg else None, 'EMA_SIDE')
        points.append(UpperSlope22(fact, prior, prior, f'{ref}:{prior.isoformat()}', avg, avg_previous))
        expected.append((freq, now))
        same_end[freq] = any(DT(row['bar_end']) == at for row in rows[freq])
    return tuple(points), tuple(expected), same_end


def inspect_chart(chart, *, source, sessions, upper, expected_prior, hypothetical_volume=None, allowed_through=None):
    """Market facts and confirmed necessary conditions, with no historical answer input."""
    if allowed_through is not None and any(row['trading_day'] > allowed_through
                                          for row in (*chart['context'], *chart['daily_context'])):
        raise ValueError('ENTRY24_OUTSIDE_OPENED_HISTORY')
    facts = study._to_market(chart, source)
    previous, current = chart['context'][-2:]
    buckets = tuple(_bucket(row, sessions) for row in (previous, current))
    a, b = buckets
    expected = tuple(end for day in sorted(sessions) if day <= current['trading_day']
                     for end in expected_intraday_ends(sessions[day], '15m') if end <= facts.cross.bar_end)
    if expected[-2:] != (a['end'], b['end']):
        raise ValueError('ENTRY24_LOCAL_ADJACENCY_UNPROVEN')
    decision = screen_jm_long(facts, as_of=facts.cross.confirmed_at, upper=upper, expected_prior=expected_prior,
                              hypothetical_volume=hypothetical_volume)
    rate = None
    if (decision.evaluated_volume is not None and decision.evaluated_volume > 0
            and facts.previous_volume is not None and facts.previous_volume > 0):
        rate = Fraction(decision.evaluated_volume) * a['minutes'] / (Fraction(facts.previous_volume) * b['minutes'])
    return dict(strict=asdict(decision), buckets=buckets,
                same_session=a['session_start'] == b['session_start'], gap_minutes=int((b['start']-a['end']).total_seconds()/60),
                diagnostic_rate_ratio=str(rate) if rate is not None else None,
                actionable_volume_threshold=None, intent=None)


def _answer07(key, quantities):
    path = study.OWNER / (OWNER07_SHA + '.txt')
    _digest(path, OWNER07_SHA)
    with path.open(encoding='utf-8') as stream:
        answers = dict(line.rstrip().removeprefix('[').split('] ', 1) for line in stream if line.startswith(f'[{key}-'))
    stamp = DT(OPENED_J[key][1]).astimezone(TZ).strftime('%Y-%m-%d %H:%M')
    found = {}
    for level, amount in quantities.items():
        name = '实量' if level == 'actual' else f'{level}%'
        label = answers[f'{key}-{name}-{amount}手 {stamp}']
        found[level] = {'开多': 'OPEN', '观察': 'OBSERVE', '不开': 'DO_NOT_OPEN'}[label]
    return answers[f'{key}-交点 {stamp}'], found


def replay():
    original, a15 = _original_charts()
    all_charts = original | _j_charts()
    train_market = clock.data('training')
    train_rows = train_market[1]
    training_days = {d['day']: d for d in train_market[-1]}
    dev_rows, dev_days = _development()
    audits = {}
    for key, (chart, source) in all_charts.items():
        at = DT(chart['cutoff'])
        facts = study._to_market(chart, source)
        rows, days = (dev_rows, dev_days) if key in ('J2', 'J3') else (train_rows, training_days)
        identity = {freq: clock.SOURCE if key in ('J2', 'J3') else train_market[4][f'{freq}.json']
                    for freq in ('15m', *UPPERS)}
        known = _session_maps(days)
        reference = {DT(row['bar_end']): row for row in rows['15m'] if DT(row['bar_end']) <= at}
        if any(_row_identity(row) != _row_identity(reference[DT(row['bar_end'])]) for row in chart['context'][-2:]):
            raise ValueError('ENTRY24_PHYSICAL_BAR_DRIFT')
        upper, expected, coincident = _upper(chart, rows, known, identity)
        actual, previous = map(int, (facts.actual_volume, facts.previous_volume))
        owner_geometry = '近零'
        if key == 'A4':
            qty = {'actual': actual, '100': previous, '90': 47713}
            labels = {'actual': 'OPEN', '100': 'OPEN', '90': 'OBSERVE'}
        elif key == 'A9':
            if (DT(a15['cutoff']), int(D(a15['actual'])), int(D(a15['previous']))) != (at, actual, previous):
                raise ValueError('ENTRY24_A15_PHYSICAL_SOURCE')
            qty = {'actual': actual, '100': previous, '95': 84128, '97': int(a15['hypothetical']), '99': 87670}
            labels = {'actual': 'OPEN', '100': 'OPEN', '95': 'OBSERVE', '97': 'OBSERVE', '99': 'OPEN'}
        else:
            qty = calibration._lots({'actual_volume': actual, 'previous_volume': previous})
            owner_geometry, labels = _answer07(key, qty)
        cells = {name: inspect_chart(chart, source=source, sessions=known, upper=upper, expected_prior=expected,
                                     hypothetical_volume=None if name == 'actual' else D(amount),
                                     allowed_through=OPENED_J['J3'][0]) for name, amount in qty.items()}
        audits[key] = dict(facts=asdict(facts), upper=tuple(map(asdict, upper)), same_endpoint_upper_excluded=coincident,
                           owner_geometry=owner_geometry, owner_actions=labels, cells=cells, market_source=identity,
                           session_sources={row['trading_day']: days[row['trading_day']]['source_sha256']
                                            for row in chart['context'][-2:]})
    return json.loads(calibration.frozen.encoded(dict(mode='OPENED_CALIBRATION_POST_ANSWER_FACT_COMPARISON',
                                                       charts=audits, independent_score=None, intent=None)))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))

"""Replay the frozen Short17 5m hypothesis over opened JM rank1 history, read-only."""
from collections import Counter, defaultdict, deque
from datetime import date, datetime
from decimal import Decimal as D
import gzip
import json
import re

from app.market_data.aggregation import SessionWindow, expected_intraday_ends
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_original_five21_inputs as inputs
from scripts.research import subing_original_probe19 as probe
from scripts.research import subing_original_short17 as old

MARKET_SHA = '34cabe405c6bf7e260b2344e3cf4fcbc8c31bd936bd3a1364eec39208a451ee9'
PUBLIC_SHA = 'bc43824d7f32c4a4578ea9c5c87304c18a9717455776aa82d22eb99661e55b1b'
PUBLIC = inputs.ROOT / 'output/subing-original-short-09/public/review-05.html'
REPORT = inputs.OUTPUT / 'report.json'
CLASS19_SHA = '0c172f41fe508048d50764b0e1bdec71247c070ecb800c5357653549081c5709'
REVIEW_SOURCE_SHA = 'c9aeda56e9800d8e567a528eeeeb9956e26c9851ddf4575f0758c90da5caad36'
DT = datetime.fromisoformat


def _public_overlap():
    raw = old.pinned(PUBLIC, PUBLIC_SHA).decode()
    pattern = r'\{"title": "(?:焦煤|纯碱)  ([A-Z]{2}\d{4})  ·  (?:30|60) 分钟", "end": "([0-9-]+ [0-9:]+)", "day": "[0-9-]+",'
    cards = re.findall(pattern, raw)
    if len(cards) != 8 or len(set(cards)) != len(cards):
        raise ValueError('FIVE21_PUBLIC_QUESTION_IDENTITY')
    return {(contract, DT(at).replace(tzinfo=inputs.source.TZ)) for contract, at in cards if contract.startswith('JM')}


def _repeated(bar):
    current = bar.trading_day
    if bar.contract == 'JM2605' and probe.SINCE <= current <= inputs.THROUGH:
        return 'PROBE19_ALREADY_REPLAYED'
    if bar.contract == 'JM2405' and old.COURSE_START <= current <= old.COURSE_HOLDOUT:
        return 'SHORT17_ALREADY_REPLAYED'
    if bar.contract == 'JM2401' and current == date(2023, 11, 21):
        return 'CLASS19_ALREADY_SHOWN'
    return None


def _excluded(bar, overlaps):
    if (bar.contract, bar.end) in overlaps:
        return 'UNDISCLOSED_PENDING_OVERLAP'
    if bar.contract == 'JM2405' and bar.trading_day == old.COURSE_HOLDOUT:
        return 'COURSE_SOURCE_DAY'
    return None


def _validate(data):
    if (data['protocol_sha256'], data['product'], tuple(data['window']), tuple(data['fields'])) != (
            inputs.PROTOCOL_SHA, 'jm', (str(inputs.SINCE), str(inputs.THROUGH)), inputs.FIELDS):
        raise ValueError('FIVE21_INPUT_SCOPE')
    calendar = tuple((date.fromisoformat(day), opened) for day, opened in data['calendar'])
    if tuple(day for day, _ in calendar) != inputs.days_since(inputs.SINCE, inputs.THROUGH) or any(type(flag) is not bool for _, flag in calendar):
        raise ValueError('FIVE21_CALENDAR_DRIFT')
    owned = tuple(str(day) for day, opened in calendar if opened)
    if set(owned) != set(data['sessions']) or tuple(day for seg in data['segments'] for day in seg['days']) != owned:
        raise ValueError('FIVE21_OWNER_DAY_DRIFT')
    sessions = {day: tuple(SessionWindow(DT(start), DT(end)) for start, end in rows)
                for day, rows in data['sessions'].items()}
    if (any(not rows or any(a.end > b.start for a, b in zip(rows, rows[1:])) for rows in sessions.values())
            or len({(s['contract'], s['since']) for s in data['segments']}) != len(data['segments'])):
        raise ValueError('FIVE21_SESSION_OR_CONTRACT_DRIFT')
    for block in data['segments']:
        if (re.fullmatch(r'JM\d{2}(?:0[1-9]|1[0-2])', block['contract']) is None
                or (block['since'], block['through']) != (block['days'][0], block['days'][-1])
                or tuple(s['frequency'] for s in block['series']) != inputs.FREQUENCIES):
            raise ValueError('FIVE21_INPUT_OWNER_SCOPE')
        for series in block['series']:
            expected_owned = tuple((end, day) for day in block['days']
                                   for end in expected_intraday_ends(sessions[day], series['frequency']))
            if (not expected_owned or len(expected_owned) != series['owned_expected']
                    or DT(series['cutoff']) != expected_owned[-1][0]):
                raise ValueError('FIVE21_INPUT_OWNED_PROOF')
            if series['status'] == 'DATA_INSUFFICIENT' and not series['rows']:
                continue
            rows = series['rows']
            points = tuple((DT(at), day) for at, day, *_ in rows)
            if (series['status'] != 'VERIFIED' or payload_hash(rows) != series['rows_sha256']
                    or payload_hash(tuple((at,date.fromisoformat(day)) for at, day in points)) != series['endpoints_sha256']
                    or tuple(p for p in points if p[1] >= block['since']) != expected_owned
                    or any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(points, points[1:]))):
                raise ValueError('FIVE21_MARKET_PREFIX_DRIFT')
    return data


def load(data=None):
    if old.digest(inputs.PROTOCOL) != inputs.PROTOCOL_SHA:
        raise ValueError('FIVE21_PROTOCOL_DRIFT')
    raw = gzip.decompress(inputs.MARKET.read_bytes()) if data is None else inputs.encode(data)
    if inputs.digest(raw) != MARKET_SHA:
        raise ValueError('FIVE21_RAW_MARKET_DRIFT')
    return _validate(json.loads(raw) if data is None else data)


def _frames(block, series, through=None):
    frequency = series['frequency']
    kernel = old.SubingThs15mKernel(frequency=frequency)
    closes = deque(maxlen=21)
    state, previous = kernel.initial_state(), None
    source = inputs.digest(inputs.encode([s.get('source_sha256') for s in block['series']]))
    segment = f"jm:{block['contract']}:{block['since']}"
    for raw in series['rows']:
        row = dict(zip(inputs.FIELDS, raw, strict=True))
        if through is not None and DT(row['bar_end']) > through:
            return
        closes.append(D(row['close']))
        state, point = kernel.step(state, float(closes[-1]), bar_end=row['bar_end'])
        average = sum(closes) / 21 if len(closes) == 21 else None
        previous = old._bar(row, previous, block['contract'], segment, frequency, source, average, (point.dif, point.dea))
        yield previous, block['since'] <= str(previous.trading_day) <= block['through']


def cohorts(data=None):
    """Yield the sealed same-contract frame tapes for independent, no-MDS audits."""
    data = load(data)
    for block in data['segments']:
        fast, slow = (tuple(_frames(block, series)) for series in block['series'])
        yield f"jm:{block['contract']}:{block['since']}", fast, slow


def _deaths(frames):
    previous = None
    for bar, owned in frames:
        if owned and previous is not None and None not in (previous.dif, previous.dea, bar.dif, bar.dea):
            cross = cross_point((previous.dif, previous.dea), bar.dif, bar.dea)
            if cross.cross == 'DEATH':
                yield bar, previous, D(str(cross.height))
        previous = bar


def _pivot_proof(tape, index, row):
    at, previous, higher, higher_previous, _, verdict = row
    time, i = verdict.prior_high_known, index.get(verdict.prior_high_known)
    if i is None or i < 2 or not time < at.end:
        raise ValueError('FIVE21_PROTECTION_PREFIX_MISSING')
    left, pivot, right = tape[i-2:i+1]
    future_to_signal = tape[i+1:index[at.end]+1]
    if (pivot.high != verdict.prior_high or any(b.trading_day != at.trading_day or b.contract != at.contract
            for b in (left, pivot, right, *future_to_signal))
            or any(b.high >= pivot.high for b in (left, right, *future_to_signal))
            or not higher_previous.end < higher.end < at.end
            or higher.close >= higher.average or higher.average >= higher_previous.average or higher.dif >= higher.dea
            or at.volume < old.rule.LESSON_VOLUMES[0]
            or at.volume * old.rule.LESSON_VOLUMES[1] < previous.volume * old.rule.LESSON_VOLUMES[0]
            or not old.rule.LESSON_NEAR <= verdict.height < 0):
        raise ValueError('FIVE21_FROZEN_OPEN_EVIDENCE_DRIFT')
    return dict(left=left.end, peak=pivot.end, confirmed=right.known, high=pivot.high,
                consecutive_later_completed_bars=len(future_to_signal), volume_ratio=at.volume / previous.volume)


def _prediction_input(fast, overlap):
    # State and preheating advance on all bars. Held-out endpoints cannot invoke evaluate().
    return tuple((bar, owned and not _excluded(bar, overlap)) for bar, owned in fast)


def _block_replay(block, fast, slow, charts, overlap):
    physical = tuple(_deaths(fast))
    rows = tuple(old._run(_prediction_input(fast, overlap), slow, charts))
    decisions = tuple(row for row in rows if row[-1].crossing == 'DEATH')
    if tuple((row[0].end, row[-1].height) for row in decisions) != tuple(
            (at.end, h) for at, _, h in physical if not _excluded(at, overlap)):
        raise ValueError('FIVE21_5M_DEATH_COVERAGE')
    checks = {row[0].end: row for row in rows[:1] + rows[-1:]}
    seen = set()
    for row in decisions:
        at, *_, verdict = row
        statuses = {(at.trading_day.year, 'strict', verdict.strict),(at.trading_day.year, 'research', verdict.research)}
        if verdict.research == 'OPEN_SHORT' or statuses - seen:
            checks[at.end] = row
        seen.update(statuses)
    for at, expected in checks.items():
        small, upper = (tuple(_frames(block, series, through=at)) for series in block['series'])
        last = tuple(old._run(_prediction_input(small, overlap), upper, charts))[-1]
        if last != expected:
            raise ValueError('FIVE21_PREFIX_CHANGED')
    tape = tuple(bar for bar, _ in fast)
    index = {bar.end: i for i, bar in enumerate(tape)}
    years, emitted, background = defaultdict(Counter), [], []
    repeats = defaultdict(Counter)
    for bar, owned in (*fast, *slow):
        if not owned:
            continue
        years[bar.trading_day.year][f'{bar.frequency}_completed'] += 1
        source = _repeated(bar)
        if source:
            repeats[source][f'{bar.frequency}_completed'] += 1
    for bar, _, _ in physical:
        summary = years[bar.trading_day.year]
        summary['5m_death'] += 1
        exclusion = _excluded(bar, overlap)
        if exclusion:
            summary[exclusion + '_5m'] += 1
    for row in decisions:
        bar = row[0]
        summary = years[bar.trading_day.year]
        verdict = row[-1]
        repeat = _repeated(bar)
        if repeat:
            repeats[repeat]['5m_death'] += 1
        summary[f'strict_{verdict.strict}'] += 1
        summary[f'research_{verdict.research}'] += 1
        summary[f'reason_{verdict.reason}'] += 1
        result = old._event(row) | {'prior_evidence': repeat}
        if verdict.research == 'OPEN_SHORT':
            result['prior_high_and_volume'] = _pivot_proof(tape, index, row)
        emitted.append(result)
    for bar, previous, height in _deaths(slow):
        summary = years[bar.trading_day.year]
        summary['15m_death'] += 1
        if _excluded(bar, overlap):
            summary['excluded_15m'] += 1
            continue
        background.append(dict(contract=bar.contract, end=bar.end, previous_end=previous.end,
                               trading_day=bar.trading_day, intersection=height, role='BACKGROUND_ONLY'))
    historical_q1 = {frequency: sum(owned and date(2024,1,1) <= bar.trading_day <= date(2024,3,31)
                                   for bar, owned in frames) for frequency, frames in zip(inputs.FREQUENCIES,(fast,slow),strict=True)}
    return years, repeats, emitted, background, len(checks), historical_q1


def replay(data=None):
    """Reproduce the separately scored research and strict results with no MDS access."""
    charts = probe._frozen_policy()
    data = load(data)
    overlap = _public_overlap()
    old.pinned(probe.REPORT, '2242bff50fe767f37abdfbf660f63f8c3754ccf0d896fefa8400fc7ae80add10')
    old.pinned(old.REPORT, REVIEW_SOURCE_SHA)
    old.pinned(inputs.ROOT / 'output/subing-original-evidence-19/class/report.json', CLASS19_SHA)
    total, q1, checks = defaultdict(Counter), Counter(), 0
    repeats, events, background, sources, gaps = defaultdict(Counter), [], [], [], []
    for block, (_, fast, slow) in zip(data['segments'], cohorts(data), strict=True):
        years, repeated, current, upper, prefix, historical_q1 = _block_replay(block, fast, slow, charts, overlap)
        for year, counts in years.items():
            total[year].update(counts)
        for label, counts in repeated.items():
            repeats[label].update(counts)
        for series in block['series']:
            proof = {k: v for k, v in series.items() if k != 'rows'} | {
                'contract':block['contract'], 'since':block['since'], 'through':block['through'], 'row_count':len(series['rows'])}
            (sources if series['status']=='VERIFIED' else gaps).append(proof)
        events.extend(current)
        background.extend(upper)
        q1.update(historical_q1)
        checks += prefix
    joint = sum(total.values(), Counter())
    return _wire(dict(policy=old.rule.VERSION, policy_lock_sha256=probe.POLICY_SHA256, protocol_sha256=inputs.PROTOCOL_SHA,
        market_sha256=MARKET_SHA, public_exclusion_sha256=PUBLIC_SHA, scope='OPENED_DEVELOPMENT_ONLY', window=data['window'],
        strict_official_approval=False, historical_2024q1=dict(identity='HISTORICAL_TEST_NO_NEW_OOS', completed=q1),
        known_at='BAR_END_PROXY', upper_role='STRICT_BEFORE_15M_BACKGROUND_ONLY', years=total, total=joint,
        gaps=gaps, sources=sources, old_repeated_scope=repeats, verified_prefix_checks=checks, events=events,
        upper_deaths=background, orders=[], independent_score=None, scoring_change=False))


if __name__ == '__main__':
    report = inputs.encode(replay())
    inputs.save(REPORT, report)
    print(inputs.digest(report), REPORT)

"""Freeze and replay the two source-separated JM short hypotheses on opened archives."""
from bisect import bisect_left
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import file_digest, sha256
import gzip
import json
from pathlib import Path
import sys

from app.market_data.research_inputs import payload_hash
from guiyi_quant.indicators import ema
from guiyi_quant.subing_original_short_course import SubingThs15mKernel
from guiyi_quant import subing_original_short17 as rule
from scripts.research import subing_original_review03_profiles as approved
from scripts.research import subing_original_seed15 as seed
from scripts.research import subing_original_short17_inputs as lesson
from scripts.research.subing_original_batch6 import publish


MARKET_SHA = '5adb48eaa2201ecc8545c81c80d92c9a65c162ecbd78d142209320cf1abaa764'
LOCK = lesson.OUTPUT / 'policy-lock.json'
REPORT = lesson.OUTPUT / 'report.json'
COURSE_FILE = Path('/Volumes/扩展盘/期货学习资料/苏冰一二三期合集/3.第三期训练营课程（23集）/005.第五节 资金管理1.6.mp4')
COURSE_SHA = 'b16c7854b22544297f9f18a742cc8ae0aa289e04c414aed4e809f0901a1eff3e'
COURSE_START = date(2024, 1, 2)
COURSE_HOLDOUT = date(2024, 1, 4)
DT = datetime.fromisoformat


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def pinned(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError('SHORT17_SOURCE_DRIFT ' + path.name)
    return raw


def _source_anchors():
    if digest(COURSE_FILE) != COURSE_SHA:
        raise ValueError('SHORT17_COURSE_IDENTITY')
    reviews = approved.replay()
    c3 = reviews['cases']['C3']['panels']
    a, b = c3['A'], c3['B']
    actual = a['scenarios']['ACTUAL']
    if (a['intersection_label'] != 'NEAR' or b['intersection_label'] != 'FAR'
            or a['label_at_signal_time'] is not None or b['label_at_signal_time'] is not None
            or a['without_entry_premise'] is not None or b['without_entry_premise'] is not None
            or (D(a['facts']['height_points']), D(b['facts']['height_points'])) != (rule.C3_NEAR, rule.C3_FAR)
            or (D(actual['actual_volume']), D(actual['previous_volume'])) != rule.C3_VOLUMES
            or actual['conditional_action'] != 'OBSERVE'
            or a['scenarios']['EQUAL_PREVIOUS']['conditional_action'] != 'OPEN_SHORT'
            or b['scenarios']['EQUAL_PREVIOUS']['conditional_action'] != 'NO_OPEN_SHORT'):
        raise ValueError('SHORT17_C3_PREMISES_DRIFT')
    source = json.loads(pinned(approved.ROOT / approved.baseline.C_FINAL_EVIDENCE, approved.EVIDENCE_SHA256))
    contexts = tuple((item['facts']['contract'], DT(item['context'][0]['bar_end']), DT(item['context'][-1]['bar_end']))
                     for item in source['charts']['C3']['chart_a_b'])
    return contexts, reviews['answers_sha256']


def lock_record():
    contexts, review_sha = _source_anchors()
    return {'policy': rule.VERSION, 'model_sha256': digest(Path(rule.__file__)),
            'replay_sha256': digest(Path(__file__)), 'capture_sha256': digest(Path(lesson.__file__)),
            'course_video_sha256': COURSE_SHA, 'course_market_sha256': MARKET_SHA,
            'c3_answers_sha256': review_sha, 'c3_chart_evidence_sha256': approved.EVIDENCE_SHA256,
            'first_fold_input_seal_sha256': seed.INPUTS_SHA256,
            'cohorts': {'5m': ['JM2405', str(COURSE_START), '2024-01-04 09:35 Asia/Shanghai'],
                        '30m': ['jm', '2023 existing first fold all owned segments and bars']},
            'held_out': {'5m_entire_trading_day': COURSE_HOLDOUT, 'c3_full_archived_panel_contexts': contexts},
            'scope': 'OFFLINE_RESEARCH_ONLY_NO_ORDERS_NO_ORIGINAL_SCORE'}


def _bar(row, previous, contract, segment, frequency, source, average, lines):
    endpoint = DT(row['bar_end'])
    return rule.Bar('jm', contract, segment, frequency, source, endpoint, endpoint,
                    date.fromisoformat(row['trading_day']), previous.end if previous else None,
                    D(row['close']), D(row['high']), D(row['volume']), average, *lines[:2])


def _lesson_frames(series):
    frequency = series['frequency']
    rows = series['rows']
    expected = [(DT(row[0]), row[1]) for row in rows]
    if (payload_hash([r[:2] for r in rows]) != series['endpoints_sha256']
            or not expected or expected[-1][0].astimezone(lesson.previous.source.TZ).strftime('%Y-%m-%d %H:%M') != series['end']
            or any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(expected, expected[1:]))):
        raise ValueError('SHORT17_LESSON_PREFIX')
    kernel = SubingThs15mKernel(frequency=frequency)
    state = kernel.initial_state()
    closes, previous = [], None
    for end, day, _, high, _, close, volume in rows:
        closes.append(D(close))
        state, point = kernel.step(state, float(close), bar_end=end)
        average = sum(closes[-21:]) / 21 if len(closes) >= 21 else None
        previous = _bar(dict(bar_end=end, trading_day=day, high=high, close=close, volume=volume), previous,
                        series['contract'], 'JM2405:course', frequency, MARKET_SHA, average, (point.dif, point.dea))
        yield previous, previous.trading_day >= COURSE_START


def _fold_frames(block, source):
    proof = block['source']
    state = ema.initial_ema_state(21, seed_policy='sma_window', round_digits=6)
    previous = None
    for row, lines, cross in seed.seed14.events(seed._rows(block), 'sma_window'):
        if (lines != (row['dif'], row['dea'], row['histogram']) or seed._side(cross) != row['cross']
                or seed._height(cross) != row['crossing_height']):
            raise ValueError('SHORT17_FIRST_FOLD_CROSS_CHANGED')
        state, average = ema.step_ema(state, float(row['close']), bar_end=row['bar_end'])
        previous = _bar(row, previous, proof['contract'], proof['segment_id'], proof['frequency'], source,
                        D(str(average.value)) if average.value is not None else None, lines)
        yield previous, row['owned']


def _cohorts():
    raw = gzip.decompress(lesson.MARKET.read_bytes())
    if sha256(raw).hexdigest() != MARKET_SHA:
        raise ValueError('SHORT17_LESSON_MARKET_DRIFT')
    fast, slow = json.loads(raw)
    for series, (_, contract, frequency, end) in zip((fast, slow), lesson.REQUESTS, strict=True):
        if (series['contract'], series['frequency'], series['end']) != (contract, frequency, end):
            raise ValueError('SHORT17_LESSON_SCOPE')
    yield 'JM2405:course', tuple(_lesson_frames(fast)), tuple(_lesson_frames(slow))
    manifest = json.loads(pinned(seed.OUTPUT / 'inputs-seal.json', seed.INPUTS_SHA256))
    archive, seal = seed.read_product('jm')
    training, _ = seed.read_training(seed.TRAINING)
    original = training['training_source']['jm']
    if (training['training_hash'] != seed.TRAINING_SHA256 or manifest['jm'] != seal or archive['gaps']
            or archive['source_hash'] != payload_hash(original) or archive['event_hash'] != training['event_hashes']['jm']):
        raise ValueError('SHORT17_FIRST_FOLD_SHA')
    canonical = {(row['segment_id'], row['frequency']): row for row in original if row['frequency'] in ('30m', '1d')}
    groups = {}
    for block in archive['blocks']:
        identity = block['source']
        segment, frequency = identity['segment_id'], identity['frequency']
        if frequency not in ('30m', '1d'):
            continue
        if canonical.pop((segment, frequency), None) != identity or identity['status'] != 'VERIFIED':
            raise ValueError('SHORT17_FIRST_FOLD_PROOF')
        groups.setdefault(segment, {})[frequency] = tuple(_fold_frames(block, seal['payload_sha256']))
    if canonical:
        raise ValueError('SHORT17_FIRST_FOLD_COVERAGE')
    for segment, periods in groups.items():
        yield segment, periods['30m'], periods['1d']


def _withheld(current, charts):
    if current.frequency == '5m':
        return current.trading_day == COURSE_HOLDOUT
    return any(current.contract == contract and start <= current.end <= end for contract, start, end in charts)


def _run(fast, slow, charts):
    slow = tuple(bar for bar, _ in slow)
    slow_times = tuple(bar.end for bar in slow)
    previous = older = pivot = None
    local_day = previous_day = None
    for current, owned in fast:
        at = current.end
        if local_day != current.trading_day:
            previous_day, local_day = local_day, current.trading_day
        if pivot and (current.high >= pivot[1].high or pivot[1].trading_day != local_day):
            pivot = None
        if owned and previous is not None:
            i = bisect_left(slow_times, at) - 1
            upper, upper_previous = (slow[i], slow[i-1]) if i >= 1 else (None, None)
            expected = None
            if upper is not None:
                expected = upper.end, previous_day if upper.frequency == '1d' else upper.trading_day
            excluded = _withheld(current, charts)
            action = rule.evaluate(current, previous, as_of=at, upper=upper, upper_previous=upper_previous,
                                   expected_upper=expected, prior_pivot=pivot, anchors_available=not excluded)
            yield current, previous, upper, upper_previous, excluded, action
        if (older is not None and older.trading_day == current.trading_day
                and previous.high > max(older.high, current.high)):
            pivot = older, previous, current
        older, previous = previous, current


def _event(row):
    current, previous, upper, upper_previous, excluded, action = row
    return dict(contract=current.contract, end=current.end, trading_day=current.trading_day, frequency=current.frequency,
                chart_excluded=excluded, action=asdict(action), market=dict(
                    current=asdict(current), previous=asdict(previous),
                    upper=asdict(upper) if upper else None, upper_previous=asdict(upper_previous) if upper_previous else None))


def replay():
    expected_lock = lesson.encode(lock_record())
    if LOCK.read_bytes() != expected_lock:
        raise ValueError('SHORT17_POLICY_LOCK_REQUIRED')
    charts = json.loads(expected_lock)['held_out']['c3_full_archived_panel_contexts']
    charts = tuple((contract, DT(begin), DT(end)) for contract, begin, end in charts)
    groups = {}
    for segment, fast, slow in _cohorts():
        rows = tuple(_run(fast, slow, charts))
        candidates = [row for row in rows if row[-1].crossing == 'DEATH']
        # Replay physically truncated bars from both periods. Every category plus both boundaries is exercised.
        checks = {rows[0][0].end: rows[0], rows[-1][0].end: rows[-1]}
        for reason in {row[-1].reason for row in candidates}:
            selection = next(row for row in candidates if row[-1].reason == reason)
            checks[selection[0].end] = selection
        for at, prior in checks.items():
            clipped_fast = tuple(item for item in fast if item[0].end <= at)
            clipped_slow = tuple(item for item in slow if item[0].end <= at)
            if tuple(_run(clipped_fast, clipped_slow, charts))[-1] != prior:
                raise ValueError('SHORT17_PREFIX_CHANGED')
        target = [row for row in candidates if not row[-2]]
        groups[segment] = dict(live_historical_receipt_proven=False, completed_rows=len(rows),
                               actual_death_rows=len(candidates), eligible_death_rows=len(target),
                               strict_counts=Counter(row[-1].strict for row in target),
                               research_counts=Counter(row[-1].research for row in target),
                               research_reasons=Counter(row[-1].reason for row in target),
                               held_out=Counter(row[-1].reason for row in candidates if row[-2]),
                               prefix_checks=len(checks), death_events=[_event(row) for row in candidates])
    return dict(policy=rule.VERSION, policy_lock_sha256=sha256(expected_lock).hexdigest(),
                score=None, orders=[], historical_known_at='BAR_END_PROXY', cohorts=groups)


def _sealed_write(path, raw):
    if not path.exists():
        publish(path, raw)
    if path.read_bytes() != raw:
        raise ValueError('SHORT17_ARTIFACT_DRIFT ' + path.name)
    print(sha256(raw).hexdigest(), path)


if __name__ == '__main__':
    if sys.argv[1:] == ['--lock']:
        _sealed_write(LOCK, lesson.encode(lock_record()))
    elif not sys.argv[1:]:
        _sealed_write(REPORT, lesson.encode(replay()))
    else:
        sys.exit('expected --lock or no arguments')

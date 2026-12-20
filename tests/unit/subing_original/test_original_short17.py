from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
import gzip
import json

import pytest

from guiyi_quant import subing_original_short17 as rule
from scripts.research import subing_original_course14 as course
from scripts.research import subing_original_short17 as study


AT = datetime(2023, 11, 13, 6, tzinfo=UTC)
STEP = timedelta(minutes=30)


def bar(offset=0, *, frequency='30m', close=90, high=94, dif=.75, dea=1.25, average=100, volume=100):
    at = AT + offset * STEP
    return rule.Bar('jm', 'JM2401', 'segment', frequency, 'validated-source', at, at, at.date(), at - STEP,
                    D(close), D(high), D(volume), D(average), dif, dea)


def setup(*, frequency='30m', height=1):
    current = bar(frequency=frequency, dif=height-.25, dea=height+.25)
    prior = bar(-1, frequency=frequency, dif=height+.25, dea=height-.25)
    upper = bar(-48, frequency=rule.HIGHER[frequency], dif=0, dea=1)
    upper_previous = bar(-49, frequency=upper.frequency, average=101)
    pivot = bar(-3, frequency=frequency), bar(-2, frequency=frequency, high=102), prior
    return current, prior, dict(as_of=AT, upper=upper, upper_previous=upper_previous,
                                expected_upper=(upper.end, upper.trading_day), prior_pivot=pivot)


@pytest.mark.parametrize(('volume', 'decision', 'reason'), [
    (110, 'OPEN_SHORT', 'C3_HYPOTHETICAL_EQUAL_TO_REAL_NONSHRINK_PROBE'),
    (37, 'OBSERVE', 'WEAK_VOLUME_AT_LEAST_AS_MARKED_AS_C3'),
    (38, 'WAIT_EVIDENCE', 'NO_MATCHED_VOLUME_DECISION'),
    (0, 'WAIT_EVIDENCE', 'POSITIVE_ADJACENT_VOLUME_UNPROVEN'),
])
def test_real_volume_branches_do_not_change_strict_original(volume, decision, reason):
    current, prior, kwargs = setup()
    action = rule.evaluate(replace(current, volume=D(volume)), prior, **kwargs)
    assert (action.strict, action.research, action.reason) == ('WAIT_EVIDENCE', decision, reason)


def test_positive_far_and_gap_differ_from_negative_and_own_average():
    for height, reason in ((25, 'SAME_SIGN_AT_LEAST_AS_FAR_AS_C3'), (8, 'NO_SAME_SIGN_NEAR_SUPPORT'),
                           (-1, 'NO_SAME_SIGN_NEAR_SUPPORT')):
        current, prior, kwargs = setup(height=height)
        assert rule.evaluate(current, prior, **kwargs).reason == reason
    current, prior, kwargs = setup()
    original_reject = rule.evaluate(replace(current, average=D(90)), prior, **kwargs)
    assert original_reject.strict == 'NO_OPEN_SHORT'
    assert rule.evaluate(replace(current, dif=2), prior, **kwargs).reason == 'NO_NEW_DEATH_CROSS_FOR_THIS_SETUP'


def test_five_minute_needs_both_large_actual_volume_and_lesson_ratio():
    current, prior, kwargs = setup(frequency='5m', height=-1)
    good = replace(current, volume=D(3815))
    assert rule.evaluate(good, prior, **kwargs).research == 'OPEN_SHORT'
    assert rule.evaluate(replace(current, volume=D(3814)), prior, **kwargs).research == 'WAIT_EVIDENCE'
    assert rule.evaluate(good, replace(prior, volume=D(471)), **kwargs).research == 'WAIT_EVIDENCE'
    assert rule.evaluate(good, prior, **(kwargs | {'anchors_available': False})).reason == 'SOURCE_CHART_EXCLUDED'


@pytest.mark.parametrize('tamper', ['future_clock', 'same_clock', 'wrong_contract', 'wrong_period', 'stale'])
def test_upper_clock_and_identity_are_required(tamper):
    current, prior, kwargs = setup()
    upper = kwargs['upper']
    if tamper == 'stale':
        kwargs['expected_upper'] = (upper.end + STEP, upper.trading_day)
    else:
        changes = {'future_clock': {'known': AT + STEP}, 'same_clock': {'known': AT},
                   'wrong_contract': {'contract': 'JM2309'}, 'wrong_period': {'frequency': '15m'}}
        kwargs['upper'] = replace(upper, **changes[tamper])
    assert rule.evaluate(current, prior, **kwargs).reason == 'STRICT_BEFORE_UPPER_PREFIX_UNPROVEN'


def test_missing_future_or_wrong_pivot_and_opposed_upper():
    current, prior, kwargs = setup()
    for pivot in (None, tuple(replace(x, source='wrong-source') for x in kwargs['prior_pivot']),
                  (*kwargs['prior_pivot'][:2], replace(prior, known=AT))):
        assert rule.evaluate(current, prior, **(kwargs | {'prior_pivot': pivot})).reason == 'PRIOR_HIGH_PROTECTION_UNPROVEN'
    oppose = replace(kwargs['upper'], close=D(105), high=D(110), average=D(102), dif=3, dea=2)
    assert rule.evaluate(current, prior, **(kwargs | {'upper': oppose})).research == 'OBSERVE'


def test_physical_lesson_anchor_and_independent_indicator_prefix():
    fast, _ = json.loads(gzip.decompress(study.lesson.MARKET.read_bytes()))
    course_cursor = course.inspect_prefix(fast, ('0104 09:35',))['0104 09:35']
    assert D(str(course_cursor['height'])) == rule.LESSON_NEAR
    assert (course_cursor['volume'], course_cursor['previous_volume']) == rule.LESSON_VOLUMES
    cutoff = course_cursor['local_end'] - timedelta(minutes=5)
    raw = [row for row in fast['rows'] if study.DT(row[0]) <= cutoff]
    trimmed = fast | {'rows': raw, 'end': '2024-01-04 09:30',
                      'endpoints_sha256': study.payload_hash([r[:2] for r in raw])}
    left = tuple(study._lesson_frames(trimmed))
    right = tuple(study._lesson_frames(fast))
    assert left == right[:len(left)]


def test_recorded_real_review_never_gives_anchor_chart_an_open_or_orders():
    result = study.replay()
    assert result['score'] is None and result['orders'] == []
    assert study.REPORT.read_bytes() == study.lesson.encode(result)
    groups = result['cohorts'].values()
    assert len(groups) == 5
    for record in groups:
        for row in record['death_events']:
            if row['chart_excluded']:
                assert row['action']['research'] != 'OPEN_SHORT'

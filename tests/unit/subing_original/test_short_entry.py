from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.entry import DailyBackground, EntryNearZero, EntryObservation
from guiyi_quant.subing_original_feature_review_v2 import ChartScope, cross_chart_facts
from guiyi_quant.subing_original_short_entry import (
    ANCHORS, C2_REVIEW_SOURCE, MIRROR_POLICY, compare_geometry, evaluate_short_direction_mirror, evaluate_short_entry,
)


AT = datetime(2025, 8, 18, 2, 0, tzinfo=UTC)
DAY = date(2025, 8, 18)
PRIOR = date(2025, 8, 15)
DAILY_AT = datetime(2025, 8, 15, 7, tzinfo=UTC)


def observation(*, height='1', volume=D(50), contract='JM2609', frequency='30m'):
    product = contract[:-4].lower()
    h = D(height)
    daily = DailyBackground(contract, PRIOR, DAILY_AT, DAILY_AT, D(1300), D(1320), 'source:daily')
    return EntryObservation(
        product, contract, frequency, DAY, AT, AT, 'source:current',
        cross='DEATH', dif=h-D(1), dea=h+D(1), previous_dif=h+D(1), previous_dea=h-D(1),
        volume=volume, previous_volume=D(100), previous_bar_end=AT-timedelta(minutes=30),
        previous_confirmed_at=AT-timedelta(minutes=30), previous_source_identity='source:previous',
        prior_trading_day=PRIOR, daily=daily, close=D(1388), ema21=D(1410),
    )


def decision(o, **kwargs):
    return evaluate_short_entry(o, as_of=AT, **kwargs)


def test_research_uses_completed_support_and_actual_volume():
    o = observation()
    strict = decision(o)
    actual = decision(o, research=True)
    equal = decision(o, research=True, equal_volume=True)
    natural_equal = decision(replace(o, volume=D(100)), research=True)
    assert strict.status == 'WAIT_EVIDENCE' and strict.geometry == 'UNPROVEN'
    assert strict.course_direction == 'SUPPORTS_SHORT'
    assert actual.status == 'OBSERVE' and actual.geometry == 'NEAR'
    assert actual.evidence.evaluated_volume_ratio == D('0.5')
    assert equal.status == natural_equal.status == 'OPEN_SHORT'
    assert equal.evidence.actual_volume == D(50)
    assert equal.evidence.volume_scenario == 'EQUAL_PREVIOUS'
    assert equal.evidence.cross == actual.evidence.cross
    assert equal.evidence.evaluated_volume_ratio == 1
    assert natural_equal.evidence.volume_scenario == 'ACTUAL'
    assert all(row.intent is None for row in (strict, actual, equal, natural_equal))
    assert decision(replace(o, volume=D(200)), research=True).status == 'WAIT_EVIDENCE'


@pytest.mark.parametrize('scope, anchors', ANCHORS)
def test_both_signed_coordinates_must_agree(scope, anchors):
    cross = cross_chart_facts(observation(), as_of=AT)
    near = replace(cross, scope=scope, height_points=anchors.near_points, close=anchors.near_close)
    far = replace(cross, scope=scope, height_points=anchors.far_points, close=anchors.far_close)
    assert compare_geometry(near) == ('NEAR', anchors.review_source_ids)
    assert compare_geometry(far) == ('FAR', anchors.review_source_ids)
    assert compare_geometry(replace(near, close=anchors.near_close-D(1)))[0] == 'UNPROVEN'
    assert compare_geometry(replace(far, close=anchors.far_close+D(1)))[0] == 'UNPROVEN'
    assert compare_geometry(replace(near, height_points=-anchors.near_points)) == ('UNPROVEN', ())
    assert compare_geometry(replace(near, height_points=D(0))) == ('UNPROVEN', ())
    midway = replace(near, height_points=(anchors.near_points+anchors.far_points)/2)
    assert compare_geometry(midway)[0] == 'UNPROVEN'


def test_geometry_scopes_do_not_transport_c3_actions():
    c4 = decision(observation(height='-1', frequency='60m'), research=True, equal_volume=True)
    c5 = decision(observation(height='1', contract='SA2609'), research=True, equal_volume=True)
    unsupported = decision(observation(frequency='15m'), research=True, equal_volume=True)
    assert c4.geometry == c5.geometry == 'NEAR'
    assert all(v.course_direction == 'SUPPORTS_SHORT' for v in (c4, c5, unsupported))
    assert c4.status == c5.status == unsupported.status == 'WAIT_EVIDENCE'
    assert unsupported.geometry == 'UNPROVEN'
    assert not compare_geometry(replace(c4.evidence.cross, scope=ChartScope('jm', '60m', 'LONG')))[1]


def test_far_and_direction_are_distinct_refusals():
    far = decision(observation(height='30'), research=True, equal_volume=True)
    assert far.status == 'NO_OPEN_SHORT' and far.geometry == 'FAR'
    assert far.reasons == ('C3_FAR_RESEARCH_REFUSAL',)
    o = observation()
    conflict = replace(o, daily=replace(o.daily, close=D(1390)))
    study = decision(conflict, research=True, equal_volume=True)
    assert study.course_direction == 'CONFLICT'
    assert study.geometry == 'NEAR' and study.status == 'NO_OPEN_SHORT'
    assert study.reasons == ('COURSE_DIRECTION_RESEARCH_REFUSAL',)
    neutral = decision(replace(o, ema21=o.close), research=True, equal_volume=True)
    assert neutral.course_direction == 'NEUTRAL' and neutral.status == 'WAIT_EVIDENCE'


def test_future_unconfirmed_wrong_leg_and_unproved_volume_abstain():
    o = observation()
    for bad in (None, replace(o.daily, contract='JM2701'), replace(o.daily, trading_day=DAY),
                replace(o.daily, confirmed_at=AT), replace(o.daily, bar_end=AT, confirmed_at=AT),
                replace(o.daily, source_identity=o.source_identity)):
        result = decision(replace(o, daily=bad), research=True, equal_volume=True)
        assert result.status == 'WAIT_EVIDENCE' and result.course_direction == 'UNPROVEN'
        assert result.evidence.daily_source_identity is None
    for changed in (replace(o, volume=None), replace(o, previous_volume=None),
                    replace(o, volume=D(0)), replace(o, previous_volume=D(0))):
        result = decision(changed, research=True, equal_volume=True)
        assert result.status == 'WAIT_EVIDENCE' and result.geometry == 'NEAR'
        assert result.evidence.evaluated_volume is None
    near_zero = EntryNearZero(o.contract, o.frequency, AT, AT, 'review', 'answer', 'POST_HOC_CONTEXT_ASSUMPTION')
    for changed in (replace(o, near_zero=near_zero), replace(o, completed=False),
                    replace(o, confirmed_at=AT+timedelta(minutes=1)),
                    replace(o, previous_source_identity=o.source_identity),
                    replace(o, previous_confirmed_at=AT)):
        result = decision(changed, research=True, equal_volume=True)
        assert result.status == 'WAIT_EVIDENCE' and result.evidence.cross is None


def test_strict_non_candidate_can_be_refused_from_observed_lines():
    o = observation()
    golden = replace(o, cross='GOLDEN', previous_dif=D(-2), previous_dea=D(-1), dif=D(2), dea=D(1))
    flat = replace(o, cross='NONE', previous_dif=D(2), previous_dea=D(1), dif=D(4), dea=D(3))
    assert decision(golden).reasons == ('COMPLETED_GOLDEN_CROSS',)
    assert decision(golden).status == decision(flat).status == 'NO_OPEN_SHORT'
    assert decision(replace(flat, previous_dif=None)).status == 'WAIT_EVIDENCE'
    assert decision(replace(flat, daily=None)).status == 'NO_OPEN_SHORT'
    with pytest.raises(ValueError, match='CROSS_CONFLICT'):
        decision(replace(golden, cross='DEATH'))


def test_direction_mirror_has_its_own_policy_and_uses_actual_volume():
    expanding = observation(volume=D(150))
    mirrored = evaluate_short_direction_mirror(expanding, as_of=AT)
    assert mirrored.status == 'OPEN_SHORT' and mirrored.policy == MIRROR_POLICY
    assert mirrored.mode == 'POST_REVIEW_DIRECTION_MIRROR_PROBE'
    assert mirrored.evidence.volume_scenario == 'ACTUAL'
    assert mirrored.evidence.evaluated_volume == D(150)
    assert C2_REVIEW_SOURCE in mirrored.evidence.course_source_ids
    assert mirrored.intent is None
    assert decision(expanding, research=True).status == 'WAIT_EVIDENCE'
    assert evaluate_short_direction_mirror(observation(volume=D(100)), as_of=AT).status == 'OPEN_SHORT'
    assert evaluate_short_direction_mirror(observation(volume=D(50)), as_of=AT).status == 'OBSERVE'


@pytest.mark.parametrize('o', [observation(height='-1', frequency='60m'), observation(contract='SA2609')])
def test_direction_mirror_labels_other_scope_volume_actions_as_extrapolation(o):
    mirrored = evaluate_short_direction_mirror(replace(o, volume=D(160)), as_of=AT)
    assert mirrored.status == 'OPEN_SHORT'
    assert 'C4_C5_VOLUME_ACTION_EXTRAPOLATION' in mirrored.reasons
    assert decision(replace(o, volume=D(160)), research=True).status == 'WAIT_EVIDENCE'


def test_direction_mirror_observes_conflict_and_requires_geometry_and_clocks():
    o = observation(volume=D(150))
    conflict = replace(o, daily=replace(o.daily, close=D(1390)))
    assert evaluate_short_direction_mirror(conflict, as_of=AT).status == 'OBSERVE'
    far = evaluate_short_direction_mirror(observation(height='35', volume=D(150)), as_of=AT)
    assert far.status == 'NO_OPEN_SHORT' and far.geometry == 'FAR'
    for changed in (replace(o, frequency='15m'), replace(o, daily=None), replace(o, volume=None),
                    replace(o, daily=replace(o.daily, confirmed_at=AT)), observation(height='8', volume=D(150))):
        assert evaluate_short_direction_mirror(changed, as_of=AT).status == 'WAIT_EVIDENCE'


def test_direction_mirror_equal_volume_is_a_counterfactual_with_original_volume_required():
    o = observation(volume=D(50))
    hypothetical = evaluate_short_direction_mirror(o, as_of=AT, equal_volume=True)
    assert hypothetical.status == 'OPEN_SHORT' and hypothetical.intent is None
    assert hypothetical.evidence.volume_scenario == 'EQUAL_PREVIOUS'
    assert hypothetical.evidence.evaluated_volume == D(100)
    assert hypothetical.evidence.actual_volume == D(50)
    assert evaluate_short_direction_mirror(o, as_of=AT).status == 'OBSERVE'
    missing = evaluate_short_direction_mirror(replace(o, volume=None), as_of=AT, equal_volume=True)
    assert missing.status == 'WAIT_EVIDENCE' and missing.evidence.evaluated_volume is None

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.entry import (
    O5_JM_15M_LONG, ORIGINAL_CONFIRMED_RANGE, ORIGINAL_JM_15M_CROSS_NEAR_ZERO,
    ORIGINAL_REVIEWED, DailyBackground, EntryEnvironment, EntryNearZero, EntryObservation, evaluate_entry,
)


AT = datetime(2026, 1, 12, 6, 30, tzinfo=UTC)
PRIOR_DAY = date(2026, 1, 9)
DAILY_END = datetime(2026, 1, 9, 7, 0, tzinfo=UTC)
PREV = AT-timedelta(minutes=15)


def observation(**changes):
    frame = EntryObservation(
        product='jm', contract='JM2605', frequency='15m', trading_day=date(2026, 1, 12),
        bar_end=AT, confirmed_at=AT, source_identity='physical-15m', cross='GOLDEN', dif=D(10), dea=D('9.9'),
        volume=D(250), previous_volume=D(100), previous_bar_end=PREV, previous_confirmed_at=PREV,
        previous_source_identity='prior-physical-15m', prior_trading_day=PRIOR_DAY,
        daily=DailyBackground('JM2605', PRIOR_DAY, DAILY_END, DAILY_END, D(1200), D(1132), 'physical-d1'),
        close=D(1230), ema21=D(1225),
    )
    return replace(frame, **changes)


def test_historical_o5_thresholds_do_not_resolve_original():
    original = evaluate_entry(observation())
    assert original.policy == ORIGINAL_REVIEWED
    assert original.status == 'WAIT_CONFIRMATION'
    assert original.reasons == ('ORIGINAL_ENTRY_RULE_UNCONFIRMED',)
    assert original.intent is None
    assert original.evidence.o5_both_lines_near_zero is True
    assert original.evidence.o5_volume_satisfies is True


def test_o5_boundaries_are_inclusive_and_create_stable_long_intent_without_sizing():
    first = evaluate_entry(observation(), O5_JM_15M_LONG)
    assert first.status == 'OPEN' and first.intent.side == 'LONG'
    assert first.intent.confirmed_at == AT and first.intent.frequency == '15m'
    assert first.intent.trading_day == date(2026, 1, 12)
    assert not hasattr(first.intent, 'quantity')
    zone = timezone(timedelta(hours=8))
    equivalent = evaluate_entry(observation(bar_end=AT.astimezone(zone)), O5_JM_15M_LONG)
    assert first.intent.decision_id == equivalent.intent.decision_id
    # The local EMA relation is observable. The older O5 approval specified
    # yesterday's D1 position and did not add a current-frame EMA filter.
    old = evaluate_entry(observation(close=D(1200)), O5_JM_15M_LONG)
    assert old.evidence.current_above_ema is False and old.status == 'OPEN'


@pytest.mark.parametrize(('kw', 'reason'), (
    ({'dif': D('10.000001')}, 'O5_LINES_OUTSIDE_NEAR_ZERO'),
    ({'dif': D('-9.9'), 'dea': D('-10.000001')}, 'O5_LINES_OUTSIDE_NEAR_ZERO'),
    ({'volume': D('249.999')}, 'O5_VOLUME_BELOW_THRESHOLD'),
    ({'cross': 'NONE'}, 'O5_NO_GOLDEN_CROSS'),
))
def test_known_o5_failure_is_distinct_from_unconfirmed_original(kw, reason):
    result = evaluate_entry(observation(**kw), O5_JM_15M_LONG)
    assert result.status == 'DO_NOT_OPEN' and result.reasons == (reason,) and result.intent is None
    assert evaluate_entry(observation(**kw)).status == 'WAIT_CONFIRMATION'


@pytest.mark.parametrize(('kw', 'reason'), (
    ({'completed': False}, 'COMPLETED_SOURCE_UNPROVEN'),
    ({'source_identity': ' '}, 'COMPLETED_SOURCE_UNPROVEN'),
    ({'cross': 'UNKNOWN'}, 'MACD_CROSS_UNAVAILABLE'),
    ({'dea': None}, 'O5_MACD_LINES_UNPROVEN'),
    ({'previous_volume': D(0)}, 'O5_PREVIOUS_VOLUME_UNPROVEN'),
    ({'previous_source_identity': None}, 'O5_PREVIOUS_VOLUME_UNPROVEN'),
    ({'previous_confirmed_at': AT}, 'O5_PREVIOUS_VOLUME_UNPROVEN'),
    ({'prior_trading_day': None}, 'O5_PRIOR_DAILY_POSITION_UNPROVEN'),
    ({'frequency': '30m'}, 'O5_SCOPE_UNCONFIRMED'),
))
def test_missing_evidence_late_predecessor_and_unregistered_scope_do_not_open(kw, reason):
    result = evaluate_entry(observation(**kw), O5_JM_15M_LONG)
    assert result.status == 'WAIT_CONFIRMATION' and result.reasons == (reason,) and result.intent is None


def test_historical_background_must_be_prior_session_same_contract_strictly_before():
    frame = observation()
    for invalid in (replace(frame.daily, confirmed_at=AT), replace(frame.daily, trading_day=frame.trading_day),
                    replace(frame.daily, contract='JM2609')):
        decision = evaluate_entry(replace(frame, daily=invalid), O5_JM_15M_LONG)
        assert decision.evidence.prior_daily_above_ema is None and decision.intent is None
    equal = replace(frame.daily, close=frame.daily.ema21)
    denied = evaluate_entry(replace(frame, daily=equal), O5_JM_15M_LONG)
    assert denied.reasons == ('O5_PRIOR_DAILY_NOT_ABOVE_EMA',) and denied.intent is None


def test_cannot_declare_an_invalid_cross_or_decide_before_bar_end():
    with pytest.raises(ValueError, match='ORIGINAL_ENTRY_CROSS_LINE_CONFLICT'):
        evaluate_entry(observation(dif=D(9), dea=D(10)))
    with pytest.raises(ValueError, match='ORIGINAL_ENTRY_OBSERVATION_IDENTITY_INVALID'):
        evaluate_entry(observation(confirmed_at=AT-timedelta(seconds=1)))


def test_original_confirmed_range_is_an_enforceable_negative_on_its_own_basis():
    env = EntryEnvironment('JM2605', '15m', AT, AT, 'CONFIRMED_RANGE', ORIGINAL_CONFIRMED_RANGE,
                           'reviewed-physical-confirmation')
    blocked = evaluate_entry(observation(environment=env))
    assert blocked.status == 'DO_NOT_OPEN' and blocked.intent is None
    assert blocked.reasons == ('ORIGINAL_CONFIRMED_RANGE_NO_NEW_ENTRY',)
    assert blocked.evidence.original_confirmed_range is True
    assert evaluate_entry(observation(environment=env), O5_JM_15M_LONG).status == 'OPEN'
    for ineligible in (replace(env, frequency='30m'), replace(env, confirmed_at=AT+timedelta(seconds=1)),
                       replace(env, rule_version='subing_dynamic_range_v2'), replace(env, source_identity=''),
                       replace(env, contract='JM2609'), replace(env, bar_end=PREV)):
        result = evaluate_entry(observation(environment=ineligible))
        assert result.status == 'WAIT_CONFIRMATION' and result.evidence.original_confirmed_range is None


def test_original_reviewed_jm15_technical_context_allows_equal_volume_without_o5_gate():
    at = AT + timedelta(days=1)
    frame = observation(bar_end=at, confirmed_at=at, trading_day=at.date(), dif=D('7.8'), dea=D('7.1'),
                        previous_dif=D('6.9'), previous_dea=D('7'))
    assessment = EntryNearZero(frame.contract, frame.frequency, at, at, ORIGINAL_JM_15M_CROSS_NEAR_ZERO,
                               'independent-current-bar-technical-facts', 'CONTEMPORANEOUS', D('7.0125'))
    for volume in (D(408), frame.previous_volume):
        candidate = replace(frame, volume=volume, near_zero=assessment)
        decision = evaluate_entry(candidate)
        assert decision.status == 'OPEN' and decision.intent.confirmed_at == at
        assert decision.evidence.original_near_zero == assessment
    assert evaluate_entry(candidate, O5_JM_15M_LONG).reasons == ('O5_VOLUME_BELOW_THRESHOLD',)
    assert evaluate_entry(replace(candidate, volume=D('99'))).reasons == (
        'ORIGINAL_JM_15M_LOWER_OR_UNKNOWN_VOLUME_UNCONFIRMED',
    )
    assert evaluate_entry(replace(candidate, volume=D('99'))).status == 'WAIT_CONFIRMATION'
    assert evaluate_entry(replace(candidate, near_zero=None)).status == 'WAIT_CONFIRMATION'
    assert evaluate_entry(replace(candidate, previous_dif=None)).status == 'WAIT_CONFIRMATION'
    assert evaluate_entry(replace(candidate, close=D(1200))).status == 'WAIT_CONFIRMATION'
    conclusive_range = EntryEnvironment(frame.contract, frame.frequency, at, at, 'CONFIRMED_RANGE',
                                         ORIGINAL_CONFIRMED_RANGE, 'independent-confirmed-range')
    assert evaluate_entry(replace(candidate, environment=conclusive_range)).status == 'DO_NOT_OPEN'
    for ineligible in (replace(assessment, source_identity=''), replace(assessment, frequency='30m'),
                       replace(assessment, contract='JM2609'), replace(assessment, rule_version='o5'),
                       replace(assessment, cross_height=D('7.0124')),
                       replace(assessment, bar_end=PREV), replace(assessment, confirmed_at=at+timedelta(seconds=1))):
        assert evaluate_entry(replace(candidate, near_zero=ineligible)).status == 'WAIT_CONFIRMATION'


def test_intersection_uses_completed_predecessor_and_keeps_sign_separate_from_distance():
    sample = observation(dif=D(-8), dea=D(-10), previous_dif=D(-14), previous_dea=D(-12))
    decision = evaluate_entry(sample)
    assert decision.evidence.original_golden_cross_height == D(-11)
    assert decision.evidence.original_golden_cross_distance == D(11)
    assert decision.status == 'WAIT_CONFIRMATION'
    for incomplete in (replace(sample, previous_confirmed_at=AT), replace(sample, previous_source_identity=None),
                       replace(sample, frequency='30m'), replace(sample, completed=False)):
        assert evaluate_entry(incomplete).evidence.original_golden_cross_height is None
    with pytest.raises(ValueError, match='ORIGINAL_ENTRY_CROSS_PREFIX_CONFLICT'):
        evaluate_entry(replace(sample, previous_dif=D(-11)))

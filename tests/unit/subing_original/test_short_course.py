from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from guiyi_quant import subing_original_short_course as course


AT = datetime(2024, 1, 4, 1, 35, tzinfo=UTC)


def proof(frequency, end, *, last='97', contract='JM2405', product='jm'):
    interval = timedelta(minutes=int(frequency[:-1]))
    endpoints = tuple(end - interval * i for i in range(39, -1, -1))
    bars = tuple(course.CompletedBar(at, at, at.date(), Decimal('100'), Decimal('10')) for at in endpoints)
    bars = (*bars[:-1], replace(bars[-1], close=Decimal(last), volume=Decimal('30')))
    expected = tuple((bar.bar_end, bar.trading_day) for bar in bars)
    return dict(product=product, contract=contract, frequency=frequency, source_identity='proof',
                bars=bars, expected=expected, as_of=end)


def test_market_facts_and_explicit_premises():
    signal = course.market_facts(**proof('5m', AT))
    upper = course.market_facts(**proof('15m', AT - timedelta(minutes=5)))
    args = dict(as_of=AT, expected_higher_end=upper.bar.bar_end)
    assert (signal.cross, signal.cross_height, signal.volume_ratio) == ('DEATH', 0.0, Decimal('3'))
    assert signal.bar.close < signal.sma21 != Decimal(str(signal.ema21))
    strict = course.evaluate_course_short(signal, upper, **args)
    assert strict.status == 'WAIT_EVIDENCE' and strict.ma_context == 'BOTH_BELOW_SMA21'
    assert strict.unproven == ('SELECTED_SHORT_DIRECTION', 'NEAR_ZERO', 'MATERIAL_VOLUME')
    assert strict.conditional_action is None
    for given, action in [(course.CoursePremise(True, True, True), 'OPEN_SHORT'),
                          (course.CoursePremise(True, False, True), 'DO_NOT_OPEN_THIS_SETUP')]:
        decision = course.evaluate_course_short(signal, upper, premise=given, **args)
        assert decision.status == 'CONDITIONAL' and decision.conditional_action == action


def test_reduced_volume_has_no_course_action_and_cannot_confirm_expansion():
    data = proof('5m', AT)
    data['bars'] = (*data['bars'][:-1], replace(data['bars'][-1], volume=Decimal('8')))
    signal = course.market_facts(**data)
    end = AT - timedelta(minutes=5)
    upper = course.market_facts(**proof('15m', end))
    for supplied, reason in [(False, 'ACTION_WITHOUT_MATERIAL_VOLUME_UNPROVEN'),
                             (True, 'ACTUAL_VOLUME_DOES_NOT_EXPAND_VS_PREVIOUS')]:
        decision = course.evaluate_course_short(signal, upper, as_of=AT, expected_higher_end=end,
                                               premise=course.CoursePremise(True, True, supplied))
        assert decision.status == 'WAIT_EVIDENCE' and decision.reason == reason
        assert decision.conditional_action is None


def test_no_new_death_and_course_scope_are_separate():
    upper_end = AT - timedelta(minutes=5)
    signal = course.market_facts(**proof('5m', AT, last='100'))
    upper = course.market_facts(**proof('15m', upper_end))
    assert course.evaluate_course_short(signal, upper, as_of=AT, expected_higher_end=upper_end).status == 'DO_NOT_OPEN_THIS_SETUP'
    sa_signal = course.market_facts(**proof('5m', AT, product='sa', contract='SA2405'))
    sa_upper = course.market_facts(**proof('15m', upper_end, product='sa', contract='SA2405'))
    res = course.evaluate_course_short(sa_signal, sa_upper, as_of=AT, expected_higher_end=upper_end,
                                       premise=course.CoursePremise(True, True, True))
    assert (res.status, res.reason, res.conditional_action) == ('WAIT_EVIDENCE', 'COURSE_CONTEXT_ONLY', None)


def test_completed_prefix_rejects_missing_row_and_late_confirmation():
    data = proof('5m', AT)
    for bars in (data['bars'][:-2] + data['bars'][-1:],
                 data['bars'][:-1] + (replace(data['bars'][-1], confirmed_at=AT + timedelta(seconds=1)),)):
        with pytest.raises(ValueError, match='SHORT_COURSE_PREFIX_NOT_PROVEN'):
            course.market_facts(**(data | {'bars': bars}))


def test_strict_before_same_contract_period_and_expected_endpoint():
    end = AT - timedelta(minutes=5)
    signal = course.market_facts(**proof('5m', AT))
    for upper, expected in ((course.market_facts(**proof('15m', AT)), AT),
                            (course.market_facts(**proof('15m', end, contract='JM2409')), end),
                            (course.market_facts(**proof('5m', end)), end),
                            (course.market_facts(**proof('15m', end)), AT)):
        res = course.evaluate_course_short(signal, upper, as_of=AT, expected_higher_end=expected,
                                           premise=course.CoursePremise(True, True, True))
        assert res.reason == 'STRICT_BEFORE_SAME_CONTRACT_CONTEXT_UNPROVEN' and res.conditional_action is None

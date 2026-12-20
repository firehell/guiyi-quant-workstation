from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitState
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_entry22 import JM_LONG, PERIODS, UpperSlope22, review_period22, screen_jm_long
from guiyi_quant.subing_original_feature_review_v2 import CrossChartFacts
from guiyi_quant.subing_original_learned_entry import EntryFactors
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import SequenceFact
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation


AT = datetime(2026, 1, 30, 7, tzinfo=UTC)
BEFORE = AT - timedelta(minutes=30)
PRODUCT, CONTRACT, SEGMENT = 'jm', 'JM2605', 'checked-jm'
FLAT = DecisionState(PRODUCT, CONTRACT)
CURSOR = PriorityCursor(PRODUCT, CONTRACT, SEGMENT)
DAY = AT.date()


def fact(freq, role, side, *, end=AT, confirmed=None):
    return PeriodFact(PRODUCT, CONTRACT, freq, end, confirmed or end, f'{freq}:{role}:{end}', side, role)


def local(slope):
    cross = CrossChartFacts(JM_LONG, CONTRACT, AT, AT, 'local', 'previous', D('1.33'), D(1184), None, None, 'LOWER', D(20))
    return EntryFactors(cross, str(DAY), D(89), D(100), local_ema21_change=slope)


def upper_slope(freq, change, *, side='LONG', end=BEFORE, confirmed=None):
    earlier = end - timedelta(hours=1)
    return UpperSlope22(fact(freq, 'EMA_SIDE', side, end=end, confirmed=confirmed), earlier, earlier,
                        f'{freq}:{earlier}', D(100) + D(change), D(100))


def long_screen(slope=D(1), *, slopes=(1, -1), sides=('LONG', 'SHORT'), later_upper=None, choice=None):
    upper = tuple(upper_slope(freq, change, side=side)
                  for freq, change, side in zip(('30m', '60m'), slopes, sides))
    if later_upper is not None:
        upper += (later_upper,)
    return screen_jm_long(local(slope), as_of=AT, upper=upper, expected_prior=(('30m', BEFORE), ('60m', BEFORE)),
                          hypothetical_volume=choice)


def test_a16_compares_strict_prior_slopes_independently_of_price_sides():
    assert long_screen().reasons == ('A16_STRICT_PRIOR_30M_AND_60M_SLOPES_OPPOSE',)
    assert long_screen(sides=('LONG', 'LONG')).status == 'DO_NOT_OPEN'
    assert long_screen(slopes=(1, 1), sides=('SHORT', 'LONG')).status == 'WAIT_EVIDENCE'
    assert long_screen(slopes=(-1, -1)).reasons[0] == 'A16_BOTH_FALLING_ACTION_UNCONFIRMED'
    assert long_screen(slopes=(0, -1)).reasons[0] == 'A16_FLAT_UPPER_SLOPE_ACTION_UNCONFIRMED'
    co_complete = upper_slope('60m', -1, end=AT)
    late = upper_slope('60m', -1, confirmed=AT)
    stale = upper_slope('60m', -1, end=BEFORE - timedelta(hours=1))
    for invalid in (co_complete, late, stale):
        actual = long_screen(sides=('LONG',), later_upper=invalid)
        assert actual.status == 'WAIT_EVIDENCE'
        assert actual.reasons[0] == 'A16_STRICT_PRIOR_30M_AND_60M_SLOPES_UNPROVEN'
    with pytest.raises(ValueError, match='ENTRY22_INVALID_UPPER_FACT'):
        long_screen(later_upper=replace(co_complete, bar=replace(co_complete.bar, contract='JM2609')))
    with pytest.raises(ValueError, match='ENTRY22_INVALID_UPPER_FACT'):
        long_screen(later_upper=replace(co_complete, previous_bar_end=AT))


@pytest.mark.parametrize('slope', (D(-1), D(0)))
def test_j2_local_slope_veto_cannot_be_bypassed_by_volume(slope):
    for volume in (None, D(99), D(100), D(140)):
        result = long_screen(slope, slopes=(1, 1), choice=volume)
        assert (result.status, result.reasons, result.intent) == ('DO_NOT_OPEN', ('J2_LOCAL_EMA21_MUST_RISE',), None)
        assert result.counterfactual is (volume is not None)
        assert result.actual_volume == D(89)


def test_a18_lower_volume_permits_but_does_not_impose_observation_or_threshold():
    result = long_screen(slopes=(1, 1))
    assert (result.status, result.shrinkage_can_observe, result.intent) == ('WAIT_EVIDENCE', True, None)
    equal = long_screen(slopes=(1, 1), choice=D(100))
    assert (equal.status, equal.shrinkage_can_observe, equal.counterfactual) == ('WAIT_EVIDENCE', False, True)
    assert equal.evaluated_volume == D(100) and equal.actual_volume == D(89)
    assert long_screen(slope=None, slopes=(1, 1)).reasons[0] == 'LOCAL_EMA21_SLOPE_UNPROVEN'
    delayed = replace(local(D(-1)).cross, confirmed_at=AT + timedelta(minutes=1))
    assert screen_jm_long(replace(local(D(-1)), cross=delayed), as_of=AT).status == 'WAIT_EVIDENCE'


def _period(roles):
    return tuple(SequenceFact(fact(freq, role, side), DAY) for freq, role, side in roles)


def _review(items, *, state=FLAT, cursor=CURSOR, inventory=None, long_background=None):
    completed = _period((freq, 'EMA_SIDE', 'LONG') for freq in sorted(PERIODS))
    receipt = EndpointFinalization(PRODUCT, CONTRACT, SEGMENT, AT, DAY, AT, 'verified inventory',
                                   tuple(map(observation, completed + (items if inventory is None else inventory))))
    return review_period22(cursor, state, incoming=completed + items, background=(), segment=SEGMENT,
                           expected_frequency=PERIODS, endpoint=AT, as_of=AT, trading_day=DAY,
                           prior_trading_day=None, finalization=receipt, long_background=long_background)


def _holding(freq='1d'):
    return DecisionState(PRODUCT, CONTRACT, as_of=BEFORE, quantity=4,
                         period=HoldingPeriod(freq, freq, BEFORE),
                         exit_state=ExitState('existing', PRODUCT, CONTRACT, 'LONG', freq, BEFORE))


def test_a17_four_independent_qualifications_merge_once_on_full_batch():
    items = _period((freq, 'INDEPENDENT_ENTRY', 'LONG') for freq in sorted(PERIODS))
    partial = _review(items[:-1], inventory=items)
    assert (partial.status, partial.cursor) == ('WAIT_INCOMPLETE_ENDPOINT', CURSOR)
    raw_only = _review(_period((freq, 'MACD_CROSS', 'LONG') for freq in sorted(PERIODS)))
    assert (raw_only.status, raw_only.raw_relation) == ('WAIT_EVIDENCE', 'SAME_SIDE')
    decision = _review(tuple(reversed(items)), cursor=partial.cursor, inventory=items)
    assert (decision.status, decision.quantity, decision.managing_frequency, decision.intent) == ('OPEN_ONCE', 4, '1d', None)
    assert _review(items, cursor=decision.cursor).status == 'REPLAY_NO_CHANGE'
    assert _review(items, state=_holding()).status == 'KEEP_POSITION'


def test_a17_reverse_depends_on_position_and_management_period_and_no_duplicate_exit():
    daily = _period((('1d', 'MACD_CROSS', 'SHORT'),))
    low = _period((('15m', 'MACD_CROSS', 'SHORT'),))
    assert _review(daily).status == 'WAIT_EVIDENCE'
    bearish = _period((freq, 'INDEPENDENT_ENTRY', 'SHORT') for freq in sorted(PERIODS))
    assert _review(bearish + daily).status == 'WAIT_EVIDENCE'
    direction = fact('1d', 'REVIEWED_DIRECTION', 'LONG', end=BEFORE)
    assert _review(daily, long_background=direction).status == 'KEEP_FLAT'
    assert _review(low, long_background=direction).status == 'WAIT_EVIDENCE'
    with pytest.raises(ValueError, match='ENTRY22_INVALID_LONG_BACKGROUND'):
        _review(daily, long_background=replace(direction, confirmed_at=AT))
    held = _holding()
    reduced = _review(daily, state=held)
    assert (reduced.status, reduced.quantity, reduced.intent, held.quantity) == ('REDUCE_EXISTING', 1, None, 4)
    assert _review(daily, state=held, cursor=reduced.cursor).status == 'REPLAY_NO_CHANGE'
    assert _review(low, state=held).status == _review(daily, state=_holding('15m')).status == 'WAIT_EVIDENCE'
    assert _review(daily, state=replace(held, quantity=1)).reasons == ('A17_ONE_LOT_CLEAR_UNCONFIRMED',)
    protection = _period((('1d', 'EXIT_ONLY', 'LONG'),))
    assert _review(daily + protection, state=held).status == 'WAIT_EVIDENCE'

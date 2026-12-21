from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitObligation, ExitState
from guiyi_quant.subing_original.holding import JM_LONG_15M_HANDOVER, HoldingPeriod
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import JM_SCOPE, SequenceFact, StandingEvidence
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation, review_priority


AT = datetime(2026, 1, 5, 2, tzinfo=UTC)
D1 = AT - timedelta(days=3)
TICK = timedelta(microseconds=1)
CURSOR = PriorityCursor('jm', 'JM2605', 'proof-segment')
FLAT = DecisionState('jm', 'JM2605')


def fact(freq, role='EMA_SIDE', side='LONG', *, at=AT, source=None):
    return SequenceFact(PeriodFact('jm', 'JM2605', freq, at, at+TICK, source or f'{freq}:{role}:{at}', side, role),
                        at.date())


def run(*facts, expected=('15m', '30m'), cursor=CURSOR, state=FLAT, endpoint=AT, **extra):
    return review_priority(cursor, state, **(dict(segment='proof-segment', incoming=facts, background=(),
                                                 endpoint=endpoint, as_of=endpoint+TICK, trading_day=AT.date(),
                                                 finalization=finalized(*dict.fromkeys(facts), endpoint=endpoint),
                                                 expected_frequency=frozenset(expected), prior_trading_day=D1.date())
                                              | extra))


def finalized(*facts, endpoint=AT):
    return EndpointFinalization('jm', 'JM2605', 'proof-segment', endpoint, AT.date(), endpoint+TICK,
                                'upstream-finalized', tuple(observation(item) for item in facts))


def test_incomplete_cohort_cannot_choose_first_arrival_or_skip_endpoint():
    short = fact('15m', 'INDEPENDENT_ENTRY', 'SHORT')
    long = fact('30m', 'INDEPENDENT_ENTRY')
    full = (fact('15m'), fact('30m'), short, long)
    partial = run(*full[:-1], finalization=finalized(*full))
    assert (partial.cursor, partial.status, partial.sequence) == (CURSOR, 'WAIT_INCOMPLETE_ENDPOINT', None)
    assert run(*full, finalization=None).status == 'WAIT_ENDPOINT_FINALIZATION'
    assert run(*full[:-1], finalization=replace(finalized(*full), finalized_at=AT+TICK*2)).status == 'WAIT_ENDPOINT_FINALIZATION'
    with pytest.raises(ValueError, match='ENDPOINT_DISCONTINUITY'):
        run(fact('15m', at=AT+timedelta(minutes=15)), expected=('15m',), cursor=partial.cursor,
            endpoint=AT+timedelta(minutes=15), expected_previous_endpoint=AT)
    completed = run(*reversed(full), finalization=finalized(*full))
    assert completed.sequence.entry.status == 'WAIT_EVIDENCE'
    assert 'INDEPENDENT_ENTRY_OPPOSITE_SIDES' in completed.sequence.conflicts


def test_same_side_distinct_frequencies_are_not_deduplicated():
    items = (fact('15m'), fact('30m'), fact('15m', 'MACD_CROSS'), fact('30m', 'MACD_CROSS'))
    first = run(*items, items[-1])
    assert first.repeated_observations == 1
    assert len(first.sequence.crosses) == 2
    assert first.sequence.entry.status == 'WAIT_EVIDENCE'
    assert 'CO_COMPLETED_CROSS_SAME_SIDE' in first.sequence.conflicts
    repeat = run(*reversed(items), cursor=first.cursor)
    assert (repeat.status, repeat.cursor, repeat.sequence) == ('REPLAY_NO_CHANGE', first.cursor, None)
    assert repeat.repeated_observations == 4
    changed = replace(items[-1], fact=replace(items[-1].fact, side='SHORT'))
    with pytest.raises(ValueError, match='CLOSED_ENDPOINT_CONFLICT'):
        run(*items[:-1], changed, cursor=first.cursor)
    renamed = replace(items[-1], fact=replace(items[-1].fact, source_identity='different-source'))
    with pytest.raises(ValueError, match='EVENT_NOT_FINALIZED'):
        run(*items[:-1], renamed, cursor=first.cursor, finalization=finalized(*items))
    with pytest.raises(ValueError, match='CLOSED_ENDPOINT_CONFLICT'):
        run(*items[:-1], renamed, cursor=first.cursor)
    later = AT+timedelta(minutes=15)
    successive = run(fact('15m', at=later), fact('15m', 'MACD_CROSS', at=later), expected=('15m',),
                     endpoint=later, cursor=first.cursor, expected_previous_endpoint=AT)
    assert successive.status == 'REVIEWED' and len(successive.cursor.closed) == 2


def test_same_endpoint_direction_is_not_strict_prior_context():
    start = fact('15m', 'INDEPENDENT_ENTRY')
    earlier = fact('30m', side='SHORT', at=AT-timedelta(minutes=30))
    options = dict(background=(earlier,), prior_endpoints=((AT, '30m', earlier.fact.bar_end),))
    result = run(fact('15m'), fact('30m'), start, **options).sequence
    thirty = next(check for check in result.comparisons if check.frequency == '30m')
    assert (thirty.relation, thirty.prior, thirty.co_completed) == ('OPPOSES', earlier.fact, (fact('30m').fact,))
    with pytest.raises(ValueError, match='STRICT_PRIOR_BACKGROUND'):
        run(fact('15m'), fact('30m'), start, background=(fact('30m'),))


def test_scoped_course_conflict_and_weak_day_exception():
    mixed = run(fact('5m'), fact('15m'), fact('5m', 'INDEPENDENT_ENTRY'),
                fact('5m', 'REVIEWED_DIRECTION'), fact('15m', 'REVIEWED_DIRECTION', 'SHORT'),
                expected=('5m', '15m'), scope='COURSE_5M_15M_RESONANCE').sequence
    assert mixed.entry.status == 'NO_NEW_ENTRY'
    entry = fact('15m', 'INDEPENDENT_ENTRY')
    options = dict(expected=('15m',), background=(fact('1d', side='SHORT', at=D1),), scope=JM_SCOPE)
    unknown = run(fact('15m'), entry, **options).sequence
    assert unknown.entry.status == 'WAIT_EVIDENCE'
    standing = StandingEvidence('jm', 'JM2605', '15m', AT, AT+TICK, 'shape', 'ESTABLISHED_ABOVE_RISING_EMA')
    established = run(fact('15m'), entry, standing=standing, **options).sequence
    assert established.entry.status == 'RECHECK_ENTRY'
    invalid = run(fact('15m'), entry, standing=replace(standing, confirmed_at=AT+TICK*2), **options).sequence
    assert invalid.entry.status == 'WAIT_EVIDENCE'


def test_exit_obligation_keeps_priority_through_delivery_retry():
    started = AT-timedelta(hours=1)
    period = HoldingPeriod('15m', '30m', started, JM_LONG_15M_HANDOVER)
    obligation = ExitObligation('clear', 'position', 'JM2605', 'CLEAR', 4, 4, AT+TICK, ('why',), ('source',))
    held = ExitState('position', 'jm', 'JM2605', 'LONG', '30m', started, pending=obligation)
    state = replace(FLAT, quantity=4, period=period, exit_state=held)
    lower = fact('15m', 'MACD_CROSS', 'SHORT')
    items = (fact('15m'), fact('30m'), lower, fact('30m', 'EXIT_ONLY'), fact('15m', 'INDEPENDENT_ENTRY', 'SHORT'))
    first = run(*items, state=state, scope=JM_SCOPE)
    assert first.sequence.entry.exit_obligation == obligation
    assert first.sequence.management == 'PRESERVE_EXIT_UNTIL_FILL'
    assert first.sequence.lower_period_warnings == (lower.fact,)
    assert run(*items, cursor=first.cursor, state=state, scope=JM_SCOPE).sequence is None
    assert state.exit_state.pending == obligation

from dataclasses import replace
from datetime import timedelta

import pytest

from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitState
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_entry27 import PullbackSupport
from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor
from guiyi_quant.subing_original_entry29 import AdjacentAverage, evaluate_entry, review_adjacent_short, review_period29
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import SequenceFact
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation
from tests.unit.subing_original.test_original_entry28 import AT, average, market


def adjacent(local, frequency, **options):
    prior = average(local, frequency, **options)
    return AdjacentAverage(prior.bar.bar_end, prior)


@pytest.mark.parametrize(('local', 'upper', 'product'), [('15m', '30m', 'jm'), ('30m', '60m', 'jm'),
                                                         ('30m', '60m', 'sa'), ('60m', '1d', 'jm')])
def test_a27_follows_adjacent_price_even_when_its_slope_falls(local, upper, product):
    target = market(frequency=local, product=product)
    facts = EntryFacts(target, 'SHORT', 'EMA21')
    anchor = GeometryAnchor('old-near', market(-1, frequency=local, product=product, height='-4'), 'SHORT', 'NEAR')
    above = adjacent(target, upper, close='1', slope='-1')
    below = adjacent(target, upper, close='-1', slope='1')
    assert review_adjacent_short(facts, above).frequency == upper
    assert evaluate_entry(facts, (anchor,), adjacent=above, as_of=AT).reason == 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
    result = evaluate_entry(facts, (anchor,), adjacent=below, as_of=AT)
    assert result.action == 'OPEN_SHORT'
    assert result.intent is None


def test_a27_missing_equal_stale_wrong_contract_wrong_period_and_same_end_abstain():
    local = market()
    facts = EntryFacts(local, 'SHORT', 'EMA21')
    anchor = GeometryAnchor('old-near', market(-1, height='-4'), 'SHORT', 'NEAR')
    valid = adjacent(local, '60m')
    equality = adjacent(local, '60m', close='0')
    assert evaluate_entry(facts, (anchor,), adjacent=equality, as_of=AT).reason == 'A27_ADJACENT_UPPER_CLOSE_AT_AVERAGE'
    wrong_contract = replace(valid, average=replace(valid.average, bar=replace(valid.average.bar, contract='JM2601')))
    previous_but_stale = replace(valid, expected_end=valid.expected_end + timedelta(minutes=15))
    confirmed_too_late = replace(valid, average=replace(valid.average, bar=replace(valid.average.bar, confirmed_at=AT)))
    for invalid in (None, wrong_contract, previous_but_stale, confirmed_too_late,
                    adjacent(local, '1d', close='-1'), adjacent(local, '60m', minutes=0)):
        assert evaluate_entry(facts, (anchor,), adjacent=invalid, as_of=AT).reason == 'A27_STRICT_PRIOR_ADJACENT_PRICE_REQUIRED'
    assert evaluate_entry(facts, (anchor,), adjacent=valid, as_of=AT - timedelta(microseconds=1)).action == 'WAIT_EVIDENCE'


def test_a25_u01_prior_daily_must_be_witnessed_and_5m_keeps_old_scope():
    short = market(frequency='60m')
    daily_above = adjacent(short, '1d', close='7.628604')
    facts = EntryFacts(short, 'SHORT', 'EMA21', (daily_above.average,))
    assert evaluate_entry(facts, (), as_of=AT, adjacent=daily_above).action == 'DO_NOT_OPEN'
    assert evaluate_entry(facts, (), as_of=AT).reason == 'A27_STRICT_PRIOR_ADJACENT_PRICE_REQUIRED'

    five = market(frequency='5m')
    target = EntryFacts(five, 'SHORT', 'SMA21')
    anchor = GeometryAnchor('old-near', market(-1, frequency='5m', height='-4'), 'SHORT', 'NEAR')
    unapproved_gate = adjacent(five, '15m', close='9')
    assert review_adjacent_short(target, unapproved_gate).status == 'A27_ADJACENT_PERIOD_UNCONFIRMED'
    assert evaluate_entry(target, (anchor,), adjacent=unapproved_gate, as_of=AT).action == 'OPEN_SHORT'
    flat = replace(target, market=replace(five, previous_local_ema=five.local_ema))
    assert evaluate_entry(flat, (), adjacent=unapproved_gate, as_of=AT).reason == 'A24_FLAT_SHORT_AVERAGE_WAIT'


def test_opened_jm15_scope_does_not_inherit_other_geometry_or_overwrite_batch28():
    from guiyi_quant.subing_original_entry28 import evaluate_entry as old_entry

    local = market(frequency='15m')
    facts = EntryFacts(local, 'SHORT', 'EMA21')
    upper = adjacent(local, '30m')
    wrong_side = GeometryAnchor('old-long', market(-1, frequency='15m', height='-4'), 'LONG', 'NEAR')
    wrong_period = GeometryAnchor('old-short-30', market(-1, height='-4'), 'SHORT', 'NEAR')
    assert evaluate_entry(facts, (wrong_side, wrong_period), as_of=AT, adjacent=upper).reason == 'A24_SIGNED_GEOMETRY_UNPROVEN'
    flat = replace(facts, market=replace(local, previous_local_ema=local.local_ema))
    assert evaluate_entry(flat, (), as_of=AT, adjacent=upper).reason == 'A24_FLAT_SHORT_AVERAGE_WAIT'
    rising = replace(facts, market=replace(local, previous_local_ema=local.local_ema - 1))
    assert evaluate_entry(rising, (), as_of=AT, adjacent=upper).reason == 'LOCAL_AVERAGE_NOT_WITH_TRADE'
    same_scope = replace(wrong_side, side='SHORT')
    assert old_entry(facts, (same_scope,), as_of=AT).reason == 'REVIEWED_SCOPE_REQUIRED'


def _close(state, frequencies, qualified, *, opposing=None):
    def fact(frequency, role, side):
        return SequenceFact(PeriodFact('jm', 'JM2605', frequency, AT, AT, f'{frequency}:{role}', side, role), AT.date())

    incoming = tuple(fact(freq, role, 'SHORT' if freq == opposing else 'LONG')
                     for freq in frequencies for role in ('EMA_SIDE', 'MACD_CROSS'))
    incoming += tuple(fact(freq, 'INDEPENDENT_ENTRY', 'LONG') for freq in qualified)
    cursor = PriorityCursor('jm', 'JM2605', 'segment')
    receipt = EndpointFinalization('jm', 'JM2605', 'segment', AT, AT.date(), AT, 'clock', tuple(map(observation, incoming)))
    options = dict(incoming=incoming, background=(), endpoint=AT, as_of=AT, trading_day=AT.date(),
                   expected_frequency=frozenset(frequencies), prior_trading_day=None, finalization=receipt, segment='segment')
    return cursor, options


@pytest.mark.parametrize(('periods', 'manager', 'quantity'), [(('15m', '30m'), '30m', None),
                                                               (('15m', '30m', '60m'), '60m', None),
                                                               (('15m', '30m', '60m', '1d'), '1d', 4)])
def test_a26_opens_once_selects_largest_and_ignores_replayed_clocks(periods, manager, quantity):
    flat = DecisionState('jm', 'JM2605')
    cursor, options = _close(flat, periods, periods)
    collision, finding = review_period29(cursor, flat, **options)
    assert (finding.action, finding.openings, finding.managing_frequency, finding.requested_quantity, finding.intent) == (
        'A26_OPEN_ONCE_MANAGED_BY_LARGEST', 1, manager, quantity, None)
    _, repeated = review_period29(collision.finalized.cursor, flat, **options)
    assert (repeated.action, repeated.openings) == ('REPLAY_NO_CHANGE', 0)


def test_a26_same_end_raw_crossover_and_opposite_cross_do_not_open():
    flat = DecisionState('jm', 'JM2605')
    cursor, options = _close(flat, ('15m', '30m'), ())
    assert review_period29(cursor, flat, **options)[1].openings == 0
    cursor, options = _close(flat, ('15m', '30m', '60m'), ('15m', '30m'), opposing='60m')
    assert review_period29(cursor, flat, **options)[1].action == 'WAIT_OPPOSITE_PERIOD_CROSSES'


def test_later_qualified_upper_retains_manager_and_a22_never_adds():
    before = AT - timedelta(minutes=15)
    held = DecisionState('jm', 'JM2605', as_of=before, quantity=4, period=HoldingPeriod('15m', '15m', before),
                         exit_state=ExitState('position', 'jm', 'JM2605', 'LONG', '15m', before))
    cursor, options = _close(held, ('15m', '30m'), ('30m',))
    _, later = review_period29(cursor, held, **options)
    assert (later.action, later.managing_frequency, later.handover_candidate, later.openings, held.quantity) == (
        'KEEP_ACTIVE_MANAGER_USE_EXISTING_HANDOVER_RULE', '15m', '30m', 0, 4)
    cursor, same = _close(held, ('15m',), ('15m',))
    support = PullbackSupport('jm', 'JM2605', '15m', AT, AT, 'verified:pullback')
    _, added = review_period29(cursor, held, **same, verified_pullback_support=support)
    assert (added.action, added.openings, added.intent, held.quantity) == ('OBSERVE_PULLBACK_NO_AUTOMATIC_ADD', 0, None, 4)

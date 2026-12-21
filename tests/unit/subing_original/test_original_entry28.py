from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitState
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_entry27 import PullbackSupport, ShortFacts
from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor, PriorAverage, evaluate_entry, review_period28
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import SequenceFact
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation


AT = datetime(2026, 2, 2, 1, 30, tzinfo=UTC)


def market(day=0, *, height='-3', frequency='30m', product='jm'):
    at = AT + timedelta(days=day)
    before = at - timedelta(minutes=int(frequency[:-1]))
    contract = f'{product.upper()}2605'
    return ShortFacts(product, contract, frequency, at.date(), at, at, before, before,
                      f'{contract}:{frequency}:{at}', f'{contract}:{frequency}:{before}', D(height), D(990),
                      D(1000), D(1001), 'UNPROVEN', D(85), D(100))


def average(local, frequency, *, close='-2', slope='-1', minutes=60):
    prior = local.bar_end - timedelta(minutes=minutes)
    bar = PeriodFact(local.product, local.contract, frequency, prior, prior, f'prior:{frequency}:{prior}', None, 'EMA_SIDE')
    return PriorAverage(bar, D(slope), D(close))


def test_a23_opens_for_lower_equal_and_higher_volume_without_intents():
    local = market(frequency='15m')
    local = replace(local, previous_local_ema=D(999))
    facts = EntryFacts(local, 'LONG', 'EMA21', tuple(average(local, freq) for freq in ('30m', '60m')))
    peer = GeometryAnchor('near', market(-1, frequency='15m', height='-4'), 'LONG', 'NEAR')
    separate = tuple(evaluate_entry(facts, (peer,), as_of=AT, hypothetical_volume=qty)
                     for qty in (None, D(100), D(105), D(42)))
    assert {result.action for result in separate} == {'OPEN_LONG'}
    assert [result.volume_ratio for result in separate] == ['17/20', '1', '21/20', '21/50']
    assert [result.counterfactual for result in separate] == [False, True, True, True]
    assert all(result.intent is None for result in separate)
    opposing = replace(facts, prior=(average(local, '30m', slope='1'), average(local, '60m')))
    assert evaluate_entry(opposing, (peer,), as_of=AT).reason == 'A16_OPPOSITE_30M_AND_60M_AVERAGES'


def test_a24_no_transfer_between_scopes_same_day_or_future_when_requested():
    target = EntryFacts(market(), 'SHORT', 'EMA21')
    shadow = replace(market(-1, height='-8'), source=target.market.source)
    altered_id = replace(market(height='-8'), trading_day=market(-1).trading_day, source='same-physical-chart')
    peers = tuple(GeometryAnchor(key, facts, side, 'NEAR') for key, facts, side in (
        ('same-day', replace(market(height='-6'), bar_end=AT + timedelta(hours=1), confirmed_at=AT + timedelta(hours=1)), 'SHORT'),
        ('same-source', shadow, 'SHORT'), ('same-physical', altered_id, 'SHORT'),
        ('wrong-product', market(-1, product='sa', height='-10'), 'SHORT'),
        ('wrong-period', market(-1, frequency='60m', height='-10'), 'SHORT'),
        ('wrong-direction', market(-1, height='-10'), 'LONG'), ('wrong-sign', market(-1, height='10'), 'SHORT'),
        ('confirmed-too-late', replace(market(-1, height='-4'), confirmed_at=AT), 'SHORT'),
        ('future', market(1, height='-4'), 'SHORT'),
    ))
    retrospective = evaluate_entry(target, peers, as_of=AT, before_target_day=False)
    assert (retrospective.action, retrospective.near_donors) == ('OPEN_SHORT', ('confirmed-too-late', 'future'))
    assert evaluate_entry(target, peers, as_of=AT, before_target_day=True).action == 'WAIT_EVIDENCE'
    assert evaluate_entry(target, peers, as_of=AT - timedelta(microseconds=1)).action == 'WAIT_EVIDENCE'
    continuous = replace(target, market=replace(target.market, contract='JM9999'))
    assert evaluate_entry(continuous, peers, as_of=AT).reason == 'COMPLETED_PHYSICAL_PREFIX_AND_AVERAGE_REQUIRED'


def test_a24_requires_agreement_of_point_and_relative_distances_and_detects_conflict():
    target = EntryFacts(market(), 'SHORT', 'EMA21')
    high_price = GeometryAnchor('split-distances', replace(market(-1, height='-4'), close=D(2000)), 'SHORT', 'NEAR')
    assert evaluate_entry(target, (high_price,), as_of=AT).geometry == 'UNPROVEN'
    near = GeometryAnchor('near', market(-1, height='-4'), 'SHORT', 'NEAR')
    far = GeometryAnchor('far', market(-2, height='-2'), 'SHORT', 'FAR')
    finding = evaluate_entry(target, (far, near), as_of=AT)
    assert (finding.action, finding.geometry, finding.near_donors, finding.far_donors) == (
        'WAIT_EVIDENCE', 'CONFLICT', ('near',), ('far',))
    assert evaluate_entry(target, (far,), as_of=AT).action == 'DO_NOT_OPEN'
    zero = replace(target, market=replace(target.market, height=D(0)))
    assert evaluate_entry(zero, (near, far), as_of=AT).geometry == 'UNPROVEN'


def test_short_flat_wait_and_new_a25_price_side_stay_in_their_reviewed_scope():
    local = market(frequency='60m')
    peer = GeometryAnchor('near', market(-1, frequency='60m', height='-4'), 'SHORT', 'NEAR')
    target = EntryFacts(local, 'SHORT', 'EMA21', (average(local, '1d', close='1', slope='-1'),))
    assert evaluate_entry(target, (peer,), as_of=AT).reason == 'A25_PRIOR_DAILY_CLOSE_ABOVE_AVERAGE'
    target_below = replace(target, prior=(average(local, '1d', close='-1', slope='1'),))
    assert evaluate_entry(target_below, (peer,), as_of=AT).action == 'OPEN_SHORT'
    at_same_time = replace(target, prior=(average(local, '1d', close='-1', minutes=0),))
    assert evaluate_entry(at_same_time, (peer,), as_of=AT).reason == 'A25_STRICT_PRIOR_DAILY_PRICE_REQUIRED'
    wrong_contract = replace(target, prior=(replace(target.prior[0],
                                                   bar=replace(target.prior[0].bar, contract='JM2601')),))
    assert evaluate_entry(wrong_contract, (peer,), as_of=AT).action == 'WAIT_EVIDENCE'
    flat = replace(target, market=replace(local, previous_local_ema=local.local_ema))
    assert evaluate_entry(flat, (peer,), as_of=AT).reason == 'A24_FLAT_SHORT_AVERAGE_WAIT'
    lower = market()
    lower_peer = replace(peer, market=market(-1, height='-4'))
    lower_target = EntryFacts(lower, 'SHORT', 'EMA21', (average(lower, '1d', close='1'),))
    assert evaluate_entry(lower_target, (lower_peer,), as_of=AT).action == 'OPEN_SHORT'


@pytest.mark.parametrize(('qualified', 'competing', 'expected'), [(True, False, 'REVIEW_TWO_RECENT_QUALIFIED_PERIODS'),
                                                                  (False, False, 'WAIT_INDEPENDENT_ENTRY_QUALIFICATION'),
                                                                  (True, True, 'WAIT_OPPOSITE_PERIOD_CROSSES')])
def test_a21_recent_pair_requires_qualified_entries_and_a22_retains_held_quantity(qualified, competing, expected):
    def fact(frequency, role, side='LONG'):
        return SequenceFact(PeriodFact('jm', 'JM2605', frequency, AT, AT, f'{frequency}:{role}', side, role), AT.date())

    frequencies = frozenset(('15m', '30m'))
    roles = ('EMA_SIDE', 'MACD_CROSS', 'INDEPENDENT_ENTRY') if qualified else ('EMA_SIDE', 'MACD_CROSS')
    packet = tuple(fact(frequency, role) for frequency in sorted(frequencies) for role in roles)
    if competing:
        frequencies |= {'60m'}
        packet += (fact('60m', 'EMA_SIDE', 'SHORT'), fact('60m', 'MACD_CROSS', 'SHORT'))
    receipt = EndpointFinalization('jm', 'JM2605', 'segment', AT, AT.date(), AT, 'clock', tuple(map(observation, packet)))
    options = dict(incoming=packet, background=(), endpoint=AT, as_of=AT, trading_day=AT.date(),
                   expected_frequency=frequencies, prior_trading_day=None, finalization=receipt, segment='segment')
    cursor = PriorityCursor('jm', 'JM2605', 'segment')
    flat = DecisionState('jm', 'JM2605')
    collision, result = review_period28(cursor, flat, **options)
    assert (result.action, result.recent_frequencies, result.intent) == (expected, ('15m', '30m') if qualified and not competing else (), None)
    assert review_period28(collision.finalized.cursor, flat, **options)[1].action != expected
    before = AT - timedelta(hours=1)
    held = DecisionState('jm', 'JM2605', as_of=before, quantity=4, period=HoldingPeriod('15m', '15m', before),
                         exit_state=ExitState('position', 'jm', 'JM2605', 'LONG', '15m', before))
    support = PullbackSupport('jm', 'JM2605', '15m', AT, AT, 'verified:pullback')
    _, result = review_period28(cursor, held, verified_pullback_support=support, **options)
    assert result.action == 'OBSERVE_PULLBACK_NO_AUTOMATIC_ADD'
    assert held.quantity == 4 and held.period.active_frequency == '15m' and result.intent is None

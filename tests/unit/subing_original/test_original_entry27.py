from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitState
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_entry27 import (
    Anchor, PullbackSupport, ShortFacts, management_reverse_action, research_short, review_period27, strict_short,
)
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import SequenceFact
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation
from scripts.research.subing_original_entry27 import _duration, _parse_sessions, _parse_u01


AT = datetime(2026, 2, 2, 1, 30, tzinfo=UTC)


def facts(days=0, *, height='-3', volume='125', duration=(30, 30, False), product='jm'):
    at = AT + timedelta(days=days)
    before = at - timedelta(minutes=30)
    contract = 'JM2605' if product == 'jm' else 'SA2605'
    return ShortFacts(product, contract, '30m', at.date(), at, at, before, before,
                      f'{contract}:{at}', f'{contract}:{before}', D(height), D(990), D(1000), D(1001),
                      'BELOW_FALLING', D(volume), D(100), duration)


def test_only_verified_positive_slope_is_original_refusal():
    rising = replace(facts(), previous_local_ema=D(999))
    assert strict_short(rising, as_of=AT).action == 'DO_NOT_OPEN'
    assert strict_short(rising, as_of=AT - timedelta(microseconds=1)).action == 'WAIT_EVIDENCE'
    assert strict_short(replace(rising, previous_local_ema=D(1000)), as_of=AT).action == 'WAIT_EVIDENCE'
    assert strict_short(replace(rising, previous_source=rising.source), as_of=AT).action == 'WAIT_EVIDENCE'
    assert strict_short(replace(rising, frequency='15m'), as_of=AT).action == 'WAIT_EVIDENCE'


def test_research_holds_out_same_day_and_keeps_equal_and_actual_separate():
    target = facts()
    peers = (Anchor('left', facts(-2, height='-5', volume='120'), 'NEAR', 'OPEN_SHORT', 'OPEN_SHORT'),
             Anchor('right', facts(-1, height='-6', volume='130'), 'NEAR', 'OPEN_SHORT', 'DO_NOT_OPEN'),
             Anchor('same-day', replace(facts(1, height='-10', volume='125'), trading_day=AT.date()),
                    'NEAR', 'DO_NOT_OPEN', 'DO_NOT_OPEN'),
             Anchor('wrong-product', facts(-1, height='-10', volume='125', product='sa'), 'NEAR', 'OBSERVE', None),
             Anchor('wrong-side-of-zero', facts(-2, height='8', volume='125'), 'NEAR', 'OBSERVE', None))
    actual = research_short(target, peers, as_of=AT)
    equal = research_short(target, peers, as_of=AT, lane='equal')
    assert (actual.action, actual.donors, actual.intent) == ('OPEN_SHORT', ('left', 'right'), None)
    assert (equal.action, equal.reason, equal.intent) == ('WAIT_EVIDENCE', 'CONFLICTING_OBSERVED_ACTION_RANGES', None)
    assert research_short(replace(target, volume=D(140)), peers, as_of=AT).action == 'WAIT_EVIDENCE'
    assert research_short(target, peers[:1], as_of=AT).action == 'WAIT_EVIDENCE'


def test_authoritative_bucket_pair_changes_comparability_and_far_needs_declining_context():
    target = facts()
    peer = Anchor('legal-tail', facts(-1, height='-5', duration=(30, 15, False)), 'NEAR', 'OPEN_SHORT', None)
    assert research_short(target, (peer,), as_of=AT).action == 'OPEN_SHORT'
    assert research_short(target, (peer,), as_of=AT, match_duration=True).action == 'WAIT_EVIDENCE'
    context = facts(-1, height='-6', volume='100')
    rising = Anchor('positive-slope-confound', replace(context, previous_local_ema=D(990)), 'FAR', 'DO_NOT_OPEN', None)
    distant = replace(target, height=D(-10))
    assert research_short(distant, (rising,), as_of=AT).reason == 'FAR_ACTION_NOT_ISOLATED_FROM_OTHER_VETOES'
    assert research_short(distant, (replace(rising, facts=context),), as_of=AT).action == 'DO_NOT_OPEN'


@pytest.mark.parametrize(('side', 'cross'), (('LONG', 'SHORT'), ('SHORT', 'LONG')))
def test_a20_current_manager_only_and_last_hand_is_retained(side, cross):
    names = dict(position_side=side, active_frequency='30m', cross_side=cross)
    def action(quantity, completed_frequency='30m', existing_exit=False):
        return management_reverse_action(quantity=quantity, completed_frequency=completed_frequency,
                                         existing_exit=existing_exit, **names)

    assert action(3) == 'REDUCE_ONE'
    assert action(1) == 'WAIT_MANAGEMENT_EMA'
    assert action(3, '15m') == 'NO_REVERSE_ACTION'
    assert action(3, existing_exit=True) == 'KEEP_EXISTING_EXIT'


def test_partial_same_side_and_add_remain_gated_by_separate_evidence():
    def step(frequency, role):
        return SequenceFact(PeriodFact('jm', 'JM2605', frequency, AT, AT, f'{frequency}:{role}', 'LONG', role), AT.date())

    frequency = frozenset(('15m', '30m'))
    packet = tuple(step(freq, role) for freq in sorted(frequency) for role in ('EMA_SIDE', 'MACD_CROSS', 'INDEPENDENT_ENTRY'))
    finalization = EndpointFinalization('jm', 'JM2605', 'segment', AT, AT.date(), AT, 'clock', tuple(map(observation, packet)))
    options = dict(incoming=packet, background=(), endpoint=AT, as_of=AT, trading_day=AT.date(),
                   expected_frequency=frequency, prior_trading_day=None, finalization=finalization, segment='segment')
    cursor = PriorityCursor('jm', 'JM2605', 'segment')
    flat = DecisionState('jm', 'JM2605')
    assert review_period27(cursor, flat, **options)[1] == 'WAIT_RECENT_ONE_OR_TWO_PERIOD_SELECTION'
    before = AT - timedelta(hours=1)
    held = DecisionState('jm', 'JM2605', as_of=before, quantity=3, period=HoldingPeriod('15m', '15m', before),
                         exit_state=ExitState('position', 'jm', 'JM2605', 'LONG', '15m', before))
    assert review_period27(cursor, held, **options)[1] == 'KEEP_POSITION_NO_CONFIRMED_PULLBACK_SUPPORT'
    support = PullbackSupport('jm', 'JM2605', '15m', AT, AT, 'verified:pullback')
    assert review_period27(cursor, held, verified_pullback_support=support, **options)[1] == (
        'RECHECK_ADD_ONLY_QUANTITY_AND_TRIGGER_UNPROVEN')
    with pytest.raises(ValueError, match='ENTRY27_PULLBACK_SUPPORT_IDENTITY_OR_CLOCK'):
        review_period27(cursor, held, verified_pullback_support=replace(support, frequency='30m'), **options)


def test_session_proof_cannot_change_an_answered_physical_endpoint():
    at = AT + timedelta(minutes=15)
    day = at.date().isoformat()
    targets = {('SA2605', '30m', day, at)}
    record = dict(contract='SA2605', frequency='30m', day=day, cutoff=at.isoformat(),
                  sessions=[((AT - timedelta(minutes=30)).isoformat(), at.isoformat())],
                  endpoints=[(AT.isoformat(), day), (at.isoformat(), day)])
    assert set(_parse_sessions([record], targets, product='sa')) == {('sa', *key) for key in targets}
    with pytest.raises(ValueError, match='ENTRY27_ENDS_NOT_AUTHORITATIVE'):
        _parse_sessions([dict(record, endpoints=record['endpoints'][1:])], targets, product='sa')
    with pytest.raises(ValueError, match='ENTRY27_SESSION_TARGET_SCOPE'):
        _parse_sessions([dict(record, contract='SA2601')], targets, product='sa')


def test_u01_completed_pair_requires_adjacent_trading_days_and_actual_endpoints():
    earlier = AT - timedelta(days=3)

    def record(at, offset):
        day = at.date().isoformat()
        return dict(contract='JM2305', frequency='60m', cutoff=at.isoformat(), day=day,
                    sessions=[((at - timedelta(minutes=offset)).isoformat(), at.isoformat())],
                    endpoints=[(at.isoformat(), day)])

    records = [record(earlier, 30), record(AT, 60)]
    targets = {('JM2305', '60m', row['day'], datetime.fromisoformat(row['cutoff'])) for row in records}
    witness = dict(product='jm', case='U01', records=records, calendar_predecessor=earlier.date().isoformat(),
                   prior_day_final_session_end=earlier.isoformat())
    exact = _parse_u01(witness, targets)
    assert _duration(({}, {}, exact), product='jm', contract='JM2305', frequency='60m',
                     current=(AT.date(), AT), previous=(earlier.date(), earlier)) == (30, 60, True)
    assert _duration(({}, {}, exact), product='jm', contract='JM2309', frequency='60m',
                     current=(AT.date(), AT), previous=(earlier.date(), earlier)) is None
    with pytest.raises(ValueError, match='ENTRY27_U01_ENDPOINTS_NOT_ADJACENT'):
        _parse_u01(dict(witness, prior_day_final_session_end=(earlier + timedelta(minutes=1)).isoformat()), targets)
    with pytest.raises(ValueError, match='ENTRY27_U01_ENDPOINTS_NOT_ADJACENT'):
        _parse_u01(dict(witness, calendar_predecessor=(earlier.date() + timedelta(days=1)).isoformat()), targets)
    early_today = (AT - timedelta(hours=1)).isoformat()
    with_earlier_bucket = dict(records[1], sessions=[((AT - timedelta(hours=2)).isoformat(), AT.isoformat())],
                               endpoints=[(early_today, AT.date().isoformat()), (AT.isoformat(), AT.date().isoformat())])
    with pytest.raises(ValueError, match='ENTRY27_U01_ENDPOINTS_NOT_ADJACENT'):
        _parse_u01(dict(witness, records=[records[0], with_earlier_bucket]), targets)

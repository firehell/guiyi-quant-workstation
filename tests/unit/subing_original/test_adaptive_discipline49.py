from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import json

import pytest

from app.market_data.research_inputs import _wire
from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_adaptive_discipline49 as rule
from tests.unit.subing_original.test_original_risk27 import _minute
from tests.unit.subing_original.test_original_risk32 import _day


def _transferred():
    opening, closes, points = _day()
    contract = 'JM2305'
    return (replace(opening, contract=contract),
            tuple(replace(row, contract=contract, known_at=row.ended_at + rule.TICK) for row in closes),
            tuple(replace(row, contract=contract, known_at=row.ended_at + rule.TICK) for row in points))


def _review(opening, closes, points, *, at=None, side='LONG'):
    at = at or closes[-1].ended_at
    return rule._review(opening, closes, points, side=side, at=at, known=at+rule.TICK)


def test_jm_transfer_only_adds_long_recheck_and_can_revoke_it():
    opening, closes, points = _transferred()
    first, old = _review(opening, closes[:1], points[:1])
    assert (first.reason, old) == ('WAIT_TWO_FULL_15M_CLOSES_AT_SIGNAL', 'P18_UNPROVEN')
    strong, old = _review(opening, closes[:2], points[:2])
    assert (strong.reason, old) == ('VWAP_STRENGTH_RECHECK', 'P18_UNPROVEN')
    assert strong.price_delta == Decimal(3) and strong.vwap_delta == Decimal(1)
    weak, _ = _review(opening, closes[:3], points[:3])
    assert weak.reason == 'STILL_IN_RANGE_WITHOUT_STRENGTH'
    short, old = _review(opening, closes[:2], points[:2], side='SHORT')
    assert short.reason == old == 'P18_SCOPE_UNPROVEN'


def test_later_break_cannot_fix_old_signal_and_missing_amount_does_not_block_confirmed_p17():
    opening, closes, points = _transferred()
    late, _ = _review(opening, closes, points, at=closes[1].ended_at)
    assert late.first_exit_at is None and late.reason == 'WAIT_SIGNAL_PREFIX_CONTAINS_LATER_CLOSE'
    missing = (points[0], replace(points[1], value=None))
    assert _review(opening, closes[:2], missing)[0].reason == 'WAIT_VERIFIED_VWAP'
    shortened = (replace(points[0], width=timedelta(minutes=5)), points[1])
    assert _review(opening, closes[:2], shortened)[0].reason == 'WAIT_TWO_FULL_15M_CLOSES_AT_SIGNAL'
    broken, _ = _review(opening, closes, ())
    assert broken.reason == 'P17_RANGE_EXIT_CONFIRMED' and broken.first_exit_at == closes[-1].ended_at


def test_opening_pass_preserves_unqualified_technical_action_and_serializes():
    opening, bars, points = _transferred()
    day = rule.Day(opening, bars, points, ())
    at = bars[1].ended_at
    cross = dict(bar_end=at.isoformat(), confirmed_at=(at+rule.TICK).isoformat(), direction='LONG', source='freeze')
    base = dict(at=at, contract='JM2305', range_reason='P18_UNPROVEN', before_range='DO_NOT_OPEN',
                action='DO_NOT_OPEN')
    outcome = rule._decision(day, cross, base)
    assert outcome['allow'] and outcome['action'] == 'DO_NOT_OPEN'
    assert json.loads(json.dumps(_wire(outcome)))['at'] == at.isoformat()


def _paused(through):
    minute = _minute(1)
    day = minute.execution.bar.trading_day
    bar = minute.execution.bar
    session = SessionProof(day, bar.session_open_at, bar.session_close_at, bar.session_open_at, 'registered')
    book = rule.p7.Account('49-review-only', ResearchPolicy(('jm',)),
                           calendar=(rule.p7.InstrumentDay(bar.physical_contract, (session,)),))
    for i in range(1, through + 1):
        book.apply(MinuteBatch((_minute(i),)))
    book.risk = replace(book.risk, counters=(('jm', 3),), halted_products=(('jm', day-timedelta(days=1)),))
    row = dict(allow=True, reason='VWAP_STRENGTH_RECHECK', source='discipline', contract=bar.physical_contract,
               at=book.last_at, known_at=book.last_at + rule.TICK, trading_day=day)
    return book, row


def test_p7_prediction_matches_native_review_and_never_submits_order():
    book, row = _paused(15)
    proposal = rule.p7_review(book, row, entry_eligible=True, entry_source='eligible-on-complete-bar')
    assert isinstance(proposal, rule.p7.ReviewOpportunity)
    assert not book.reviews and not book.pending_opens
    book.apply(proposal)
    assert list(book.reviews.values()) == [(proposal.evidence, True)]
    assert not book.risk.halted_products and not book.order_events


@pytest.mark.parametrize('through,problem', [(15,'same-day'), (15,'unqualified'), (15,'waiting'), (30,'session-end')])
def test_p7_guard_does_not_make_evidence_for_ineligible_recovery(through, problem):
    book, row = _paused(through)
    if problem == 'same-day':
        book.risk = replace(book.risk, halted_products=(('jm', book.day),))
    if problem == 'waiting':
        row['allow'] = False
    assert rule.p7_review(book, row, entry_eligible=problem != 'unqualified', entry_source='source') is None
    assert book.risk.halted_products and not book.reviews

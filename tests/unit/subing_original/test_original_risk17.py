from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json

import pytest

from guiyi_quant import subing_original_capital16 as cap
from guiyi_quant import subing_original_discipline as disc
from guiyi_quant import subing_original_risk17 as risk
from guiyi_quant.subing_original_sizing import RiskBudget, TechnicalStop
from scripts.research import subing_original_risk17 as study
from scripts.research.subing_original_batch6 import encoded
from tests.unit.subing_original.test_account import minute


DAY = datetime(2025, 12, 4, 1, tzinfo=timezone.utc)
LATER = DAY + timedelta(days=1)
EARLIER = DAY - timedelta(days=1)
TICK = timedelta(microseconds=1)


def point(at, *, equity=D(10000), qty=0, op=(), op_done=(), ex=(), ex_done=(), rounds=(), reading=True,
          candidate=None, recheck=None, accepted=None, complete=True):
    day = at.date()
    session = disc.SessionProof(day, at.replace(hour=0), at.replace(hour=4), EARLIER, 'calendar')
    ledger = disc.LedgerReading('a', day, at, 'trusted-journal', disc.EQUITY_NET, D(10000), equity,
                                qty, ex, ex_done) if reading else None
    budget = disc.DailyBudget('a', D(5000), disc.EQUITY_NET, EARLIER, 'approved-nov08-daily-risk')
    event = disc.DisciplineEvent('a', 'jm', at, at.isoformat(), session, ledger, budget)
    return risk.Checkpoint(event, qty if reading else None, op, op_done, rounds, candidate, recheck, accepted, complete)


def candidate(at, *, signal_at=None, clock=0, qty=1, role=risk.NOV08_STOP):
    signal_at = signal_at or at
    facts = replace(minute(1).execution.facts, trading_day=at.date())
    stop = TechnicalStop('JM2605', '30m', 'LONG', D(90), at - 2 * TICK, at - TICK, 'chart-anchor')
    return risk.Candidate('open-reviewed', 'a', 'qualified-setup', signal_at - TICK, signal_at,
        'TREND', True, True, cap.EntryPrice('JM2605', at.date(), '30m', 'LONG', D(100), at, 'reference'),
        qty, risk.InitialProtection(stop, role, at.date(), at - TICK, 'independent-protection'),
        RiskBudget(D(2000), at.date(), at - TICK, 'approved-nov08-trade-risk'),
        cap.ExecutionReceipt(facts, at - TICK, 1, 100, 'bounded'), cap.KnownCosts(1, 1, at - TICK, 'explicit-cost'),
        risk.ReconciledFunding('a', 'trusted-journal', cap.MarginRoom(D(500), at.date(), at, 'reconciled-funding')), clock)


def one_lot():
    return risk.initial_state('a', 'jm', streak_scope=risk.StreakScope(risk.NOV08, EARLIER))


def round_(at, i, *, qty=1, net=D(-1)):
    return risk.ClosedRound(f'r{i}', 'JM2605', '30m', qty, (f'open{i}', f'exit{i}'),
                            at, at.date(), net + 1, D(1))


def test_initial_protection_and_cost_cap_reverse_foreign_stale_and_missing_evidence():
    given = candidate(DAY)
    checkpoint = point(DAY, candidate=given)
    state, review = risk.advance(one_lot(), checkpoint)
    assert review.status == 'ELIGIBLE_FOR_ACCOUNT_RECHECK' and review.nominal.lots == 4
    assert review.admissible_lot_ceiling == 1
    assert risk.advance(state, checkpoint) == (state, review)
    for changes, reason in (
        ({'protection': replace(given.protection, role='RESEARCH_10_POINT_PROBE')}, 'WAIT_TECHNICAL_STOP'),
        ({'protection': replace(given.protection, known_at=DAY + TICK)}, 'WAIT_TECHNICAL_STOP'),
        ({'protection': replace(given.protection, stop=replace(given.protection.stop, side='SHORT'))},
         'WAIT_TECHNICAL_PLAN_IDENTITY'),
        ({'funding': replace(given.funding, room=replace(given.funding.room, known_at=DAY - TICK))}, 'WAIT_AVAILABLE_MARGIN'),
        ({'funding': replace(given.funding, account_id='foreign')}, 'WAIT_AVAILABLE_MARGIN'),
        ({'funding': replace(given.funding, ledger_source_identity='foreign')}, 'WAIT_AVAILABLE_MARGIN'),
        ({'funding': replace(given.funding, room=replace(given.funding.room, available=D(0)))}, 'REJECT_BELOW_MINIMUM_ORDER'),
        ({'budget': replace(given.budget, confirmed_at=DAY + TICK)}, 'WAIT_APPROVED_LOSS_BUDGET'),
    ):
        _, result = risk.advance(one_lot(), replace(checkpoint, candidate=replace(given, **changes)))
        assert result.status == reason and result.nominal.lots in (None, 0)
    _, result = risk.advance(one_lot(), replace(checkpoint, candidate=replace(given, account_id='other')))
    assert result.status == 'WAIT_PROTECTIVE_STOP_PLAN' and result.nominal is None
    assert 'WAIT_CANDIDATE_CLOCK_OR_IDENTITY' in result.reasons


def test_daily_lock_pending_orders_and_cross_day_authority_require_receipts():
    first, triggered = risk.advance(one_lot(), point(DAY, equity=D(5000), qty=4, op=('a', 'b'), ex=('x', 'y')))
    assert triggered.status == 'EXIT_OBLIGATION_FIRST'
    assert first.discipline.rules.account_clear_pending
    assert first.discipline.rules.daily_halt_on == DAY.date()
    second, result = risk.advance(first, point(DAY + TICK, equity=D(5200), qty=3, op=(), op_done=('a',), ex=(), ex_done=('x',)))
    assert second.pending_opens == ('b',) and second.discipline.pending_exits == ('y',)
    assert result.status == 'EXIT_OBLIGATION_FIRST'
    stale = point(LATER, candidate=candidate(LATER), op=None, ex=None)
    third, result = risk.advance(second, stale)
    assert result.status == 'EXIT_OBLIGATION_FIRST' and third.discipline.rules.account_clear_pending
    at = LATER + TICK
    fourth, result = risk.advance(third, point(at, op_done=('b',), ex_done=('y',), candidate=candidate(at)))
    assert not fourth.discipline.rules.account_clear_pending and result.status == 'WAIT_POST_DAILY_HALT_AUTHORITY'
    at += TICK
    proof = risk.DailyRecheck(DAY.date(), LATER.date(), at, 'later-approved-daily-recheck')
    _, approval = risk.advance(fourth, point(at, candidate=candidate(at), recheck=proof))
    assert approval.status == 'ELIGIBLE_FOR_ACCOUNT_RECHECK'
    _, rejected = risk.advance(fourth, point(at, candidate=candidate(at), recheck=replace(proof, known_at=DAY)))
    assert rejected.status == 'WAIT_POST_DAILY_HALT_AUTHORITY'


def test_fixed_day_start_cannot_be_rebased_to_avoid_freeze():
    state, _ = risk.advance(one_lot(), point(DAY, equity=D(6000)))
    same_day = point(DAY + TICK, equity=D(4500))
    rebased = replace(same_day.event, ledger=replace(same_day.event.ledger, start_equity=D(9000)))
    with pytest.raises(ValueError, match='FIXED_DAILY_START_CONFLICT'):
        risk.advance(state, replace(same_day, event=rebased))
    _, trigger = risk.advance(state, same_day)
    assert trigger.status == 'DAILY_NEW_ENTRY_BLOCKED' and trigger.daily_loss == D(5500)
    next_day = point(LATER, equity=D(4500))
    new_state, _ = risk.advance(state, replace(next_day, event=replace(next_day.event,
                                ledger=replace(next_day.event.ledger, start_equity=D(4500)))))
    assert new_state.fixed_day_start == (LATER.date(), D(4500))


def test_three_complete_net_rounds_latch_and_only_matching_later_fill_releases():
    state = one_lot()
    steps = [DAY + i * TICK for i in range(5)]
    for i, at in enumerate(steps[:3]):
        state, outcome = risk.advance(state, point(at, rounds=(round_(at, i),)))
    assert state.streak_count == 3 and state.streak_halted_at == steps[2]
    assert outcome.status == 'PRODUCT_NEW_ENTRY_BLOCKED_AFTER_LOSS_STREAK'
    _, result = risk.advance(state, point(steps[3], candidate=candidate(steps[3])))
    assert result.status == 'PRODUCT_NEW_ENTRY_BLOCKED_AFTER_LOSS_STREAK'
    stale = candidate(LATER, signal_at=steps[0], clock=4)
    late = candidate(LATER, clock=6)
    for given in (stale, late):
        _, result = risk.advance(state, point(LATER, candidate=given))
        assert result.status == 'PRODUCT_NEW_ENTRY_BLOCKED_AFTER_LOSS_STREAK'
    reviewed, good = risk.advance(state, point(LATER, candidate=candidate(LATER, clock=5)))
    assert good.status == 'ELIGIBLE_FOR_ACCOUNT_RECHECK' and reviewed.streak_count == 3
    queued, _ = risk.advance(reviewed, point(LATER + TICK, op=('open-reviewed',)))
    at = LATER + 2 * TICK
    valid = risk.OpenReceipt('open-reviewed', 'sim-fill', 'JM2605', 'LONG', LATER.date(), at, 1)
    unqueued, without_order = risk.advance(reviewed, point(at, qty=1, op_done=('open-reviewed',), accepted=valid))
    assert unqueued.streak_count == 3 and without_order.recheck_open_fill is None
    reused, duplicate = risk.advance(queued, point(at, qty=1, op_done=('open-reviewed',),
                                                   accepted=replace(valid, fill_id='open0')))
    assert reused.streak_count == 3 and duplicate.recheck_open_fill is None
    rejected, invalid = risk.advance(queued, point(at, qty=1, op_done=('open-reviewed',),
                                                  accepted=replace(valid, fill_at=LATER)))
    assert rejected.streak_count == 3 and invalid.recheck_open_fill is None
    accepted, recover = risk.advance(queued, point(at, qty=1, op_done=('open-reviewed',), accepted=valid))
    assert accepted.streak_count == 0 and not accepted.discipline.rules.product_halts
    assert accepted.streak_halted_at is None and recover.recheck_open_fill == 'sim-fill'


def test_a_receipt_gap_cannot_be_repaired_by_later_partial_counts_or_four_lot_rounds():
    a, _ = risk.advance(one_lot(), point(DAY, complete=False))
    b, denied = risk.advance(a, point(DAY + TICK, candidate=candidate(DAY + TICK)))
    assert b.streak_count is None and denied.status == 'WAIT_RISK_FACTS'
    with pytest.raises(ValueError, match='ONE_LOT_EVIDENCE_SCOPE'):
        risk.advance(one_lot(), point(DAY, rounds=(round_(DAY, 1, qty=4),)))
    with pytest.raises(ValueError, match='CLOSED_ROUND_IDENTITY'):
        risk.advance(one_lot(), point(DAY, rounds=(round_(DAY + TICK, 1),)))
    a, _ = risk.advance(one_lot(), point(DAY, rounds=(round_(DAY, 1),)))
    b, _ = risk.advance(a, point(DAY + TICK, rounds=(round_(DAY + TICK, 2, net=D(0)),)))
    assert b.streak_count == 0
    with pytest.raises(ValueError, match='CLOSED_ROUND_IDENTITY'):
        risk.advance(b, point(DAY + 2 * TICK, rounds=(round_(DAY + 2 * TICK, 1),)))


def test_opened_ledger_all_requests_rounds_and_cross_process_recovery():
    source = study.OUTPUT / 'report.json'
    if not source.exists():
        pytest.skip('local Original training journal is not present')
    report = study.replay(verify_process=True)
    assert encoded(report) == source.read_bytes()
    assert report['actual_account']['opening_orders'] == {'FILLED': 9, 'REJECTED': 2}
    assert len(report['opened_requests']) == 11 and len(report['settled_rounds']) == 9
    assert report['original']['authorized_openings'] == 0
    assert report['diagnostics']['first_third_net_loss_in_four_lots'] == '2026-01-09T03:17:00+00:00'
    saved = json.loads(source.read_bytes())
    assert saved['checkpoints']['fresh_process']['unresolved_restart_prefix']['pending_exits']
    moments = saved['diagnostics']['day_prefix_minima']
    assert moments['2026-01-13']['first_5000_on_actual_four_lot_equity_diagnostic'] == '2026-01-12T13:44:00+00:00'
    assert not any(row['actual_training_halt_first_at'] for row in moments.values())

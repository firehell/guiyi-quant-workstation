from dataclasses import asdict, replace
from datetime import timedelta
from decimal import Decimal as D
import json
import subprocess
import sys

import pytest

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_risk22 as rules
from guiyi_quant import subing_original_risk23 as p7
from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.exits import ExitObligation
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_risk23 as study
from tests.unit.subing_original.test_account import minute, open_request


def rb(n, **kwargs):
    return minute(n, product='rb', contract='RB2605', **kwargs)


def sa(n, **kwargs):
    return minute(n, product='sa', contract='SA605', **kwargs)


def open_(ledger, record, key):
    request = open_request(record, identity=key)
    ledger.apply(SubmitOpenings(record.received_at, (request,)))
    return request


def exit_(ledger, record, name, qty, action='CLEAR'):
    position = ledger.positions[record.execution.bar.physical_contract]
    ledger.apply(SubmitExit(ExitObligation(name, position.position_id, position.contract,
                                        action, qty, qty, record.received_at, ('fixture',), ('fixture',))))


def test_opened_15_product_journal_replays_with_p7_and_natural_stop_count_zero():
    report = study.replay()
    assert len(report['products']) == 15
    assert sum(day['clocks'] for day in report['daily'].values()) == 1110
    assert sum(day['minute_rows'] for day in report['daily'].values()) == 9810
    assert report['original_fills'] == report['p7_fills'] == 3
    assert len(report['restart_commands']) == 3
    assert report['natural_p7_daily_or_product_halt'] is False
    assert report['snapshot']['counters'] == [['jm', 1]]
    assert len(report['snapshot']['closed_rounds']) == 1 and report['independent_score'] is None


def test_injected_daily_cross_cancels_all_opens_then_handles_partial_zero_volume_and_cross_day_restart():
    ledger = p7.Account('stress-shared', ResearchPolicy(('jm', 'rb', 'sa'), initial_cash=D(10400)))
    ledger.apply(MinuteBatch((minute(1), rb(1), sa(1))))
    open_(ledger, minute(1), 'jm')
    open_(ledger, rb(1), 'rb')
    ledger.apply(MinuteBatch((minute(2), rb(2), sa(2))))
    exit_(ledger, minute(2), 'reduce-jm', 1, 'REDUCE')
    open_(ledger, sa(2), 'cancel-sa')
    ledger.apply(MinuteBatch((sa(3), rb(3, close=95), minute(3, close=94))))
    assert ledger.day_loss_triggers == [(minute(3).execution.bar.trading_day, minute(3).received_at, D(10400), D(520))]
    assert ledger.clear_pending and ledger.day_halted and len(ledger.fills) == 2
    assert not ledger.pending_opens
    assert {k: (o.action, o.remaining) for k, o in ledger.pending_exits.items()} == {
        'JM2605': ('CLEAR', 4), 'RB2605': ('CLEAR', 4)}
    assert [(e.decision_id, e.status) for e in ledger.order_events if e.at == minute(3).received_at][:2] == [
        ('cancel-sa', 'CANCELLED'), ('reduce-jm', 'SUPERSEDED')]
    obligations = {k: o.intent_id for k, o in ledger.pending_exits.items()}
    ledger.apply(MinuteBatch((minute(4, close=94, volume=2), rb(4, close=94, volume=0), sa(4))))
    assert {k: p.quantity for k, p in ledger.positions.items()} == {'JM2605': 2, 'RB2605': 4}
    assert ledger.pending_exits['RB2605'].remaining == 4
    assert any(e.decision_id == obligations['RB2605'] and e.status == 'UNFILLED'
               and e.reason == 'ZERO_EXECUTABLE_EXIT_VOLUME' for e in ledger.order_events)
    checkpoint = len(ledger.tape)
    payload = dict(run_id=ledger.run_id, policy=_wire(asdict(ledger.policy)),
                   commands=[study.record(c) for c in ledger.tape])
    restored = json.loads(subprocess.check_output([sys.executable, '-B', '-m', study.__name__, '--restore'],
                                                input=json.dumps(payload).encode()))
    assert restored == study.projection(ledger)
    ledger.apply(MinuteBatch((minute(1, day=1, close=94), rb(1, day=1, close=94, maximum=1), sa(1, day=1))))
    assert ledger.clear_pending and not ledger.day_halted
    assert set(ledger.positions) == {'RB2605'} and ledger.pending_exits['RB2605'].intent_id == obligations['RB2605']
    assert ledger.fills[-1].fee_kind == 'close'
    open_(ledger, sa(1, day=1), 'blocked-in-carry')
    assert ledger.order_events[-1].reason == p7.DAILY
    ledger.apply(MinuteBatch((minute(2, day=1, close=94), rb(2, day=1, close=94), sa(2, day=1))))
    assert not ledger.positions and not ledger.pending_exits and not ledger.clear_pending
    assert ledger.fills[-1].contract == 'RB2605' and ledger.fills[-1].fee_kind == 'close'
    assert [f.fee_kind for f in ledger.fills] == ['open', 'open', 'close_today', 'close', 'close']
    replayed = study.restore(ledger.run_id, ledger.policy, payload['commands'])
    for command in ledger.tape[checkpoint:]:
        replayed.apply(command)
    assert study.projection(replayed) == study.projection(ledger)


def test_injected_realized_loss_does_not_use_legacy_fixed_day_loss_gate():
    policy = ResearchPolicy(('jm',), initial_cash=D(10000), day_loss_limit=D(20))
    ledger = p7.Account('stress-no-equity-loss-gate', policy)
    ledger.apply(MinuteBatch((minute(1),)))
    open_(ledger, minute(1), 'open-1')
    ledger.apply(MinuteBatch((minute(2),)))
    exit_(ledger, minute(2), 'clear-1', 4)
    ledger.apply(MinuteBatch((minute(3),)))
    assert ledger.equity() - ledger.day_start < -policy.day_loss_limit
    assert not ledger.day_halted and not ledger.clear_pending
    open_(ledger, minute(3), 'open-2')
    ledger.apply(MinuteBatch((minute(4),)))
    assert ledger.fills[-1].decision_id == 'open-2' and ledger.largest_floating_loss < D(500)


@pytest.mark.parametrize('jm_active', (True, False))
def test_missing_held_leg_uses_authoritative_schedule_before_allowing_another_open(jm_active):
    marks = [minute(n) for n in (1, 2)]
    session = marks[0].execution.bar.session_open_at
    close = session + timedelta(minutes=10 if jm_active else 2)
    marks = [replace(mark, execution=replace(mark.execution,
                     bar=replace(mark.execution.bar, session_close_at=close))) for mark in marks]
    day = marks[0].execution.bar.trading_day
    proof = SessionProof(day, session, close, session - timedelta(minutes=1), 'fixture-jm-session')
    ledger = p7.Account('stress-missing-mark', ResearchPolicy(('jm', 'sa')),
                        calendar=(p7.InstrumentDay('JM2605', (proof,)),))
    ledger.apply(MinuteBatch((marks[0], sa(1))))
    open_(ledger, marks[0], 'existing-jm')
    ledger.apply(MinuteBatch((marks[1], sa(2))))
    open_(ledger, sa(2), 'next-sa')
    ledger.apply(MinuteBatch((sa(3),)))
    if jm_active:
        assert ledger.unproven_marks == {'JM2605'} and ledger.valuation()['equity'] is None
        assert ledger.order_events[-1].reason == 'P7_DAY_START_OR_MARK_UNPROVEN'
        assert [fill.decision_id for fill in ledger.fills] == ['existing-jm']
    else:
        assert not ledger.unproven_marks and ledger.valuation()['equity'] is not None
        assert [fill.decision_id for fill in ledger.fills] == ['existing-jm', 'next-sa']
    restored = study.restore(ledger.run_id, ledger.policy, (study.record(c) for c in ledger.tape),
                             calendar=ledger.calendar)
    assert study.projection(restored) == study.projection(ledger)


def test_same_minute_profitable_close_exposes_threshold_before_another_open_fills():
    ledger = p7.Account('stress-close-before-open', ResearchPolicy(('jm', 'rb', 'sa'), initial_cash=D(10000)))
    first = MinuteBatch((minute(1), rb(1), sa(1)))
    ledger.apply(first)
    with pytest.raises(ValueError, match='RANKED_SINGLE_ADMISSION_REQUIRED'):
        ledger.apply(SubmitOpenings(minute(1).received_at, (
            open_request(minute(1), identity='rejected-batch-jm'), open_request(rb(1), identity='rejected-batch-rb'))))
    assert not ledger.pending_opens
    open_(ledger, minute(1), 'jm')
    open_(ledger, rb(1), 'rb')
    ledger.apply(MinuteBatch((minute(2), rb(2), sa(2))))
    exit_(ledger, rb(2), 'ordinary-profit-exit', 4)
    open_(ledger, sa(2), 'must-cancel')
    at = minute(3).received_at
    ledger.apply(MinuteBatch((sa(3), minute(3, close=88), rb(3, close=105))))
    assert [fill.contract for fill in ledger.fills] == ['JM2605', 'RB2605', 'RB2605']
    assert ledger.fills[-1].gross == D(120)
    assert ledger.day_loss_triggers[-1][1:] == (at, D(10000), D(520))
    assert ledger.pending_exits['JM2605'].confirmed_at == at
    assert ledger.positions['JM2605'].quantity == 4
    assert next(e for e in reversed(ledger.order_events) if e.decision_id == 'must-cancel').status == 'CANCELLED'


def _fresh(at_row, bar_end=None):
    bar = at_row.execution.bar
    at = at_row.received_at
    expected = bar_end or at
    proof = SessionProof(bar.trading_day, bar.session_open_at, bar.session_close_at,
                         bar.session_open_at - timedelta(minutes=1), 'closed-fixture-calendar')
    clock = rules.Completion(bar.physical_contract, '5m', expected, at, proof)
    return rules.Opportunity(bar.physical_contract, bar.trading_day, expected, at, 'fixture-independent-signal',
                             True, clock)


def _sessions(*rows):
    return tuple(p7.InstrumentDay(row.execution.bar.physical_contract, (_fresh(row).completion.session,))
                 for row in rows)


def test_first_new_day_mark_cannot_retroactively_prove_missing_held_previous_close():
    cal = _sessions(minute(1), minute(1, day=1))
    ledger = p7.Account('stress-missing-prior-close', ResearchPolicy(('jm', 'sa'), initial_cash=D(10000)), calendar=cal)
    ledger.apply(MinuteBatch((minute(1), sa(1))))
    open_(ledger, minute(1), 'held-across-day')
    ledger.apply(MinuteBatch((minute(2), sa(2))))
    # The entire first day's remaining portfolio clocks are absent.
    ledger.apply(MinuteBatch((minute(1, day=1), sa(1, day=1))))
    assert ledger.day_start_known_at is None and ledger._frame(ledger.last_received_at).limit is None
    open_(ledger, sa(1, day=1), 'blocked-by-day-start')
    assert ledger.order_events[-1].reason == 'P7_DAY_START_OR_MARK_UNPROVEN'
    assert set(ledger.positions) == {'JM2605'}


def test_product_net_streak_counts_only_closed_rounds_and_rechecks_a_later_fresh_setup():
    cal = _sessions(*(factory(1, day=day) for day in range(3) for factory in (minute, rb)))
    ledger = p7.Account('stress-per-product', ResearchPolicy(('jm', 'rb')), calendar=cal)
    ledger.apply(MinuteBatch((minute(1), rb(1))))
    open_(ledger, minute(1), 'jm-1')
    open_(ledger, rb(1), 'rb-1')
    for sequence, number in enumerate((2, 4, 6), 1):
        ledger.apply(MinuteBatch((minute(number), rb(number))))
        exit_(ledger, minute(number), f'clear-jm-{sequence}', 4)
        closing = minute(number+1, close=102, volume=2 if sequence == 3 else 9)
        ledger.apply(MinuteBatch((closing, rb(number+1))))
        if sequence < 3:
            assert ledger.risk.counters == (('jm', sequence),)
            open_(ledger, closing, f'jm-{sequence+1}')
    assert ledger.risk.counters == (('jm', 2),) and not ledger.risk.halted_products
    assert ledger.pending_exits['JM2605'].remaining == 2
    ledger.apply(MinuteBatch((minute(8, close=102), rb(8))))
    assert ledger.risk.halted_products == (('jm', minute(8).execution.bar.trading_day),)
    assert all(not item.gross and item.fees > 0 for item in ledger.closed_rounds)
    open_(ledger, minute(8), 'denied-same-day')
    assert ledger.order_events[-1].reason == p7.STREAK
    for n in (9, 10):
        ledger.apply(MinuteBatch((minute(n), rb(n))))
    for n in range(1, 7):
        ledger.apply(MinuteBatch((minute(n, day=1), rb(n, day=1))))
    target = minute(6, day=1)
    with pytest.raises(ValueError, match='P7_RECOVERY_EVIDENCE_OR_CLOCK'):
        ledger.apply(p7.ReviewOpportunity(_fresh(target, bar_end=minute(5).received_at)))
    actual = _fresh(target)
    restamped = replace(actual.completion.session, start=actual.completion.session.start + timedelta(minutes=1))
    forged = replace(actual, completion=replace(actual.completion, session=restamped))
    with pytest.raises(ValueError, match='P7_RECOVERY_EVIDENCE_OR_CLOCK'):
        ledger.apply(p7.ReviewOpportunity(forged))
    assert ledger.risk.halted_products and len(ledger.fills) == 8
    for n in range(7, 11):
        ledger.apply(MinuteBatch((minute(n, day=1), rb(n, day=1))))
    for n in range(1, 6):
        ledger.apply(MinuteBatch((minute(n, day=2), rb(n, day=2))))
    target = minute(5, day=2)
    ledger.apply(p7.ReviewOpportunity(_fresh(target)))
    assert not ledger.risk.halted_products and ledger.risk.counters == (('jm', 0),)
    assert set(ledger.positions) == {'RB2605'} and not ledger.pending_opens
    open_(ledger, target, 'new-jm')
    ledger.apply(MinuteBatch((minute(6, day=2), rb(6, day=2))))
    assert ledger.fills[-1].decision_id == 'new-jm'
    replayed = study.restore(ledger.run_id, ledger.policy, (study.record(c) for c in ledger.tape), calendar=cal)
    assert study.projection(replayed) == study.projection(ledger)


def test_recovery_cannot_self_declare_an_intraday_session_as_daily_close():
    start = minute(1).execution.bar.session_open_at
    day = start.date()
    first = SessionProof(day, start, start+timedelta(minutes=5), start-timedelta(minutes=1), 'first')
    last = SessionProof(day, start+timedelta(hours=2), start+timedelta(hours=3), start, 'last')
    ledger = p7.Account('stress-daily-session-identity', ResearchPolicy(('jm',)),
                        calendar=(p7.InstrumentDay('JM2605', (first, last)),))
    for number in range(1, 6):
        mark = minute(number)
        mark = replace(mark, execution=replace(mark.execution,
                       bar=replace(mark.execution.bar, session_close_at=first.end)))
        ledger.apply(MinuteBatch((mark,)))
    evidence = _fresh(mark)
    forged_day_end = replace(evidence, completion=replace(evidence.completion, frequency='1d',
                                                        session=first, final_session=True))
    with pytest.raises(ValueError, match='P7_RECOVERY_EVIDENCE_OR_CLOCK'):
        ledger.apply(p7.ReviewOpportunity(forged_day_end))

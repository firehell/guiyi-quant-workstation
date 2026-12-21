from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_risk27 as rule
from guiyi_quant.subing_original.account import MinuteBatch, SubmitOpenings
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_risk27 as study
from tests.unit.subing_original.test_account import START, minute
from tests.unit.subing_original.test_original_risk24 import example


CONTRACT = 'JM2605'
MINUTE = timedelta(minutes=1)


def _minute(number, *, day=1, **options):
    r = minute(1, day=day, **options)
    bar = r.execution.bar
    shift = (number - 1) * MINUTE
    close = replace(bar, bar_end=bar.bar_end + shift, confirmed_at=bar.confirmed_at + shift,
                    session_close_at=bar.session_open_at + 30 * MINUTE)
    return replace(r, execution=replace(r.execution, bar=close),
                   received_at=r.received_at + shift, facts_known_at=r.facts_known_at + shift)


def _account(side='LONG', cash='1000000'):
    old, basis, req = example(side, cash=cash)
    one, next_day = old.calendar
    session, = next_day.sessions
    session = replace(session, end=session.start + 30 * MINUTE)
    day = timedelta(days=1)
    following = replace(session, trading_day=session.trading_day + day, start=session.start + day,
                        end=session.end + day)
    calendar = (one, *(rule.InstrumentDay(CONTRACT, (window,)) for window in (session, following)))
    book = rule.Account('risk27-test', old.policy, calendar=calendar)
    book.apply(old.tape[0])
    book.apply(basis)
    book.apply(SubmitOpenings(req.confirmed_at, (req,)))
    book.apply(MinuteBatch((_minute(1),)))
    return book


def _close(book, row, frequency='15m'):
    bar = row.execution.bar
    return rule.ManagementClose(book.positions[CONTRACT].position_id, CONTRACT, frequency, bar.bar_end,
                                bar.bar_end + rule.TICK, bar.close, 'completed-test')


@pytest.mark.parametrize('side,adverse', [('LONG', 85), ('SHORT', 116)])
def test_p9_only_current_managing_close_queues_full_protection_and_retains_unfilled_balance(side, adverse):
    book = _account(side)
    for i in range(2, 15):
        book.apply(MinuteBatch((_minute(i, close=adverse if i == 2 else 100),)))
    assert not book.pending_exits
    recovered = _minute(15)
    book.apply(MinuteBatch((recovered,)))
    assert book.expects_management_close(CONTRACT)
    with pytest.raises(ValueError, match='P9_REQUIRED_MANAGEMENT_CLOSE_MISSING'):
        book.apply(MinuteBatch((_minute(16),)))
    with pytest.raises(ValueError, match='P9_ACTIVE_MANAGEMENT_ENDPOINT'):
        book.apply(_close(book, recovered, '30m'))
    book.apply(_close(book, recovered))
    assert not book.pending_exits
    for i in range(16, 31):
        book.apply(MinuteBatch((_minute(i, close=adverse),)))
    end = _minute(30, close=adverse)
    command = _close(book, end)
    with pytest.raises(ValueError, match='P9_CURRENT_PHYSICAL_CLOSE'):
        book.apply(replace(command, close=D(99)))
    book.apply(command)
    assert book.pending_exits[CONTRACT].reasons == (rule.REASON,)
    assert book.positions[CONTRACT].quantity == 4
    count = len(book.tape)
    book.apply(command)
    assert len(book.tape) == count
    restored = study.restore(book.run_id, book.policy, map(study.record, book.tape), calendar=book.calendar)
    assert study.projection(restored) == study.projection(book)
    restored.apply(MinuteBatch((_minute(1, day=2, close=adverse, volume=2),)))
    assert restored.pending_exits[CONTRACT].remaining == 2
    restored.apply(MinuteBatch((_minute(2, day=2, close=adverse),)))
    assert not restored.positions and not restored.pending_exits
    assert [f.quantity for f in restored.fills] == [4, 2, 2]


def test_p7_floating_loss_still_acts_on_nonmanagement_minute():
    book = _account(cash='10000')
    book.apply(MinuteBatch((_minute(2, close=85),)))
    assert book.day_halted and book.pending_exits[CONTRACT].reasons != (rule.REASON,)
    book.apply(MinuteBatch((_minute(3, close=85, volume=2),)))
    assert book.pending_exits[CONTRACT].remaining == 2
    assert book.positions[CONTRACT].quantity == 2
    book.apply(MinuteBatch((_minute(4, close=85),)))
    assert not book.positions and book.fills[-1].quantity == 2


def test_t5_straddling_upper_bucket_cannot_trigger_p9():
    start = START
    window = SessionProof(start.date(), start, start + 90 * MINUTE, start, 'fixture')
    after_15 = HoldingPeriod('15m', '30m', start + 15 * MINUTE + rule.TICK, 'verified-transfer')
    assert not rule._eligible_endpoint(after_15, (window,), start + 30 * MINUTE)
    assert rule._eligible_endpoint(after_15, (window,), start + 60 * MINUTE)


def test_a20_uses_the_old_managing_bar_before_a_same_close_handover(monkeypatch):
    at = datetime.fromisoformat('2026-01-12T13:30:00+00:00')
    run = study.LongReplay(study.longs._prepared(), reverse_management=True)
    manage = run._manage

    def with_handover_due(minute, frequency, end):
        if end == at:
            progress = replace(run.state.holding_progress, qualified_run=5, handover_blocked=False)
            run.state = replace(run.state, holding_progress=progress)
        return manage(minute, frequency, end)

    monkeypatch.setattr(run, '_manage', with_handover_due)
    run.drive(through=at)
    assert run.state.period.active_frequency == '15m'
    pending = run.account.pending_exits[CONTRACT]
    assert pending.reasons == ('A20_ACTIVE_MACD_REVERSE_REDUCE_ONE',) and pending.quantity == 1
    assert run.state.exit_state.pending == pending and run.state.quantity == 4


def test_p8_directions_distinguish_zero_and_duration_at_the_signed_horizons():
    points = [rule.DurationPoint(START + i * MINUTE, D(0), D(-1)) for i in range(6)]
    assert rule.duration_branches('60m', points[:5])['status'] == 'WAIT_DURATION'
    sixty = rule.duration_branches('60m', points)['branches']
    assert sixty['gross_remaining'] == {'current': False, 'every': False}
    assert sixty['net_round_mark'] == {'current': True, 'every': True}
    daily = rule.duration_branches('1d', points[:3])['branches']
    assert daily['gross_remaining'] == {'current': True, 'every': True}


def test_p10_first_15_completed_minutes_required_and_a_later_breakout_cannot_be_erased():
    first = _minute(1).execution.bar.session_open_at
    session = SessionProof(first.date(), first, first + 30 * MINUTE, first, 'fixture')
    rows = tuple(_minute(i, close=105 if i == 17 else 100) for i in range(1, 21))
    assert rule.opening_range(session, rows[:15], as_of=first + 14 * MINUTE) is None
    assert rule.opening_range(session, rows[1:16], as_of=first + 16 * MINUTE) is None
    assert rule.range_assessment(session, rows[:16], as_of=first + 16 * MINUTE)['status'] == 'INSIDE_SO_FAR'
    later = rule.range_assessment(session, rows, as_of=first + 20 * MINUTE)
    assert (later['lower'], later['upper'], later['first_exit']) == (D(96), D(104), first + 17 * MINUTE)
    assert later['status'] == 'LEFT_OPENING_RANGE'

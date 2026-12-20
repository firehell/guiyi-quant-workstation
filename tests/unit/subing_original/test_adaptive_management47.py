from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute, Fill
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_adaptive_management47 as management


DAY = date(2024, 1, 2)
AT = datetime.fromisoformat
ONE = timedelta(minutes=1)
TICK = timedelta(microseconds=1)
START = AT('2024-01-02T01:00:00+00:00')
AFTERNOON = AT('2024-01-02T05:30:00+00:00')
CONTRACT = 'JM2405'


def _session(day, start, end):
    return SessionProof(day, start, end, start-ONE, 'session-proof')


def _fill(at, *, quantity=4, decision='entry', kind='OPEN', price='103', source='minute-proof'):
    return Fill(f'fill-{at.isoformat()}', decision, CONTRACT, 'SHORT', kind, quantity, D(price), D(0),
                'open' if kind == 'OPEN' else 'close_today', D(0), at, at, at.date(),
                source, 'execution-proof', 'fees-proof')


def _bar(at, close, ema='110', *, low='90', high='108', frequency='15m'):
    return management.CompletedBar('jm', CONTRACT, frequency, at.date(), at, at+TICK,
                                   D(close), D(low), D(high), D(ema), D(1), D(2), 'physical-bar')


def _opened(sessions, at, *, frequency='15m'):
    engine = management.ManagementReplay('jm', CONTRACT, sessions)
    engine.queue(EntryIntent('entry', 'jm', CONTRACT, 'SHORT', at+TICK, frequency, at, at.date()))
    assert engine.state.quantity == 0
    next_minute = next(max(at, session.start)+ONE for session in sessions if at < session.end)
    engine.receive(_fill(next_minute))
    return engine


def _minute(at, start, end, price):
    fee = FeeSchedule(D('.001'), D(0), D('.001'), D(0), D('.001'), D(0), 'dated-fees')
    facts = ExecutionFacts(CONTRACT, at.date(), D('.5'), D(60), D(100), D('.1'), D('.1'),
                           D(140), D(80), fee, 'dated-facts')
    price = D(price)
    bar = StrategyBar('jm', CONTRACT, '1m', at, at.date(), price, price, price, price, D(100),
                      None, 'minute-proof', at, session_open_at=start, session_close_at=end)
    return ExecutionMinute(ExecutionBar(bar, facts), at, start-ONE, True, 1, 50)


def test_short_reduces_once_and_quantity_waits_for_receipt():
    at = START + 15*ONE
    engine = _opened((_session(DAY, START, START+90*ONE),), at)
    previous = _bar(at, '100', high='101')
    current = _bar(at+15*ONE, '102')
    decision = engine.completed(previous, current)
    assert decision['exit'].reasons == ('S1_FIRST_CLOSE_ABOVE_PREVIOUS_HIGH',)
    assert engine.state.quantity == 4 and engine.pending.remaining == 1
    with pytest.raises(ValueError, match='ACTIVE_BAR_IDENTITY_OR_CLOCK'):
        engine.completed(previous, current)
    at = current.end + 2*ONE
    fill = _fill(at, quantity=1, decision=engine.pending.intent_id, kind='REDUCE')
    engine.receive(fill)
    assert engine.state.quantity == 3 and engine.pending is None
    with pytest.raises(ValueError, match='DUPLICATE_RECEIPT'):
        engine.receive(fill)
    interruption = engine.rollover('JM2409', at+ONE, 'rank1-source')
    assert interruption['quantity'] == 3 and interruption['status'] == 'ROLLOVER_INTERRUPTED'
    with pytest.raises(ValueError, match='ACTIVE_BAR_IDENTITY_OR_CLOCK'):
        engine.completed(current, _bar(current.end+15*ONE, '103'))


def test_manager_rejects_same_clock_predecessor_and_skipped_complete_root():
    at = START + 15*ONE
    engine = _opened((_session(DAY, START, START+90*ONE),), at)
    previous, current = _bar(at, '100', high='112'), _bar(at+15*ONE, '110', high='112')
    with pytest.raises(ValueError, match='ACTIVE_BAR_IDENTITY_OR_CLOCK'):
        engine.completed(replace(previous, known_at=current.end), current)
    with pytest.raises(ValueError, match='ADJACENT_PREDECESSOR|MISSING_ACTIVE_BAR'):
        engine.completed(current, _bar(current.end+15*ONE, '110', high='112'))
    assert engine.completed(previous, current)['exit'] is None
    decision = engine.completed(current, _bar(current.end+15*ONE, '110.5', high='112'))
    assert decision['exit'].action == 'CLEAR' and decision['exit'].quantity == 4
    assert engine.state.quantity == 4


def test_p14_uses_1450_physical_loss_and_keeps_existing_clear():
    end = AFTERNOON+90*ONE
    engine = _opened((_session(DAY, AFTERNOON, end),), AFTERNOON+15*ONE)
    at = end-10*ONE
    assert engine.minute_mark(_minute(at-ONE, AFTERNOON, end, '105')) is None
    clear = engine.minute_mark(_minute(at, AFTERNOON, end, '105'))
    assert clear.reasons == ('P14_CURRENT_15M_OR_30M_LOSS_AT_1450',)
    assert clear.quantity == 4 and clear.confirmed_at == at+TICK
    assert engine.minute_mark(_minute(at, AFTERNOON, end, '105')) is None


def test_direct_daily_nonprofit_triggers_on_third_completed_close():
    sessions = tuple(_session((START+i*timedelta(days=1)).date(), START+i*timedelta(days=1),
                              START+i*timedelta(days=1)+60*ONE) for i in range(5))
    previous = _bar(sessions[0].end, '103', frequency='1d')
    engine = _opened(sessions, previous.end, frequency='1d')
    for idx, session in enumerate(sessions[1:4], 1):
        current = _bar(session.end, '103', frequency='1d')
        assert engine.completed(previous, current)['exit'] is None
        intent = engine.minute_mark(_minute(session.end, session.start, session.end, '103'))
        if idx == 3:
            assert intent.reasons == ('P11_DAY_THREE_CURRENT_REMAINING_NONPROFIT',)
        else:
            assert intent is None
        previous = current


def test_jm2405_same_contract_pairs_and_upper_prefix():
    path = (management.ROOT / 'output/subing-adaptive-47/universe/2024q1/jm/'
            'JM2405-2024-01-02-2024-03-29/receipt.json')
    tape = management.PhysicalEvidence(path)
    coverage = tape.coverage()
    assert coverage['manager_pairs'] == {'15m': 1318, '30m': 688, '60m': 402, '1d': 58}
    assert coverage['position_status'] == 'LEDGER_RECEIPTS_REQUIRED'
    target = AT('2024-03-29T06:45:00+00:00')
    previous, current = tape.pair('15m', target)
    assert previous.known_at < current.end and current.contract == previous.contract == CONTRACT
    upper = tape.upper('15m', target, 'SHORT')
    assert upper.confirmed_at < current.end and upper.contract == CONTRACT


def test_long_handover_binds_straddling_predecessor_before_ema_clear():
    from guiyi_quant.subing_original.holding import HoldingObservation

    session = _session(DAY, START, START+180*ONE)
    engine = management.ManagementReplay('jm', CONTRACT, (session,))
    entry = START+15*ONE
    engine.queue(EntryIntent('long-entry', 'jm', CONTRACT, 'LONG', entry+TICK, '15m', entry, DAY))
    engine.receive(replace(_fill(entry+ONE), side='LONG', decision_id='long-entry'))
    previous = _bar(entry, '106', ema='100', low='100')
    for offset in range(1, 7):
        current = _bar(entry+offset*15*ONE, '106', ema='100', low='100')
        target = None
        if offset == 6:
            known = START+90*ONE
            target = HoldingObservation('jm', CONTRACT, '30m', known, known+TICK, True)
        result = engine.completed(previous, current, gross_floating=D(720), upper=target)
        previous = current
    assert result['handover'].active_frequency == '30m'
    straddling = _bar(START+120*ONE, '103', ema='100', low='100', frequency='30m')
    first = _bar(START+150*ONE, '98', ema='100', low='95', frequency='30m')
    assert not engine.expects(straddling.end, DAY)
    assert engine.expects(first.end, DAY)
    clear = engine.completed(straddling, first)['exit']
    assert clear.quantity == 4 and management.rules.B19 in clear.reasons


@pytest.mark.parametrize('delays', [0, 1, 3])
def test_opt_in_p9_handover_keeps_the_old_manager_until_new_positive_evidence(delays):
    from guiyi_quant.subing_original.holding import HoldingObservation

    session = _session(DAY, START, START+180*ONE)
    engine = management.ManagementReplay('jm', CONTRACT, (session,), require_p9_handover=True)
    entry = START+15*ONE
    engine.queue(EntryIntent('long-entry', 'jm', CONTRACT, 'LONG', entry+TICK, '15m', entry, DAY))
    engine.receive(replace(_fill(entry+ONE), side='LONG', decision_id='long-entry'))
    previous = _bar(entry, '106', ema='100', low='100')
    upper_at = START+90*ONE
    target = HoldingObservation('jm', CONTRACT, '30m', upper_at, upper_at+TICK, True)
    for offset in range(1, 7):
        current = _bar(entry+offset*15*ONE, '106', ema='100', low='100')
        result = engine.completed(previous, current, gross_floating=D('-600'),
                                  upper=target if offset == 6 else None)
        previous = current
    assert engine.policy == management.P9_GATE_POLICY
    assert result['status'] == 'WAIT_EVIDENCE' and result['reasons'] == ('P9_HANDOVER_NONPOSITIVE_FLOATING',)
    assert result['handover'] is None and engine.state.period.active_frequency == '15m'
    assert engine.state.exit_state.last_bar_end == current.end and engine.state.holding_progress.qualified_run == 6
    for offset in range(delays):
        following = _bar(current.end+15*ONE, '106', ema='100', low='100')
        result = engine.completed(current, following, gross_floating=D(0))
        assert result['handover'] is None and result['exit'] is None
        assert engine.state.period.active_frequency == '15m'
        assert engine.state.holding_progress.qualified_run == 7 + offset
        assert engine.state.exit_state.last_bar_end == following.end
        current = following
    following = _bar(current.end+15*ONE, '106', ema='100', low='100')
    prior = max(t for t in engine.endpoints['30m'] if t < following.end)
    target = HoldingObservation('jm', CONTRACT, '30m', prior, prior+TICK, True)
    result = engine.completed(current, following, gross_floating=D(300), upper=target)
    assert result['handover'].active_frequency == '30m'
    assert result['handover'].active_since == following.known_at

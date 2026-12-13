from datetime import datetime, timedelta
from types import SimpleNamespace

from scripts.research import subing_original_discipline80 as audit


TICK = timedelta(microseconds=1)
START = datetime.fromisoformat('2026-02-03T21:00:00+08:00')
DAY = datetime.fromisoformat('2026-02-04T00:00:00+08:00').date()


def at(minutes):
    return START + timedelta(minutes=minutes)


def window(left, right):
    return SimpleNamespace(start=at(left), end=at(right), trading_day=DAY)


def inputs(prices, *, cut, delay=TICK):
    bars = [dict(bar_end=at(n).isoformat(), confirmed_at=(at(n)+TICK).isoformat(), trading_day=str(DAY),
                 phase='OWNED', quality='VERIFIED', source=str(n), completed=True, low='90', high='110',
                 close=str(price)) for n, price in prices]
    tape = audit.ENTRY.Tape(dict(product='jm',physical_contract='JM2605',frequencies={'15m':dict(bars=bars)}))
    cross = dict(product='jm', physical_contract='JM2605', trading_day=str(DAY), frequency='15m',
                 direction='LONG', bar_end=at(cut).isoformat(), confirmed_at=(at(cut)+delay).isoformat(),
                 source=str(cut))
    return tape, cross


def test_unproven_calendar_prefix_cannot_admit_after_missing_middle_close():
    sessions = (window(0, 60),)
    tape, cross = inputs([(15,100), (45,111)], cut=45)
    assert tape.opening(cross).reason == 'P17_RANGE_EXIT_CONFIRMED'
    strict = audit.strict_opening(tape, cross, sessions)
    assert strict.reason == 'P17_COMPLETED_15M_PREFIX_UNPROVEN'
    assert audit.risk.qualify_entry('OPEN_LONG', strict) == 'WAIT_OPENING_RANGE'
    tape, cross = inputs([(15,100), (30,110), (45,111)], cut=45)
    assert audit.strict_opening(tape, cross, sessions).first_exit_at == at(45)


def test_opening_line_is_required_and_signal_cannot_read_an_unconfirmed_close():
    sessions = (window(0,60),)
    tape, cross = inputs([(30,100), (45,112)], cut=45)
    assert audit.strict_opening(tape, cross, sessions) == audit.UNPROVEN
    tape, cross = inputs([(15,100), (30,101), (45,112)], cut=45, delay=timedelta(0))
    assert audit.strict_opening(tape, cross, sessions) == audit.UNPROVEN
    tape, cross = inputs([(15,100), (30,101), (45,112)], cut=45)
    assert audit.strict_opening(tape, dict(cross, source='wrong-contract-source'), sessions) == audit.UNPROVEN
    tape, cross = inputs([(15,100)], cut=15)
    assert audit.strict_opening(tape, cross, sessions).reason == 'P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE'


def test_night_opening_carries_across_disconnected_sessions_on_same_trading_day():
    sessions = (window(0,30), window(720,750))
    tape, cross = inputs([(15,100), (30,111), (735,110), (750,89)], cut=735)
    result = audit.strict_opening(tape, cross, sessions)
    assert result.first_exit_at == at(30)
    assert result.reason == 'P17_RANGE_EXIT_CONFIRMED'
    assert audit.strict_opening(*inputs([(15,100), (30,111), (735,110)], cut=735), sessions) == result
    assert audit.strict_opening(tape, cross, sessions[1:]) == audit.UNPROVEN


def test_transition_trace_strict_edges_direct_switch_and_immutable_prefix():
    points = [dict(at=at(n*15), known_at=at(n*15)+TICK, close=audit.D(price), low=audit.D(90), high=audit.D(110),
                   vwap=audit.D(100), gap=None, last_minute_source=str(n))
              for n, price in enumerate([100,110,111,89,90,91,112,100], 1)]
    states, events = audit.trace(points)
    assert [e['event'] for e in events] == [
        'FIRST_EXIT','DIRECT_SIDE_SWITCH','RETURN_EDGE','REEXIT','RETURN_INTERIOR',
    ]
    assert states[at(30)]['phase'] == 'NEVER_EXITED'
    assert states[at(75)]['phase'] == 'INSIDE_AFTER_RETURN'
    assert states[at(105)]['phase'] == 'OUTSIDE_AFTER_RETURN'
    assert states[at(120)]['last_return']['known'] == at(120)+TICK
    for count in range(1, len(points)+1):
        prefix, _ = audit.trace(points[:count])
        end = points[count-1]['at']
        assert prefix[end] == states[end]

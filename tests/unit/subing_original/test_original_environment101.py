from datetime import date, datetime, time, timedelta
from hashlib import sha256

import pytest

from scripts.research import subing_original_anchors86 as anchors
from scripts.research import subing_original_environment101 as env
from scripts.research import subing_original_multiperiod101 as periods
from tests.unit.subing_original.test_original_forward93 import BJT, _bar, make_example


def _pin(value):
    return sha256(value.encode()).hexdigest()


def test_higher_period_approval_never_becomes_a_15m_order():
    periods.protocol()
    day = date(2024, 1, 25)
    end = datetime.combine(day, time(10), BJT)
    signals = [
        dict(frequency=f, contract='JM2405', at=end, confirmed_at=end, day=str(day),
             side='SHORT', source=_pin(f), action='OPEN_SHORT')
        for f in ('15m', '30m')
    ]
    group = dict(signals=signals, contract='JM2405', day=day, at=end, confirmed_at=end,
                 unavailable=(), finalization=True, relation='SAME_SIDE', qualified=('15m', '30m'),
                 review='A26_OPEN_ONCE_MANAGED_BY_LARGEST', manager='30m')
    proofs = {s['frequency']: dict(s, known_at=end, scope='REVIEWED', status='VERIFIED', missing={})
              for s in signals}
    assert periods.gate(group, proofs) == 'HIGHER_EXECUTION_UNSUPPORTED'
    proofs['30m']['missing'] = {'local': 'ADJACENT_ENDPOINT_UNPROVEN'}
    assert periods.gate(group, proofs) == 'WAIT_ADJACENT_EVIDENCE'


def _session(day, first, last):
    return env.forward.SessionProof(day,first,last,first-env.TICK,_pin(day.isoformat()))


def _calendar(sessions):
    day = sessions.sessions[0].trading_day
    earlier = day-timedelta(days=1)
    now = sessions.sessions
    before = (_session(earlier,datetime.combine(earlier,time(13),BJT),
                       datetime.combine(earlier,time(15),BJT)),)
    return env.EnvironmentCalendar({earlier:before,day:now},source=_pin('calendar'))


def _tape(template, **changes):
    rows = dict(template.rows,**changes)
    return env.forward.admission.TAPE(dict(product=template.product,physical_contract=template.contract,
                                           frequencies={f:dict(bars=r) for f,r in rows.items()}))


def _stale_upper(tape):
    previous, current = tape.rows['30m']
    stale = dict(previous,trading_day='2026-10-05')
    for k in ('bar_end','confirmed_at'):
        stale[k] = (env.AT(previous[k])-timedelta(days=70)).isoformat()
    return _tape(tape, **{'30m': [stale, current]})


def test_previous_upper_endpoint_cannot_be_replaced_by_old_physical_line():
    tape, cross, sessions = make_example()
    calendar = _calendar(sessions)
    evidence = env.inspect(tape, cross, calendar)
    assert evidence['status'] == 'VERIFIED'
    assert evidence['upper']['30m']['previous_end'].hour == 15
    # Missing evidence must stop admission before consulting the geometry library.
    result = env.admit(_stale_upper(tape), cross, calendar, library=None)
    assert result['action'] == 'WAIT_EVIDENCE'
    assert result['missing']['30m']['reason'] == 'ADJACENT_ENDPOINT_UNPROVEN'


@pytest.mark.skipif(not (anchors.OUTPUT / f'{env.forward.LIBRARY}.json').exists(),
                    reason='Requires the sealed batch 86 geometry archive')
def test_sealed_library_preserves_valid_admission_but_rejects_stale_upper():
    tape, cross, sessions = make_example()
    calendar = _calendar(sessions)
    library = env.forward.load_library()
    original = env.forward.admit(tape,cross,sessions,library)
    assert env.admit(tape,cross,calendar,library) == original
    changed = _stale_upper(tape)
    assert env.forward.admit(changed,cross,sessions,library)['action'] == 'OPEN_SHORT'
    result = env.admit(changed,cross,calendar,library)
    assert result['action'] == 'WAIT_EVIDENCE'
    assert result['missing']['30m']['reason'] == 'ADJACENT_ENDPOINT_UNPROVEN'


def test_same_clock_upper_and_future_sessions_do_not_change_evidence():
    tape, cross, sessions = make_example()
    calendar = _calendar(sessions)
    first = env.inspect(tape,cross,calendar)
    at = env.AT(cross['bar_end'])
    today = sessions.sessions[0]
    following = today.trading_day+timedelta(days=1)
    next_day = _session(following,today.start+timedelta(days=1),today.end+timedelta(days=1))
    added = env.EnvironmentCalendar(dict(calendar.sessions)|{following:(next_day,)},source=_pin('longer'))
    future = _bar(at,2000,999,'42')
    changed = _tape(tape,**{'30m':[*tape.rows['30m'],future]})
    assert env.inspect(changed,cross,added) == first
    truncated = _tape(tape,**{'15m':[tape.rows['15m'][0],tape.rows['15m'][-1]]})
    assert env.inspect(truncated,cross,calendar)['missing']['local']['reason'] == 'ADJACENT_ENDPOINT_UNPROVEN'


def test_weekend_night_session_and_daily_use_proven_trading_day_order():
    thursday, friday, monday = (date(2025,7,n) for n in (24,25,28))
    thu_open = datetime.combine(thursday,time(9),BJT)
    fri_open = datetime.combine(friday,time(9),BJT)
    night = datetime.combine(friday,time(21),BJT)
    day_open = datetime.combine(monday,time(9),BJT)
    sessions = {thursday:(_session(thursday,thu_open,thu_open+timedelta(hours=6)),),
                friday:(_session(friday,fri_open,fri_open+timedelta(hours=6)),),
                monday:(_session(monday,night,night+timedelta(hours=2)),
                        _session(monday,day_open,day_open+timedelta(hours=6)))}
    calendar = env.EnvironmentCalendar(sessions,source=_pin('authoritative days'))
    local, gap = calendar.expected_pair(monday,'15m',night+timedelta(minutes=15),local=True)
    assert gap is None and local == ((friday,sessions[friday][-1].end),(monday,night+timedelta(minutes=15)))
    daily, gap = calendar.expected_pair(monday,'1d',sessions[monday][-1].end,local=False)
    assert gap is None and daily == ((thursday,sessions[thursday][-1].end),(friday,sessions[friday][-1].end))
    incomplete = env.EnvironmentCalendar({monday:sessions[monday]},source=_pin('owned day only'))
    assert incomplete.expected_pair(monday,'1d',sessions[monday][-1].end,local=False) == (
        (), 'PREVIOUS_SESSION_UNPROVEN')

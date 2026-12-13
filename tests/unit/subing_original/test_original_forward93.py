"""Synthetic cross and clock fixtures. No post-March market data is accessed."""

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo

import pytest

from scripts.research import subing_original_forward93 as forward


BJT = ZoneInfo('Asia/Shanghai')
MINUTE = timedelta(minutes=1)
TICK = forward.TICK
CONTRACT = 'JM2705'


def _source(label):
    return sha256(label.encode()).hexdigest()


def _bar(end, close, ema, dif, dea='-1', *, low=1255, high=1290):
    return dict(bar_end=end.isoformat(),confirmed_at=(end+TICK).isoformat(),trading_day=end.date().isoformat(),
                source=_source(end.isoformat()+':'+str(close)+':'+str(ema)),phase='OWNED',epoch=0,completed=True,
                factor_ready=True,quality='VERIFIED',close=str(close),open=str(close),low=str(low),high=str(high),
                volume='50',ema=str(ema),dif=str(dif),dea=str(dea),ema_slope='-2')


def make_example(day=date(2026,12,15)):
    """Build a synthetic 09:45 bearish crossover using the real sealed calibration library."""
    start = datetime.combine(day,time(9),BJT)
    yesterday = day-timedelta(days=1)
    prior = datetime.combine(yesterday,time(15),BJT)
    rows = [
        _bar(start+15*MINUTE,1278,1282,'0',low=1265),
        _bar(start+30*MINUTE,1270,1280,'0',low=1267),
        _bar(start+45*MINUTE,1258,1278,'-2',low=1255,high=1270),
    ]
    upper30 = [_bar(prior,1274,'1275.5','0'),_bar(start+30*MINUTE,1270,1275,'0')]
    upper60 = [_bar(prior-60*MINUTE,1279,1285,'0'),_bar(prior,1274,1284,'0')]
    tape = forward.admission.TAPE(dict(product='jm',physical_contract=CONTRACT,
                frequencies={'15m':dict(bars=rows),'30m':dict(bars=upper30),'60m':dict(bars=upper60)}))
    cross = dict(rows[-1],product='jm',physical_contract=CONTRACT,frequency='15m',direction='SHORT',height='-1')
    sessions = forward.InstrumentDay(CONTRACT,(
        forward.SessionProof(day,start,start+75*MINUTE,start-TICK,_source(day.isoformat())),))
    return tape,cross,sessions


def test_real_library_synthetic_after_activation_and_no_backdating():
    lib = forward.load_library()
    tape,cross,sessions = make_example()
    row = forward.admit(tape,cross,sessions,lib)
    assert row==forward.admission._row(forward.admission._signal(tape,cross,sessions.sessions,lib))
    assert (row['action'],row['geometry'],row['range_reason'],row['intent'])==(
        'OPEN_SHORT','NEAR','P17_RANGE_EXIT_CONFIRMED',None)
    assert row['range_exit']==row['at'] and row['at'].astimezone(BJT).strftime('%H:%M')=='09:45'
    older = make_example(date(2026,12,10))
    waiting = forward.admit(*older,lib)
    assert waiting['action']=='WAIT_EVIDENCE' and waiting['geometry']=='UNPROVEN'


@pytest.mark.parametrize('forgery', ['partial','clock','label','source'])
def test_partial_or_mutated_library_fails_closed(forgery):
    lib = forward.load_library()
    first,*others = lib
    changed = {
        'partial': tuple(others),
        'clock': (replace(first,known_by=first.known_by-timedelta(days=5)),*others),
        'label': (replace(first,anchor=replace(first.anchor,geometry='NEAR' if first.anchor.geometry=='FAR'
                                              else 'FAR')),*others),
        'source': (replace(first,answer_source='not-sealed'),*others),
    }
    with pytest.raises(ValueError,match='LIBRARY_MEMBERS_OR_CLOCK'):
        forward.admit(*make_example(),changed[forgery])


def test_future_upper_not_used_and_missing_visible_upper_fails_closed():
    tape,cross,sessions = make_example()
    lib = forward.load_library()
    genuine = forward.admit(tape,cross,sessions,lib)
    bars = {f:rows[:] for f,rows in tape.rows.items()}
    bars['30m'].append(_bar(forward._at(cross['bar_end']),1800,1000,'9'))
    new = forward.admission.TAPE(dict(product=tape.product,physical_contract=tape.contract,
                                     frequencies={f:dict(bars=r) for f,r in bars.items()}))
    assert forward.admit(new,cross,sessions,lib)==genuine
    bars['30m'].pop(1)
    missing = forward.admission.TAPE(dict(product=tape.product,physical_contract=tape.contract,
                                         frequencies={f:dict(bars=r) for f,r in bars.items()}))
    with pytest.raises(ValueError,match='UPPER_ENDPOINTS'):
        forward.admit(missing,cross,sessions,lib)


def test_reject_misbound_calendar_and_retimestamped_signal():
    tape,cross,sessions = make_example()
    lib = forward.load_library()
    with pytest.raises(ValueError,match='CALENDAR_CONTRACT'):
        forward.admit(tape,cross,replace(sessions,contract='JM2709'),lib)
    late = replace(sessions.sessions[0],known_at=forward._at(cross['confirmed_at']))
    with pytest.raises(ValueError,match='CALENDAR_PREFIX'):
        forward.admit(tape,cross,replace(sessions,sessions=(late,)),lib)
    stale = cross|dict(confirmed_at=cross['bar_end'])
    with pytest.raises(ValueError,match='SIGNAL_CLOCK'):
        forward.admit(tape,stale,sessions,lib)


def test_extra_cross_attributes_cannot_inject_labels_or_counterfactual_volume():
    tape,cross,sessions = make_example(date(2026,12,10))
    lib = forward.load_library()
    attempted = cross | dict(geometry='NEAR', action='OPEN_SHORT', hypothetical_volume='100000')
    assert forward.admit(tape,attempted,sessions,lib)==forward.admit(tape,cross,sessions,lib)

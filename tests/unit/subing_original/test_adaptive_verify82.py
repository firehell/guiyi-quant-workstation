from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest

from scripts.research import subing_adaptive_verify82 as audit


AT = audit.TARGET
TICK = audit.TICK


def minute(at, day):
    return Obj(execution=Obj(bar=Obj(bar_end=at,trading_day=day)))


@dataclass(frozen=True)
class Execution:
    minutes: tuple
    rank1_by_day: dict
    calendar: tuple


def test_episode_starts_from_trade_day_first_minute_and_excludes_later_market():
    start = AT-timedelta(hours=13)
    day = AT.date()
    later = day+timedelta(days=1)
    calendar = (Obj(contract=audit.CONTRACT,sessions=(Obj(start=start,trading_day=day),)),)
    rows = (minute(start+timedelta(minutes=1),day),minute(AT,day),minute(AT+timedelta(days=1),later))
    original = Execution(rows,{day:audit.CONTRACT,later:audit.CONTRACT},calendar)
    report = dict(minute_count=2,daily=[dict(day=day.isoformat(),at=AT.isoformat())])
    result = audit.episode_input((original,{},None),report,day)
    assert result[0].minutes == rows[:2] and result[2]==rows[0].execution.bar.bar_end
    with pytest.raises(ValueError,match='EPISODE_WINDOW'):
        audit.episode_input((original,{},None),dict(report,minute_count=3),day)


def test_marks_on_the_same_close_keep_exit_pending_after_confirmation(monkeypatch):
    old = audit.CONTRACT,'SHORT',AT-timedelta(days=1)
    leg = dict(action='OPEN',quantity=4,price='1078.5',trading_day=AT.date().isoformat(),gross='0',fee='25')
    exit_order = (old,'CLEAR',4,(AT+TICK).isoformat(),('CONFIRMED_EXIT',))
    events = {old[2]:[('FILL',(old,leg))],AT+TICK:[('ORDER',('exit-id',exit_order))]}
    monkeypatch.setattr(audit.cohort,'state_events',lambda book:(events,{}))
    view = audit.state_on({},(AT,AT+TICK))
    assert view[AT]['inventory']==((old,4),) and view[AT]['pending']==()
    assert view[AT+TICK]['inventory']==((old,4),) and view[AT+TICK]['pending']==(exit_order,)
    assert view[AT+TICK]['cash']==D(999975)


def test_command_slice_preserves_order_within_the_same_physical_minute():
    day = AT.date()
    earlier = AT-timedelta(minutes=1)
    execution = Obj(minutes=(minute(earlier,day),minute(AT,day)))
    report = dict(ledger_commands=[dict(after=1,command='prior'),
                                   dict(after=2,command='management'),dict(after=2,command='clear')])
    result = audit.command_slice(report,execution,AT,AT)
    assert [r['command'] for r in result] == ['management','clear']

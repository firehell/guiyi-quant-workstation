from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj

from scripts.research import subing_adaptive_verify79 as audit


AT = datetime(2024,2,29,7,0,tzinfo=timezone.utc)
CONTRACT = 'JM2405'
MINUTE = timedelta(minutes=1)


def row(at, start, end, day, *, contract=CONTRACT, active=True):
    bar = Obj(physical_contract=contract,bar_end=at,trading_day=day,session_open_at=start,session_close_at=end)
    return Obj(active_rank1=active,execution=Obj(bar=bar))


def test_first_quote_may_cross_a_small_session_and_trading_day():
    night = AT+timedelta(hours=6)
    first = night+MINUTE
    end = night+timedelta(hours=2)
    old_day, new_day = AT.date(), (AT+timedelta(days=1)).date()
    origin = row(AT,AT-timedelta(hours=1),AT,old_day)
    first_row = row(first,night,end,new_day)
    request = dict(contract=CONTRACT,confirmed_at=(AT+audit.chain.base.p9.TICK).isoformat())
    market = Obj(rows={(CONTRACT,AT):origin,(CONTRACT,first):first_row},
                 candidate_after=lambda contract,known:first,
                 sessions={(CONTRACT,new_day,night):end})
    clock = audit.clock_witness(market,request,AT)
    assert clock['crosses_session'] and clock['same']
    assert clock['first']==first and clock['due']==first+MINUTE
    assert audit.sessions_match(first_row,row(first+MINUTE,night,end,new_day))


def test_retry_cannot_cross_small_session_roll_or_skip_one_minute():
    start, end = AT, AT+timedelta(hours=1)
    day = AT.date()
    first = row(AT+MINUTE,start,end,day)
    assert not audit.sessions_match(first,row(AT+MINUTE*3,start,end,day))
    assert not audit.sessions_match(first,row(AT+MINUTE*2,start+MINUTE,end,day))
    assert not audit.sessions_match(first,row(AT+MINUTE*2,start,end,day,contract='JM2409'))
    assert not audit.sessions_match(first,row(AT+MINUTE*2,start,end,day,active=False))

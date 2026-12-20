from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_whipsaw58 as s


def test_transitions_skip_ties_without_extending_history():
    assert s.transitions(list(map(D,[1,0,-1,0,1,0])))==2
    assert s.transitions(list(map(D,[-1,0,-1,0,1,0])))==1
    assert s.transitions([D(0)]*6)==0
    with pytest.raises(ValueError,match='WINDOW'):
        s.transitions([D(1)]*5)


def sample():
    times = [datetime(2025,1,2,tzinfo=timezone.utc)+timedelta(minutes=15*i) for i in range(8)]
    series = [dict(bar_end=t.isoformat(),confirmed_at=(t+s.c.base.p9.TICK).isoformat(),phase='OWNED',
                   completed=True,quality='VERIFIED',factor_ready=True,epoch=1,source=str(i),close=str(10+v),ema='10')
              for i,(t,v) in enumerate(zip(times,[-1,1,0,-1,1,1,1,-1]))]
    tape = SimpleNamespace(contract='JM2505',ends={'15m':times},data={'15m':series})
    row = dict(at=times[6],contract=tape.contract,action='OPEN_LONG',side='LONG',source='6',evidence='key',
               confirmed_at=times[6]+s.c.base.p9.TICK)
    return row,tape


def test_only_screens_original_openings_and_is_prefix_stable():
    row,tape = sample()
    wait = dict(row,action='WAIT_EVIDENCE')
    rows,gates = s.apply([wait,row],{tape.contract:tape})
    assert rows[0]==wait and rows[1]['action']=='WAIT_WHIPSAW58' and row['action']=='OPEN_LONG'
    assert len(gates)==1 and gates[0]['changes']==2 and gates[0]['sources']==list('123456')
    tape.data['15m'].pop()
    tape.ends['15m'].pop()
    assert s.screen(row,tape)==(rows[1],gates[0])
    tape.data['15m'][3]['close']='10'
    assert s.screen(row,tape)[0]==row


@pytest.mark.parametrize('bad',[dict(epoch=2),dict(completed=False),dict(quality='UNKNOWN'),
                               dict(confirmed_at='2025-01-03T12:00:00+00:00')])
def test_breaks_and_clock_drift_are_not_a_side_change(bad):
    row,tape = sample()
    tape.data['15m'][3].update(bad)
    with pytest.raises(ValueError,match='BAR'):
        s.screen(row,tape)


def test_month_check_fails_if_settled_delta_is_misassigned_to_cash():
    pair = dict(delta=D('25'),unrealized=D('5'),changes=[dict(contract='JM2501',realized_difference=D(20))])
    assert s.realized_by_month(pair)=={'JM2501':D(20)}
    with pytest.raises(ValueError,match='CASH'):
        s.realized_by_month(dict(pair,unrealized=D(0)))

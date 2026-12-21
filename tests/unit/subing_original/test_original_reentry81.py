from dataclasses import replace
from datetime import datetime, timedelta
import json

import pytest

from scripts.research import subing_original_reentry81 as audit


START = datetime.fromisoformat('2026-02-03T21:00:00+08:00')
DAY = datetime.fromisoformat('2026-02-04T00:00:00+08:00').date()
TICK = timedelta(microseconds=1)


def bar(minute, close, volume=100):
    at = START + timedelta(minutes=minute)
    return audit.Bar('JM2605', DAY, at, at+TICK, str(minute), audit.D(min(90,close)), audit.D(max(110,close)),
                     audit.D(close), audit.D(volume) if volume is not None else None)


def test_reentry_persists_at_edges_and_ends_at_next_strict_exit():
    bars = [bar(n*15,close) for n,close in enumerate([100,110,111,89,90,91,110,112,100],1)]
    states = tuple(audit.scan(bars,[b.at for b in bars]))
    assert [state.inside_run for state in states] == [0,0,0,0,1,2,3,0,1]
    assert [state.event for state in states] == [
        None,None,'FIRST_EXIT','DIRECT_SIDE_SWITCH','RETURN_EDGE',None,None,'REEXIT','RETURN_INTERIOR',
    ]
    assert states[1].first_exit is None
    assert states[2].first_exit == bars[2].at
    assert states[6].last_return == bars[4].at
    assert states[7].reentered is False
    assert states[8].last_reexit == bars[7].at


def test_prefix_and_json_checkpoint_are_identical_across_night_and_day_sessions():
    bars = [bar(15,100,25),bar(30,112,25),bar(45,106,10),bar(735,103,20),bar(750,90,None),bar(765,89,51)]
    ends = [b.at for b in bars]
    all_bars = tuple(audit.scan(bars,ends))
    assert all_bars[3].reentered
    assert all_bars[3].opening.at == bars[0].at
    assert all_bars[3].previous == bars[2]
    assert [state.volume_relation for state in all_bars] == ['UNPROVEN','EQUAL','LESS','MORE','UNPROVEN','UNPROVEN']
    for i in range(1,len(bars)):
        prefix = tuple(audit.scan(bars[:i],ends[:i]))
        assert prefix == all_bars[:i]
        saved = json.loads(json.dumps(audit.checkpoint(prefix[-1])))
        resumed = audit.advance(audit.restore(saved), bars[i], expected_at=ends[i])
        assert resumed == all_bars[i]
    next_day = replace(bar(1515,105,25), day=DAY+timedelta(days=1))
    next_open = audit.advance(None, next_day, expected_at=next_day.at, prior=bars[-1])
    assert not next_open.reentered
    assert next_open.volume_relation == 'LESS'
    assert next_open.opening == next_day


def test_missing_endpoint_and_cross_contract_or_late_predecessor_are_rejected():
    first, second, third = bar(15,100),bar(30,111),bar(45,109)
    with pytest.raises(ValueError,match='SCHEDULE'):
        tuple(audit.scan([first,third],[first.at,second.at,third.at]))
    with pytest.raises(ValueError,match='PREDECESSOR'):
        audit.advance(None, second, expected_at=second.at, prior=replace(first,contract='JM2509'))
    with pytest.raises(ValueError,match='PREDECESSOR'):
        audit.advance(None, second, expected_at=second.at, prior=replace(first,known=second.at))
    first_state = audit.advance(None, first, expected_at=first.at)
    with pytest.raises(ValueError,match='SCOPE'):
        audit.advance(first_state, replace(second,day=DAY+timedelta(days=1)), expected_at=second.at)

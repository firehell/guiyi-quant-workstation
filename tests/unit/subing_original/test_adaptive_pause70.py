from datetime import date, datetime, timezone

from scripts.research import subing_adaptive_pause70 as m


def test_following_trading_day_is_required_even_if_unfolded_at_night():
    halted = m.s57.Streak(losses=(1,2,3),halted=date(2025,9,25),touched=True)
    evidence = dict(technical=True,day=date(2025,9,26),completed=True,changed=False,lots=0,pending=(),
                    guarded=False,funded=True,sized=True)
    assert m.gates(halted,**evidence)==m.REVIEW
    assert m.gates(halted,**dict(evidence,day=date(2025,9,25)))=='SAME_TRADING_DAY'
    assert m.gates(halted,**dict(evidence,completed=False))=='OUTSIDE_CURRENT_COMPLETION'
    assert m.gates(halted,**dict(evidence,changed=True))==m.OCCUPIED
    assert m.gates(halted,**dict(evidence,pending=('exit',)))==m.OCCUPIED
    assert m.gates(halted,**dict(evidence,guarded=True))==m.DAILY
    assert m.gates(halted,**dict(evidence,technical=False))=='TECHNICAL_FILTER'


def test_order_frontier_excludes_current_submission_and_clears_superseded_exit():
    before = datetime(2025,9,25,14,tzinfo=timezone.utc)
    at = before.replace(minute=15)
    later = at.replace(minute=30)
    rows = (before,at,later)
    signals = {x:dict(confirmed_at=(x+m.TICK).isoformat()) for x in rows}
    attempts = {at:dict(request_id='just-opened')}
    def event(id_, point, status):
        return dict(decision_id=id_,at=point.isoformat(),status=status)
    events = [event('old-exit',before,'PENDING'),event('old-exit',at,'SUPERSEDED'),
              event('just-opened',at+m.TICK,'PENDING')]
    known = m.frontier(events,signals,attempts)
    assert known[before]['pending']==('old-exit',)
    assert known[at]['pending']==() and known[at]['at_clock']==(events[1],)
    assert known[later]['pending']==('just-opened',) and known[later]['at_clock']==()

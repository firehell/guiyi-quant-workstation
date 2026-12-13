from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

from scripts.research import subing_adaptive_retry58 as r


def test_recovery_requires_preexisting_price_rejection_and_the_same_minute(monkeypatch):
    contract, side, signal = r.FOCUS
    at = '2024-09-26T06:01:00+00:00'
    original_attempt = dict(contract=contract, side=side, at=signal, status='QUEUED', request_id='old')
    candidate_attempt = dict(original_attempt, request_id='new')
    old = dict(attempts=[original_attempt], order_events=[
        dict(decision_id='old', at=at, status='REJECTED', reason=r.grace.QUOTE_REJECTED)],
        daily=[dict(cash='1000000')], settled_net='0', ledger_commands=[])
    candidate = dict(attempts=[candidate_attempt], order_events=[
        dict(decision_id='new', at=at, status='FILLED', reason='OPEN')],
        daily=[dict(cash='999998')], settled_net='6', ledger_commands=[])
    monkeypatch.setattr(r.continuous, 'compare_paths', lambda *_: [
        dict(contract=contract, side=side, signal=signal, kind='ADDED', before=None,
             after=[(contract,side,'OPEN',4,'1343.5','2','open','0')])])
    monkeypatch.setattr(r.continuous, 'rounds', lambda *_: {})
    state = r.attempts(candidate)
    grants = {r.FOCUS: dict(side=side,terminal='FILLED',initial={'at':at})}
    result = r.attribution(old,candidate,state,grants)
    assert result['quote_restorations']['LONG'] == 1 and result['floating_change'] == D(8)
    assert result['realized_by_mechanism']['SAME_INITIAL_QUOTE_REJECTION'] == D(-2)
    grants[r.FOCUS]['initial']['at'] = '2024-09-26T06:02:00+00:00'
    result = r.attribution(old,candidate,state,grants)
    assert not result['quote_restorations'] and result['other_retry_fills'][
        'REJECTED:SLIPPAGE_OUTSIDE_BAR'] == 1


def test_first_candidate_requires_strictly_available_terms():
    market = object.__new__(r.Market)
    start = datetime(2024, 10, 8, 1, tzinfo=timezone.utc)
    first, second = start+timedelta(minutes=1), start+timedelta(minutes=2)
    market.active = {'JM2501':[first,second]}
    def minute(at,known):
        return SimpleNamespace(execution=SimpleNamespace(bar=SimpleNamespace(bar_end=at)), facts_known_at=known)
    market.rows = {('JM2501',first):minute(first,first),
                   ('JM2501',second):minute(second,first)}
    assert market.candidate_after('JM2501',start) == second


def test_position_roll_event_does_not_overwrite_an_opening_fill_state():
    row = {'request_id':'same-id','status':'QUEUED'}
    events = {'same-id':[
        {'status':'PENDING','reason':'AFTER_CONFIRMATION_ONLY'},
        {'status':'FILLED','reason':'OPEN'},
        {'status':'WAITING','reason':'ROLLOVER_OLD_PHYSICAL_POSITION'},
    ]}
    assert r.observed_state(row,events) == 'FILLED:OPEN'
    assert r.rejection_evidence(row,events) is None
    assert set(r.protocol()) == {'base','medium','high'}

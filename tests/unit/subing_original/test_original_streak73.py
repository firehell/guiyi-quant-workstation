from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_streak73 as m


def at(day,hour):
    return datetime(2025,9,day,hour,tzinfo=timezone.utc)


def test_permission_resets_native_count_even_without_an_open_while_cash_streak_remains():
    closes = [dict(at=at(23,n),day='2025-09-23',net=D(-1)) for n in (2,3,4)]
    closes += [dict(at=at(25,4),day='2025-09-25',net=D(-2)),dict(at=at(25,6),day='2025-09-25',net=D(0))]
    reviews = [dict(allowed=True,evidence=dict(known_at=at(24,2).isoformat(),day='2025-09-24'))]
    factual = m.timeline(closes,reviews)
    assert len(factual['halts'])==1 and factual['reviews'][0]['rolling_before']==3
    assert [(v['count'],v['rolling']) for v in factual['transitions']][-3:]==[(0,3),(1,4),(0,0)]
    assert factual['terminal_halt'] is None and factual['terminal_count']==0


def test_same_trading_day_review_is_rejected_by_independent_state_scan():
    closes = [dict(at=at(23,n),day='2025-09-23',net=D(-1)) for n in (2,3,4)]
    review = dict(allowed=True,evidence=dict(known_at=at(23,5).isoformat(),day='2025-09-23'))
    with pytest.raises(ValueError,match='RECOVERY_DAY'):
        m.timeline(closes,[review])


def test_following_same_day_offers_use_exchange_day_and_preserve_unfilled_attempt():
    later,night = at(26,6),at(26,13)
    def mark(day):
        return SimpleNamespace(execution=SimpleNamespace(bar=SimpleNamespace(trading_day=day,source_identity='minute')))
    active = {later:(mark('2025-09-26'),1),night:(mark('2025-09-29'),2)}
    book = SimpleNamespace(orders={'i':[dict(status='REJECTED',reason='SLIPPAGE_OUTSIDE_BAR')]})
    rows = [dict(contract='JM2601',at=t.isoformat(),known_at=(t+m.pause.TICK).isoformat(),status='QUEUED',
                 request_id='i',side='LONG') for t in (later,night)]
    result = m.boundary_offers(rows,{},book,SimpleNamespace(active=active),at(26,5),'2025-09-26')
    assert len(result)==1 and result[0]['signal']==later.isoformat() and result[0]['opened'] is None
    assert result[0]['terminal']['status']=='REJECTED'


def test_open_fill_remains_terminal_when_roll_wait_note_reuses_the_id():
    fill = dict(status='FILLED',reason='OPEN')
    notice = dict(status='WAITING',reason='ROLLOVER_OLD_PHYSICAL_POSITION')
    assert m.opening_terminal([dict(status='PENDING'),fill,notice]) is fill

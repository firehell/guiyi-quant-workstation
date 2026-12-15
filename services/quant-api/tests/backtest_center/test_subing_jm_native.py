from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.backtest_center.subing_jm_native import DecisionState, SubingLeg
from app.backtest_center.native_plus import AVAILABILITY


@pytest.mark.parametrize('name', ['_minute_batch', '_try_open', '_try_close', '_fill_open', '_append_fill'])
def test_no_local_matching(name):
    with pytest.raises(RuntimeError, match='NATIVE_RECEIPTS_REQUIRED'):
        getattr(object.__new__(DecisionState), name)(None, None)


def test_unavailable_intent_waits_and_keeps_its_reference_across_break():
    leg = object.__new__(SubingLeg)
    at = datetime(2025, 1, 6, 2, 15, tzinfo=timezone.utc)
    request = SimpleNamespace(decision_id='entry', side='SHORT', quantity=4)
    book = SimpleNamespace(pending_opens={'JM2505': request}, positions={}, day=at.date())
    leg.contract, leg.attempts, leg.pending = 'JM2505', [], None
    leg.manager = SimpleNamespace(identity='test', policy=SimpleNamespace(book=book),
                                  schedule={}, changed_at=None)
    leg.queue(at, Decimal('1295'), 'OPEN', request, at.isoformat())
    seen = []
    leg.submit_native = lambda m, a, *args: seen.append((m.end, a['order_reference_price'], *args))
    session = SimpleNamespace(end=at + timedelta(hours=1), day=at.date())
    leg.drive(SimpleNamespace(end=at, session=session), True, False)
    assert not seen
    assert datetime.fromisoformat(leg.pending['signal_available_at']) == at + AVAILABILITY
    later = at + timedelta(minutes=16)
    leg.drive(SimpleNamespace(end=later, session=session), True, False)
    assert seen == [(later, '1295', 4, 'SHORT', 'OPEN')]

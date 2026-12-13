from datetime import datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from scripts.research import subing_adaptive_protect42 as study


def test_cost_line_includes_realized_proceeds_fees_and_one_later_tick():
    fees = NS(amount=lambda _kind, price, multiplier: price * multiplier * D('0.0001'))
    minute = NS(execution=NS(bar=NS(close=D(106), trading_day='day'),
                             facts=NS(fees=fees, multiplier=D(60), tick_size=D('.5'))))
    position = NS(side='LONG', quantity=3, lots=[NS(price=D(100), quantity=3, trading_day='day')])
    book = NS(round_legs={study.CONTRACT: [NS(gross=D(0), fee=D('2.4')), NS(gross=D(120), fee=D('.612'))]})
    net, mark_protection = study._money(book, minute, position)
    assert net == D(120) + D(6)*3*60 - D('3.012') - (D(106)*D(180)*D('.0001'))
    expected_fill = mark_protection-D('.5')
    assert abs((expected_fill-D(100))*D(180) + D(120) - D('3.012') - (
        expected_fill*D(180)*D('.0001'))) < D('1E-20')


def test_fixed_trigger_first_and_existing_obligation_never_submits():
    at = datetime.fromisoformat('2026-02-03T11:15:00+08:00')
    minute = NS(confirmed_at=at+timedelta(microseconds=1), bar_end=at)
    existing = NS(intent_id='original-owner', action='CLEAR')
    account = NS(pending_exits={study.CONTRACT: existing})
    replay = NS(account=account)
    position = NS(position_id='pos')
    watch = study.Protection('06', D('.5'), {}, probe=True)
    state = {'first_trigger': None}
    assert not watch._submit(replay, position, state, minute, 'CLEAR', 3, 'ADAPTIVE42_PROTECTION_06', D('1120'))
    assert [item['stage'] for item in watch.events] == ['FIRST_TRIGGER', 'COVERED_BY_ORIGINAL']
    assert account.pending_exits[study.CONTRACT] is existing
    assert not watch.requests


@pytest.fixture(scope='module')
def followup():
    return next(item for item in study._native_inputs() if item[0] == '37')


def test_controlled_half_r_path_does_not_backdate_its_trigger(followup):
    _, prepared, gate, actions, market, baseline, _ = followup
    factors = study._previous_and_atr(gate.data)
    candidates = {row['at']: row for row in actions}
    signal = datetime.fromisoformat('2026-02-27T22:45:00+08:00')
    _, _, opening = next((at, round_, fill) for at, round_, fill in study._opening_map(baseline) if at == signal)
    watcher = study.Protection('06', D('.5'), factors)
    data = study.diagnostic.MarketWindow(gate.data, market)
    result = study._isolate(prepared, gate, data, candidates[signal], opening, (watcher,), 'controlled-06-test')
    assert result['status'] == 'SAME_OPEN_CLOSED'
    active, = [event for event in watcher.events if event['stage'] == 'ACTIVATED']
    assert active['at'] == datetime.fromisoformat('2026-03-02T10:15:00.000001+08:00')
    for trigger in (event for event in watcher.events if event['stage'] == 'FIRST_TRIGGER'):
        assert trigger['at'] > active['at']
    for fill in (event for event in watcher.events if event['stage'] == 'FILL'):
        order = next(event for event in watcher.events if event['stage'] == 'SUBMITTED'
                     and event['intent']['intent_id'] == fill['decision_id'])
        assert fill['at'] > order['at']


def test_protocol_matches_the_frozen_specification():
    study.check_plan()
    assert study.CODES == ('06', '07', '08')
    assert study.LEVELS == tuple(map(D, ('.5', '1', '1.5', '2')))

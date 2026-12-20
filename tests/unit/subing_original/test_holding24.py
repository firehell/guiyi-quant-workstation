from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_holding24 as study


DT = datetime.fromisoformat


@pytest.fixture(scope='module')
def report():
    return study.replay()


def _fills(lane):
    return lane['account']['account']['fills']


def _origin(report, frequency, time):
    return next(row for row in report['origins'] if row['frequency'] == frequency
                and DT(row['entry_at']) == DT(time))


def test_seven_isolated_p6_p7_books_reconcile_at_actual_flat(report):
    assert len(report['origins']) == 7
    assert not report['autonomous_entries'] and report['independent_score'] is None
    ids = set()
    for origin in report['origins']:
        freq = origin['frequency']
        for target in origin['references']:
            if target.get('status') == 'POSITION_CLEARED_BEFORE_TARGET':
                assert DT(origin['p6_p7']['last_at']) < DT(target['target'])
        for name in ('p6_p7', 'if_given_handover'):
            lane = origin[name]
            if lane is None:
                continue
            assert lane['status'] == 'FLAT_AFTER_EXECUTION' and lane['quantity'] == 0
            assert 'opening_pending' in lane['restart_checks']
            assert 'technical_exit_pending' in lane['restart_checks']
            assert lane['account']['account']['pending_exits'] == {}
            assert lane['account']['account']['pending_opens'] == {}
            assert lane['account']['account']['positions'] == {}
            request = lane['request']
            assert request['decision_id'] not in ids and request['evidence_id'] == study.GIVEN
            ids.add(request['decision_id'])
            basis, plan = lane['account']['opening_plans'][request['decision_id']]
            assert request['protective_stop'] is True
            assert basis['frequency'] == freq and D(basis['ema']) + 15 == D(request['risk_stop'])
            assert plan['target_lots'] == request['quantity'] == 4
            opening, *closing = _fills(lane)
            assert opening['quantity'] == sum(fill['quantity'] for fill in closing) == 4
            assert DT(opening['bar_end']) > DT(request['confirmed_at'])
            assert lane['old_budget_probe']['exceeds_old_budget']
            assert len(lane['account']['closed_rounds']) == 1
    assert len(ids) == 9


def test_real_s1_s2_quantities_and_handover_in_the_new_ledgers(report):
    s1 = _origin(report, '15m', '2025-12-08T21:15:00+08:00')['p6_p7']
    assert [(row['action'], row['quantity']) for row in _fills(s1)] == [
        ('OPEN', 4), ('REDUCE', 1), ('REDUCE', 2), ('CLEAR', 1),
    ]
    reasons = [event['reason'] for event in s1['account']['account']['order_events'] if event['status'] == 'UNFILLED']
    assert reasons == ['SLIPPAGE_OUTSIDE_BAR'] * 3
    for day in ('2025-12-10T15:00:00+08:00', '2026-01-15T11:30:00+08:00'):
        lane = _origin(report, '30m', day)['p6_p7']
        inside, = [item for item in lane['management'] if study.previous.rule.SHORT_BOX_INSIDE in item['reasons']]
        settled, = [fill for fill in _fills(lane) if fill['decision_id'] == inside['exit']['intent_id']]
        assert (inside['box_run'], settled['quantity']) == (3, 1)
        assert DT(settled['bar_end']) > DT(inside['exit']['confirmed_at'])
    for origin in (row for row in report['origins'] if row['if_given_handover'] is not None):
        original, alternate = origin['p6_p7'], origin['if_given_handover']
        transfer = alternate['handover']
        assert transfer['owner_signed'] is False and transfer['given_approval'] is True
        assert alternate['restart_checks']['given_handover']
        assert DT(transfer['upper_known']) < DT(transfer['at'])
        assert DT(transfer['at']) < DT(transfer['required_first_upper_start'])
        assert transfer['observed_first_upper_end'] == transfer['required_first_upper_end']
        assert _fills(original)[-1]['fill_at'] != _fills(alternate)[-1]['fill_at']


def test_p6_native_stop_keeps_quantity_until_later_executable_minute():
    data, _ = study.previous._load()
    frequency, at = study.STARTS[0]
    driver = study.Study(data, study.Scenario(frequency, at, None, ()), namespace='test-holding24')
    for tick in driver.minutes:
        driver.step(tick)
        if driver.account.fills:
            break
    opening, = driver.account.fills
    trigger_row, blocked_row, executable_row = driver.minutes[driver.count:driver.count + 3]
    stop_quote = driver.plan.execution_protection

    def close_at_stop(minute, *, high):
        execution = minute.execution
        bar = replace(execution.bar, open=stop_quote, close=stop_quote, low=stop_quote, high=high)
        return replace(minute, execution=replace(execution, bar=bar))

    driver.step(close_at_stop(trigger_row, high=stop_quote))
    pending = driver.account.pending_exits[study.CONTRACT]
    assert pending.reasons == ('RESEARCH_EXPLICIT_PRICE_STOP',)
    assert pending.quantity == driver.engine.state.quantity == 4
    assert len(driver.account.fills) == 1 and driver.cursor.safe_handover_run == 0
    driver.step(close_at_stop(blocked_row, high=stop_quote))
    assert driver.account.pending_exits[study.CONTRACT] == pending and len(driver.account.fills) == 1
    driver.step(close_at_stop(executable_row, high=stop_quote + D('0.5')))
    _, closing = driver.account.fills
    assert (closing.decision_id, closing.quantity, driver.finish) == (pending.intent_id, 4, 'FLAT_AFTER_EXECUTION')
    assert opening.fill_at < pending.confirmed_at < closing.fill_at
    assert driver.checkpoints['account_clear_pending'] < driver.count

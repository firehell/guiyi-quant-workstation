from decimal import Decimal

import pytest

from scripts.research import subing_original_integrated as joint
from scripts.research.subing_original_entry_study import training_cases


def test_registered_calendar_and_no_jump_or_missing_frame():
    with pytest.raises(ValueError, match='UNREGISTERED'):
        joint.inputs('blind-base')
    settings, events, _ = joint.inputs('training-base')
    stream = joint.JointStream(settings)
    with pytest.raises(ValueError, match='SOURCE_TIMING'):
        stream.step(events[1])
    for event in events:
        if event[-1]:
            with pytest.raises(ValueError, match='SOURCE_TIMING'):
                stream.step((*event[:-1], {}))
            assert stream.last < joint.DT(event[0])
            break
        stream.step(event)
        with pytest.raises(ValueError, match='SOURCE_TIMING'):
            stream.step(event)
    else:
        pytest.fail('missing first completion')


def test_contrast_only_removes_price_side_never_independent_entries():
    bar = {'bar_end': '2026-01-15T01:15:00+00:00', 'trading_day': '2026-01-15'}
    observed = tuple(
        joint.periods._fact(f, bar, {}, 'SHORT', role, source_ref=f'{f}-{role}')
        for role in ('EMA_SIDE', 'REVIEWED_DIRECTION', 'INDEPENDENT_ENTRY', 'MACD_CROSS', 'EXIT_ONLY')
        for f in ('15m', '30m', '60m', '1d')
    )
    focused = joint._day_focus(observed)
    assert len(focused) == 18
    assert {(r.fact.frequency, r.fact.role) for r in set(observed) - set(focused)} == {
        ('30m', 'EMA_SIDE'), ('60m', 'EMA_SIDE')}


def test_two_separate_ledgers_and_owner_conflict():
    first, day = [joint.run('training-base', verify=False, contrast=flag) for flag in (False, True)]
    assert first['minute_count'] == day['minute_count'] == 14715
    assert first['run'] != day['run'] and first['contrast'] is None and day['contrast'] == joint.CONTRAST
    assert [x['signal'] for x in first['candidates']] == [x['signal'] for x in day['candidates']]
    assert len(first['candidates']) == 35
    assert len(first['fills']) == 14 and len(day['fills']) == 22
    assert day['comparison']['common_fills'] == 22 and not day['comparison']['changes']
    example = training_cases()['A9']
    assert [x.action for x in example.actions if not x.counterfactual] == ['OPEN']
    for case, expected in ((first, 'WAIT_PERIOD_EVIDENCE'), (day, 'OPEN_ORDER_PENDING_AFTER_SIGNAL')):
        row, = [x for x in case['candidates'] if joint.DT(x['bar_end']) == example.factors.cross.bar_end]
        assert row['applied'] == expected and Decimal(row['actual']) == example.factors.actual_volume
        assert not row['owner_order'] and not row['signal']['counterfactual']
        assert not case['original_authorized_orders'] and case['independent_score'] is None
        assert not case['remaining'] and not case['pending_exits'] and not case['verified_prefixes']
        requests = {x['simulation_only_intent_id']: x for x in case['candidates'] if 'simulation_only_intent_id' in x}
        assert sum(x['simulation_queue'] == 'NEXT_SESSION_ONLY' for x in requests.values()) == 1
        for fill in case['fills']:
            if fill['action'] != 'OPEN':
                continue
            request = requests[fill['decision_id']]
            assert request['signal']['status'] == 'OPEN' and request['period'] == 'RECHECK_ENTRY'
            assert request['research_plan']['nominal_size']['quantity'] >= fill['quantity']
            assert joint.DT(request['bar_end']) + joint.TICK < joint.DT(fill['fill_at'])
            if request['simulation_queue'] == 'NEXT_SESSION_ONLY':
                assert request['discipline'] == 'SESSION_CLOSED_OR_AT_BOUNDARY'
                assert joint.DT(fill['fill_at']) == joint.DT('2025-12-23T21:01:00+08:00')


def test_new_open_cannot_use_the_same_minute_as_a_fill():
    from dataclasses import replace
    settings, events, _ = joint.inputs('training-base')
    stream = joint.JointStream(settings)
    for event in events:
        if joint.DT(event[0]) == joint.DT('2025-12-17T11:00:00+08:00'):
            # Narrow clock guard test. A same-clock account event blocks a
            # second action even when the classification itself supports entry.
            stream.state = replace(stream.state, as_of=joint.DT(event[0]))
            stream.step(event)
            assert stream.candidates[-1]['signal']['status'] == 'OPEN'
            assert stream.candidates[-1]['applied'] == 'ACCOUNT_EVENT_AT_SIGNAL_CLOCK'
            assert not stream.account.pending_opens
            break
        stream.step(event)
    else:
        pytest.fail('missing reference event')


def test_trade_limit_check_rejects_before_simulation():
    result = joint.run('development-trade_cap', verify=False, contrast=True)
    assert result['actions']['RESEARCH_SIZE_LIMIT'] == 1
    assert not result['fills'] and not result['orders']
    request, = (r for r in result['candidates'] if r['applied'] == 'RESEARCH_SIZE_LIMIT')
    assert request['research_plan']['nominal_size']['quantity'] == 0
    assert not result['remaining']

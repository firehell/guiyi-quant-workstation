from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

import pytest

from scripts.research import subing_original_shared_inputs as inputs
from scripts.research import subing_original_shared_replay as replay
from scripts.research import subing_original_shared_signals as signals


@pytest.fixture(scope='module')
def sample():
    if not (inputs.OUTPUT / inputs.SEAL_NAME).is_file():
        pytest.skip('Shared two-day archive not available')
    data = inputs.load()
    return data, signals.replay(data)


def test_only_same_clock_eligible_signal_enters_a_cold_account(sample):
    data, forecasts = sample
    stream = replay.run(data, forecasts)
    assert stream.count == 1110 and stream.jm_count == 690
    assert len(stream.account.policy.products) == 15
    assert len(stream.clocks) == 29 and sum(b['proposed'] for b in stream.clocks) == 1
    first = stream.clocks[0]
    assert [(r['product'], r['status'], bool(r['intent_id'])) for r in first['reviews']] == [
        ('fg', 'WAIT_EVIDENCE', False), ('i', 'WAIT_EVIDENCE', False),
        ('jm', 'OPEN', True), ('sa', 'WAIT_EVIDENCE', False),
    ]
    account = stream.account
    assert [(f.contract, f.action, f.quantity, f.fee_kind) for f in account.fills] == [
        ('JM2605', 'OPEN', 4, 'open'), ('JM2605', 'REDUCE', 1, 'close_today'),
        ('JM2605', 'CLEAR', 3, 'close_today'),
    ]
    assert account.fills[0].fill_at == first['at'] + timedelta(minutes=1)
    assert {str(f.trading_day) for f in account.fills} == {'2026-02-04'}
    assert account.cash == Decimal('996823.504') and not stream.state.quantity
    assert replay.compare_single(stream)['matching_position_steps'] == 8


def test_market_rejects_external_requests_missing_products_and_wrong_clock(sample):
    data, _ = sample
    at, expected = replay._calendar(data['days'])[0]
    record = deepcopy(data['minutes'][0])
    with pytest.raises(ValueError, match='SHARED_MARKET_ONLY'):
        replay._market({'kind': 'EntryRequest'}, at, expected)
    with pytest.raises(ValueError, match='SHARED_MARKET_TIME_OR_OWNER'):
        replay._market(record, at + timedelta(minutes=1), expected)
    record['value']['rows'].pop()
    with pytest.raises(ValueError, match='SHARED_INCOMPLETE_BATCH'):
        replay._market(record, at, expected)


@pytest.mark.parametrize('field', ['counterfactual', 'intent', 'confirmed_at', 'event_id', 'duplicate'])
def test_no_early_counterfactual_or_duplicated_decisions(sample, field):
    data, forecasts = sample
    batch = deepcopy(forecasts['batches'][0])
    at = replay.DT(batch['at'])
    expected = dict(replay._calendar(data['days']))[at]
    signal = next(row for row in batch['events'] if row['status'] == 'OPEN')
    if field in ('counterfactual', 'intent'):
        signal['learned'][field] = True
    elif field == 'confirmed_at':
        signal[field] = (at + timedelta(minutes=1)).isoformat()
    elif field == 'event_id':
        signal[field] = batch['events'][0]['event_id']
    else:
        batch['events'].append(signal)
    with pytest.raises(ValueError, match='SHARED_INVALID_FORECAST'):
        replay._batch_signals(batch, expected, at)


def test_omitted_clock_cannot_reuse_a_valid_market_hash(sample):
    data, forecasts = sample
    with pytest.raises(ValueError, match='SHARED_SIGNAL_PROVENANCE'):
        replay.run(data, {**forecasts, 'batches': forecasts['batches'][1:]})

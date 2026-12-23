"""Settled synthetic receipts only. No engine, order simulation or market access."""
from decimal import Decimal as D

import pytest

from scripts.research import subing_quality_cohort as reader
from tests.unit.subing_original.test_carry_causes import PAIR, account, clock


def control(side='LONG', **kwargs):
    bars, record, stats, points, body = account(side, **kwargs)
    stats['rounds'][0]['quantity'] = 1
    held = set()
    measured = reader.causes.measure(bars, record, stats, keys=held)
    return bars, body, stats, reader.carry.index(body, stats, held), measured


@pytest.mark.parametrize('side,entry,end,positive', [
    ('LONG', '103', 50, True), ('SHORT', '97', 50, True), ('LONG', '104', 50, False),
    ('LONG', '103', 45, False), ('LONG', '103', 46, False), ('LONG', '103', None, False),
])
def test_exact_third_mark_requires_still_held_and_observable(side, entry, end, positive):
    args = control(side, entry=entry, end=end)
    assert len(reader.positive(*args)) == int(positive)


@pytest.mark.parametrize('path', ['all', 'TREND', 'TACTICAL', 'FAR'])
def test_positive_must_tie_to_original_per_path(path):
    args = control(entry='103')
    args[-1][path]['third_mark']['positive']['loss_net'] = '0.01'
    with pytest.raises(ValueError, match='QUALITY_CONTROL_SUM'):
        reader.positive(*args)


def paired(path='TREND', net='3.12', *, reduction=False):
    changes = [(22, 'REDUCE', '105')] if reduction else []
    _, _, stats, _, body = account(path=path, entry='103', changes=changes, net=net, end=60 if reduction else 22)
    size = 2 if reduction else 1
    row = stats['rounds'][0]
    row.update(quantity=size, frequency='60m')
    body['filters'][0]['frequency'] = body['applications'][0]['frequency'] = '60m'
    if reduction:
        body['attempts'][0]['orders'][0].update(filled=2, quantity=2)
        body['native_fills'][0].update(quantity=2, positions_after={PAIR[0]: 2})
        body['native_fills'][1].update(positions_after={PAIR[0]: 1})
        body['native_fills'][2].update(quantity=1)
        body['attempts'][2]['orders'][0].update(quantity=1, filled=1)
    key = reader.carry.key(row)
    after = reader.carry.index(body, stats, {key})
    before = {key: (*after[key][:-1], D('-1.232'))}
    return key, before, after, body, stats


@pytest.mark.parametrize('path,name,reason', [
    ('TREND', 'harvest', reader.audit.HARVEST), ('TACTICAL', 'quick', reader.audit.CASH),
    ('FAR', 'far_exit', 'QUALITY_FAR_FIRST_ADVERSE_CLOSE'),
])
def test_actual_early_close_or_partial_reduction_is_credited(path, name, reason):
    key, before, after, body, stats = paired(path, reduction=path == 'TREND')
    order = body['attempts'][1]
    order.update(reasons=[reason], signal_available_at=clock(20.5))
    order['orders'][0]['candidate_open_at'] = clock(21)
    result = reader.compare({key}, before, after, body, stats)
    assert result['trend_multi_losses'] == int(path == 'TREND')
    assert result['fixed'] == result[name + '_fixed'] == result[name + '_count'] == result[name + '_losses'] == 1
    assert result['net'] == result[name + '_net'] == '4.352'
    order['orders'][0]['native_order_id'] = 'other'
    with pytest.raises(ValueError, match='QUALITY_FILL'):
        reader.compare({key}, before, after, body, stats)


def test_unfilled_request_and_flat_after_winner():
    key, before, after, body, stats = paired('TACTICAL', net='0')
    before[key] = (*before[key][:-1], D('1.23'))
    body['attempts'].append(dict(body['attempts'][-1], signal_id='no-fill', signal_available_at=clock(20.5),
                                 orders=[], reasons=[reader.audit.CASH]))
    result = reader.compare({key}, before, after, body, stats)
    assert result['lost'] == 1 and result['net'] == '-1.23'
    assert not result['quick_count'] and not result['quick_lost']


@pytest.mark.parametrize('field,value', [(0, 'TACTICAL'), (1, 2), (2, D('103.01')), (3, reader.AT(clock(3)))])
def test_absent_or_changed_opening_cannot_rescue_a_loss(field, value):
    key, before, after, body, stats = paired()
    absent = (*key[:-1], clock(6))
    before[absent] = before[key]
    before[key] = (*before[key][:field], value, *before[key][field + 1:])
    result = reader.compare(set(before), before, after, body, stats)
    assert result['different'] == result['missing'] == result['different_losses'] == result['missing_losses'] == 1
    assert result['matched'] == result['fixed'] == 0 and result['net'] == '0'


@pytest.mark.parametrize('path', ['TREND', 'FAR'])
def test_original_far_transfer_is_not_new_daily_intervention(path):
    key, before, after, body, stats = paired(path)
    row = dict(at=clock(15), contract=PAIR[0], frequency='60m', side='LONG', quantity=1, safe=6,
               status='HANDOVER', counter=False, reasons=[], gross='1',
               handover=dict(active_frequency='1d', active_since=clock(16), upper_end=clock(10)))
    if path == 'TREND':
        row['quality_days'] = [{'source': src} for src in ('a', 'b', 'c')]
    body['management'].append(row)
    result = reader.compare({key}, before, after, body, stats)
    assert result['handover_count'] == result['handover_fixed'] == int(path == 'TREND')
    row['handover']['early'] = {}
    with pytest.raises(ValueError, match='QUALITY_EARLY'):
        reader.compare({key}, before, after, body, stats)

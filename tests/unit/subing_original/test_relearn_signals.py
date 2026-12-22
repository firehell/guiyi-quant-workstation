"""Candidate selection on synthetic, source-bound physical prefixes. No account or answer labels."""
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from scripts.research import subing_relearn_signals as signals


KEY = 'JM2505'
NOW = datetime.fromisoformat('2025-01-06T10:00:00+08:00')
DAY = str(NOW.date())
CONFIRMED = 'P17_RANGE_EXIT_CONFIRMED'


def bar(at, frequency, close=100, ema=100, dif='0', volume=100):
    return dict(trading_day=str(at.date()), bar_end=at.isoformat(), source=f'{frequency}-{at}',
                confirmed_at=(at + timedelta(microseconds=1)).isoformat(), epoch=1, quality='VERIFIED',
                completed=True, phase='OWNED', factor_ready=True, ema=str(ema), close=str(close),
                low=str(close - 1), high=str(close + 1), volume=str(volume), dif=str(dif), dea='0')


def sample(side='LONG', *, rank='NEAR', frequency='15m', far=False, recover=False, continuation=False):
    """The first 15m range is known. Every upper series also has an equal-time bar."""
    sign = 1 if side == 'LONG' else -1
    opening = [bar(NOW - timedelta(minutes=m), '15m') for m in (45, 30, 15)]
    opening.append(bar(NOW, '15m', 100 + 4 * sign))
    step = timedelta(minutes=int(frequency[:-1]))
    local = [bar(NOW - step * i, frequency, dif=-sign) for i in range(20, 0, -1)]
    for r in local[:-3]:
        r['phase'] = 'LISTING_PREFIX'
    current = bar(NOW, frequency, 100 + 4 * sign, 100 + sign, sign * (2 if far else 0.25), 300)
    local.append(current)
    if continuation:
        local.append(bar(NOW + step, frequency, 100 + 7 * sign, 100 + 2 * sign, sign, 900))
    data = {'15m': opening}
    for period, delta in (('30m', timedelta(minutes=30)), ('60m', timedelta(hours=1)), ('1d', timedelta(days=1))):
        data[period] = [
            bar(NOW - delta * 2, period, ema=100 - sign),
            bar(NOW - delta, period, 100 + 2 * sign, dif=sign),
            bar(NOW, period, 100 + 3 * sign, 100 + sign, sign),
            bar(NOW + delta, period, 100 - 4 * sign, 100 - sign, -sign),
        ]
    if recover:
        data['30m'][1].update(close='98' if sign > 0 else '102')
    data[frequency] = local
    item = dict(product='jm', physical_contract=KEY, frequencies={f: dict(bars=rows) for f, rows in data.items()})
    tape = signals.base.Tape(item)
    part = SimpleNamespace(contract=KEY, product='jm', data=data, ends=tape.ends, item=item)
    _, prior = signals.base.support(tape, frequency, NOW, side)
    opening_reason = tape.opening(dict(current, direction=side, frequency=frequency)).reason
    event = dict(contract=KEY, frequency=frequency, at=current['bar_end'], cross_at=current['bar_end'],
                 kind='CROSS', source=current['source'], side=side, trading_day=DAY, near=rank,
                 scale='original-scale', prior=prior, opening=opening_reason,
                 **signals.base.environment(local[16:21], side))
    points = {signals.AT(r['bar_end']): dict(source=r['source'], confirmed_at=r['confirmed_at'],
              ready=True, false_break=False, in_box=False, break_side=side, break_status='OUTSIDE',
              trend=side, stage='BREAKOUT', space_long=None, space_short=None) for r in local[20:]}
    labels = {DAY: dict(active=True, known_at=(NOW - timedelta(days=1)).isoformat(), side=side, efficiency='0.5')}
    return {KEY: part}, [event], {KEY: {frequency: points}}, labels


@pytest.mark.parametrize(('dif', 'dea', 'expected'), [
    ('0.5', '-0.5', 'NEAR'), ('-0.5000000001', '0', 'FAR'), ('0', '0.5000000001', 'FAR'),
])
def test_relative_uses_both_lines_with_inclusive_boundary(dif, dea, expected):
    assert signals.relative('100', dif, dea) == expected
    with pytest.raises(ValueError, match='PRICE_SCALE'):
        signals.relative('0', dif, dea)


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
@pytest.mark.parametrize(('freq', 'expected'), [
    ('15m', ('30m', '60m', '1d')), ('30m', ('60m', '1d')), ('60m', ('1d',)),
])
def test_only_strictly_earlier_upper_periods_and_no_future_drift(freq, expected, side):
    args = sample(side, frequency=freq)
    original = deepcopy(args)
    streams = signals.produce(*args)
    assert args == original
    event, = streams['resonance']
    detail = event['facts']
    assert detail['n'] == 4 and detail['local'] == 'ALIGNED'
    assert detail['supports'] == dict(macd=True, volume=True, midpoint=True, breakout=True)
    assert tuple(detail['upper']) == expected
    assert event['action'] == 'OPEN' and not event['light']
    data = args[0][KEY].data
    for f, u in detail['upper'].items():
        assert signals.AT(u['known']) < NOW and u['source'] == data[f][1]['source']
        data[f][2].update(close='1', dif='-99', ema='9000')
        data[f][3].update(quality='BAD', factor_ready=False)
    assert signals.produce(*args) == streams
    for f in expected:
        del data[f][2:]
        del args[0][KEY].ends[f][2:]
    assert signals.produce(*args) == streams


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_probe_only_at_cross_no_duplicate_when_upper_recovers(side):
    args = sample(side, recover=True, continuation=True)
    prefix = signals.produce(*sample(side, recover=True))
    streams = signals.produce(*args)
    for arm in signals.ARMS:
        assert streams[arm][:1] == prefix[arm]
    probe, = streams['probe']
    assert (probe['check_reason'], probe['reason'], probe['action'], probe['light']) == (
        'UPPER_EMA', 'PASS', 'OPEN', True)
    assert [(e['kind'], e['action']) for e in streams['price']] == [('CROSS', 'OBSERVE'), ('BREAK', 'OPEN')]
    assert len(signals.select(streams['probe'])) == 1
    # A stale follow-up in the prior run must not inject an additional decision.
    args[1].append(dict(streams['price'][-1], source='stale'))
    assert signals.produce(*args) == streams


def test_rank_verdict_price_override_and_inadequate_history_are_distinct():
    rules = signals.produce(*sample(rank='FAR'))
    assert rules['rules'][0]['reason'] == 'FAR'
    assert rules['price'][0]['action'] == 'OPEN' and rules['price'][0]['near'] == 'NEAR'
    assert rules['probe'][0]['light']
    price = signals.produce(*sample(rank='NEAR', far=True))
    assert price['rules'][0]['action'] == 'OPEN' and price['price'][0]['reason'] == 'FAR'
    assert price['probe'][0]['light']
    for events in signals.produce(*sample(rank='UNPROVEN')).values():
        assert events[0]['reason'] == 'UNPROVEN' and not signals.select(events)


def test_daily_observation_keeps_its_original_rank_across_reconstruction():
    physical, _, points, labels = sample()
    part = physical[KEY]
    rows = part.data['15m']
    earlier = signals.AT(rows[0]['bar_end']) - timedelta(minutes=15)
    rows.insert(0, dict(bar(earlier, '15m'), phase='LISTING_PREFIX'))
    part.ends['15m'].insert(0, earlier)
    for i, row in enumerate(rows):
        row.update(dea='0.2', dif='0.3' if i % 2 else '0.1')
    cross = dict(rows[-1], direction='LONG', frequency='15m', physical_contract=KEY, height='0.2')
    part.item['crossings'] = {'15m': [cross], '30m': [], '60m': []}
    points[KEY].update({'30m': {}, '60m': {}})
    rank = [dict(trading_day=DAY, contract=KEY)]
    raw = signals.dynamic.observations(physical, rank, points, labels, 'daily')
    assert len(raw) == 1 and raw[0]['references'] == 20 and raw[0]['near'] == 'NEAR'
    e, = signals.produce(physical, raw, points, labels)['rules']
    assert e['rank_near'] == raw[0]['near'] and e['action'] == 'OPEN'


@pytest.mark.parametrize(('field', 'bad'), [
    ('source', 'other'), ('cross_at', '2025-01-06T09:45:00+08:00'), ('trading_day', '2025-01-03'),
    ('kind', 'BREAK'), ('contract', 'JM2509'), ('side', 'SHORT'), ('prior', []), ('near', 'MISSING'),
    ('opening', 'P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE'), ('volume', '999'), ('previous', '0'),
    ('impulse', False), ('turns', 4), ('aligned', False), ('range_high', '1000'),
])
def test_reject_relabelled_source_and_stale_derived_facts(field, bad):
    physical, (raw,), _, _ = sample()
    tape = signals.base.Tape(physical[KEY].item)
    with pytest.raises(ValueError, match='CROSS'):
        signals.seed(dict(raw, **{field: bad}), tape, 'price')


@pytest.mark.parametrize(('index', 'change'), [
    (-1, dict(phase='LISTING_PREFIX')), (-1, dict(quality='BAD')), (-1, dict(completed=False)),
    (-1, dict(factor_ready=False)), (-1, dict(confirmed_at=(NOW + timedelta(seconds=3)).isoformat())),
    (-1, dict(dif='0')), (-2, dict(dif='1')), (-4, dict(confirmed_at=NOW.isoformat())),
])
def test_invalid_or_late_local_evidence_cannot_spawn_an_opportunity(index, change):
    args = sample()
    args[0][KEY].data['15m'][index].update(change)
    with pytest.raises(ValueError, match='CROSS|PREFIX'):
        signals.produce(*args)


@pytest.mark.parametrize('field', ['close', 'ema'])
@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_price_or_slope_touch_is_not_direction_confirmation(side, field):
    args = sample(side, far=True)
    local = args[0][KEY].data['15m']
    if field == 'close':
        local[-1]['ema'] = local[-1]['close']
    else:
        local[-1]['ema'] = local[-2]['ema']
    args[1][0].update(signals.base.environment(local[-5:], side))
    for events in signals.produce(*args).values():
        assert events[0]['reason'] == 'LOCAL_EMA' and not signals.select(events)


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
@pytest.mark.parametrize('rank,far', [('NEAR', True), ('FAR', False)])
@pytest.mark.parametrize('change', [
    dict(stage='LATE'), dict(space_long='17.999', space_short='17.999'), dict(ready=False),
    dict(false_break=True), dict(in_box=True), dict(break_status='OPPOSITE'),
])
def test_probe_cannot_mask_timing_space_or_structure_protections(side, rank, far, change):
    args = sample(side, rank=rank, far=far)
    args[2][KEY]['15m'][NOW].update(change)
    event, = signals.produce(*args)['probe']
    assert event['action'] != 'OPEN' and not event['light']


def test_upper_conflict_exemption_still_checks_space():
    args = sample(recover=True)
    args[2][KEY]['15m'][NOW]['space_long'] = '17'
    event, = signals.produce(*args)['probe']
    assert event['initial_reason'] == 'UPPER_EMA' and event['action'] == 'OBSERVE' and not event['light']


def test_trial_scope_and_three_of_four_indicators():
    e, = signals.produce(*sample(far=True))['price']
    assert signals.qualify(e, e['facts'], 'probe') == ('PASS', True)
    for change in (dict(kind='BREAK'), dict(impulse=False), dict(opening='UNPROVEN'),
                   dict(rank_near='UNPROVEN'), dict(initial_reason='CHOP')):
        assert signals.qualify(dict(e, **change), e['facts'], 'probe') == ('FAR', False)
    e['facts']['upper']['60m'] = None
    assert signals.qualify(e, e['facts'], 'probe') == ('FAR', False)
    args = sample()
    point = args[2][KEY]['15m'][NOW]
    point.update(break_status='NONE', break_side=None)
    three, = signals.produce(*args)['resonance']
    assert three['facts']['n'] == 3 and three['action'] == 'OPEN'
    local = args[0][KEY].data['15m']
    local[-1].update(volume='100')
    args[1][0].update(signals.base.environment(local[-5:], 'LONG'))
    two, = signals.produce(*args)['resonance']
    assert two['facts']['n'] == 2 and two['reason'] == 'INSUFFICIENT_SUPPORT'
    point.update(break_status='CONFIRMED', break_side='LONG')
    local[-1].update(volume='300')
    args[1][0].update(signals.base.environment(local[-5:], 'LONG'))
    local[0]['epoch'] += 1
    missing, = signals.produce(*args)['resonance']
    assert missing['facts']['n'] == 3 and missing['facts']['supports']['midpoint'] is None
    assert missing['reason'] == 'INSUFFICIENT_SUPPORT'


def test_midpoint_requires_an_ordered_known_prefix_and_is_not_the_ema():
    args = sample()
    local = args[0][KEY].data['15m']
    for row in local[:-1]:
        row.update(close='104')
    assert not signals.middle(local, 'LONG') and not signals.middle(local, 'SHORT')
    assert signals.middle(local[1:], 'LONG') is None
    local[0]['confirmed_at'] = NOW.isoformat()
    with pytest.raises(ValueError, match='MIDDLE_PREFIX'):
        signals.middle(local, 'LONG')


@pytest.mark.parametrize('period', ['30m', '60m', '1d'])
def test_upper_period_must_be_known_not_later_or_equal(period):
    args = sample('SHORT')
    rows = args[0][KEY].data[period]
    rows[1]['confirmed_at'] = NOW.isoformat()
    # The archived prior must agree with the same prefix, even when the adjacent bar is unavailable.
    tape = signals.base.Tape(args[0][KEY].item)
    args[1][0]['prior'] = signals.base.support(tape, '15m', NOW, 'SHORT')[1]
    e, = signals.produce(*args)['resonance']
    assert e['facts']['upper'][period] is None and e['action'] != 'OPEN'
    with pytest.raises(ValueError, match='TREND_TIME'):
        signals.context(rows[:2], NOW, 'SHORT')


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_weakened_day_requires_both_adverse_price_breach_and_losing_impulse(side):
    args = sample(side)
    a, b = args[0][KEY].data['1d'][:2]
    if side == 'LONG':
        a.update(low='103', close='104', high='105', dif='2')
    else:
        a.update(high='97', close='96', low='95', dif='-2')
    event, = signals.produce(*args)['probe']
    assert event['reason'] == 'DAY_WEAKENING'
    a['dif'] = b['dif']
    assert signals.produce(*args)['probe'][0]['action'] == 'OPEN'
    b['close'] = b['ema']
    assert signals.produce(*args)['probe'][0]['reason'] == 'DAY_UNKNOWN'


def test_counter_tail_on_the_trading_date_only_and_night_session_still_eligible():
    args = sample()
    args[0][KEY].data['1d'][1]['close'] = '98'
    event, = signals.produce(*args)['price']
    assert signals.select([event])[NOW]['counter']
    for at, reason in [('2025-01-06T06:49:59+00:00', 'PASS'), ('2025-01-06T06:50:00+00:00', 'COUNTER_TAIL'),
                       ('2025-01-03T21:15:00+08:00', 'PASS')]:
        assert signals.qualify(dict(event, at=at), event['facts'], 'price') == (reason, False)


def test_selection_uses_largest_eligible_period_refuses_conflicts_and_duplicate_crosses():
    args = sample()
    events = [signals.produce(*sample(frequency=f))['price'][0] for f in ('15m', '60m', '30m')]
    selected, = signals.select(events).values()
    assert selected['frequency'] == '60m' and selected['source'] == events[1]['source']
    assert not signals.select([events[0], signals.produce(*sample('SHORT', frequency='30m'))['price'][0]])
    with pytest.raises(ValueError, match='MULTIPLE'):
        signals.select([events[0], events[0]])
    args[1].append(deepcopy(args[1][0]))
    with pytest.raises(ValueError, match='SOURCE_COUNT'):
        signals.produce(*args)


def test_flex_does_not_borrow_a_later_label_or_the_signal_bars_range():
    args = sample()
    assert not signals.produce(*args)['flex'][0]['quick']
    args[-1][DAY]['efficiency'] = '0.49999'
    event, = signals.produce(*args)['flex']
    assert event['quick'] and event['band']['mean_tr'] == '2'
    args[-1][DAY]['known_at'] = NOW.isoformat()
    with pytest.raises(ValueError, match='FOCUS_TIME'):
        signals.produce(*args)

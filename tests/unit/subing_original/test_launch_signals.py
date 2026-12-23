"""Synthetic, timestamped physical prefixes only. No accounts or answer labels."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal as D

import pytest

from scripts.research import subing_launch_signals as rules
from tests.unit.subing_original.test_four_signals import source
from tests.unit.subing_original.test_relearn_signals import KEY, NOW, bar


STEP = timedelta(minutes=15)


def line(event):
    return dict(source=event['source'], known_at=event['structure']['confirmed_at'], minutes=30,
                bounds=dict(same_side=True, stable=True), previous=None, opening=dict(bounds=dict(extended=False)))


def prefix(side='LONG', count=3):
    physical, raw, structure, labels = source(side)
    part = physical[KEY]
    rows = part.data['15m']
    points = structure[KEY]['15m']
    sign = rules.sign_of(side)
    # Known swing level just touched at B0. The point published on B0 itself would pass.
    prior = rows[-2]
    points[NOW - STEP] = dict(points[NOW], source=prior['source'], confirmed_at=prior['confirmed_at'],
                              high_at=rows[-4]['bar_end'], low_at=rows[-4]['bar_end'],
                              high_known_at=prior['confirmed_at'], low_known_at=prior['confirmed_at'],
                              recent_high='104', recent_low='96')
    for i in range(1, count + 1):
        at = NOW + i * STEP
        row = bar(at, '15m', 100 + 7 * sign, 100 + (1 + i) * sign, sign)
        rows.append(row)
        part.ends['15m'].append(at)
        points[at] = dict(points[NOW], source=row['source'], confirmed_at=row['confirmed_at'])
    return physical, raw, structure, labels


def watch(side='LONG', count=3):
    physical, raw, structure, labels = prefix(side, count)
    event, = rules.common.produce(physical, raw, structure, labels)['price']
    edge = event['range_high' if side == 'LONG' else 'range_low']
    original = rules.apply(dict(event, evidence=dict(edge=edge, geometry=dict(verdict='NEAR'))),
                           dict(swing=None), 'confirm')
    return physical[KEY], structure[KEY]['15m'], original


def waiting(part, points, original, *others):
    events = {e['at']: e for e in (original, *others)}
    return list(rules.candidates(part, '15m', points, events))


@pytest.mark.parametrize('side,sign', [('LONG', 1), ('SHORT', -1)])
def test_prior_ten_exclude_trigger_future_and_an_eleventh_bar(side, sign):
    physical, raw, structure, labels = prefix(side)
    part = physical[KEY]
    event, = rules.common.produce(physical, raw, structure, labels)['price']
    rows = part.data['15m']
    prior = rows[10:20]
    for i, r in enumerate(prior):
        r['ema'] = str(100 + (i - 9) * sign)

    def observe():
        return rules.observe(part, event, structure[KEY]['15m'], {})['lead']

    result = observe()
    assert result['through'] == prior[-1]['confirmed_at']
    assert result['aligned'] and D(result['slope']) == sign * 100
    for i in (9, 20, 21):
        rows[i]['ema'] = '500'
    assert observe() == result
    assert rules.leading(prior[1:], rows[20], sign) is None
    prior[0]['ema'] = '100'
    assert not observe()['aligned']
    assert rules.apply(event, dict(lead=observe()), 'lead')['reason'] == 'LEAD_SLOPE'
    for change in (dict(epoch=0), dict(factor_ready=False)):
        assert rules.leading([dict(prior[0], **change), *prior[1:]], rows[20], sign) is None
    prior[-1]['confirmed_at'] = event['at']
    with pytest.raises(ValueError, match='PRIOR_TEN'):
        observe()


@pytest.mark.parametrize('reset', [dict(completed=False), dict(quality='BAD'), dict(epoch=2)])
def test_daily_ema60_needs_sixty_new_closes_after_a_discontinuity(reset):
    days = [dict(bar(NOW + timedelta(days=i), '1d', close=100 if i < 60 else 200), ema=None)
            for i in range(121)]
    days[60].update(reset)
    days[59]['ema'], days[120]['ema'] = '100', '200'
    assert {k: D(v) for k, v in rules.daily_index(days).items()} == {
        days[59]['bar_end']: 100, days[120]['bar_end']: 200}
    days[120]['ema'] = '199'
    with pytest.raises(ValueError, match='EMA21_PARITY'):
        rules.daily_index(days)


def test_daily_ema60_seed_and_next_step_leave_prior_prefix_unchanged():
    days = [dict(bar(NOW + timedelta(days=i), '1d', close=price), ema=None)
            for i, price in enumerate([100] * 59 + [160, 162])]
    first = rules.daily_index(days[:-1])
    assert len(first) == 1 and D(first[days[59]['bar_end']]) == 101
    both = rules.daily_index(days)
    assert both.items() >= first.items() and D(both[days[60]['bar_end']]) == 103
    days[-1]['confirmed_at'] = days[-2]['bar_end']
    with pytest.raises(ValueError, match='DAY_POINT'):
        rules.daily_index(days)


@pytest.mark.parametrize('side,sign', [('LONG', 1), ('SHORT', -1)])
def test_daily_only_prior_confirmed_and_both_lines_against(side, sign):
    physical, raw, structure, labels = prefix(side)
    event, = rules.common.produce(physical, raw, structure, labels)['price']
    part = physical[KEY]
    prior, simultaneous = part.data['1d'][1:3]
    prior.update(close='100', ema=str(100 + sign))
    parent = event['facts']['upper']['1d']
    parent.update(against=True, same_side=False)

    def verdict(long):
        index = {simultaneous['bar_end']: '9999'}
        if long is not None:
            index[prior['bar_end']] = str(long)
        fact = rules.higher(part, event, index)
        assert fact['source'] == prior['source']
        return rules.apply(event, dict(daily=fact), 'daily')['reason']

    assert verdict(None) == 'DAILY_WARMUP'
    assert verdict(100 + sign) == 'DAILY_OPPOSED'
    assert verdict(100) == verdict(100 - sign) == 'PASS'
    prior['ema'] = str(100 - sign)
    parent.update(against=False, same_side=True)
    assert verdict(100 + sign) == 'PASS'
    parent['known'] = prior['confirmed_at'] = event['at']
    with pytest.raises(ValueError, match='STRICT_DAY'):
        verdict(100)


@pytest.mark.parametrize('sign,edge', [(1, 'high'), (-1, 'low')])
def test_swing_and_box_require_strict_break_and_prior_knowledge(sign, edge):
    point = prefix()[2][KEY]['15m'][NOW - STEP]
    level = D(point['recent_' + edge])
    point.update(in_box=True, box_known_at=point['confirmed_at'])
    point['box_' + edge] = str(level + sign)
    assert not rules.level(point, sign, level + sign, NOW)['beyond']
    assert rules.level(point, sign, level + 2 * sign, NOW)['beyond']
    with pytest.raises(ValueError, match='BOX_CLOCK'):
        rules.level(dict(point, box_known_at=NOW.isoformat()), sign, level, NOW)
    point.update(in_box=False)
    assert not rules.level(point, sign, level, NOW)['beyond']
    assert rules.level(point, sign, level + sign, NOW)['beyond']
    point[edge + '_known_at'] = NOW.isoformat()
    with pytest.raises(ValueError, match='SWING_CLOCK'):
        rules.level(point, sign, level, NOW)
    point['recent_' + edge] = None
    assert rules.level(point, sign, level, NOW) is None


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_only_b3_close_can_open_without_rewriting_b0_or_requiring_another_impulse(side, monkeypatch):
    monkeypatch.setattr(rules.first.joint.vwap, 'observe', lambda inputs, events: map(line, events))

    def derive(count, clear=False):
        physical, raw, points, labels = prefix(side, count)
        # Only the two most recent daily bars have EMA21 available.
        daily = physical[KEY].data['1d']
        sign = rules.sign_of(side)
        daily[:] = [dict(bar(NOW - timedelta(days=i), '1d'), ema=None) for i in range(22, 0, -1)]
        daily[-2]['ema'] = '100'
        daily[-1].update(ema=str(100 + sign), close=str(100 + 11 * sign))
        physical[KEY].ends['1d'] = [rules.AT(r['bar_end']) for r in daily]
        if clear:
            points[KEY]['15m'][NOW - STEP].update(recent_high='103', recent_low='97')
        return rules.derive((physical,), raw, points, labels)

    streams = derive(4)
    initial, delayed = streams['confirm']
    assert initial['action'] == 'OBSERVE' and initial['reason'] == 'OBSERVE_THREE'
    assert streams['probe'][0]['action'] == 'OPEN' and streams['swing'][0]['reason'] == 'SWING_NOT_BROKEN'
    for count in (0, 1, 2):
        assert derive(count)['confirm'] == [initial]
    assert derive(3)['confirm'] == [initial, delayed]
    assert delayed['launch_origin'] == initial['at'] and delayed['at'] == (NOW + 3 * STEP).isoformat()
    assert (delayed['action'], delayed['path'], delayed['light']) == ('OPEN', 'TACTICAL', True)
    assert delayed['evidence']['edge'] == initial['evidence']['edge'] != delayed['evidence']['current_edge']
    assert not delayed['impulse'] and not delayed['evidence']['breakout']
    assert delayed['launch_sources'] == [bar(NOW + i * STEP, '15m')['source'] for i in range(4)]
    immediate = derive(4, clear=True)
    assert immediate['swing'] == immediate['confirm'] and immediate['confirm'][0]['action'] == 'OPEN'


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
@pytest.mark.parametrize('step', [1, 2, 3])
@pytest.mark.parametrize('touch', ['edge', 'ema', 'macd'])
def test_touch_on_any_close_cancels_even_when_later_closes_recover(side, step, touch):
    part, points, origin = watch(side, count=4)
    current = part.data['15m'][20 + step]
    if touch == 'macd':
        current['dif'] = current['dea']
    elif touch == 'ema':
        current['ema'] = current['close']
    else:
        current.update(close=origin['evidence']['edge'], ema='100')
    assert waiting(part, points, origin) == []


@pytest.mark.parametrize('change', [dict(epoch=2), dict(trading_day='2025-01-07'), dict(phase='LISTING_PREFIX'),
                                    dict(quality='BAD'), dict(completed=False), dict(factor_ready=False)])
def test_discontinuity_aborts_observation(change):
    part, points, origin = watch()
    part.data['15m'][21].update(change)
    assert waiting(part, points, origin) == []


@pytest.mark.parametrize('change', [dict(false_break=True), dict(break_status='OPPOSITE'),
                                    dict(break_status='INVALID'), dict(ready=False)])
def test_invalidated_swing_aborts_observation(change):
    part, points, origin = watch()
    points[NOW + STEP].update(change)
    assert waiting(part, points, origin) == []


def test_new_cross_replaces_pending_even_if_rejected_and_follows_start_at_actual_entry():
    part, points, origin = watch(count=4)
    at = (NOW + STEP).isoformat()
    new = dict(origin, at=at, cross_at=at, source=points[NOW + STEP]['source'])
    assert not waiting(part, points, origin, dict(new, reason='FAILED_BREAK', action='SKIP'))
    for replacement in (new, dict(new, kind='BREAK', cross_at=origin['at'])):
        (parent, current), = waiting(part, points, origin, replacement)
        assert parent == replacement and current['launch_origin'] == at
        assert current['at'] == (NOW + 4 * STEP).isoformat()
    points[NOW + 2 * STEP]['confirmed_at'] = (NOW + 3 * STEP).isoformat()
    with pytest.raises(ValueError, match='B3_STEP'):
        waiting(part, points, origin)


def test_b3_rechecks_context_and_rejects_late_or_unrelated_mean():
    (origin, current), = waiting(*watch())
    mean = line(current)
    for path, value, reason in [
        (('at',), '2025-01-06T14:50:00+08:00', 'B3_TAIL'),
        (('aligned',), False, 'LOCAL_EMA'),
        (('facts', 'gap'), '0.49', 'B3_GAP'),
        (('structure', 'confirmed_divergence'), 'TOP', 'B3_STRUCTURE'),
        (('opening',), 'UNKNOWN', 'OPENING_BOX'),
        (('facts', 'upper', '1d', 'weakening'), True, 'B3_DAY'),
        (('facts', 'supports', 'midpoint'), False, 'B3_ACTIVITY'),
    ]:
        row = deepcopy(current)
        target = row
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        result = rules.settle(origin, row, mean)
        assert (result['reason'], result['action'], result['light']) == (reason, 'SKIP', False)
    opposite = dict(mean, bounds=dict(same_side=False, stable=True))
    assert rules.settle(origin, current, opposite)['reason'] == 'B3_MEAN'
    for mismatch in (dict(source='different'), dict(known_at=(NOW + 4 * STEP).isoformat())):
        with pytest.raises(ValueError, match='B3_LINE'):
            rules.settle(origin, current, dict(mean, **mismatch))


def test_synchronous_arbitration_uses_only_eligible_signals_after_delay():
    (origin, current), = waiting(*watch())
    now = rules.settle(origin, current, line(current))
    other = dict(now, frequency='60m', source='60m-source')
    assert rules.common.select([origin, now, other])[NOW + 3 * STEP]['frequency'] == '60m'
    assert not rules.common.select([origin, now, dict(other, side='SHORT')])
    blocked = rules.apply(other, dict(swing=None), 'swing')
    chosen = rules.common.select([origin, blocked, now])
    assert list(chosen) == [NOW + 3 * STEP] and chosen[NOW + 3 * STEP]['source'] == now['source']


def test_b3_can_only_replace_a_rejected_follow_from_the_same_origin():
    part, points, origin = watch()
    at = NOW + 3 * STEP
    follow = dict(origin, kind='BREAK', at=at.isoformat(), action='SKIP', reason='ALREADY_USED',
                  source=points[at]['source'])
    assert len(waiting(part, points, origin, follow)) == 1
    with pytest.raises(ValueError, match='B3_COLLISION'):
        waiting(part, points, origin, dict(follow, cross_at=(NOW + STEP).isoformat()))
    assert not waiting(part, points, origin, dict(follow, action='OPEN', reason='PASS'))

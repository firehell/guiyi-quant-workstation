"""Synthetic physical prefixes and pure decisions. No account, answer sheet or backtest output."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal as D

import pytest

from scripts.research import subing_four_signals as rules
from scripts.research.subing_four_replay import parent
from tests.unit.subing_original.test_relearn_signals import KEY, NOW, sample


def source(side='LONG', **kwargs):
    physical, raw, points, labels = sample(side=side, **kwargs)
    for rows in points[KEY].values():
        for s in rows.values():
            s.update(recent_high='101', recent_low='99', divergence=None, confirmed_divergence=None)
    return physical, raw, points, labels


def event(side='LONG', **kwargs):
    e, = rules.common.produce(*source(side, **kwargs))['price']
    return e


def inspect(e, near='NEAR', median='100', **kwargs):
    mean = dict(side=True, opening_known=True, chase=False, minutes=20, stable=True)
    mean.update(kwargs)
    return rules.inspect(e, dict(verdict=near), dict(median=median) if median is not None else None, mean)


@pytest.mark.parametrize('sign', [-1, 1])
def test_both_intersection_limits_are_inclusive_and_require_history(sign):
    h = sign * D('1.5')
    assert rules.classify(h, D('300'), '2', 'FAR') == 'NEAR'
    assert rules.classify(h, D('299.9999999'), '2', 'NEAR') == 'FAR'
    assert rules.classify(h, D('300'), '1.9999999', 'NEAR') == 'FAR'
    assert rules.classify(h, D('300'), None, 'NEAR') == 'UNPROVEN'
    assert rules.classify(h, D('300'), '2', 'UNPROVEN') == 'UNPROVEN'
    with pytest.raises(ValueError, match='GEOMETRY'):
        rules.classify(h, D('300'), '0', 'FAR')


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_cross_is_interpolated_and_source_bound(side):
    args = source(side, far=True)
    part = args[0][KEY]
    e, = rules.common.produce(*args)['price']
    assert e['near'] == 'FAR'
    result = rules.geometry(part, e)
    assert result['verdict'] == 'NEAR' and D(result['height']) == 0
    assert result['sources'] == [b['source'] for b in part.data['15m'][-2:]]
    with pytest.raises(ValueError, match='CROSS_SIGN'):
        rules.geometry(part, dict(e, side='SHORT' if side == 'LONG' else 'LONG'))
    with pytest.raises(ValueError, match='CROSS_CLOCK'):
        rules.geometry(part, dict(e, source='unrelated'))
    part.data['15m'][-2]['confirmed_at'] = e['at']
    with pytest.raises(ValueError, match='CROSS_CLOCK'):
        rules.geometry(part, e)


def test_twenty_prior_bars_exclude_current_future_and_previous_contract_epoch():
    args = source(continuation=True)
    part = args[0][KEY]
    e = rules.common.produce(*args)['price'][0]
    bars = part.data['15m']
    for i, b in enumerate(bars):
        b['volume'] = str(i + 1)
    prior = rules.activity(part, e)
    assert D(prior['median']) == D('10.5')
    bars[20]['volume'] = bars[21]['volume'] = '999999999'
    assert rules.activity(part, e) == prior
    bars[0]['epoch'] = 0
    assert rules.activity(part, e) is None
    bars[0].update(epoch=1, confirmed_at=e['at'])
    with pytest.raises(ValueError, match='VOL_PREFIX'):
        rules.activity(part, e)
    del part.ends['15m'][0], bars[0]
    assert rules.activity(part, e) is None


@pytest.mark.parametrize('side,warning,edge', [('LONG', 'TOP', 'range_high'), ('SHORT', 'BOTTOM', 'range_low')])
def test_direction_and_structure_have_priority_over_exceptional_volume(side, warning, edge):
    e = event(side)
    assert rules.route(e, inspect(e, near='FAR')) == ('FAR', [])
    for change, reason in [
        (dict(aligned=False), 'LOCAL_EMA'),
        (dict(facts=dict(e['facts'], local='OPPOSITE')), 'LOCAL_EMA'),
        (dict(facts=dict(e['facts'], local='ON_LINE')), 'LOCAL_EMA'),
        (dict(opening='UNCONFIRMED'), 'OPENING_BOX'),
        (dict(structure=dict(e['structure'], false_break=True)), 'FAILED_BREAK'),
        (dict(structure=dict(e['structure'], ready=False)), 'UNKNOWN_STRUCTURE'),
        (dict(structure=dict(e['structure'], confirmed_divergence=warning)), 'CONFIRMED_DIVERGENCE'),
        (dict(facts=dict(e['facts'], gap='0.49')), 'TOUCH_EMA'),
        (dict(facts=dict(e['facts'], supports=dict(midpoint=None))), 'MIDPOINT'),
        ({edge: e['facts']['close'], 'impulse': False}, 'NO_LOCAL_BREAK'),
    ]:
        row = dict(e, **change)
        assert rules.route(row, inspect(row, near='FAR')) == ('BLOCK', [reason])
    assert rules.route(e, inspect(e, near='UNPROVEN')) == ('BLOCK', ['UNKNOWN_SCALE'])
    omitted = deepcopy(e)
    omitted['facts']['upper']['30m'] = None
    assert rules.route(omitted, inspect(omitted)) == ('BLOCK', ['UPPER_UNKNOWN'])
    e['facts']['upper']['1d']['weakening'] = True
    assert rules.route(e, inspect(e)) == ('BLOCK', ['DAY_WEAKENING'])
    e['facts']['upper']['1d'] = None
    # Missing daily evidence also fails the independent non-weakening check.
    assert rules.route(e, inspect(e)) == ('BLOCK', ['UPPER_UNKNOWN', 'DAY_WEAKENING'])


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_forward_space_relative_to_gap_on_both_sides(side):
    e = event(side)
    assert inspect(e)['space'] == 'CLEAR'
    level = 'recent_high' if side == 'LONG' else 'recent_low'
    e['structure'][level] = None
    assert rules.route(e, inspect(e)) == ('BLOCK', ['NO_ROOM'])
    assert D(e['facts']['gap']) == 3
    for distance, room, path in [('2.99', 'THIN', 'BLOCK'), ('3', 'SHORT', 'TACTICAL'),
                                 ('17.99', 'SHORT', 'TACTICAL'), ('18', 'FULL', 'TREND')]:
        e['structure'][level] = str(D(e['facts']['close']) + (1 if side == 'LONG' else -1) * D(distance))
        e['structure']['space_' + side.lower()] = distance
        proof = inspect(e)
        assert proof['space'] == room and rules.route(e, proof)[0] == path


@pytest.mark.parametrize('volume,route', [('100', 'BLOCK'), ('101', 'TREND'), ('199', 'TREND'), ('200', 'TREND')])
def test_tactical_needs_twice_previous_volume_and_cannot_take_extended_signal(volume, route):
    e = dict(event(), volume=volume, impulse=False)
    assert rules.route(e, inspect(e))[0] == route
    e['prior'][1]['slope'] = '-1'
    assert not inspect(e)['upper']
    assert rules.route(e, inspect(e))[0] == ('TACTICAL' if volume == '200' else 'BLOCK')
    assert rules.route(e, inspect(e, near='FAR'))[0] == 'BLOCK'


def test_intraday_evidence_must_be_known_and_stable_when_chasing():
    e = event()
    for changes, reason in [
        (dict(side=None), 'INTRADAY_DIRECTION'), (dict(side=False), 'INTRADAY_DIRECTION'),
        (dict(opening_known=False), 'OPENING_UNKNOWN'),
        (dict(chase=True, minutes=19), 'WAIT_STABLE'), (dict(chase=True, stable=False), 'WAIT_STABLE'),
    ]:
        assert rules.route(e, inspect(e, **changes)) == ('BLOCK', [reason])
    row = rules.apply(e, inspect(e, chase=True), 'core', set())
    assert row['path'] == 'TREND' and row['light']


@pytest.mark.parametrize('trigger', ['distance', 'gap', 'stage'])
def test_extended_requires_three_times_both_positive_benchmarks_and_original_cross(trigger):
    e = event()
    near = 'FAR' if trigger == 'distance' else 'NEAR'
    if trigger == 'gap':
        e['facts']['gap'] = str(D(e['band']['mean_tr']) * 2)
        assert rules.route(e, inspect(e))[0] == 'TREND'
        e['facts']['gap'] = str(D(e['facts']['gap']) + D('0.001'))
    if trigger == 'stage':
        e['structure']['stage'] = 'LATE'
    proof = inspect(e, near)
    assert rules.route(e, proof) == ('FAR', [])
    for arm in rules.ARMS:
        row = rules.apply(e, proof, arm, set())
        assert row['light'] == (row['path'] == 'FAR') == (arm in ('probe', 'trail'))
        assert parent(row) == e
    for median in ('100.01', '0', None):
        assert rules.route(e, inspect(e, near, median)) == ('BLOCK', ['EXTENDED_NOT_CONFIRMED'])
    for row in [dict(e, volume='299', impulse=False), dict(e, kind='BREAK')]:
        assert rules.route(row, inspect(row, near)) == ('BLOCK', ['EXTENDED_NOT_CONFIRMED'])
    e['turns'] = 3
    assert rules.route(e, inspect(e, near)) == ('BLOCK', ['TACTICAL_NOT_CONFIRMED'])


@pytest.mark.parametrize('cause', ['box', 'counter', 'turns'])
def test_tactical_cutoff_uses_trading_day_and_local_clock(cause):
    e = event()
    if cause == 'box':
        e['structure']['in_box'] = True
    elif cause == 'counter':
        e['facts']['upper']['1d'].update(same_side=False, against=True)
    else:
        e['turns'] = 3
    for time, allowed in [('06:49:59', True), ('06:50:00', False), ('06:51:00', False)]:
        e['at'] = e['trading_day'] + 'T' + time + '+00:00'
        row = rules.apply(e, inspect(e), 'local', set())
        assert (row['path'] == 'TACTICAL') == row['light'] == allowed
    e['trading_day'] = str((NOW + timedelta(days=1)).date())
    e['at'] = str(NOW.date()) + 'T21:30:00+08:00'
    assert rules.route(e, inspect(e))[0] == 'TACTICAL'
    assert rules.apply(e, inspect(e), 'core', set())['reason'] == 'TACTICAL_OFF'


def test_follow_requires_parent_confirmation_and_per_period_unused_origin():
    e = event()
    taken = set()
    follow = dict(e, kind='BREAK', at=(NOW + timedelta(minutes=15)).isoformat(), reason='RANGE')
    assert rules.apply(follow, inspect(follow), 'probe', taken)['reason'] == 'UNCONFIRMED_FOLLOW'
    assert not taken
    follow.update(reason='PASS')
    assert rules.apply(follow, inspect(follow), 'probe', taken)['path'] == 'TREND'
    assert rules.apply(e, inspect(e), 'probe', taken)['reason'] == 'ALREADY_USED'
    for change in [dict(frequency='30m'), dict(contract='JM2509')]:
        assert rules.apply(dict(e, **change), inspect(e), 'probe', taken)['path'] == 'TREND'
    for f in ('15m', '30m', '60m'):
        current = dict(e, frequency=f)
        heard = set()
        row = rules.apply(current, inspect(current), 'hour', heard)
        assert row['reason'] == ('PASS' if f == '60m' else 'HOUR_ONLY')
        assert bool(heard) == (f == '60m')


def test_derive_reuses_geometry_for_watch_and_matches_price_prefix(monkeypatch):
    def observe(inputs, base):
        for e in base:
            yield dict(source=e['source'], known_at=e['structure']['confirmed_at'], minutes=30,
                       bounds=dict(same_side=True, stable=True), previous=None, opening=dict(bounds=dict(extended=False)))

    def derive(args):
        physical, raw, points, labels = args
        return rules.derive((physical,), raw, points, labels)

    monkeypatch.setattr(rules.joint.vwap, 'observe', observe)
    args = source(recover=True, continuation=True)
    before = deepcopy(args)
    full = derive(args)
    prefix = derive(source(recover=True))
    assert args == before and full['probe'] == full['trail']
    price = rules.common.produce(*args)['price']
    for arm in rules.ARMS:
        first, follow = full[arm]
        assert prefix[arm] == [first]
        assert [parent(r) for r in full[arm]] == price
        assert first['evidence']['geometry'] == follow['evidence']['geometry']
        assert follow['kind'] == 'BREAK'
    assert full['local'][0]['path'] == 'TACTICAL' and full['local'][1]['reason'] == 'ALREADY_USED'
    for invalid in [dict(source='foreign'), dict(known_at=(NOW + timedelta(minutes=1)).isoformat())]:
        monkeypatch.setattr(rules.joint.vwap, 'observe',
                            lambda inputs, events: (dict(r, **invalid) for r in observe(inputs, events)))
        with pytest.raises(ValueError, match='EVIDENCE_TIME'):
            derive(args)

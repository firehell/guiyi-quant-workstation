"""Synthetic receipts for the independent audit only. No pricing or strategy replay."""
from datetime import datetime, timedelta, timezone

import pytest

from scripts.research import subing_quality_audit as audit

CLOCK = datetime(2024, 2, 6, 3, tzinfo=timezone.utc)
KEY = 'JM2405'
MIN = timedelta(minutes=1)


def bar(when, sign):
    return dict(bar_end=when.isoformat(), confirmed_at=(when + timedelta(seconds=2)).isoformat(),
                phase='OWNED', epoch=1, quality='VERIFIED', source='bar-' + when.isoformat(),
                completed=True, factor_ready=True, trading_day=when.date().isoformat(),
                close=str(100 + 5 * sign), low='90', high='110', ema='100', dif=sign, dea=0)


def sample(arm='harvest', sign=1, filled=True):
    quick = arm == 'quick'
    side, size = ('LONG' if sign == 1 else 'SHORT'), (1 if quick else 2)
    signal = CLOCK - timedelta(hours=1 if arm != 'handover' else 24)
    base = dict(contract=KEY, frequency='60m', side=side, counter=False, quick=quick, light=quick)
    app = dict(base, at=signal.isoformat(), status='QUEUED', source='entry', target='5', high='120',
               structure=dict(break_side=None, box_low=None, box_high=None),
               day=signal.date().isoformat())
    event = dict(app, action='OPEN', path='TACTICAL' if quick else 'TREND', band=dict(mean_tr='5'))
    opening = dict(contract=KEY, signal_id='in', native_fill_at=(signal + 2 * MIN).isoformat(),
                   direction=side, position_effect='OPEN', quantity=size, signal_bar_end=app['at'], price='100')
    row = dict(base, at=CLOCK.isoformat(), basis_bars=1, quantity=size, gross='5', safe=0, handover=None,
               reasons=[], previous_breach=False, cross='NONE', box_run=0, trail_next=None, status='HOLD')
    body = dict(native_fills=[opening], filters=[event], applications=[app], management=[row], attempts=[])
    mark = bar(CLOCK, sign)
    bars = {(KEY, '60m', CLOCK): (bar(CLOCK - timedelta(hours=1), sign), mark)}
    if arm == 'handover':
        for i in range(1, 6):
            stamp = CLOCK - timedelta(hours=6 - i)
            bars[KEY, '60m', stamp] = bar(stamp - timedelta(hours=1), sign), bar(stamp, sign)
            body['management'].insert(i - 1, dict(row, at=stamp.isoformat(), basis_bars=i, safe=i))
        ends = [CLOCK - timedelta(hours=h) for h in (68, 44, 20)]
        first, prior, last = [bar(end, sign) for end in ends]
        first.update(phase='WARMUP')
        prior.update(phase='WARMUP', ema=str(100 - sign))
        bars[KEY, '1d', ends[1]] = first, prior
        bars[KEY, '1d', ends[2]] = prior, last
        evidence = [{k: d[k] for k in ('source', 'confirmed_at', 'bar_end')} for d in (first, prior, last)]
        row.update(safe=6, basis_bars=6, status='HANDOVER', quality_days=evidence, handover=dict(
            upper_end=last['bar_end'], active_frequency='1d', active_since=mark['confirmed_at'],
            evidence=audit.VERSION + ':' + mark['source']))
    elif arm in ('quick', 'harvest'):
        reason, role = (audit.CASH, 'CLEAR') if quick else (audit.HARVEST, 'REDUCE')
        row.update(status=role, reasons=[reason])
        modeled = (CLOCK + MIN).isoformat()
        child = dict(candidate_open_at=modeled, quantity=1, filled=int(filled), native_order_id='order')
        request = dict(signal_bar_end=row['at'], contract=KEY, role=role, signal_id='out',
                       signal_available_at=mark['confirmed_at'])
        body['attempts'].append(dict(request, orders=[child], reasons=[reason]))
        if filled:
            body['native_fills'].append(dict(request, native_order_id='order', direction=side,
                                              positions_after={} if quick else {KEY: sign}, quantity=1,
                                              modeled_fill_at=modeled, native_fill_at=(CLOCK + 2 * MIN).isoformat(),
                                              position_effect='CLOSE'))
    return body, bars


@pytest.mark.parametrize('arm', ('harvest', 'quick'))
@pytest.mark.parametrize('sign', (1, -1))
def test_request_needs_its_own_fill_and_balance(arm, sign):
    body, bars = sample(arm, sign)
    counts = audit.verify(body, arm, bars)
    assert counts[arm + '_requests'] == counts[arm + '_fills'] == 1 and sum(counts.values()) == 2
    body['native_fills'][1]['positions_after'] = {KEY: 8}
    with pytest.raises(ValueError, match='QUALITY_BALANCE'):
        audit.verify(body, arm, bars)
    body['native_fills'].pop()
    with pytest.raises(ValueError, match='QUALITY_CHILD'):
        audit.verify(body, arm, bars)


@pytest.mark.parametrize('arm', ('harvest', 'quick'))
def test_waiting_obligation_counts_once_even_without_orders(arm):
    body, bars = sample(arm, filled=False)
    row = body['management'][0]
    body['management'].append(dict(row, at=(CLOCK + timedelta(hours=1)).isoformat(), basis_bars=4))
    for orders in (body['attempts'][0]['orders'], []):
        body['attempts'][0]['orders'] = orders
        counts = audit.verify(body, arm, bars)
        assert counts[arm + '_requests'] == counts[arm + '_unfilled'] == 1 and not counts[arm + '_fills']


@pytest.mark.parametrize('arm', ('harvest', 'quick'))
def test_omitted_first_target_and_phantom(arm):
    body, bars = sample(arm)
    body['management'][0].update(status='HOLD', reasons=[])
    with pytest.raises(ValueError, match='QUALITY_TRIGGER'):
        audit.verify(body, arm, bars)
    body['management'].clear()
    with pytest.raises(ValueError, match='QUALITY_ORPHAN'):
        audit.verify(body, arm, bars)


@pytest.mark.parametrize('case', ('adverse', 'cross', 'late', 'below', 'one', 'add', 'third_inside'))
def test_harvest_priority(case):
    body, bars = sample()
    row = body['management'][0]
    prev, mark = bars[KEY, '60m', CLOCK]
    if case == 'adverse':
        prev['low'], row['previous_breach'] = '106', True
    elif case == 'cross':
        mark['dif'], row['cross'] = -1, 'DEATH'
    elif case == 'late':
        row['basis_bars'] = 4
    elif case == 'below':
        mark['close'] = '104.99'
    elif case == 'one':
        row['quantity'] = body['native_fills'][0]['quantity'] = 1
    elif case == 'add':
        row['quantity'] = 3
        body['native_fills'][0]['price'] = '95'
        body['native_fills'].append(dict(body['native_fills'][0], price='106', quantity=1,
                                         signal_id='add', native_fill_at=(CLOCK - MIN).isoformat()))
    else:
        row['box_run'] = 3
    with pytest.raises(ValueError, match='QUALITY_TRIGGER'):
        audit.verify(body, 'harvest', bars)


def test_no_second_harvest_after_fill():
    body, bars = sample()
    body['management'].append(dict(body['management'][0], at=(CLOCK + 3 * MIN).isoformat(), quantity=1))
    with pytest.raises(ValueError, match='QUALITY_TRIGGER'):
        audit.verify(body, 'harvest', bars)


@pytest.mark.parametrize('sign', (1, -1))
def test_three_day_transfer_and_baseline(sign):
    body, bars = sample('handover', sign)
    assert audit.verify(body, 'handover', bars)['day_transfers'] == 1
    with pytest.raises(ValueError, match='QUALITY_TRANSFER'):
        audit.verify(body, 'trend_local', bars)
    body['filters'][0].update(path='FAR', light=True)
    body['applications'][0]['light'] = True
    body['native_fills'][0]['quantity'] = 1
    for r in body['management']:
        r.update(light=True, quantity=1)
    body['management'][-1].pop('quality_days')
    assert not any(audit.verify(body, 'trend_local', bars).values())


@pytest.mark.parametrize('case', ('epoch', 'source', 'price', 'macd', 'clock', 'slope', 'missing', 'skip', 'safe'))
def test_transfer_rejects_unverified_prefix(case):
    body, bars = sample('handover')
    row = body['management'][-1]
    first, prior = bars[KEY, '1d', CLOCK - timedelta(hours=44)]
    if case == 'epoch':
        first['epoch'] = 2
    elif case == 'source':
        row['quality_days'][0]['source'] = 'different'
    elif case == 'price':
        first['close'] = first['ema']
    elif case == 'macd':
        prior['dif'] = prior['dea']
    elif case == 'clock':
        first['confirmed_at'] = row['quality_days'][0]['confirmed_at'] = prior['bar_end']
    elif case == 'slope':
        prior['ema'] = '100'
    elif case == 'missing':
        row.pop('quality_days')
    elif case == 'skip':
        t = CLOCK - MIN
        bars[KEY, '1d', t] = prior, bar(t, 1)
    else:
        row['safe'] = 5
    with pytest.raises(ValueError, match='QUALITY_'):
        audit.verify(body, 'handover', bars)


@pytest.mark.parametrize('case', ('missing', 'safe', 'breach', 'frequency', 'exit', 'previous', 'roll', 'reopen'))
def test_six_safe_closes_must_come_from_one_period(case):
    body, bars = sample('handover')
    at = CLOCK - timedelta(hours=2)
    row = body['management'][3]
    if case == 'missing':
        del body['management'][3]
    elif case == 'safe':
        row['safe'] -= 1
    elif case == 'breach':
        row['previous_breach'] = True
    elif case == 'frequency':
        row['frequency'] = '1d'
    elif case == 'exit':
        row.update(status='REDUCE', reasons=['another'])
    elif case == 'previous':
        bars[KEY, '60m', at][0]['low'] = '106'
    elif case == 'roll':
        bars[KEY, '60m', at] = bar(at - 80 * MIN, 1), bar(at, 1)
    else:
        entry = body['native_fills'][0]
        app = body['applications'][0]
        stamp = (at + 2 * MIN).isoformat()
        body['applications'].append(dict(app, at=stamp, source='second'))
        body['filters'].append(dict(body['filters'][0], at=stamp, source='second'))
        body['native_fills'].extend([
            dict(entry, signal_id='flat', position_effect='CLOSE', native_fill_at=(at + MIN).isoformat()),
            dict(entry, signal_id='second', signal_bar_end=stamp, native_fill_at=(at + 4 * MIN).isoformat())])
    with pytest.raises(ValueError, match='QUALITY_SIX'):
        audit.verify(body, 'handover', bars)


def far_sample(sign=1, *, daily=False, filled=True):
    body, bars = sample('quick', sign, filled)
    row = body['management'][0]
    if daily:
        before, prefix = sample('handover', sign)
        body['management'] = before['management'] + [row]
        body['applications'] = before['applications']
        body['filters'] = before['filters']
        body['native_fills'][0] = dict(before['native_fills'][0], quantity=1)
        body['management'][-2].pop('quality_days')
        bars = prefix
        partial, at = CLOCK + timedelta(hours=4), CLOCK + timedelta(hours=28)
        prior = bar(partial, sign)
        bars[KEY, '1d', partial] = bars[KEY, '1d', CLOCK - timedelta(hours=20)][1], prior
        bars[KEY, '1d', at] = prior, bar(at, sign)
        row.update(frequency='1d', at=at.isoformat())
    else:
        at = CLOCK
        prior = bars[KEY, '60m', at][0]
    prior['close'] = str(100 + 7 * sign)
    prior['low' if sign > 0 else 'high'] = str(100 + 6 * sign)
    for item in body['applications'] + body['filters'] + body['management']:
        item.update(light=True, quick=False)
    for item in body['management']:
        item.update(quantity=1, breaks=0)
    body['filters'][0].update(path='FAR')
    row.update(reasons=[audit.FAR_EXIT], previous_breach=True, breaks=1)
    attempt = body['attempts'][0]
    attempt.update(reasons=row['reasons'], signal_bar_end=row['at'],
                   signal_available_at=(at + timedelta(seconds=2)).isoformat())
    attempt['orders'][0].update(candidate_open_at=(at + MIN).isoformat())
    if filled:
        body['native_fills'][-1].update(signal_bar_end=row['at'], modeled_fill_at=(at + MIN).isoformat(),
                                        native_fill_at=(at + 2 * MIN).isoformat())
    return body, bars


@pytest.mark.parametrize('sign', (1, -1))
@pytest.mark.parametrize('daily', (True, False))
@pytest.mark.parametrize('filled', (True, False))
def test_far_first_close_and_request_link(sign, daily, filled):
    body, bars = far_sample(sign, daily=daily, filled=filled)
    counts = audit.verify(body, 'far_warn', bars)
    assert audit.ACTIONS[audit.FAR_EXIT] == ('far_exit', 'CLEAR')
    assert counts['far_exit_requests'] == 1 and counts['far_exit_fills'] == int(filled)
    assert counts['far_exit_unfilled'] == int(not filled) and sum(counts.values()) == 2
    with pytest.raises(ValueError, match='QUALITY_'):
        audit.verify(body, 'far_local', bars)


def test_far_local_rejects_transfer_and_leaves_other_arms_unchanged():
    body, bars = far_sample(daily=True, filled=False)
    body['attempts'].clear()
    body['management'].pop()
    with pytest.raises(ValueError, match='QUALITY_FAR_PERIOD'):
        audit.verify(body, 'far_local', bars)
    body['management'][-1].update(status='HOLD', handover=None)
    assert not any(audit.verify(body, 'far_local', bars).values())
    assert 'far_exit_requests' not in audit.verify(body, 'trend_local', bars)


@pytest.mark.parametrize('case', ('equality', 'omitted', 'ema', 'multi', 'wrong_path', 'pending', 'prior'))
def test_far_excludes_equal_touch_and_prior_obligations(case):
    body, bars = far_sample(filled=False)
    row = body['management'][0]
    prev, cur = bars[KEY, '60m', CLOCK]
    if case == 'equality':
        prev['low'] = cur['close']
        row.update(previous_breach=False, breaks=0)
    elif case == 'omitted':
        row.update(reasons=[], status='HOLD')
        body['attempts'].clear()
    elif case == 'ema':
        cur.update(ema='106')
    elif case == 'multi':
        body['native_fills'][0]['quantity'] = row['quantity'] = 2
    elif case == 'wrong_path':
        body['filters'][0]['path'] = 'TREND'
    elif case == 'pending':
        body['management'].insert(0, dict(row, at=(CLOCK - MIN).isoformat(), reasons=['existing']))
        body['management'][0].pop('safe')
    else:
        row['breaks'] = 2
    with pytest.raises(ValueError, match='QUALITY_'):
        audit.verify(body, 'far_warn', bars)
    if case == 'ema':
        row['reasons'] = [audit.base.b19.B19]
        body['attempts'].clear()
        assert not any(audit.verify(body, 'far_warn', bars).values())


@pytest.mark.parametrize('case', ('trail', 'platform', 'day_high', 'duration'))
def test_far_existing_hard_exit_is_not_credited_to_warning(case):
    sign = -1 if case == 'day_high' else 1
    body, bars = far_sample(sign, filled=False)
    first, row = body['native_fills'][0], body['management'][0]
    app = body['applications'][0]
    prev, cur = bars[KEY, '60m', CLOCK]
    if case == 'day_high':
        app.update(high='94')
        reason = audit.DAY_HIGH
    else:
        n = 5 if case == 'duration' else 1
        stamp = CLOCK - timedelta(hours=n + 1)
        first.update(signal_bar_end=stamp.isoformat(), native_fill_at=(stamp + 2 * MIN).isoformat())
        app['at'] = body['filters'][0]['at'] = stamp.isoformat()
        prior = bar(stamp, sign)
        for i in range(1, n + 1):
            clock = stamp + timedelta(hours=i)
            bars[KEY, '60m', clock] = prior, prev if i == n else bar(clock, sign)
            prior = bars[KEY, '60m', clock][1]
            body['management'].insert(i - 1, dict(row, at=clock.isoformat(), basis_bars=i, safe=i, status='HOLD',
                                                 previous_breach=False, breaks=0, reasons=[]))
        row.update(basis_bars=n + 1)
        if case == 'platform':
            app['structure'].update(break_side='LONG', box_low='106', box_high='109')
            body['management'][0].update(box_run=1)
            reason = 'S2_OPPOSITE_EDGE_AFTER_REENTRY_PROXY'
        elif case == 'trail':
            body['management'][0].update(trail_next='105')
            reason = 'TRAILING_CLOSE'
        else:
            row.update(gross='-1')
            cur.update(close='99', ema='98')
            reason = audit.base.duration.SIXTY_REASON
    with pytest.raises(ValueError, match='QUALITY_FAR_EXIT'):
        audit.verify(body, 'far_warn', bars)
    row.update(reasons=[reason])
    body['attempts'].clear()
    assert not any(audit.verify(body, 'far_warn', bars).values())


def ordinary_far(sign=1):
    body, bars = far_sample(sign, daily=True, filled=False)
    body['management'][-1].update(reasons=[], status='HOLD')
    body['attempts'].clear()
    return body, bars


@pytest.mark.parametrize('arm', ('trend_local', 'handover', 'quick', 'room', 'light', 'far_warn'))
@pytest.mark.parametrize('sign', (1, -1))
def test_far_uses_latest_daily_direction_and_only_prior_ema(arm, sign):
    body, bars = ordinary_far(sign)
    # The previous close may have been against us. None of the three-day TREND criteria apply.
    del bars[KEY, '1d', CLOCK - timedelta(hours=44)]
    prior, last = bars[KEY, '1d', CLOCK - timedelta(hours=20)]
    prior.update(close=str(100 - 10 * sign), dif=-sign)
    body['management'].pop()
    assert not any(audit.verify(body, arm, bars).values())
    last.update(dif=0)
    with pytest.raises(ValueError, match='QUALITY_UPPER_DIRECTION'):
        audit.verify(body, arm, bars)


@pytest.mark.parametrize('case', ('late', 'clock', 'skip', 'slope', 'price', 'source', 'unowned', 'epoch'))
def test_far_requires_latest_complete_confirmed_daily_pair(case):
    body, bars = ordinary_far()
    prior, last = bars[KEY, '1d', CLOCK - timedelta(hours=20)]
    if case == 'late':
        last['confirmed_at'] = CLOCK.isoformat()
    elif case == 'clock':
        prior['confirmed_at'] = last['bar_end']
    elif case == 'skip':
        end = CLOCK - MIN
        bars[KEY, '1d', end] = last, bar(end, 1)
    elif case == 'slope':
        prior['ema'] = last['ema']
    elif case == 'price':
        last['close'] = last['ema']
    elif case == 'source':
        prior['source'] = ''
    elif case == 'unowned':
        last['phase'] = 'WARMUP'
    else:
        prior['epoch'] = 2
    with pytest.raises(ValueError, match='QUALITY_(DAILY_PAIR|UPPER)'):
        audit.verify(body, 'trend_local', bars)


@pytest.mark.parametrize('case', ('partial', 'skipped', 'same_day_night', 'count', 'contradictory_day'))
def test_far_first_management_excludes_partial_day_and_does_not_skip_full_day(case):
    body, bars = ordinary_far()
    row = body['management'][-1]
    assert not any(audit.verify(body, 'room', bars).values())
    partial, first = CLOCK + timedelta(hours=4), CLOCK + timedelta(hours=28)
    if case == 'partial':
        row['at'] = partial.isoformat()
    elif case == 'skipped':
        later = first + timedelta(days=1)
        bars[KEY, '1d', later] = bars[KEY, '1d', first][1], bar(later, 1)
        row['at'] = later.isoformat()
    elif case == 'same_day_night':
        # A night session belongs to the following trading day. Calendar dates are irrelevant.
        bars[KEY, '60m', CLOCK][1]['trading_day'] = bars[KEY, '1d', first][1]['trading_day']
    elif case == 'count':
        row['basis_bars'] = 2
    else:
        bars[KEY, '1d', first][1]['trading_day'] = bars[KEY, '1d', partial][1]['trading_day']
    with pytest.raises(ValueError, match='QUALITY_FAR_FIRST_DAY'):
        audit.verify(body, 'room', bars)


def test_no_daily_close_needed_after_earlier_exit():
    body, bars = ordinary_far()
    body['management'].pop()
    body['native_fills'].append(dict(contract=KEY, direction='LONG', position_effect='CLOSE',
                                     quantity=1, signal_id='roll', native_fill_at=(CLOCK + 3 * MIN).isoformat()))
    assert not any(audit.verify(body, 'trend_local', bars).values())


@pytest.mark.parametrize('sign', (1, -1))
def test_timing_enforces_local_exit_and_preserves_daily_observation(sign):
    body, bars = far_sample(sign)
    assert audit.verify(body, 'far_before', bars)['far_exit_fills'] == 1
    body, bars = far_sample(sign, daily=True, filled=False)
    with pytest.raises(ValueError, match='QUALITY_REASON'):
        audit.verify(body, 'far_before', bars)
    body['attempts'].clear()
    body['management'][-1].update(status='HOLD', reasons=[])
    assert audit.verify(body, 'far_before', bars)['far_exit_requests'] == 0
    with pytest.raises(ValueError, match='QUALITY_FAR_EXIT'):
        audit.verify(body, 'far_warn', bars)

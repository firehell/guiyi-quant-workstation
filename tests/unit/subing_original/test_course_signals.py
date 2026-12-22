"""Entry causality, repeatability and paired ablation controls."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from scripts.research import subing_course_signals as entry


def bar(i, **fields):
    end = datetime(2025, 1, 2, 1, tzinfo=timezone.utc) + timedelta(minutes=15 * i)
    return dict(dict(trading_day='2025-01-02', bar_end=end.isoformat(), source=f's{i}', factor_ready=True,
                     phase='OWNED', quality='VERIFIED', completed=True, epoch=0, close='99', high='100',
                     confirmed_at=(end + timedelta(microseconds=1)).isoformat(), volume='10', low='98',
                     ema='100', dif='1', dea='0'), **fields)


def signal(freq, side='LONG', kind='CROSS'):
    return dict(at=bar(0)['bar_end'], frequency=freq, side=side, kind=kind, contract='JM2505',
                source='a', cross_at=bar(-1 if kind == 'BREAK' else 0)['bar_end'], scale='b',
                reason='PASS', attention={'active': True})


def test_multi_period_one_entry_and_ablation():
    candidates = [signal('15m'), signal('30m'), signal('60m', kind='BREAK')]
    for variant, freq in [('course', '60m'), ('fixed15', '15m'), ('immediate', '30m')]:
        result, = entry.schedule(candidates, variant).values()
        assert result['frequency'] == freq and result['wait'] == 0 and result['at'] == result['origin']
    assert not entry.schedule([signal('15m'), signal('60m', 'SHORT')], 'course')
    assert not entry.schedule([dict(signal('15m'), attention={'active': None})], 'attention')
    with pytest.raises(ValueError, match='COLLISION'):
        entry.schedule([signal('30m'), signal('30m')], 'course')


@pytest.mark.parametrize('case', [dict(quality='MISSING'), dict(phase='OWNED', epoch=1), dict(completed=False),
                                  dict(confirmed_at=bar(4)['bar_end']), dict(factor_ready=False)])
def test_bad_prior_bar(case):
    rows = [bar(i) for i in range(5)]
    rows[1].update(case)
    with pytest.raises(ValueError, match='PREFIX'):
        entry.environment(rows, 'LONG')


def test_impulse_is_strict_and_threefold_with_positive_previous_volume():
    prefix = [bar(i) for i in range(4)]
    target = bar(4, high='110', close='101', volume='30')
    assert entry.environment(prefix + [target], 'LONG')['impulse']
    assert not entry.environment(prefix + [dict(target, close='100')], 'LONG')['impulse']
    assert not entry.environment(prefix + [dict(target, volume='29')], 'LONG')['impulse']
    assert entry.environment(prefix + [dict(target, close='97', low='96')], 'SHORT')['impulse']
    prefix[-1]['volume'] = '0'
    assert not entry.environment(prefix + [target], 'LONG')['impulse']


def sequence(n=24, override=None):
    rows = [bar(i, phase='WARMUP' if i < 21 else 'OWNED', dif='11' if i % 2 else '9', dea='10')
            for i in range(22)]
    for i in range(22, n):
        rows.append(bar(i, close=str(80+i), high=str(81+i), volume=str(10 * 3**(i-21)),
                        ema=str(79+i), dif='11', dea='10'))
    if override:
        rows[22].update(override)
    higher = [bar(i, ema=str(61+i), close='99') for i in (14, 18, 22)]
    # A conflicting higher close exactly at the possible breakout must be ignored.
    higher[-1]['close'] = '1'
    tape = entry.Tape(dict(product='jm', physical_contract='JM2505',
                           frequencies={f: {'bars': rows if f == '15m' else higher}
                                        for f in ('15m', '30m', '60m')}))
    cross = dict(rows[21], direction='LONG', frequency='15m', physical_contract='JM2505', height='10')
    part = SimpleNamespace(contract='JM2505', item={'crossings': {'15m': [cross]}})
    return list(entry.decisions(part, tape, '15m', {'2025-01-02': 'JM2505', '2025-01-03': 'JM2505'}, None))


def test_delayed_break_single_use_prefix_and_strict_upper():
    events = sequence()
    assert [(e['kind'], e['reason']) for e in events] == [('CROSS', 'LOCAL_EMA'), ('BREAK', 'PASS')]
    assert sequence(22) == events[:1] and sequence(23) == events
    assert events[-1]['references'] == 20 and events[-1]['cross_at'] < events[-1]['at']
    assert all(a['known'] < events[-1]['at'] for a in events[-1]['prior'])
    assert entry.schedule(events, 'course') and not entry.schedule(events, 'immediate')


@pytest.mark.parametrize('change', [dict(dif='9'), dict(trading_day='2025-01-03')])
def test_cancel_break_on_macd_or_day(change):
    assert len(sequence(override=change)) == 1


def test_after_failed_first_impulse_only_new_control_can_recheck():
    rows = sequence()
    raw = rows[1]
    extra = dict(raw, confirmation_only=True, at=bar(24)['bar_end'])
    # Same-period failed first impulse cannot be treated as approved by the main policy.
    events = [rows[0], dict(raw, reason='UPPER_EMA'), extra]
    assert not entry.schedule(events, 'course')
    assert not entry.schedule(events, 'fixed15')
    assert set(entry.schedule(events, 'confirmed')) == {entry.AT(extra['at'])}
    assert not entry.schedule([dict(rows[0], reason='PASS')], 'confirmed')


def test_confirmation_only_never_enters_primary_after_already_approved_cross():
    rows = [bar(i, phase='WARMUP' if i < 21 else 'OWNED', dif='11' if i % 2 else '9', dea='10')
            for i in range(22)]
    # A 15 minute close outside the box is visible before the cross.
    for i in (18, 19, 20):
        rows[i]['phase'] = 'OWNED'
    rows[19].update(close='101', high='102')
    rows[20].update(close='101', high='102')
    rows[-1].update(close='103', high='104', ema='101')
    rows.append(bar(22, close='110', high='111', ema='102', volume='55', dif='11', dea='10'))
    higher = [bar(i, ema=str(61+i), close='99') for i in (14, 18)]
    item = dict(product='jm', physical_contract='JM2505',
                frequencies={f: {'bars': rows if f == '15m' else higher} for f in ('15m', '30m', '60m')})
    cross = dict(rows[21], direction='LONG', frequency='15m', physical_contract='JM2505', height='10')
    part = SimpleNamespace(contract='JM2505', item={'crossings': {'15m': [cross]}})
    args = (part, entry.Tape(item), '15m', {'2025-01-02': 'JM2505'})
    results = list(entry.decisions(*args, None))
    assert [(x['reason'], x['confirmation_only']) for x in results] == [('PASS', False), ('PASS', True)]
    assert list(entry.schedule(results, 'course')) == [entry.AT(rows[21]['bar_end'])]
    assert list(entry.schedule(results, 'confirmed')) == [entry.AT(rows[22]['bar_end'])]
    with pytest.raises(ValueError, match='SELECTION_TIME'):
        list(entry.decisions(*args, {'2025-01-02': dict(known_at=None, active=True)}))

import pytest

from scripts.research import subing_dynamic_signals as signals
from tests.unit.subing_original.test_course_signals import bar, signal


def point(r, **fields):
    return dict(dict(ready=True, source=r['source'], confirmed_at=r['confirmed_at'],
                     false_break=False, in_box=False, break_status='NONE', stage='EARLY',
                     space_long=None, space_short=None, trend='LONG'), **fields)


def watch(n=9, changes=None, label=None, initial='UPPER_EMA', variant='wait'):
    rows = [bar(i, close=str(101+i), high=str(101+i), ema=str(97+i), volume='100') for i in range(n)]
    for i, fields in (changes or {}).items():
        rows[i].update(fields)
    # Same-clock information cannot supply the upper recovery.
    upper = [bar(i, close='99', ema=str(94+i/2)) for i in (0, 2, 5, 6)]
    upper[1].update(close='90')
    upper[3].update(close='90')
    tape = signals.base.Tape(dict(product='jm', physical_contract='JM2505',
                                  frequencies={f: {'bars': rows if f == '15m' else upper}
                                               for f in ('15m', '30m', '60m')}))
    at = rows[4]['bar_end']
    event = dict(signal('15m'), at=at, cross_at=at, source='s4', reason=initial,
                 trading_day=rows[4]['trading_day'], near='NEAR', impulse=False)
    points = {signals.AT(r['bar_end']): point(r) for r in rows}
    return list(signals.stream(tape, '15m', {at: event}, points,
                               {'2025-01-02': label} if label else None, variant))


def test_one_recovered_signal_strictly_after_known_upper():
    events = watch()
    assert watch(5) == events[:1] and watch(6) == events[:2]
    assert [(e['age'], e['action']) for e in events] == [(0, 'OBSERVE'), (1, 'OBSERVE'), (2, 'OPEN')]
    assert all(signals.AT(p['known']) < signals.AT(events[-1]['at']) for p in events[-1]['prior'])
    assert len(watch(initial='PASS')) == 1


@pytest.mark.parametrize('fields', [{'epoch': 2}, {'dif': '-1'}, {'trading_day': '2025-01-03'}])
def test_reset_even_if_next_bar_would_qualify(fields):
    assert len(watch(changes={5: fields})) == 1


def test_three_bars_then_expire():
    rows = watch(initial='LOCAL_EMA')
    assert len(rows) == 4 and rows[-1]['age'] == 3 and rows[-1]['action'] == 'SKIP'


def test_missing_or_future_labels():
    with pytest.raises(ValueError, match='FOCUS_TIME'):
        watch(label=dict(active=True, known_at=bar(4)['bar_end']), variant='focus')
    row, = watch(label=dict(active=None, known_at=None), variant='focus')
    assert row['reason'] == 'NOT_IN_FOCUS' and row['action'] == 'SKIP'


@pytest.mark.parametrize('change,reason', [
    (dict(false_break=True), 'FAILED_BREAK'), (dict(break_status='OPPOSITE'), 'FAILED_BREAK'),
    (dict(in_box=True), 'RANGE'), (dict(stage='LATE'), 'LATE_TREND'),
    (dict(space_long='15'), 'SPACE'), (dict(space_long='16'), 'PASS'),
])
def test_avoid_fading_break_and_insufficient_space(change, reason):
    assert signals.gate(signal('15m'), point(bar(1), **change), bar(1), True) == reason


def test_relative_period_only_after_signal_and_never_on_conflict():
    fast = dict(signal('15m'), structure={'trend': 'LONG'}, impulse=False)
    slow = dict(signal('30m'), structure={'trend': 'MIXED'}, impulse=True)

    def select(rows, v):
        return next(iter(signals.schedule(rows, v).values()))['frequency']

    assert select([fast, slow], 'protect') == select([slow, fast], 'protect') == '30m'
    assert select([slow, fast], 'timing') == select([fast, slow], 'daily') == '15m'
    assert not signals.schedule([fast, dict(slow, side='SHORT')], 'daily')


def test_failed_platform_cross_cannot_reactivate_on_later_impulse():
    from types import SimpleNamespace
    bars = [bar(i) for i in (1, 2)]
    events = {}
    for i, row in enumerate(bars):
        events[row['bar_end']] = dict(signal('15m', kind='BREAK' if i else 'CROSS'),
                                      at=row['bar_end'], source=row['source'], trading_day=row['trading_day'],
                                      cross_at=bars[0]['bar_end'], near='NEAR', confirmation_only=False,
                                      reason='PASS' if i else 'UPPER_EMA')
    points = {signals.AT(r['bar_end']): point(r, false_break=not i) for i, r in enumerate(bars)}
    tape = SimpleNamespace(rows={'15m': bars})
    seen = list(signals.stream(tape, '15m', events, points, None, 'structure'))
    assert len(seen) == 1 and seen[0]['action'] == 'SKIP'

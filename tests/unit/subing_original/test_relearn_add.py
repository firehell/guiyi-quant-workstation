"""The staged continuation gate uses a local prefix and two verified OI snapshots."""
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import json
from types import SimpleNamespace as NS

import pytest

from scripts.research.subing_relearn_add import confirm, validate_oi

KEY = 'JM2609'
DAY = date(2026, 5, 12)


def setup_case(side='LONG'):
    night = datetime.fromisoformat('2026-05-11T21:15:00+08:00')
    morning = datetime.fromisoformat('2026-05-12T09:15:00+08:00')
    ends = [night + timedelta(minutes=15 * i) for i in range(4)]
    ends += [morning + timedelta(minutes=i) for i in (0, 15, 30, 45, 60, 90)]
    # The night-session wick is outside the first break's four-bar lookback.
    values = [(97, 110, 99, 98)] * 3 + [(97, 103, 99, 98)] * 4
    values += [(98, 107, 106, 100), (101, 105, 104, 101), (103, 113, 111, 102)]
    rows, minutes, packet = [], {}, {}
    for i, (at, (low, high, close, ema)) in enumerate(zip(ends, values, strict=True)):
        if side == 'SHORT':
            low, high, close, ema = 220 - high, 220 - low, 220 - close, 220 - ema
        rows.append(dict(bar_end=at.isoformat(), confirmed_at=(at + timedelta(microseconds=1)).isoformat(),
                         completed=True, phase='OWNED', trading_day=str(DAY), quality='VERIFIED', epoch=0,
                         source=f'physical-{i}', factor_ready=True, close=str(close), low=str(low),
                         high=str(high), ema=str(ema), dif='1' if side == 'LONG' else '-1', dea='0',
                         volume=str(100 + i)))
        # The one-minute volume falls while the fifteen-minute volume rises.
        native = packet[at] = NS(end=at, session=NS(day=DAY), volume=50 - i, open_interest=1000 + i)
        bar = NS(physical_contract=KEY, product='jm', trading_day=DAY, frequency='1m', close=D(close),
                 bar_end=at, confirmed_at=at, source_identity=f'raw-{i}', observation_eligible=True,
                 volume=D(native.volume), open_interest=D(native.open_interest))
        minutes[KEY, at] = NS(received_at=at, active_rank1=True, execution=NS(bar=bar))
    part = NS(product='jm', contract=KEY, data={'15m': rows}, ends={'15m': ends})
    first = NS(action='OPEN', side=side, contract=KEY, quantity=1, trading_day=DAY,
               fill_at=ends[7] + timedelta(minutes=2))
    specs = [(NS(contract=KEY), NS(minutes=packet), None)]
    inputs = specs, [], [dict(trading_day=str(DAY), contract=KEY)], minutes, {KEY: part}
    args = (part, minutes, KEY, '15m', first, ends[9], ends[7])
    return args, inputs, rows


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_first_break_at_signal_pullback_after_receipt_then_rebreak_across_recess(side):
    args, inputs, rows = setup_case(side)
    assert validate_oi(inputs) == dict(count=10, missing=0)
    result = confirm(*args)
    assert json.loads(json.dumps(result)) == result
    assert result['allow'] and result['reason'] == 'PASS'
    assert result['breakout']['prior_four'] == ('103' if side == 'LONG' else '117')
    assert result['breakout']['at'] == rows[7]['bar_end']
    assert result['pullback']['at'] == rows[8]['bar_end']
    assert result['rebreak']['prior_day_extreme'] == '110'
    assert result['rebreak']['previous_oi'] == '1008' and result['rebreak']['oi'] == '1009'
    assert result['rebreak']['previous_minute'] == 'raw-8'
    # Future corrupt bars are outside the decision prefix.
    args[0].ends['15m'].append(args[5] + timedelta(minutes=15))
    rows.append(dict(completed=False, high='999'))
    assert confirm(*args) == result


def test_break_after_signal_and_held_pullback_required():
    args, _, rows = setup_case()
    prior = args[0].ends['15m'][6]
    args[4].fill_at = prior + timedelta(minutes=2)
    result = confirm(*args[:-1], prior.isoformat())
    assert result['allow'] and result['breakout']['at'] == rows[7]['bar_end']
    args[4].fill_at = args[0].ends['15m'][8]
    assert confirm(*args)['reason'] == 'NO_HELD_PULLBACK'


@pytest.mark.parametrize(('idx', 'changes', 'reason'), [
    (7, dict(close='103'), 'NO_FIRST_BREAK'),
    (7, dict(ema='106'), 'BREAK_EMA_POSITION'),
    (8, dict(low='102'), 'NO_HELD_PULLBACK'),
    (8, dict(close='101'), 'NO_HELD_PULLBACK'),
    (8, dict(low='97'), 'ORIGIN_BROKEN'),
    (9, dict(low='97'), 'ORIGIN_BROKEN'),
    (8, dict(dif='0'), 'MACD_INTERRUPTED'),
    (9, dict(close='110'), 'NO_DAY_BREAK'),
    (9, dict(ema='111'), 'EMA_POSITION'),
    (9, dict(ema='101'), 'EMA_SLOPE'),
    (9, dict(volume='108'), 'VOLUME_NOT_UP'),
    (9, dict(completed=False), 'UNVERIFIED_DAY_PREFIX'),
    (8, dict(phase='LISTING_PREFIX'), 'UNVERIFIED_DAY_PREFIX'),
    (8, dict(confirmed_at='2026-05-12T10:45:00+08:00'), 'UNVERIFIED_DAY_PREFIX'),
    (9, dict(confirmed_at='2026-05-12T10:45:03+08:00'), 'UNVERIFIED_DAY_PREFIX'),
    (7, dict(trading_day='2026-05-11'), 'SIGNAL_NOT_SAME_DAY_OR_LATE'),
])
def test_disqualified_prefix(idx, changes, reason):
    args, _, rows = setup_case()
    rows[idx].update(changes)
    result = confirm(*args)
    assert result['allow'] is False and result['reason'] == reason


def test_four_bar_history_cannot_cross_days_and_breakout_cannot_predate_signal():
    args, _, rows = setup_case()
    for row in rows[:4]:
        row['trading_day'] = '2026-05-11'
    assert confirm(*args)['reason'] == 'NO_FIRST_BREAK'
    args, _, rows = setup_case()
    later = args[0].ends['15m'][8]
    args[4].fill_at = later + timedelta(minutes=2)
    assert confirm(*args[:-1], later)['reason'] == 'NO_FIRST_BREAK'


def test_mismatched_receipt_or_non_endpoint_is_not_a_valid_setup():
    args, _, _ = setup_case()
    assert confirm(*args[:5], args[5] + timedelta(minutes=1), args[6])['reason'] == 'UNVERIFIED_DAY_PREFIX'
    args[4].contract = 'JM2610'
    assert confirm(*args)['reason'] == 'FIRST_FILL'


@pytest.mark.parametrize('corrupt', ['absent', 'rank', 'physical_contract', 'trading_day', 'close', 'late'])
def test_oi_cannot_come_from_an_alternate_minute(corrupt):
    args, _, _ = setup_case()
    at = args[0].ends['15m'][8]
    minute = args[1][KEY, at]
    if corrupt == 'absent':
        del args[1][KEY, at]
    elif corrupt == 'rank':
        minute.active_rank1 = False
    elif corrupt == 'late':
        minute.received_at += timedelta(seconds=1)
    else:
        setattr(minute.execution.bar, corrupt, 'other')
    assert confirm(*args)['reason'] == 'UNVERIFIED_TERMINAL_MINUTE'


@pytest.mark.parametrize('oi', [None, 1008, 1007])
def test_missing_flat_or_decreasing_open_interest_never_allows_top_up(oi):
    args, inputs, _ = setup_case()
    inputs[0][0][1].minutes[args[5]].open_interest = oi
    args[1][KEY, args[5]].execution.bar.open_interest = D(oi) if oi is not None else None
    assert validate_oi(inputs)['missing'] == int(oi is None)
    assert confirm(*args)['reason'] == ('OI_MISSING' if oi is None else 'OI_NOT_UP')


@pytest.mark.parametrize('corrupt', ['open_interest', 'volume', 'missing'])
def test_verification_checks_all_physical_minutes_not_only_breakout_endpoints(corrupt):
    args, inputs, _ = setup_case()
    key = KEY, args[0].ends['15m'][0]
    if corrupt == 'missing':
        del args[1][key]
    else:
        setattr(args[1][key].execution.bar, corrupt, D(999))
    with pytest.raises(ValueError, match='RELEARN_NATIVE_'):
        validate_oi(inputs)

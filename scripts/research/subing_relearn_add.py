"""Offline continuation evidence, after the original staged risk and receipt gates.

The four-bar level, first breakout candle's far edge, same-day window and
strict volume increase are research proxies. Only completed local bars supply
period volume and price. Open interest is a stock at the last physical minute.
"""
from bisect import bisect_left
from datetime import date, datetime
from decimal import Decimal as D

from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY
from scripts.research.subing_direction import direction

VERSION = 'subing_relearn_add_v1'
AT = datetime.fromisoformat


def validate_oi(inputs):
    """Supplement minute_proof once per input, before any compacting of the tape."""
    specs, _, rank, minutes, _ = inputs
    packets = {cfg.contract: packet for cfg, packet, _ in specs}
    owners = {date.fromisoformat(r['trading_day']): r['contract'] for r in rank}
    active = missing = 0
    for (key, at), minute in minutes.items():
        bar = minute.execution.bar
        try:
            native = packets[key].minutes[at]
        except KeyError:
            raise ValueError('RELEARN_NATIVE_COVERAGE') from None
        owned = owners.get(native.session.day) == key
        if not (key == bar.physical_contract and at == native.end == bar.bar_end
                and bar.trading_day == native.session.day and minute.active_rank1 is owned
                and bar.volume == native.volume >= 0 and bar.open_interest == native.open_interest
                and (native.open_interest is None or native.open_interest >= 0)):
            raise ValueError('RELEARN_NATIVE_VOLUME_OI')
        active += int(owned)
        missing += int(bar.open_interest is None)
    expected = sum(owners.get(m.session.day) == key for key, p in packets.items() for m in p.minutes.values())
    if not active or active != expected:
        raise ValueError('RELEARN_NATIVE_COVERAGE')
    return dict(count=len(minutes), missing=missing)


def _prefix(part, frequency, at, day):
    """Use the authenticated session endpoints, including breaks and short bars."""
    ends = part.ends.get(frequency, ())
    i = bisect_left(ends, at)
    if i == len(ends) or ends[i] != at:
        return []
    rows = part.data[frequency]
    start = i + 1
    while start and rows[start - 1]['trading_day'] == day:
        start -= 1
    for j in range(start, i + 1):
        row, end = rows[j], ends[j]
        if not (row['completed'] is True and row['phase'] == 'OWNED' and row['quality'] == 'VERIFIED'
                and row['factor_ready'] and row['source'] and row['epoch'] == rows[i]['epoch']
                and AT(row['bar_end']) == end <= AT(row['confirmed_at']) <= end + INTRADAY_AVAILABILITY
                and (j == i or AT(row['confirmed_at']) < ends[j + 1])):
            return []
    return rows[start:i + 1]


def _terminal(minutes, part, row):
    at = AT(row['bar_end'])
    try:
        minute = minutes[part.contract, at]
    except KeyError:
        return None
    bar = minute.execution.bar
    if (minute.active_rank1 and bar.observation_eligible and bar.frequency == '1m' and bar.source_identity
            and (bar.product, bar.physical_contract) == (part.product, part.contract)
            and str(bar.trading_day) == row['trading_day'] and bar.close == D(row['close'])
            and bar.bar_end == bar.confirmed_at == minute.received_at == at):
        return bar
    return None


def _point(row):
    return dict(at=row['bar_end'], known_at=row['confirmed_at'], source=row['source'],
                close=str(row['close']), ema=str(row['ema']), dif=str(row['dif']), dea=str(row['dea']))


def confirm(part, minutes, key, frequency, first, at, signal_at):
    """Explain an eligible top-up candidate without creating an order or changing a position."""
    side, day = first.side, str(first.trading_day)
    signal = AT(signal_at) if isinstance(signal_at, str) else signal_at
    result = dict(version=VERSION, contract=key, frequency=frequency, trading_day=day, side=side,
                  signal_at=signal.isoformat(), fill_at=first.fill_at.isoformat(), at=at.isoformat(),
                  breakout=None, pullback=None, rebreak=None)

    def reject(reason):
        return dict(result, allow=False, reason=reason)

    if not (first.contract == key == part.contract and first.action == 'OPEN' and first.quantity > 0
            and side in ('LONG', 'SHORT') and frequency in ('15m', '30m', '60m')
            and signal < first.fill_at < at):
        return reject('FIRST_FILL')
    rows = _prefix(part, frequency, at, day)
    if not rows:
        return reject('UNVERIFIED_DAY_PREFIX')
    start = next((i for i, row in enumerate(rows) if AT(row['bar_end']) == signal), None)
    if start is None or AT(rows[start]['confirmed_at']) >= first.fill_at:
        return reject('SIGNAL_NOT_SAME_DAY_OR_LATE')
    sign = 1 if side == 'LONG' else -1
    near, far, extreme = ('high', 'low', max) if sign == 1 else ('low', 'high', min)

    # The opening signal itself can be the first break. An intervening bar
    # already finished before the fill cannot be used as a held setup.
    for i in range(max(start, 4), len(rows) - 2):
        row = rows[i]
        if i != start and AT(row['bar_end']) <= first.fill_at:
            continue
        level = extreme(D(r[near]) for r in rows[i - 4:i])
        if sign * (D(row['close']) - level) > 0:
            origin = D(row[far])
            result['breakout'] = dict(_point(row), prior_four=str(level), origin=str(origin))
            break
    else:
        return reject('NO_FIRST_BREAK')

    # Keep the first break fixed. A later setup cannot erase a spoiled one.
    if direction(side, row['close'], row['ema']) != 'ALIGNED':
        return reject('BREAK_EMA_POSITION')
    for j in range(i, len(rows)):
        row = rows[j]
        if sign * (D(str(row['dif'])) - D(str(row['dea']))) <= 0:
            return reject('MACD_INTERRUPTED')
        if j == i:
            continue
        if sign * (D(row[far]) - origin) < 0:
            return reject('ORIGIN_BROKEN')
        if (j < len(rows) - 1 and not result['pullback'] and first.fill_at < AT(row['bar_end'])
                and sign * (D(row[far]) - D(row['ema'])) <= 0
                and direction(side, row['close'], row['ema']) == 'ALIGNED'):
            result['pullback'] = dict(_point(row), touch=str(row[far]))
    if not result['pullback']:
        return reject('NO_HELD_PULLBACK')

    prev, cur = rows[-2:]
    level = extreme(D(r[near]) for r in rows[:-1])
    evidence = result['rebreak'] = dict(_point(cur), prior_day_extreme=str(level), previous_at=prev['bar_end'],
                                        previous_ema=str(prev['ema']), volume=str(cur['volume']),
                                        previous_volume=str(prev['volume']))
    if sign * (D(cur['close']) - level) <= 0:
        return reject('NO_DAY_BREAK')
    if direction(side, cur['close'], cur['ema']) != 'ALIGNED':
        return reject('EMA_POSITION')
    if direction(side, cur['ema'], prev['ema']) != 'ALIGNED':
        return reject('EMA_SLOPE')
    if not D(cur['volume']) > D(prev['volume']) >= 0:
        return reject('VOLUME_NOT_UP')
    old, new = _terminal(minutes, part, prev), _terminal(minutes, part, cur)
    if not old or not new:
        return reject('UNVERIFIED_TERMINAL_MINUTE')
    evidence.update(previous_minute=old.source_identity, minute=new.source_identity)
    if old.open_interest is None or new.open_interest is None:
        return reject('OI_MISSING')
    evidence.update(previous_oi=str(old.open_interest), oi=str(new.open_interest))
    if not new.open_interest > old.open_interest >= 0:
        return reject('OI_NOT_UP')
    return dict(result, allow=True, reason='PASS')

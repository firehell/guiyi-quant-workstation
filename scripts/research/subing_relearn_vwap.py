"""Turnover evidence for the course study. No trading decisions or account mutations."""
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Context, Decimal as D, localcontext
from hashlib import sha256

from app.backtest_center.codec import digest, encode
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY, intraday_endpoints
from app.backtest_center.plus_inputs import MINUTE
from scripts.research.subing_original_intraday29 import Turnover

VERSION = 'subing_relearn_native_vwap_and_volume_bounds_v2'
AT = datetime.fromisoformat


def _check(ok, reason):
    if not ok:
        raise ValueError('RELEARN_VWAP_' + reason)


def _at(value):
    stamp = AT(value)
    _check(stamp.utcoffset() is not None, 'CLOCK')
    return stamp


def _prefix(spec, windows, minutes, start, wanted):
    """Keep only requested snapshots. A later bad amount cannot invalidate an earlier one."""
    cfg, packet, costs = spec
    key, day = cfg.contract, windows[0].day
    multiplier = D(GUIDED_PRODUCTS[cfg.product].multiplier)
    identity = digest([packet.slice_hash, costs.rows_sha256, str(day)])
    _check(start == windows[0].start and key == costs.contract and packet.slice_hash
           and costs.rows_sha256 and all(a.end <= b.start for a, b in zip(windows, windows[1:])), 'SESSION')
    state, points, count = Turnover(), {}, 0
    low_sum = high_sum = volume = D(0)
    proof = sha256(encode([VERSION, key, str(day), str(multiplier)]).encode())
    stop = max(wanted)
    for window in windows:
        for end in window.minute_ends():
            at = end.astimezone(timezone.utc)
            native, mark = packet.minutes.get(at), minutes.get((key, at))
            _check(native and mark and native.end == at and native.session == window
                   and mark.active_rank1 is True and mark.received_at == at
                   and mark.facts_known_at == start < at, 'MINUTE')
            bar, facts = mark.execution.bar, mark.execution.facts
            _check(facts.physical_contract == key and facts.trading_day == day
                   and facts.source_id == identity and facts.multiplier == multiplier, 'TERMS')
            _check(bar.observation_eligible and bar.frequency == '1m' and bar.product == cfg.product
                   and bar.physical_contract == key and bar.trading_day == day
                   and bar.session_open_at == window.start and bar.session_close_at == windows[-1].end
                   and bar.bar_end == bar.confirmed_at == at
                   and bar.source_identity == packet.slice_hash + ':' + at.isoformat()
                   and (bar.open, bar.high, bar.low, bar.close, bar.volume) ==
                       (native.open, native.high, native.low, native.close, native.volume), 'JOIN')
            state, _ = state.observe(low=bar.low, high=bar.high, amount=native.turnover,
                                     volume=bar.volume, multiplier=multiplier)
            low_sum += bar.volume * bar.low
            high_sum += bar.volume * bar.high
            volume += bar.volume
            count += 1
            proof.update(encode([at.isoformat(), str(bar.low), str(bar.high), str(bar.close),
                                 str(bar.volume), str(native.turnover)]).encode())
            if at in wanted:
                points[at] = (bar, state, count, proof.hexdigest(), low_sum, high_sum, volume)
            if at == stop:
                _check(points.keys() == wanted, 'COVERAGE')
                return points
    raise ValueError('RELEARN_VWAP_COVERAGE')


def envelope(price, sign, low, high, volume):
    """Prove a side using only the interval containing all feasible executions. No amount estimate."""
    _check(sign in (-1, 1) and price > 0 and high >= low >= 0 and volume >= 0, 'INTERVAL')
    if not volume:
        return dict(same_side=None, extended=None, stable=None, lower=None, upper=None)
    _check(low > 0, 'LOWER_BOUND')
    value = sign * price * volume
    lower, upper = (low, high) if sign == 1 else (-high, -low)
    side = True if value > upper else False if value <= lower else None
    scale = D(1) + sign * D('.01')
    extended = True if value >= upper * scale else False if value < lower * scale else None
    return dict(same_side=side, extended=extended, lower=str(low / volume), upper=str(high / volume),
                stable=D('.99') * high < price * volume < D('1.01') * low)


def _point(snapshot, sign):
    bar, state, count, proof, low, high, volume = snapshot
    line = state.verified_average
    valid = line is not None
    reason = 'VERIFIED' if valid else 'TURNOVER_GAP' if state.excluded_minutes else 'NO_VOLUME'
    # Compare before division. A price exactly on the line is neutral.
    gap = bar.close * state.accepted_weight - state.total
    return dict(at=bar.bar_end.isoformat(), known_at=bar.confirmed_at.isoformat(), minute_source=bar.source_identity,
                available=valid, reason=reason, close=str(bar.close), vwap=str(line) if valid else None,
                deviation=str(gap / state.total) if valid else None, same_side=sign * gap > 0 if valid else None,
                turnover=str(state.total) if valid else None, weight=str(state.accepted_weight) if valid else None,
                bounds=envelope(bar.close, sign, low, high, volume),
                excluded_minutes=state.excluded_minutes, minutes=count, prefix_sha256=proof)


def _signal(part, event, at, previous, points):
    freq = event['frequency']
    rows, ends = part.data[freq], part.ends[freq]
    i = bisect_left(ends, at)
    _check(i < len(ends) and ends[i] == at and rows[i]['source'] == event['source']
           and D(rows[i]['close']) == D(event['facts']['close']), 'SIGNAL')
    sign = 1 if event['side'] == 'LONG' else -1

    def joined(k, stamp):
        _check(k >= 0 and ends[k] == stamp, 'PREVIOUS')
        row = rows[k]
        known = _at(row['confirmed_at'])
        evidence = _point(points[stamp], sign)
        _check(_at(row['bar_end']) == stamp <= known <= stamp + INTRADAY_AVAILABILITY
               and (stamp == at or known < at) and row['source'] and row['phase'] == 'OWNED'
               and row['completed'] is True and row['quality'] == 'VERIFIED'
               and row['trading_day'] == event['trading_day'] and D(row['close']) == D(evidence['close']), 'BAR')
        return dict(evidence, known_at=known.isoformat(), source=row['source'])

    current = joined(i, at)
    prior = joined(i - 1, previous) if previous else None
    cross = None
    if current['available'] and prior and prior['available']:
        cross = current['same_side'] and not prior['same_side']
    return dict(current, previous=prior, cross=cross)


def _opening(points, cutoff, sign):
    """Opening slope is the last completed minute's change, minute 14 to minute 15."""
    end, before = _point(points[cutoff], sign), _point(points[cutoff - MINUTE], sign)
    delta = None
    if end['available'] and before['available']:
        delta = D(end['vwap']) - D(before['vwap'])
    bar = points[cutoff][0]
    low, high, qty = points[cutoff - MINUTE][-3:]
    # An extra minute raises the average iff that minute's own mean exceeds the old mean.
    slope = None
    if qty:
        start, stop = (bar.low * qty - high, bar.high * qty - low)
        if sign < 0:
            start, stop = -stop, -start
        slope = False if not bar.volume or stop <= 0 else True if start > 0 else None
    end['bounds']['slope'] = slope
    return dict(end, previous_at=before['at'], previous_vwap=before['vwap'],
                vwap_change=str(delta) if delta is not None else None,
                vwap_aligned=sign * delta > 0 if delta is not None else None)


def observe(inputs, events):
    """Return JSON-safe rows in event order, for the verified course inputs.

    Deviation is (close - VWAP) / VWAP, signed and unscaled. Cross requires the
    previous same-day close on or beyond the other side of its own line. Missing
    evidence is None, distinct from False. Identity or minute coverage drift fails.
    """
    specs, _, rank, minutes, physical = inputs
    legs = {cfg.contract: (cfg, packet, costs) for cfg, packet, costs in specs}
    owners = {r['trading_day']: r for r in rank}
    _check(len(owners) == len(rank) and len(legs) == len(specs), 'SCOPE')
    sessions, groups = defaultdict(list), defaultdict(list)
    for key, (_, packet, _) in legs.items():
        for window in packet.sessions:
            sessions[key, window.day].append(window)
    for i, event in enumerate(events):
        key, day = event['contract'], event['trading_day']
        _check(event['side'] in ('LONG', 'SHORT') and event['frequency'] in ('5m', '15m', '30m', '60m')
               and key in legs and key in physical and day in owners and owners[day]['contract'] == key
               and physical[key].contract == key and physical[key].product == legs[key][0].product, 'EVENT')
        groups[key, date.fromisoformat(day)].append((i, event))
    result = [None] * len(events)
    with localcontext(Context(prec=38)):
        for (key, day), rows in groups.items():
            start = _at(owners[str(day)]['first_session_open'])
            windows = sessions[key, day]
            cutoff = start + 15 * MINUTE
            _check(windows and windows[0].end >= cutoff, 'OPENING_SESSION')
            ends = {f: sorted(intraday_endpoints(tuple(windows), f)) for f in {e['frequency'] for _, e in rows}}
            wanted, stamps = set(), []
            for i, event in rows:
                at = _at(event['at'])
                period = ends[event['frequency']]
                j = bisect_left(period, at)
                _check(j < len(period) and period[j] == at, 'ENDPOINT')
                wanted.add(at)
                if j:
                    wanted.add(period[j - 1])
                if at >= cutoff:
                    wanted.update((cutoff - MINUTE, cutoff))
                stamps.append((i, event, at, period[j - 1] if j else None))
            points = _prefix(legs[key], windows, minutes, start, wanted)
            for i, event, at, previous in stamps:
                point = _signal(physical[key], event, at, previous, points)
                opening = _opening(points, cutoff, 1 if event['side'] == 'LONG' else -1) if at >= cutoff else None
                result[i] = dict(point, contract=key, trading_day=str(day), frequency=event['frequency'],
                                 side=event['side'], opening=opening,
                                 multiplier=str(minutes[key, at].execution.facts.multiplier))
    return result

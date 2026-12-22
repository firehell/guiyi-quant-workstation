"""Strictly earlier physical five-minute SMA21 evidence for 15m signals. No orders."""
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Context, localcontext
from types import SimpleNamespace

from app.backtest_center.codec import digest
from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY, intraday_endpoints
from app.backtest_center.plus_inputs import Session
from guiyi_quant.subing_original.exits import ExitObservation
from guiyi_quant.subing_original_protection16 import Sma21Window, sma21_pair
from scripts.research.subing_direction import direction

AT = datetime.fromisoformat
VERSION = 'subing_relearn_prior_5m_sma21_v1'


def _buckets(windows):
    """Keep each session's actual short tail. Gaps between sessions are not missing minutes."""
    for session in windows:
        start = session.start
        for end in sorted(intraday_endpoints((session,), '5m')):
            yield end, session, start
            start = end


def _close(cfg, packet, marks, bucket):
    """A missing interior minute invalidates the bucket even though only its last price is used."""
    end, session, start = bucket
    key = cfg.contract
    for t in Session(session.day, start, end).minute_ends():
        at = t.astimezone(timezone.utc)
        native = packet.minutes.get(at)
        try:
            mark = marks[key, at]
        except KeyError:
            return None
        if not (native and native.session == session and native.end == at and mark.active_rank1
                and mark.received_at == at and packet.slice_hash):
            return None
        bar = mark.execution.bar
        if not (bar.observation_eligible and bar.frequency == '1m' and bar.product == cfg.product
                and bar.physical_contract == key and bar.trading_day == session.day
                and bar.session_open_at == session.start and bar.bar_end == bar.confirmed_at == at
                and bar.source_identity == packet.slice_hash + ':' + at.isoformat()
                and bar.close == native.close and bar.close.is_finite() and bar.close > 0):
            return None
    return bar.close, bar.source_identity


def _review(cfg, packet, marks, cache, buckets, side, at):
    point = dict(contract=cfg.contract, frequency='5m', side=side, signal_at=at.isoformat(),
                 available=False, aligned=None, source=None, end=None, known_at=None, bars=len(buckets))
    if len(buckets) < 22:
        return dict(point, reason='WARMUP')
    prices, proof = [], []
    for bucket in buckets:
        end = bucket[0]
        if end not in cache:
            cache[end] = _close(cfg, packet, marks, bucket)
        if cache[end] is None:
            return dict(point, reason='MINUTE_UNVERIFIED', failed_end=end.isoformat())
        close, identity = cache[end]
        prices.append((end, close))
        proof.append((end.isoformat(), str(close), identity))
    source = digest([VERSION, cfg.contract, proof])
    end, close = prices[-1]
    known = end + INTRADAY_AVAILABILITY
    window = Sma21Window(cfg.contract, '5m', source, known, tuple(prices))
    # The shared pair helper consumes only frame.bar. No holding state or exit is inferred.
    bar = ExitObservation(cfg.product, cfg.contract, '5m', end, known, close, prices[-2][0], None)
    with localcontext(Context(prec=50)):
        previous, current = sma21_pair(window, SimpleNamespace(bar=bar))
    same = direction(side, close, current) == 'ALIGNED'
    slope = direction(side, current, previous) == 'ALIGNED'
    point.update(available=True, reason='VERIFIED', aligned=same and slope, source=source,
                 start=prices[0][0].isoformat(), end=end.isoformat(), known_at=known.isoformat(),
                 close=str(close), sma21=str(current), previous_sma21=str(previous),
                 previous_end=prices[-2][0].isoformat(), same_side=same, slope_aligned=slope)
    return point


def observe(inputs, events):
    """One result per supplied event, None outside 15m. Prefix marks may cover a single leg."""
    specs, _, rank, marks, _ = inputs
    legs = {cfg.contract: (cfg, packet) for cfg, packet, _ in specs}
    owners = {r['trading_day']: r['contract'] for r in rank}
    if len(legs) != len(specs) or len(owners) != len(rank) or list(owners) != sorted(owners):
        raise ValueError('RELEARN_FAST_SCOPE')
    result = [None] * len(events)
    wanted, through = defaultdict(list), {}
    for i, event in enumerate(events):
        if event['frequency'] != '15m':
            continue
        key, day, at = event['contract'], event['trading_day'], AT(event['at'])
        if not (key in legs and owners.get(day) == key and event['side'] in ('LONG', 'SHORT')
                and at.utcoffset() is not None):
            raise ValueError('RELEARN_FAST_EVENT')
        wanted[key, day].append((i, event['side'], at))
        through[key] = max(day, through.get(key, day))
    sessions = defaultdict(list)
    for key in through:
        for window in legs[key][1].sessions:
            sessions[key, window.day].append(window)

    previous, carry, cache = None, [], {}
    for r in rank:
        key, day = r['contract'], r['trading_day']
        if previous != key:
            previous, carry, cache = key, [], {}
        if key not in through or day > through[key]:
            continue
        windows = tuple(sessions[key, date.fromisoformat(day)])
        if not windows or windows[0].start != AT(r['first_session_open']):
            raise ValueError('RELEARN_FAST_SESSION')
        valid = intraday_endpoints(windows, '15m')
        buckets = carry + list(_buckets(windows))
        ends = [b[0] for b in buckets]
        if any(a >= b for a, b in zip(ends, ends[1:])):
            raise ValueError('RELEARN_FAST_SESSION_ORDER')
        for i, side, at in wanted[key, day]:
            if at not in valid:
                raise ValueError('RELEARN_FAST_ENDPOINT')
            stop = bisect_left(ends, at - INTRADAY_AVAILABILITY)
            result[i] = _review(*legs[key], marks, cache, buckets[max(0, stop-22):stop], side, at)
        carry = buckets[-22:]
    return result

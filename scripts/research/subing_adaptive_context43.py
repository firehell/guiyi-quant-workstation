"""Prequential trade economics and completed-line environment for the three development accounts."""
from bisect import bisect_left
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import sys

from guiyi_quant.indicators.atr import atr_series
from guiyi_quant.indicators.ema import ema_series
from scripts.research import subing_adaptive_evaluation as evaluation
from scripts.research import subing_adaptive_window40 as window

PLAN = '6e16a09d386d4aa19915f68235e72cbe6babca4bfc84e68d88f7db0b2ec393ac'
DAILY = '5d4b46738f44ea676e4eca7dc6d4f58652bbc29d0cdef4b1ee65a62e4f6b36f6'
DT = datetime.fromisoformat


def inputs():
    if sha256((window.ROOT / 'docs/research/subing-adaptive-context43.md').read_bytes()).hexdigest() != PLAN:
        raise ValueError('CONTEXT43_PLAN')
    window.check_plan()
    frozen = window.load('inputs', evaluation.PHYSICAL)
    if frozen['physical']['1d'] != DAILY or frozen['status'] != 'COMPLETE':
        raise ValueError('CONTEXT43_PHYSICAL')
    return frozen


def capture():
    frozen = inputs()
    blind = window.training.blind
    with blind.readonly_source(blind.ARCHIVE) as source:
        end = DT(frozen['proofs'][-1]['sessions'][-1]['end'])
        bars = window.bars.history(source.market, window.BarFrequency('1d'), source.fact.listed_date,
                                   window.END, end)
        records = [b.as_record() for b in bars]
        if window.payload_hash(records) != DAILY:
            raise ValueError('CONTEXT43_DAILY_DRIFT')
        return window.store(records, 'context43_daily')


if __name__ == '__main__' and sys.argv[1:] == ['capture']:
    print(capture())
    sys.exit(0)


def _clock(rows):
    ends = tuple(DT(r['bar_end']) for r in rows)
    if not ends or any(x.utcoffset() is None for x in ends) or any(x >= y for x, y in zip(ends, ends[1:])):
        raise ValueError('CONTEXT43_CLOCK')
    return ends


def daily_context(rows):
    ends = _clock(rows)
    close = [float(r['close']) for r in rows]
    ema = ema_series(close, 21).points
    atr = atr_series([float(r['high']) for r in rows], [float(r['low']) for r in rows], close, 14,
                     smoothing_policy='wilder_sma_seed', round_digits=12).points
    values, results = [], []
    for i, row in enumerate(rows):
        price = D(row['close'])
        if price <= 0:
            raise ValueError('CONTEXT43_CLOSE')
        trend = 'UNKNOWN'
        if i and ema[i-1].value is not None and ema[i].value is not None:
            current, prior = D(str(ema[i].value)), D(str(ema[i-1].value))
            trend = 'UP' if price > current > prior else 'DOWN' if price < current < prior else 'NEUTRAL'
        v = D(str(atr[i].value)) / price if atr[i].value is not None else None
        previous = values[-252:]
        eligible = v is not None and len(previous) == 252
        rank = sum(x <= v for x in previous) if eligible else None
        band = ('UNKNOWN' if rank is None else 'LOW' if rank <= 84 else 'HIGH' if rank > 168 else 'MIDDLE')
        results.append(dict(bar_end=ends[i], trend=trend, ema=ema[i].value, normalized_atr=v, prior_count=len(previous),
                            rank=rank, volatility=band, gap=None if eligible else 'ATR_WARMUP' if v is None else 'SHORT_252'))
        if v is not None:
            values.append(v)
    return results


def structure(bars):
    if len(bars) != 21:
        raise ValueError('CONTEXT43_PATH_LENGTH')
    closes = [D(r['close']) for r in bars]
    path = sum(abs(y-x) for x, y in zip(closes, closes[1:]))
    displacement = abs(closes[-1]-closes[0])
    context = ('FLAT' if not path else 'CHOP' if displacement*3 <= path else
               'DIRECTIONAL' if displacement*3 >= 2*path else 'TRANSITION')
    high = max(D(r['high']) for r in bars[:-1])
    low = min(D(r['low']) for r in bars[:-1])
    breakout = 'UP' if closes[-1] > high else 'DOWN' if closes[-1] < low else 'INSIDE'
    return dict(efficiency=displacement/path if path else None, path=context, breakout=breakout,
                prior_high=high, prior_low=low)


class Environment:
    def __init__(self, frames, daily):
        self.frames = frames
        self.daily = daily_context(daily)
        self.ends = {freq: _clock(frames[freq]) for freq in window.training.FREQS}
        self.ends['1d'] = _clock(daily)

    def label(self, at):
        indexes = {k: bisect_left(rows, at) for k, rows in self.ends.items()}
        pos = indexes['15m']
        if (pos < 20 or pos >= len(self.ends['15m']) or self.ends['15m'][pos] != at
                or min(indexes['30m'], indexes['60m']) < 2 or indexes['1d'] < 1):
            raise ValueError('CONTEXT43_PREFIX')
        slope = {}
        for freq in ('30m', '60m'):
            j = indexes[freq]
            before, now = self.frames[freq][j-2:j]
            change = D(str(now['ema'])) - D(str(before['ema']))
            slope[freq] = dict(at=self.ends[freq][j-1], delta=change)
        product = slope['30m']['delta'] * slope['60m']['delta']
        return dict(at=at, day=self.frames['15m'][pos]['trading_day'], daily=self.daily[indexes['1d']-1],
                    **structure(self.frames['15m'][pos-20:pos+1]), slopes=slope,
                    alignment='ALIGNED' if product > 0 else 'CONFLICT' if product < 0 else 'LEVEL')


def expectation(samples, before):
    """Use only completely closed rounds known strictly before the new signal."""
    history = [r for r in samples if r['closed_at'] < before]
    n = len(history)
    if not n:
        return dict(n=0, expected_net=None, usable=False)
    positive = [r['spread'] for r in history if r['spread'] > 0]
    negative = [-r['spread'] for r in history if r['spread'] < 0]
    costs = sum(r['fee']+r['slippage'] for r in history)
    gross = sum(positive) - sum(negative)
    net = sum(r['net'] for r in history)
    if net != gross - costs:
        raise ValueError('CONTEXT43_COST_BRIDGE')
    return dict(n=n, last_close=max(r['closed_at'] for r in history), positive=len(positive),
                zero=n-len(positive)-len(negative), negative=len(negative), spread_win_rate=D(len(positive))/n,
                mean_gain=sum(positive)/len(positive) if positive else None,
                mean_loss=sum(negative)/len(negative) if negative else None,
                net_win_rate=D(sum(r['net'] > 0 for r in history))/n, expected_spread=gross/n,
                average_cost=costs/n, expected_net=net/n, usable=n >= 30)


def _accounts():
    for batch in (36, 37):
        bundle = evaluation.review.checked(38, 'joint', evaluation.ARCHIVES[batch][2])
        yield batch, bundle['accounts']['timed'], bundle['audits']['timed']
    third = evaluation.third_window()
    yield 40, third['run'], third['proof']


def _verify_frames(frames, environment):
    # Older exports used UTC and a longer unready prefix. Compare the actual observations.
    prior = window.followup._load()['frames']
    for freq in prior:
        if [row for row in frames[freq] if row['trading_day'] <= '2026-03-16'] != prior[freq]:
            raise ValueError('CONTEXT43_SECOND_DRIFT')
    old = window.training.load_inputs()[1]
    for freq in window.training.FREQS:
        def overlap(rows):
            return {DT(r['bar_end']): tuple(r[k] for k in ('trading_day','high','low','close','ema','dif','dea'))
                    for r in rows if '2025-12-01' <= r['trading_day'] <= '2026-02-05'}
        if not overlap(old[freq]) or overlap(old[freq]) != overlap(frames[freq]):
            raise ValueError('CONTEXT43_FIRST_DRIFT')
    if [(x['bar_end'], x['ema']) for x in environment.daily[-len(frames['1d']):]] != [
            (DT(r['bar_end']), r['ema']) for r in frames['1d']]:
        raise ValueError('CONTEXT43_DAILY_EMA')


def _economics(run, metrics, tick_cost):
    fills = {fill['fill_id']: fill for fill in run['fills']}
    rounds = {}
    for row in run['rounds']:
        legs = [fills[k] for k in row['fill_ids']]
        slip = tick_cost * sum(x['quantity'] for x in legs)
        if (row['contract'] != window.CONTRACT or row['round_id'] in rounds
                or row['round_id'] != legs[0]['decision_id'] or legs[0]['action'] != 'OPEN'):
            raise ValueError('CONTEXT43_ROUND')
        gross, fee = D(row['gross']), D(row['fees'])
        rounds[row['round_id']] = dict(closed_at=DT(row['closed_at']), opened_at=DT(legs[0]['fill_at']),
                                      side=row['side'], spread=gross+slip, net=gross-fee, fee=fee, slippage=slip)
    if (sum(x['slippage'] for x in rounds.values()) != metrics['slippage_in_price']
            or sum(x['net'] for x in rounds.values()) != metrics['net'] or metrics['terminal_quantity']):
        raise ValueError('CONTEXT43_PATH_COST')
    return rounds


def report():
    frozen = inputs()
    frames = frozen['frames']
    daily = window.load('context43_daily', DAILY)
    env = Environment(frames, daily)
    _verify_frames(frames, env)
    plus = window.load('plus', evaluation.PLUS)
    tick_cost = D(str(plus['tick'])) * D(str(plus['multiplier']))
    windows, history = {}, []
    previous = None
    for batch, run, proof in _accounts():
        metrics = evaluation.evaluate(run, proof)
        outcomes = _economics(run, metrics, tick_cost)
        rows = []
        for candidate in run['candidates']:
            at = DT(candidate['at'])
            if (previous and at <= previous) or not at < DT(candidate['confirmed_at']):
                raise ValueError('CONTEXT43_ORDER')
            previous = at
            context = env.label(at)
            if context['day'] != candidate['trading_day']:
                raise ValueError('CONTEXT43_DAY')
            tag = {'SHORT': ':SIGNAL:', 'LONG': ':GIVEN:'}[candidate['side']]
            identity = run['run_id'] + tag + candidate['at']
            prior_estimate = expectation(history, at)
            result = outcomes.pop(identity, None)
            if result:
                if (not DT(candidate['confirmed_at']) < result['opened_at'] <= result['closed_at']
                        or candidate['side'] != result['side']):
                    raise ValueError('CONTEXT43_LOOKAHEAD')
                history.append(result)
            rows.append(dict(**context, side=candidate['side'], prior=prior_estimate,
                             action=candidate['action'], signal_id=identity, realized_later=result))
        if outcomes or not rows:
            raise ValueError('CONTEXT43_UNBOUND')
        groups = {}
        for field in ('trend','volatility','path','alignment','breakout'):
            def label(row):
                return row['daily'][field] if field in ('trend','volatility') else row[field]
            groups[field] = dict(crosses=dict(Counter(map(label, rows))),
                                 closed=dict(Counter(label(r) for r in rows if r['realized_later'])))
        windows[str(batch)] = dict(groups=groups, rows=rows, account=metrics['account_sha256'])
    return window._wire(dict(protocol=PLAN, daily=DAILY, inputs=evaluation.PHYSICAL, windows=windows,
                             descriptive_only=True, independent_score=None))


if __name__ == '__main__':
    result = report()
    print(window.store(result, 'context43'))
    for batch, data in result['windows'].items():
        print(batch, data['groups'])

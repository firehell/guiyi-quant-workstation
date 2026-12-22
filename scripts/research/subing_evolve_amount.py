"""Development-only sensitivity to a one-tick bound on cumulative VWAP error.

No price or turnover is repaired. The original strict observation and the
OHLCV-only bounds remain available separately from this conditional interval.
"""
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, timezone
from decimal import Context, Decimal as D, localcontext

from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_products import GUIDED_PRODUCTS
from scripts.research import subing_relearn_joint as joint, subing_relearn_vwap as vwap
from scripts.research.subing_course_market import check

VERSION = 'subing_assumed_cumulative_vwap_one_tick_v1'
AT = vwap.AT


@dataclass(frozen=True, slots=True)
class Interval:
    """Keep amounts in CNY and weight in volume times multiplier to avoid rounding the test."""
    weight: D = D(0)
    reported: D = D(0)
    lower: D = D(0)
    upper: D = D(0)
    failure: str | None = None
    first_bad_at: str | None = None

    def advance(self, bar, amount, multiplier, tick):
        if self.failure:
            return self
        qty = bar.volume * multiplier
        check(qty >= 0 and multiplier > 0 and tick > 0 and 0 < bar.low <= bar.high, 'AMOUNT_TERMS')
        if (type(amount) is not D or not amount.is_finite() or amount < 0
                or (amount == 0) != (qty == 0)):
            return Interval(failure='UNUSABLE_AMOUNT', first_bad_at=bar.bar_end.isoformat())
        weight, total = self.weight + qty, self.reported + amount
        lower = max(self.lower + bar.low * qty, total - tick * weight)
        upper = min(self.upper + bar.high * qty, total + tick * weight)
        if lower > upper:
            return Interval(failure='EMPTY_INTERSECTION', first_bad_at=bar.bar_end.isoformat())
        return Interval(weight, total, lower, upper)

    def record(self, tick):
        valid = not self.failure and self.weight > 0
        reason = self.failure or ('ASSUMED_ONE_TICK' if valid else 'NO_VOLUME')
        fields = asdict(self)
        for key in ('weight', 'reported', 'lower', 'upper'):
            fields[key] = None if self.failure else str(fields[key])
        return dict(version=VERSION, tick=str(tick), reason=reason, available=valid, **fields)


def _prefixes(inputs, lines):
    """vwap.observe has verified the complete physical join up to each requested endpoint."""
    specs, _, _, marks, _ = inputs
    wanted, snapshots = defaultdict(set), {}
    for line in lines:
        stamps = wanted[line['contract'], date.fromisoformat(line['trading_day'])]
        stamps.add(AT(line['at']))
        if line['previous']:
            stamps.add(AT(line['previous']['at']))
        if line['opening']:
            stamps.update((AT(line['opening']['at']), AT(line['opening']['previous_at'])))
    for cfg, packet, _ in specs:
        key = cfg.contract
        windows = defaultdict(list)
        for session in packet.sessions:
            windows[session.day].append(session)
        for day, group in windows.items():
            stamps = wanted.pop((key, day), None)
            if not stamps:
                continue
            tick, state = execution_tick(cfg.product, day), Interval()
            for end in (t for session in group for t in session.minute_ends()):
                at = end.astimezone(timezone.utc)
                mark = marks[key, at].execution
                check(mark.facts.tick_size == tick, 'AMOUNT_TICK')
                state = state.advance(mark.bar, packet.minutes[at].turnover, mark.facts.multiplier, tick)
                if at in stamps:
                    snapshots[key, at] = state.record(tick)
                    stamps.remove(at)
                    if not stamps:
                        break
            check(not stamps, 'AMOUNT_END')
    check(not wanted, 'AMOUNT_DAY')
    return snapshots


def _slope(prev, low, high, volume, sign):
    """Require the entire last-minute range to clear the preceding conditional mean."""
    if not prev['available']:
        return None
    qty = D(prev['weight'])
    start, stop = D(low) * qty - D(prev['upper']), D(high) * qty - D(prev['lower'])
    if sign < 0:
        start, stop = -stop, -start
    return False if not D(volume) or stop <= 0 else True if start > 0 else None


def _bounds(point, sign):
    row = point['amount']
    if row['available']:
        bounds = vwap.envelope(D(point['close']), sign, D(row['lower']), D(row['upper']), D(row['weight']))
    else:
        bounds = vwap.envelope(D(point['close']), sign, D(0), D(0), D(0))
    if 'slope_basis' in point:
        bounds['slope'] = _slope(**point['slope_basis'], sign=sign) if row['available'] else None
    return bounds


def _decision(source, proof, votes):
    check((source['reason'] == 'PASS') == (source['action'] == 'OPEN'), 'AMOUNT_PARENT')
    why, light = joint.bounded_admission(source, proof, votes, 'bounds')
    action = 'OPEN' if why == 'PASS' else 'SKIP' if source['reason'] == 'PASS' else source['action']
    return dict(reason=why, light=light, action=action)


def derive(inputs, price_events):
    """Use only already completed prefixes. Neither the base signals nor the inputs are modified."""
    lines = vwap.observe(inputs, price_events)
    shorts = joint.fast.observe(inputs, price_events)
    result, attempted = [], set()
    with localcontext(Context(prec=38)):
        records = _prefixes(inputs, lines)
        for event, line, short in zip(price_events, lines, shorts, strict=True):
            key = event['contract']
            cross = key, event['frequency'], event['cross_at']
            if cross in attempted:
                continue
            line['product'] = inputs[-1][key].product
            sign = 1 if event['side'] == 'LONG' else -1
            for point in (line, line['previous'], line['opening']):
                if point is None:
                    continue
                at = AT(point['at'])
                point['amount'] = records[key, at]
                point['ohlcv'] = point['bounds']
                if point is line['opening']:
                    bar = inputs[3][key, at].execution.bar
                    point['slope_basis'] = dict(prev=records[key, AT(point['previous_at'])],
                                                low=str(bar.low), high=str(bar.high), volume=str(bar.volume))
                point['bounds'] = _bounds(point, sign)
            proof = joint.conservative(line)
            votes = dict(event['facts']['supports'], midpoint=joint.crossed(inputs[-1][key], event),
                         vwap=proof['cross'])
            source = dict(reason=event['reason'], action=event['action'])
            decision = _decision(source, proof, votes)
            if decision['action'] == 'OPEN':
                attempted.add(cross)
            result.append(dict(event, line=line, bound=proof, votes=votes, short=short, price_gate=source,
                               **decision))
    return result


def _verify_record(row, tick, at):
    if row['failure']:
        state = Interval(failure=row['failure'], first_bad_at=row['first_bad_at'])
        check(row == state.record(tick) and state.failure in ('UNUSABLE_AMOUNT', 'EMPTY_INTERSECTION')
              and AT(state.first_bad_at) <= at, 'AMOUNT_FAILURE')
        return
    state = Interval(*(D(row[k]) for k in ('weight', 'reported', 'lower', 'upper')),
                     row['failure'], row['first_bad_at'])
    check(row == state.record(tick) and state.weight >= 0 and state.reported >= 0
          and 0 <= state.lower <= state.upper, 'AMOUNT_RECORD')
    if state.weight:
        check(not state.first_bad_at and state.lower > 0 and state.reported > 0
              and state.reported - tick * state.weight <= state.lower <= state.upper
              <= state.reported + tick * state.weight, 'AMOUNT_INTERSECTION')
    else:
        check(state == Interval(), 'AMOUNT_EMPTY')


def verify(event):
    """Recheck the recorded interval, order gate and opening condition without pricing a trade."""
    line = event['line']
    tick = execution_tick(line['product'], date.fromisoformat(line['trading_day']))
    check(event['side'] in ('LONG', 'SHORT') and all(line[k] == event[k] for k in (
        'contract', 'frequency', 'side', 'trading_day', 'source')) and AT(line['at']) == AT(event['at'])
        and line['contract'][:-4].lower() == line['product']
        and D(line['multiplier']) == D(GUIDED_PRODUCTS[line['product']].multiplier)
        and D(line['close']) == D(event['facts']['close']), 'AMOUNT_SIGNAL')
    sign = 1 if event['side'] == 'LONG' else -1
    with localcontext(Context(prec=38)):
        for point in (line, line['previous'], line['opening']):
            if point is None:
                continue
            at = AT(point['at'])
            check(at <= AT(event['at']) and at <= AT(point['known_at']) <= AT(line['known_at']) and
                  (point is not line['previous'] or AT(point['known_at']) < AT(event['at'])), 'AMOUNT_TIME')
            _verify_record(point['amount'], tick, at)
            if point['available']:
                check(not point['excluded_minutes'] and point['amount']['available']
                      and D(point['weight']) == D(point['amount']['weight'])
                      and D(point['turnover']) == D(point['amount']['reported']), 'AMOUNT_EXACT')
            if point is line['opening']:
                check(point['minutes'] == 15 and AT(point['previous_at']) + vwap.MINUTE == at, 'AMOUNT_OPEN')
                _verify_record(point['slope_basis']['prev'], tick, AT(point['previous_at']))
            expected = _bounds(point, sign)
            check(point['bounds'] == expected, 'AMOUNT_BOUND')
            if point['amount']['available']:
                check(D(point['ohlcv']['lower']) <= D(expected['lower']) <= D(expected['upper'])
                      <= D(point['ohlcv']['upper']), 'AMOUNT_SUBSET')
    proof = joint.conservative(line)
    expected = _decision(event['price_gate'], proof, event['votes'])
    check(proof == event['bound'] and proof['cross'] is event['votes']['vwap']
          and all(event[k] == v for k, v in expected.items()), 'AMOUNT_GATE')

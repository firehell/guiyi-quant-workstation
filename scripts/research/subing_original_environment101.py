"""Bind Original environment facts to adjacent authorized exchange endpoints."""

from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import asdict
from datetime import date
from decimal import Decimal as D
from hashlib import sha256
from itertools import pairwise
from types import MappingProxyType

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_original_forward93 as forward
from scripts.research import subing_original_periods90 as periods


ROOT, AT, DAY, TICK = forward.ROOT, forward._at, periods.DAY, forward.TICK
PLAN = '8b375cb78410e691be795097fb2c96eaa987666e3dca20bb3a28a62cce113852'
POLICY = 'subing_original101_adjacent_environment_v1'
OUTPUT = ROOT/'output/subing-original-101/environment'
FREQUENCIES = tuple(periods.COUNTS)
REQUIRED = {('15m','LONG'): ('30m','60m'), ('15m','SHORT'): ('30m',),
            ('30m','SHORT'): ('60m',), ('60m','SHORT'): ('1d',)}
PIN90 = '33ffb89a4382cff8466712a40c427d4a08ada333c9c457949ed9fa0b375e61b4'


def require(ok, reason):
    if not ok:
        raise ValueError('ENVIRONMENT101_'+reason)


def protocol():
    raw = (ROOT/'docs/research/subing-original-environment101.md').read_bytes()
    require(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest() == PLAN,'PLAN')


class EnvironmentCalendar:
    """The caller supplies a contiguous, authoritative sequence of JM trading days.

    Session hours are product facts. Rows and indicators are always of the target contract.
    A first supplied day has no authenticated predecessor in this calendar.
    """

    def __init__(self, sessions_by_day, *, source):
        days = tuple(sessions_by_day)
        require(forward._source(source) and days and all(type(d) is date for d in days)
                and days == tuple(sorted(set(days))), 'CALENDAR_IDENTITY')
        sessions = {day:tuple(sessions_by_day[day]) for day in days}
        for day, batch in sessions.items():
            require(batch and all(
                type(s) is forward.SessionProof and s.trading_day == day and forward._source(s.source_identity)
                and AT(s.known_at) <= AT(s.start) < AT(s.end) for s in batch)
                and all(a.end <= b.start for a,b in pairwise(batch)), 'CALENDAR_SESSION')
        require(all(sessions[a][-1].end < sessions[b][0].start for a,b in pairwise(days)), 'CALENDAR_ORDER')
        ends = {(day,f): ((batch[-1].end,) if f == '1d' else expected_intraday_ends(batch,f))
                for day,batch in sessions.items() for f in FREQUENCIES}
        self.sessions, self.ends = MappingProxyType(sessions), MappingProxyType(ends)
        self.previous = MappingProxyType({b:a for a,b in pairwise(days)})
        self.source = payload_hash((POLICY,source,{day:[asdict(s) for s in batch] for day,batch in sessions.items()}))

    def expected_pair(self, day, frequency, at, *, local):
        ends = self.ends[day,frequency]
        if local and at not in ends:
            return (), 'UNSCHEDULED_LOCAL_ENDPOINT'
        selected = [(day,end) for end in ends if end <= at] if local else [
            (day,end) for end in ends if end + TICK < at]
        prior_day = day
        while len(selected) < 2:
            prior_day = self.previous.get(prior_day)
            if prior_day is None:
                return tuple(selected), 'PREVIOUS_SESSION_UNPROVEN'
            selected = [(prior_day,end) for end in self.ends[prior_day,frequency]] + selected
        return tuple(selected[-2:]), None


def from_execution(ex):
    """Use each dated rank1 session from an already verified, complete execution tape."""
    owners = ex.rank1_by_day
    sessions = {}
    for instrument in ex.calendar:
        require(type(instrument) is forward.InstrumentDay and instrument.sessions, 'OWNERSHIP_CALENDAR')
        day = instrument.sessions[0].trading_day
        require(day in owners, 'SESSION_OWNER_DAY')
        if instrument.contract == owners[day]:
            require(day not in sessions, 'DUPLICATE_OWNER_DAY')
            sessions[day] = instrument.sessions
    require(owners.keys() == sessions.keys(), 'CALENDAR_COVERAGE')
    return EnvironmentCalendar({day:sessions[day] for day in sorted(sessions)}, source=ex.sources['snapshot'])


def _visible_pair(tape, calendar, day, frequency, at, *, local):
    expected, gap = calendar.expected_pair(day,frequency,at,local=local)
    if gap:
        return None, dict(reason=gap, expected=expected)
    if frequency not in tape.ends:
        return None, dict(reason='STREAM_UNPROVEN', expected=expected)
    ends = tape.ends[frequency]
    stop = bisect_right(ends,at) if local else bisect_left(ends,at-TICK)
    rows = tape.rows[frequency][max(0,stop-2):stop]
    actual = tuple((DAY(r['trading_day']),AT(r['bar_end'])) for r in rows)
    if actual != expected:
        return None, dict(reason='ADJACENT_ENDPOINT_UNPROVEN', expected=expected, actual=actual)
    old, new = rows
    for r in rows:
        fields = ('ema','close','dif','dea','volume') if local else ('ema','close')
        if (r.get('contract',tape.contract) != tape.contract or r.get('frequency',frequency) != frequency
                or r['completed'] is not True or r['quality'] != 'VERIFIED' or r.get('factor_ready') is not True
                or not forward._source(r['source']) or AT(r['bar_end']) + TICK != AT(r['confirmed_at'])
                or not all(r.get(k) is not None and D(str(r[k])).is_finite() for k in fields)
                or D(new['close']) <= 0 or D(old['close']) <= 0):
            return None, dict(reason='COMPLETED_FACTS_UNPROVEN', expected=expected, actual=actual)
    if old['epoch'] is None or old['epoch'] != new['epoch'] or AT(old['confirmed_at']) >= AT(new['bar_end']):
        return None, dict(reason='CONTINUOUS_PAIR_UNPROVEN', expected=expected, actual=actual)
    return rows, None


def _proof(pair, calendar):
    old, new = pair
    authority = []
    for row in pair:
        day, end = DAY(row['trading_day']), AT(row['bar_end'])
        session, = (s for s in calendar.sessions[day] if s.start < end <= s.end)
        authority.append(dict(day=day,start=session.start,end=session.end,known=session.known_at,
                              source=session.source_identity))
    return dict(end=AT(new['bar_end']), known=AT(new['confirmed_at']), day=new['trading_day'],
                source=new['source'], previous=old['source'], previous_end=AT(old['bar_end']),
                previous_known=AT(old['confirmed_at']), previous_day=old['trading_day'],
                slope=D(new['ema'])-D(old['ema']), close_minus_average=D(new['close'])-D(new['ema']),
                sessions=authority)


def inspect(tape, cross, calendar):
    """Bind current and strictly prior evidence. VERIFIED is never an opening permit."""
    f, side = cross['frequency'], cross['direction']
    require(type(tape) is forward.admission.TAPE and tape.product == cross['product'] == 'jm'
            and tape.contract == cross['physical_contract'] and forward._CONTRACTS['jm'].fullmatch(tape.contract)
            and f in FREQUENCIES and side in ('LONG','SHORT') and forward._source(cross['source']), 'CROSS_SCOPE')
    at, known, day = AT(cross['bar_end']), AT(cross['confirmed_at']), DAY(cross['trading_day'])
    require(known == at+TICK and type(calendar) is EnvironmentCalendar, 'CROSS_CLOCK')
    roles = REQUIRED.get((f,side))
    status = dict(at=at, known_at=known, source=cross['source'], contract=tape.contract,
                  frequency=f, side=side, day=str(day), scope='REVIEWED' if roles else 'OUTSIDE_REVIEWED_SCOPE',
                  local=None, upper={}, missing={}, intent=None)
    if day not in calendar.sessions:
        status['missing']['calendar'] = dict(reason='TRADING_DAY_UNPROVEN')
    else:
        pair, failure = _visible_pair(tape,calendar,day,f,at,local=True)
        if failure:
            status['missing']['local'] = failure
        else:
            old, current = pair
            point = cross_point((float(old['dif']),float(old['dea'])),float(current['dif']),float(current['dea']))
            require(current['phase'] == 'OWNED' and current['source'] == cross['source']
                    and AT(current['confirmed_at']) == known and D(old['volume']) >= 0 and D(current['volume']) >= 0
                    and {'GOLDEN':'LONG','DEATH':'SHORT'}.get(point.cross) == side
                    and D(str(point.height)) == D(str(cross['height']))
                    and all(D(str(current[k])) == D(str(cross[k])) for k in ('close','volume','ema','ema_slope'))
                    and D(current['ema']) - D(old['ema']) == D(current['ema_slope']), 'CROSS_FACTS')
            status['local'] = _proof(pair,calendar)
        for upper in roles or ():
            pair, failure = _visible_pair(tape,calendar,day,upper,at,local=False)
            if failure:
                status['missing'][upper] = failure
            else:
                status['upper'][upper] = _proof(pair,calendar)
    status['status'] = 'WAIT_EVIDENCE' if status['missing'] else 'VERIFIED'
    # Use only the exact session and endpoint evidence that is visible to this cross.
    status['evidence'] = payload_hash((POLICY,status))
    return status


def admit(tape, cross, calendar, library):
    """Apply the existing JM15 rule only after validating its actual adjacent environment."""
    proof = inspect(tape,cross,calendar)
    require(proof['frequency'] == '15m', 'ADMISSION_FREQUENCY')
    if proof['missing']:
        return dict(proof,action='WAIT_EVIDENCE',reason='ADJACENT_MARKET_ENVIRONMENT_UNPROVEN')
    day = DAY(proof['day'])
    sessions = forward.InstrumentDay(tape.contract,calendar.sessions[day])
    row = forward.admit(tape,cross,sessions,library)
    for frequency, witnessed in proof['upper'].items():
        require(all(witnessed[k] == row['upper_evidence'][frequency][k]
                    for k in ('end','known','source','previous','slope','close_minus_average')), 'ADMISSION_UPPER_DRIFT')
    return row


def historical(q):
    """Recompute only the already opened historical crossings, preserving the old answer tape."""
    from scripts.research import subing_original_anchors86 as anchors
    from scripts.research import subing_original_distance86 as distance

    protocol()
    ex, parts, _ = q
    calendar = from_execution(ex)
    old = periods.chain.read(periods.OUTPUT/'signals',PIN90)['rows']
    rows90 = {(r['contract'],r['frequency'],AT(r['at'])):r for r in old}
    parts90 = forward.admission._calendar(ex)
    rows = []
    for contract, part in parts.items():
        tape = forward.admission.TAPE(part.item)
        for f in FREQUENCIES:
            for cross in periods.verify_crosses(part,f,parts90):
                proof = inspect(tape,cross,calendar)
                r = rows90[contract,f,proof['at']]
                require(proof['source'] == r['source'] and proof['known_at'] == AT(r['confirmed_at'])
                        and proof['side'] == r['side'] and proof['day'] == r['day'], 'HISTORICAL_CROSS')
                if proof['local'] is not None:
                    require(proof['local']['previous'] == r['previous_source'], 'LOCAL_PARITY')
                for upper, p in proof['upper'].items():
                    require(_wire({k:p[k] for k in r['upper'][upper]}) == r['upper'][upper], 'UPPER_PARITY')
                rows.append(dict(proof,original_action=r['action'],original_reason=r['reason'],original_gap=r['gap']))
    require(Counter(r['frequency'] for r in rows) == periods.COUNTS, 'HISTORICAL_COUNTS')
    rows.sort(key=lambda r:(r['at'],FREQUENCIES.index(r['frequency'])))
    anchor_rows = periods.chain.read(anchors.OUTPUT,distance.LIBRARY)['rows']
    sources = {(r['frequency'],r['source']):r for r in rows}
    linked = []
    for anchor in anchor_rows:
        m = anchor['market']
        point = sources.get((m['frequency'],m['source']))
        if point is not None:
            require(point['contract'] == m['contract'] and point['at'] == AT(m['bar_end'])
                    and point['side'] == anchor['side'] and point['known_at'] == AT(m['confirmed_at']), 'CALIBRATION_IDENTITY')
        linked.append(dict(case=anchor['case'],linked=point is not None,status=point['status'] if point else None,
                           source=m['source']))
    summary = Counter((r['frequency'],r['scope'],r['status']) for r in rows)
    return dict(protocol=PLAN,market=PIN90,calibration=distance.LIBRARY,calendar=calendar.source,rows=rows,
                counts=[(*k,n) for k,n in sorted(summary.items())], linked=linked)


if __name__ == '__main__':
    print(periods.chain.store(OUTPUT,historical(periods.chain.h.prepare(market_only=True))).stem)

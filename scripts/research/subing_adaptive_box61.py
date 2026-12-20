"""Apply the sealed 60B native box evidence to the thirteen-quarter market tape."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_box60 as box
from scripts.research import subing_adaptive_history60 as history
from scripts.research.subing_adaptive_learning41 import market_crosses

PLAN = '391e4b6e694757b19975a767d8712e852822925c4ae801058119c6771cb9eacf'
SOURCE = 'aa51aa540905b2a588976e56cf59fd751e252ae675ee9c42554e8447a6a6e420'
PHYSICAL = 'a5f2718038d21a17e60330933cf2d252c87e221ceed133c485613f3e0b46ce97'
VERSION = 'subing_adaptive61_native_box60_market_evidence_v1'
PERIODS = {'15m': timedelta(minutes=15), box.FREQUENCY: timedelta(minutes=30)}
FIRST_DAY = date(2023,1,3)
LAST_DAY = date(2026,3,31)
FIRST_LATE_DAY = date(2024,4,1)


def require(ok, reason):
    if not ok:
        raise ValueError('BOX61_' + reason)


def _coverage(prepared):
    execution, physical, seam = prepared
    owners = execution.rank1_by_day
    end = box.STOP - box.TICK
    expected_snapshot = history.w.payload_hash([history.base.YEAR, history.base.TERMS,
                                               history.w.payload_hash(list(history.w.TERMS.values()))])
    require(execution.sources == dict(snapshot=expected_snapshot,clock='HISTORICAL_COMPLETION_PROXY')
            and len(owners)==783 and min(owners)==FIRST_DAY and max(owners)==LAST_DAY
            and len(physical)==10 and set(physical)==set(owners.values()), 'HISTORY_SCOPE')
    expected = defaultdict(list)
    session_days = set()
    late_starts = []
    for item in execution.calendar:
        for session in item.sessions:
            day = session.trading_day
            if owners.get(day) != item.contract:
                continue
            require(session.start.utcoffset() is not None and session.start<session.end<=end, 'SESSION_CLOCK')
            session_days.add(day)
            if day==FIRST_LATE_DAY:
                late_starts.append(session.start)
            for freq, width in PERIODS.items():
                at = session.start
                while at < session.end:
                    at = min(at+width, session.end)
                    expected[item.contract,freq].append((at,str(day)))
    require(session_days==owners.keys() and late_starts and seam==min(late_starts)+timedelta(minutes=1),
            'DAYS_OR_SEAM')
    return expected


def _rows(tape, contract, expected):
    require((tape.product,tape.contract)==('jm',contract) and not tape.missing
            and payload_hash(tape.item)==tape.identity, 'PHYSICAL_IDENTITY')
    for freq in PERIODS:
        bars = tape.data.get(freq)
        require(bars and bars is tape.item['frequencies'][freq]['bars'], 'DETACHED_TAPE')
        ends = [box.AT(r['bar_end']) for r in bars]
        require(ends==sorted(set(ends)) and all(
            end.utcoffset() is not None and end+box.TICK==box.AT(r['confirmed_at'])<=box.STOP
            and r['completed'] is True and r['source'] for end,r in zip(ends,bars,strict=True)), 'BAR_CLOCK')
        owned = [(end,r['trading_day']) for end,r in zip(ends,bars,strict=True) if r['phase']=='OWNED']
        require(owned==sorted(expected[contract,freq]) and owned and all(
            r['quality']=='VERIFIED' and r['factor_ready'] for r in bars if r['phase']=='OWNED'),
            'OWNED_COVERAGE_'+freq)


def _targets(tape):
    bars = tape.data['15m']
    by_clock = {box.AT(r['bar_end']):r for r in bars if r['phase']=='OWNED'}
    epochs = defaultdict(list)
    for row in bars:
        if row['quality']=='VERIFIED':
            epochs[row['epoch']].append(row)
    computed = {}
    for rows in epochs.values():
        for event in market_crosses(rows,contract=tape.contract,frequency='15m',source='box61'):
            if event['at'] in by_clock:
                computed[event['at']] = event['side']
    crosses = tape.item['crossings']['15m']
    supplied = {box.AT(r['bar_end']):r for r in crosses}
    require(len(supplied)==len(crosses) and supplied.keys()==computed.keys(), 'CROSS_COVERAGE')
    for at, cross in supplied.items():
        raw = by_clock[at]
        require((cross['product'],cross['physical_contract'],cross['frequency'],cross['direction'])==
                ('jm',tape.contract,'15m',computed[at]) and all(cross[k]==raw[k] for k in
                ('bar_end','confirmed_at','trading_day','source','close')), 'CROSS_IDENTITY')
        yield at, raw, computed[at]


def _market_witness(contract, at, raw, side, prior):
    return dict(contract=contract, at=at, confirmed_at=box.AT(raw['confirmed_at']), trading_day=raw['trading_day'],
                close=box.D(raw['close']), side=side, source=raw['source'],
                prior_30=box.describe(prior), verdict=box.evaluate_box(prior,box.D(raw['close'])))


def _scan(prepared):
    expected = _coverage(prepared)
    _, physical, seam = prepared
    result = {}
    for contract, tape in physical.items():
        _rows(tape,contract,expected)
        frames = box.replay_native(contract,tape.data[box.FREQUENCY])
        known = [frame.known for frame in frames]
        for at, raw, side in _targets(tape):
            index = box.clock_scope(known,at)
            require(at not in result, 'DUPLICATE_TARGET')
            result[at] = _market_witness(contract,at,raw,side,frames[index] if index is not None else None)
    require(payload_hash({contract:tape.identity for contract,tape in physical.items()})==PHYSICAL, 'PHYSICAL_SET')
    require(len(result)==1379 and sum(at<seam for at in result)==573, 'TARGET_SCOPE')
    return dict(sorted(result.items()))


def _waits(rows):
    return {at:payload_hash((VERSION,PLAN,box.PLAN,row)) for at,row in rows.items() if row['verdict']==box.WAIT}


def waits(prepared):
    """Return market-only wait evidence IDs keyed by confirmed-signal 15m bar end."""
    return _waits(_scan(prepared))


def compare_late(rows, seam):
    archived = box.holding.read(box.OUTPUT,SOURCE)
    require((archived['protocol'],archived['native'])==(box.PLAN,box.subing_range.VERSION), 'BOX60_SOURCE')
    late = {at:row for at,row in rows.items() if at>=seam}
    prior = {box.AT(row['at']):row for row in archived['targets']}
    require(len(late)==len(prior)==len(archived['targets'])==806 and late.keys()==prior.keys(), 'BOX60_TARGETS')
    for at,row in late.items():
        require(all(_wire(value)==prior[at][name] for name,value in row.items()), 'BOX60_WITNESS_'+at.isoformat())
    return Counter(row['verdict'] for row in late.values())


def report(prepared):
    path = box.ROOT/'docs/research/subing-adaptive-box61.md'
    body, marker, _ = path.read_bytes().partition('\n## 结果\n'.encode())
    require(marker and sha256(body).hexdigest()==PLAN, 'PROTOCOL')
    rows = _scan(prepared)
    seam = prepared[2]
    late = compare_late(rows,seam)
    early = Counter(row['verdict'] for at,row in rows.items() if at<seam)
    vetoes = _waits(rows)
    return dict(protocol=PLAN,source=SOURCE,version=VERSION,seam=seam,early=early,late=late,
                waits=vetoes,targets=list(rows.values()))

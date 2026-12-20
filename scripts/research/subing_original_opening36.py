"""R5. Replay the opening restriction only on six previously answered historical charts."""
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.domain import BarFrequency as F
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk31 as p17
from guiyi_quant import subing_original_risk32 as p18
from scripts.research import subing_candidate36 as files
from scripts.research import subing_original_full_blind_holding as h
from scripts.research import subing_original_prefix35 as prefix
from scripts.research.subing_original_account_witness import archive_days
from scripts.research.subing_original_intraday29 import Turnover
from scripts.research.subing_original_risk34 import opening_checks

PLAN = '59d4992f758db6bd4fd1332748cc105bc5502cdb6b56fd6c602f971331897f42'
CASES = 'd465810fc0b1c3cb6f23874faf4ba8db0d8d9ffbe2e7b150cc01b621fa7e83ae'
TICK = timedelta(microseconds=1)
CONTRACT = 'JM2605'


def inputs():
    if sha256((files.ROOT / 'docs/research/subing-original-opening36-protocol.md').read_bytes()).hexdigest() != PLAN:
        raise ValueError('OPEN36_PLAN')
    checked = prefix.prior.study._checked
    charts = checked(files.ROOT / 'output/subing-original-evidence-34/entry/report.json', CASES)['cases']
    times = {k: datetime.fromisoformat(c['market']['bar_end']).astimezone(prefix.END.tzinfo)
             for k, c in charts.items() if c['market']['trading_day'] >= '2026-02-06' and c['side'] == 'LONG'}
    if set(times) != {'A12a', 'A12b', 'A12c', 'J2', 'J3', 'MAR02'} or max(times.values()) != prefix.END:
        raise ValueError('OPEN36_SCOPE')
    tape = checked(prefix.OUTPUT / (prefix.ARCHIVE + '.json'), prefix.ARCHIVE)['bars']
    frames = {datetime.fromisoformat(r['bar_end']): r for r in tape}
    for k, at in times.items():
        row = charts[k]['market']
        if (row['contract'] != CONTRACT or row['trading_day'] != frames[at]['trading_day']
                or any(D(row[f]) != D(frames[at][f]) for f in ('close', 'volume'))):
            raise ValueError('OPEN36_CASE')
    return times, frames


def compute(at, minutes, targets, frames, multiplier):
    day = at.date()
    if not targets or targets[-1] != at or not minutes or minutes[-1].bar_end != at:
        raise ValueError('OPEN36_ENDPOINTS')
    turnover, closes, averages = Turnover(), [], []
    offset = 0
    for i, end in enumerate(targets):
        block = minutes[offset:offset + 15]
        if (len(block) != 15 or any(b.bar_end != end - timedelta(minutes=14-j)
                                    or b.trading_day != day for j, b in enumerate(block))):
            raise ValueError('OPEN36_SESSION')
        frame = frames[end]
        lower, upper = min(b.low for b in block), max(b.high for b in block)
        ohlcv = block[0].open, upper, lower, block[-1].close, sum(b.volume for b in block)
        if (frame['trading_day'] != str(day)
                or ohlcv != tuple(D(frame[f]) for f in ('open', 'high', 'low', 'close', 'volume'))):
            raise ValueError('OPEN36_PARITY')
        for b in block:
            turnover, _ = turnover.observe(low=b.low, high=b.high, volume=b.volume,
                                            amount=b.turnover, multiplier=multiplier)
        offset += len(block)
        source = payload_hash((frame, tuple(b.as_record() for b in block)))
        if i == 0:
            opening = p17.OpeningRange('jm', CONTRACT, day, lower, upper, end + TICK, source, targets[1:])
            continue
        closes.append(p17.RangeClose(CONTRACT, day, '15m', end, end + TICK, ohlcv[3], source))
        averages.append(p18.VWAPClose(CONTRACT, day, end, end + TICK, turnover.verified_average,
                                       source, timedelta(minutes=15)))
    if offset != len(minutes):
        raise ValueError('OPEN36_EXTRA_MINUTE')
    decision = p18.review_opening_discipline(opening, tuple(closes), tuple(averages), side='LONG',
                                             signal_frequency='15m', signal_end=at, as_of=at+TICK)
    allowed = opening_checks(decision)
    # Missing turnover invalidates the average, but the two completed closes remain observable.
    if decision.reason == 'WAIT_VERIFIED_VWAP':
        allowed['rising_close'] = closes[-1].close > closes[-2].close
    return dict(at=at, lower=opening.lower, upper=opening.upper, minute_count=offset,
                bars=len(targets), excluded=turnover.excluded_minutes, vwap=turnover.verified_average,
                review=asdict(decision), allowed=allowed)


def capture():
    times, frames = inputs()
    days = tuple(at.date() for at in times.values())
    owners, terms, _ = archive_days(h.ARCHIVE, ('jm',), days)
    data = {}
    with h.readonly_source(h.ARCHIVE) as source:
        for k, at in sorted(times.items(), key=lambda t: t[1]):
            day = at.date()
            windows, owner = source.schedule(day)
            if owner != CONTRACT or owners['jm', day] != owner:
                raise ValueError('OPEN36_RANK')
            multiplier = terms[owner, day][0].multiplier
            expected = source.endpoints(F.M1, day, cutoff=at)
            minutes, request = source.query(F.M1, windows[0].start, at, expected)
            targets = tuple(end for end, d in source.endpoints(F.M15, day, cutoff=at) if d == day)
            data[k] = dict(compute(at, minutes, targets, frames, multiplier),
                           multiplier=multiplier, query=payload_hash(request),
                           physical=payload_hash(tuple(b.as_record() for b in minutes)))
    return _wire(dict(cases=data, plan=PLAN, charts=CASES, prefix=prefix.ARCHIVE, independent_score=None))


if __name__ == '__main__':
    result = capture()
    print(files.store(result, 'opening'))
    for name, row in result['cases'].items():
        print(name, row['minute_count'], row['excluded'], row['review'], row['allowed'])

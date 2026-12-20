"""P10: bind turnover to the existing 43-day physical replay. No order or strategy change."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import payload_hash
from scripts.research import subing_original_full_blind_holding as h
from scripts.research import subing_original_continue18 as archive
from scripts.research import subing_original_long24 as study


DEST = Path(__file__).resolve().parents[2] / 'output/subing-original-evidence-27/turnover.json'
IDENTITY = '3f9b33c4e18b60d3f0aea94f7592ecd31d5bcbcd81d93245b26b65411d54e76c'


def capture():
    # MarketDataService checks contracts, actual daily sessions and coverage.
    minutes = study._prepared()[2]
    by_day = defaultdict(list)
    for row in minutes:
        by_day[row.execution.bar.trading_day].append(row)
    days = []
    with h.readonly_source(h.ARCHIVE) as source:
        for day, rows in by_day.items():
            windows, contract = source.schedule(day)
            if (contract != study.CONTRACT or {w.start for w in windows} !=
                    {row.execution.bar.session_open_at for row in rows}):
                raise ValueError('INTRADAY27_SESSION')
            bars, request = source.query(BarFrequency.M1, windows[0].start, windows[-1].end,
                                         source.endpoints(BarFrequency.M1, day))
            amounts = []
            for bar, row in zip(bars, rows, strict=True):
                mark = row.execution.bar
                if (mark.physical_contract != contract or bar.turnover is None
                        or any(getattr(mark, prop) != getattr(bar, prop) for prop in
                               ('bar_end', 'trading_day', 'open', 'high', 'low', 'close', 'volume', 'open_interest'))):
                    raise ValueError('INTRADAY27_SOURCE_DRIFT')
                amounts.append(str(bar.turnover))
            days.append(dict(day=day.isoformat(), query=payload_hash(request),
                             physical=payload_hash(tuple(bar.as_record() for bar in bars)),
                             amounts=amounts))
    raw = h.encoded(days)
    DEST.parent.mkdir(parents=True, exist_ok=True)
    return archive._once(DEST, raw)


def _period(rows, *, reset):
    pv = volume = total = Decimal(0)
    count = 0
    start = None
    usable = True
    for mark, amount in rows:
        b = mark.execution.bar
        if start != b.session_open_at:
            if reset:
                pv = volume = total = Decimal(0)
                count = 0
                usable = True
            start = b.session_open_at
        multiplier = mark.execution.facts.multiplier
        if not amount.is_finite() or multiplier <= 0 or b.volume < 0:
            raise ValueError('INTRADAY27_INVALID_AMOUNT')
        # Do not clip or discard an outlying increment to make later VWAP look valid.
        usable &= b.low * multiplier * b.volume <= amount <= b.high * multiplier * b.volume
        count += 1
        total += b.close
        pv += amount
        volume += b.volume * multiplier
        yield total / count, pv / volume if usable and volume else None


def report():
    raw = DEST.read_bytes()
    if h.digest(raw) != IDENTITY:
        raise ValueError('INTRADAY27_TURNOVER_IDENTITY')
    by_day = defaultdict(list)
    for row in study._prepared()[2]:
        by_day[str(row.execution.bar.trading_day)].append(row)
    counts, example, unavailable = Counter(), None, []
    for (day, minutes), source in zip(by_day.items(), json.loads(raw), strict=True):
        if day != source['day']:
            raise ValueError('INTRADAY27_DAY')
        rows = tuple(zip(minutes, map(Decimal, source['amounts']), strict=True))
        for (row, _), daily, segment in zip(rows, _period(rows, reset=False), _period(rows, reset=True), strict=True):
            bar = row.execution.bar
            counts['minutes'] += 1
            if None in (*daily, *segment):
                unavailable.append(bar.bar_end.isoformat())
                continue
            first15 = (bar.bar_end - bar.session_open_at).total_seconds() <= 15 * 60
            # The course example uses upside distance. This is only one ingredient of P10.
            tests = tuple(bar.close >= mean * Decimal('1.01') for mean in (*daily, *segment))
            counts['day_mean_vs_day_vwap'] += tests[0] != tests[1]
            counts['reset_mean_vs_reset_vwap'] += tests[2] != tests[3]
            counts['vwap_reset_difference'] += tests[1] != tests[3]
            if first15 and len(set(tests)) > 1:
                counts['first15_differ'] += 1
            if example is None and first15 and tests[1] != tests[3]:
                example = dict(at=bar.bar_end.isoformat(), close=str(bar.close),
                               day_mean=str(daily[0]), day_vwap=str(daily[1]),
                               segment_mean=str(segment[0]), segment_vwap=str(segment[1]))
    return dict(source=IDENTITY, days=len(by_day), counts=dict(counts), unavailable=unavailable,
                example=example, intent=None)


if __name__ == '__main__':
    print(json.dumps(report(), sort_keys=True))

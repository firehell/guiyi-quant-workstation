"""Complete later development window for the three frozen JM2605 research policies."""
from collections import defaultdict
from dataclasses import asdict
from datetime import date
from hashlib import sha256
import json

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_blind as bars
from scripts.research import subing_original_training_chain as training
from scripts.research import subing_original_prefix35 as listing

ROOT = training.archive.ROOT
OUTPUT = ROOT / 'output/subing-original-evidence-37'
START, END = date(2026, 2, 6), date(2026, 3, 16)
PLAN = '352659c3259b3764e8e779cdbd8cad1fa5e21240e77a95f7e99963b1dd702272'
CONTRACT = 'JM2605'


def check_plan():
    if sha256((ROOT / 'docs/research/subing-candidate-37-protocol.md').read_bytes()).hexdigest() != PLAN:
        raise ValueError('WINDOW37_PLAN')


def store(value, folder):
    raw = json.dumps(_wire(value), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()
    path = OUTPUT / folder / (sha256(raw).hexdigest() + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as fd:
            fd.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('WINDOW37_OUTPUT_DRIFT')
    return path


def check_listing(rows):
    # Compare only through the last complete 16 March record. The older file continues into J3.
    if not rows or rows[-1]['trading_day'] != str(END):
        raise ValueError('WINDOW37_LISTING_CUTOFF')
    raw = json.dumps({'bars': rows}, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()[:-2]
    if sha256(raw).hexdigest() != '8f81834903b9dec9791369cd9704e7697a51ee3075c00c17082db5613e04a0bf':
        raise ValueError('WINDOW37_LISTING_PREFIX')
    with (listing.OUTPUT / (listing.ARCHIVE + '.json')).open('rb', buffering=0) as fd:
        if fd.read(len(raw)) != raw:
            raise ValueError('WINDOW37_LISTING_DRIFT')


def capture():
    check_plan()
    blind = training.blind
    with blind.readonly_source(blind.ARCHIVE) as source:
        calendar = tuple((d, opened) for d, opened in
                         source.market.calendar_day_facts(symbol='jm', since=START, through=END))
        if tuple(day for day, _ in calendar) != training._date_range(START, END):
            raise ValueError('WINDOW37_CALENDAR')
        days = [day for day, opened in calendar if opened]
        if days[0] != START or days[-1] != END:
            raise ValueError('WINDOW37_BOUNDS')
        owners, terms, params = training.minutes.archive_days(source.archive, ('jm',), days)
        buckets, proofs, turnover = defaultdict(list), [], []
        for day in days:
            windows, owner = source.schedule(day)
            if (owner != CONTRACT or owners.get(('jm', day)) != owner or (owner, day) not in terms
                    or None in terms[owner, day][1:]):
                raise ValueError('WINDOW37_RANK_OR_TERMS ' + str(day))
            training.minutes._contract_day(source.market, buckets, proofs, terms, 'jm', owner, day, rank1=True)
            proofs[-1]['sessions'] = tuple(asdict(w) for w in windows)
            freq = BarFrequency.M1
            source_bars, request = source.query(freq, windows[0].start, windows[-1].end, source.endpoints(freq, day))
            if any(b.turnover is None for b in source_bars):
                raise ValueError('WINDOW37_MISSING_TURNOVER')
            turnover.append(dict(day=str(day), query=payload_hash(request), amounts=[str(b.turnover) for b in source_bars],
                                 physical=payload_hash([b.as_record() for b in source_bars])))
        tape = []
        for _, group in sorted(buckets.items()):
            minute, = group
            tape.append(blind.minute_record(minute))
        result, original = {}, {}
        for f in (*training.FREQS, '1d'):
            frequency = BarFrequency(f)
            full = bars.history(source.market, frequency, source.fact.listed_date, END, windows[-1].end)
            original[f] = payload_hash([b.as_record() for b in full])
            rows = []
            for b, factor in bars.run_factors(frequency, full):
                if not factor.ready or not factor.valid:
                    if rows or b.trading_day >= START:
                        raise ValueError('WINDOW37_FACTOR_UNREADY')
                    continue
                row = _wire(bars.factors_row(b, factor))
                row['ema'] = row.pop('ema21')
                rows.append(row)
            result[f] = rows
        check_listing(result['15m'])
        training._scope(result, START, END, _wire(proofs))
        return store(dict(plan=PLAN, calendar=calendar, physical=original, frames=result, proofs=proofs,
                          commands=tape, turnover=turnover, terms=params, listing=listing.ARCHIVE), 'inputs')


if __name__ == '__main__':
    print(capture())

"""Seal the registered historical JM inputs. No model execution, generated orders or owner answers."""

from __future__ import annotations

from datetime import date
import gzip
from hashlib import sha256
import json

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_training_chain as chain
from scripts.research import subing_original_chain_check as old
from scripts.research import subing_original_blind as market
from scripts.research.subing_original_batch6 import publish

START = date(2026, 3, 4)
END = date(2026, 4, 10)
OUT = old.ROOT / 'output/subing-original-clock-08'
PROTOCOL = '6f4ac59dcad6bb6c414e8d44c2738f462a342c1ed3726341ed2d9db64dfb6245'
PATH = OUT / 'development.json.gz'


def collect():
    old.read(old.ROOT / 'docs/research/subing-original-clock-protocol.md', PROTOCOL)
    rows, hashes = {}, {}
    with chain.blind.readonly_source(chain.blind.ARCHIVE) as src:
        windows, owner = src.schedule(END)
        if owner != market.CONTRACT:
            raise ValueError('CLOCK_OWNER')
        for freq in (*chain.FREQS, '1d'):
            bars = market.history(src.market, BarFrequency(freq), src.fact.listed_date, END, windows[-1].end)
            hashes[freq + '.json'] = payload_hash([bar.as_record() for bar in bars])
            series = []
            for bar, factor in market.run_factors(BarFrequency(freq), bars):
                if bar.trading_day >= START and not (factor.ready and factor.valid):
                    raise ValueError('CLOCK_WARMUP')
                series.append(dict(bar_end=bar.bar_end, trading_day=bar.trading_day,
                                   **{key: getattr(bar, key) for key in ('open', 'high', 'low', 'close', 'volume')},
                                   ema=factor.ema21, dif=factor.dif, dea=factor.dea, hist=factor.macd))
            rows[freq] = _wire(series)
        minutes, days, terms = chain.collect_minutes(src, START, rows, through=END)
    if not minutes or any(row['status'] != 'VERIFIED' for row in days):
        print([(str(d['day']), d['status']) for d in days if d['status'] != 'VERIFIED'])
        raise ValueError('CLOCK_EXECUTION_INPUTS_INCOMPLETE')
    data = _wire(dict(protocol=PROTOCOL, model=chain.MODEL_SHA, start=START, end=END, days=days,
                      series=rows, series_sha256=hashes, execution_sources=terms,
                      minutes=[chain.blind.minute_record(row) for row in minutes]))
    raw = gzip.compress(json.dumps(data, sort_keys=True, allow_nan=False, separators=(',', ':')).encode(), mtime=0)
    OUT.mkdir(parents=True, exist_ok=True)
    publish(PATH, raw)
    print(sha256(raw).hexdigest(), len(days), len(minutes))


if __name__ == '__main__':
    collect()

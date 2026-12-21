"""Summarize the explicitly selected local repair without reading Live or Canonical."""

from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq

from app.market_data.product_retirement import load_retired_products


def read_night_repair(path: Path) -> dict:
    columns = ['symbol', 'contract', 'trading_day', 'frequency', 'bar_end', 'live_comparison']
    table = pq.read_table(path, columns=columns)
    metadata = table.schema.metadata or {}
    if metadata.get(b'scope') != b'develop isolated repair; not active Canonical or Live observation':
        raise ValueError('DEVELOP_NIGHT_REPAIR_INVALID')
    cutoff = datetime.fromisoformat(metadata.get(b'coverage_cutoff', b'').decode())
    rows = table.to_pylist()
    days = {row['trading_day'] for row in rows}
    if len(days) != 1 or None in days or cutoff.tzinfo is None:
        raise ValueError('DEVELOP_NIGHT_REPAIR_INVALID')

    items = {}
    seen = set()
    derived = 0
    retired = load_retired_products()
    for row in rows:
        symbol, contract = row['symbol'], row['contract']
        frequency, end, comparison = row['frequency'], row['bar_end'], row['live_comparison']
        key = (contract, frequency, end)
        if not symbol or not contract or end is None or end.tzinfo is None or end > cutoff or key in seen:
            raise ValueError('DEVELOP_NIGHT_REPAIR_INVALID')
        seen.add(key)
        item = items.setdefault(symbol, dict(symbol=symbol, contract=contract, last_1m=None,
                                               minute_count=0, repaired_count=0, corrected_count=0))
        if item['contract'] != contract:
            raise ValueError('DEVELOP_NIGHT_REPAIR_INVALID')
        if frequency == '1m' and comparison in ('matched_live', 'missing_live', 'differs_from_live'):
            item['last_1m'] = max(end, item['last_1m'] or end)
            item['minute_count'] += 1
            item['repaired_count'] += comparison == 'missing_live'
            item['corrected_count'] += comparison == 'differs_from_live'
        elif frequency in ('5m', '15m', '30m', '60m') and comparison == 'recomputed':
            if symbol not in retired:
                derived += 1
        else:
            raise ValueError('DEVELOP_NIGHT_REPAIR_INVALID')

    for item in items.values():
        if item['last_1m'] is None:
            raise ValueError('DEVELOP_NIGHT_REPAIR_INVALID')
        item['last_1m'] = item['last_1m'].isoformat()
    return {'trading_day': days.pop().isoformat(), 'cutoff': cutoff.isoformat(),
            'derived_count': derived, 'items': [items[symbol] for symbol in sorted(items.keys() - retired)]}

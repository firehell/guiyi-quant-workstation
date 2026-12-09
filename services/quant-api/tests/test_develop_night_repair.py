from datetime import UTC, date, datetime

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from app.market_data.develop_night_repair import read_night_repair


def test_night_repair_counts_recovery_and_recomputed_periods(tmp_path):
    day = date(2026, 12, 7)
    end = datetime(2026, 12, 4, 13, 1, tzinfo=UTC)
    minute = dict(symbol='ag', contract='AG2702', trading_day=day,
                  frequency='1m', bar_end=end, live_comparison='missing_live')
    derived = dict(minute, frequency='5m', live_comparison='recomputed')
    retired_minute = dict(minute, symbol='pr', contract='PR2702')
    retired_derived = dict(derived, symbol='pr', contract='PR2702')
    path = tmp_path / 'current.parquet'
    table = pa.Table.from_pylist([minute, derived, retired_minute, retired_derived]).replace_schema_metadata({
        b'scope': b'develop isolated repair; not active Canonical or Live observation',
        b'coverage_cutoff': b'2026-12-05T02:30:02+08:00',
    })
    pq.write_table(table, path)

    snapshot = read_night_repair(path)
    assert snapshot['trading_day'] == '2026-12-07'
    assert snapshot['items'] == [{
        'symbol': 'ag', 'contract': 'AG2702', 'last_1m': end.isoformat(),
        'minute_count': 1, 'repaired_count': 1, 'corrected_count': 0,
    }]
    assert snapshot['derived_count'] == 1

    pq.write_table(pa.concat_tables([table, table]), path)
    with pytest.raises(ValueError, match='DEVELOP_NIGHT_REPAIR_INVALID'):
        read_night_repair(path)

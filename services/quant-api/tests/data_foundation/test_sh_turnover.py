from datetime import timedelta
import json

import pandas as pd
import pyarrow.parquet as pq
import pytest

from app.market_data.aggregation import aggregate_bucket
from app.market_data.approved_turnover import ORIGINAL, DAY, FIELDS, RULE
from app.market_data.domain import ContractError, DatasetKey
from app.market_data.rqdata_adapter import RQDataMarketAdapter, _canonical_bar
from app.market_data.storage import CanonicalMonthlyStore, PublishRequest

KEY = DatasetKey("contract", "sh", "SH2703", "1m")


def source(end):
    row = dict(zip(FIELDS, ORIGINAL[end], strict=True))
    row["total_turnover"] = row.pop("turnover")
    return dict(row, order_book_id="SH2703", trading_date=str(DAY), datetime=end)


def fetch(row, end, key=KEY):
    class Client:
        def price(self, *_):
            return pd.DataFrame([row])

    return RQDataMarketAdapter(session=None, client=Client())._minute_bars(key, (end,), (DAY,))[0]


@pytest.mark.parametrize("end", ORIGINAL)
def test_exact_sh_only(end, tmp_path):
    row = source(end)
    bar = fetch(row, end)
    assert bar.turnover is None and row == source(end)
    assert tuple(getattr(bar, k) for k in FIELDS[:-1]) == ORIGINAL[end][:-1]
    with pytest.raises(Exception, match="RQDATA_TURNOVER_INVALID"):
        _canonical_bar(row, end, DAY)
    assert fetch(dict(row, total_turnover=0), end) == bar
    positive = fetch(dict(row, total_turnover=123), end)
    assert positive.turnover == 123
    assert aggregate_bucket((bar, positive), bucket_end=end, contract="SH2703").turnover is None
    assert aggregate_bucket((bar, positive), bucket_end=end, contract="SH2705").turnover == 123
    store = CanonicalMonthlyStore(tmp_path)
    request = PublishRequest(KEY, 2026, 12, (bar,), (end,))
    path = store.publish(request).parquet_path
    assert store.publish(request).parquet_path == path
    table = pq.ParquetFile(path).read()
    assert table.column("turnover").null_count == 1
    policy = json.loads(table.schema.metadata[b"guiyi.approved_turnover_policy"])
    assert policy["rule_id"] == RULE
    assert policy["records"][0]["original"]["turnover"] == row["total_turnover"]


@pytest.mark.parametrize("end", ORIGINAL)
@pytest.mark.parametrize("change", [
    {"volume": 1}, {"close": 1}, {"open": 1}, {"high": 1}, {"low": 1},
    {"open_interest": 1}, {"close_oi": 1}, {"total_turnover": -1}, {"amount": 0},
])
def test_sh_drift_blocked(end, change):
    with pytest.raises(ContractError):
        fetch(dict(source(end), **change), end)


def test_same_negative_other_endpoint_invalid():
    end = next(iter(ORIGINAL))
    later = end + timedelta(minutes=1)
    with pytest.raises(Exception, match="RQDATA_TURNOVER_INVALID"):
        fetch(dict(source(end), datetime=later), later)
    with pytest.raises(Exception, match="RQDATA_TURNOVER_INVALID"):
        fetch(dict(source(end), order_book_id="SH2705"), end, DatasetKey("contract", "sh", "SH2705", "1m"))

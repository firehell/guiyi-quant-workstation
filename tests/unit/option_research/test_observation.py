from datetime import datetime
import pandas as pd
import pytest
from app.market_data.option_observation import observe, itm, fetch_live

DAY = "2026-12-21"
SPANS = [
    ("2026-12-18T21:00:00+08:00", "2026-12-18T23:00:00+08:00"),
    ("2026-12-21T09:00:00+08:00", "2026-12-21T10:15:00+08:00"),
]
CODE = "MA2702P3350"
AT = datetime(2026, 12, 18, 21, 16)


def sample():
    return pd.DataFrame(
        [
            dict(
                order_book_id=CODE,
                datetime=AT.replace(second=i),
                trading_date=DAY,
                a1=159,
                b1=158,
                a1_v=5,
                b1_v=2,
                volume=i,
                last=158,
                limit_down=0.5,
                limit_up=800,
            )
            for i in range(3)
        ]
    )


def test_overnight_and_prefix():
    q = sample()
    a = observe(q, CODE, DAY, SPANS, AT)
    assert a["n"] == 1 and a["status"] == "OK" and a["spread_ticks"] == "2"
    assert observe(q, CODE, DAY, SPANS, AT.replace(second=2), a)["n"] == 3
    q.loc[0, "b1"] = 150
    with pytest.raises(ValueError, match="PREFIX_CHANGED"):
        observe(q, CODE, DAY, SPANS, AT.replace(second=2), a)
    assert (
        observe(q, CODE, DAY, SPANS, datetime(2026, 12, 21, 9, 1))["status"]
        == "NO_CURRENT_QUOTE"
    )
    assert (
        observe(q, CODE, DAY, SPANS, datetime(2026, 12, 18, 23))["status"]
        == "OUT_OF_SESSION"
    )
    assert observe(q, CODE, DAY, SPANS, AT.replace(minute=18))["status"] == "STALE"


@pytest.mark.parametrize(
    "field,value", [("a1_v", 0), ("b1", 160), ("b1", 158.1), ("b1", float("nan"))]
)
def test_no_old_quote_fallback(field, value):
    q = sample().astype({"b1": float})
    q.loc[2, field] = value
    assert (
        observe(q, CODE, DAY, SPANS, AT.replace(second=3))["status"] == "INVALID_BOOK"
    )


def test_ambiguous_and_scope():
    q = sample()
    q.loc[2, "datetime"] = q.loc[1, "datetime"]
    assert (
        observe(q, CODE, DAY, SPANS, AT.replace(second=3))["status"]
        == "AMBIGUOUS_QUOTE"
    )
    q.loc[0, "trading_date"] = "2026-12-18"
    with pytest.raises(ValueError, match="DAY"):
        observe(q, CODE, DAY, SPANS, AT)
    with pytest.raises(ValueError, match="QUOTA"):
        fetch_live(None, lambda: 100, CODE, DAY, SPANS, AT)


def test_real_month_selection():
    chain = [
        dict(
            listed_date="2026-10-01",
            de_listed_date="2027-01-13",
            maturity_date="2027-01-13",
            underlying_order_book_id="MA2702",
            underlying_symbol="MA",
            contract_multiplier=10,
            option_type="P",
            strike_price=s,
            order_book_id=f"MA2702P{s}",
        )
        for s in (3200, 3300, 3350)
    ]
    args = ("ma", "MA2702", "2027-01-13", DAY, "P", 3300)
    assert itm(chain, *args) == CODE
    with pytest.raises(ValueError, match="MISSING_ITM"):
        itm(chain[:-1], *args)
    with pytest.raises(ValueError, match="STRIKE"):
        itm(chain + chain, *args)
    chain[1]["contract_multiplier"] = 15
    with pytest.raises(ValueError, match="IDENTITY"):
        itm(chain, *args)

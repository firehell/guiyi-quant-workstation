from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from guiyi_quant.newow.auxiliary_reference import auxiliary_reference
from guiyi_quant.newow.models import NewowDailyBar
from guiyi_quant.newow.product_contracts import ProductBar, ProductFrequency


def rows(prices):
    result = []
    for i, price in enumerate(prices):
        at = datetime(2026, 1, 1, 7, tzinfo=UTC) + timedelta(days=i)
        bar = NewowDailyBar("rb", "RB2701", "rb-a", at.date(), at, Decimal(100), Decimal(200),
                            Decimal(100), Decimal(price), 100, 500, "test", True, True)
        result.append(ProductBar(bar, ProductFrequency.DAILY))
    return tuple(result)


def project(items):
    return auxiliary_reference(items, items[-1].bar.bar_end)


@pytest.mark.parametrize("price,zone,near", [
    ("100", 0, None), ("134.2", 0, 0), ("134.199", 0, None), ("138.2", 1, 0),
    ("150", 2, 1), ("161.8", 3, 2), ("165.8", 3, 2), ("200", 3, None),
])
def test_fibonacci_boundaries(price, zone, near):
    items = rows([120] * 10 + [price])
    old = replace(items[0], bar=replace(items[0].bar, high=Decimal(500)))
    fib = project((old,) + items[1:])["fibonacci"]
    assert list(map(Decimal, fib["levels"])) == list(map(Decimal, ("138.2", "150", "161.8")))
    assert (fib["zone"], fib["near"]) == (zone, near)
    assert Decimal(fib["position"]) == Decimal(price) - 100


def test_thresholds_knowable_later_and_last_leg_moves():
    items = rows([100] * 17 + [200, 190, "199.5", 200])
    first = project(items[:-1])["waves"]
    rise, fall, last = first["legs"]
    assert rise["end"]["confirmed_at"] == items[18].bar.bar_end.isoformat()
    assert fall["end"]["confirmed_at"] == items[19].bar.bar_end.isoformat()
    assert Decimal(fall["change_pct"]) == -5
    assert last["end"] == first["tentative"] and last["end"]["confirmed_at"] is None
    assert project(items)["waves"]["tentative"]["index"] == 20
    assert first["legs"][:2] == project(items)["waves"]["legs"][:2]


def test_caps_flat_and_insufficient():
    value = project(rows([200, 100] * 35))
    assert value["count"] == 60 and not value["executable"] and not value["page_parity"]
    assert value["page_kernel_parity"] and value["price_source"] == "completed_close"
    waves = value["waves"]
    assert "".join(leg["label"] for leg in waves["legs"]) == "12345ABC"
    assert waves["legs"][0]["direction"] == "down"
    assert waves["leg_count"] == 60 and waves["tentative"]["index"] == 59
    assert waves["legs"][-1]["end"]["confirmed_at"]
    flat = tuple(replace(x, bar=replace(x.bar, high=Decimal(100))) for x in rows([100] * 20))
    assert project(flat)["fibonacci"]["reason"] == "FLAT_RANGE"
    assert project(flat[:-1])["waves"]["reason"] == "INSUFFICIENT_BARS"
    assert project(flat)["waves"]["legs"][0]["change_pct"] == "0"
    assert project(flat[:9])["fibonacci"]["reason"] == "INSUFFICIENT_BARS"


def test_contract_segment_gap_and_cutoff():
    items = rows([110] * 30)
    old = items[-10]
    for x in (replace(old, calculation_segment_id="other"),
              replace(old, bar=replace(old.bar, physical_contract="RB2705")),
              replace(old, bar=replace(old.bar, segment_id="rb-b")),
              replace(old, bar=replace(old.bar, observation_eligible=False))):
        assert project(items[:-10] + (x,) + items[-9:])["count"] == 9
    assert auxiliary_reference(items, items[-2].bar.bar_end) is None
    assert auxiliary_reference((), items[-1].bar.bar_end) is None

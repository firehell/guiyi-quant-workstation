"""No front account activity. Verify the comparison rejects aliases and mixed economic events."""

import pytest
from scripts.research import s8_reconcile as check
from scripts.research.s8_dated import symmetric

TIME = "2026-12-17T09:15:00+08:00"


def test_same_signal_different_actions():
    key = check.key("JM2705", "OPEN", TIME, "BUY")
    assert key == check.key("JM2705", "SIGNAL_OPEN", "2026-12-17T01:15:00+00:00", "BUY")
    assert key != check.key("JM2705", "JM_REDUCE", TIME, "BUY")
    assert key != check.key("JM2701", "OPEN", TIME, "BUY")
    assert key != check.key("JM2705", "OPEN", TIME, "SELL")
    assert key != check.key("JM2705", "OPEN", "2026-12-17T09:16:00+08:00", "BUY")


def test_unfilled_and_different_execution_are_visible():
    e = dict(
        fill=dict(
            signed_quantity=-2, price="1100", commission="1", execution_cost="60"
        ),
        submitted=TIME,
        endpoint="2026-12-17T09:16:00+08:00",
        confirmed="2026-12-17T09:13:03+08:00",
    )
    n = dict(
        quantity=2,
        price="1100.0",
        commission="1.0",
        execution_cost="60",
        native_order_at=TIME,
        native_fill_at=e["endpoint"],
        signal_available_at=e["confirmed"],
    )
    assert check.differences(e, n) == "SAME_FILL_FIELDS"
    assert (
        check.differences(e, dict(n, commission="2", quantity=4))
        == "quantity,commission"
    )
    assert check.differences(dict(e, fill=None), n) == "PAPER_UNFILLED"


def test_two_identical_candidates_are_not_matched_by_position():
    order = dict(native_order_id="123", filled=1)
    fields = dict(contract="JM2705", role="OPEN")
    a = dict(**fields, orders=[order], signal_bar_end=TIME)
    f = dict(
        **fields,
        native_order_id="123",
        side="SELL",
        trading_day="2026-12-17",
        fee="60",
        commission="0",
        execution_cost="60",
    )
    with pytest.raises(ValueError, match="AMBIGUOUS_FILL"):
        check.native_orders(dict(attempts=[a], fills=[f, f]))


@pytest.mark.parametrize(
    "lo,hi,cap,close,valid",
    [
        (2, 3, 10, 2, True),
        (2, 3, 10, 1, False),
        (1, 10, None, 1, False),
        (1, 0, 100, 1, False),
    ],
)
def test_dated_eligibility(lo, hi, cap, close, valid):
    assert symmetric({TIME: (lo, hi, cap)}, {TIME: close}, [TIME]) is valid

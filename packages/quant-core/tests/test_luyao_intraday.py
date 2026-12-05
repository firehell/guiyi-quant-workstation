from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.luyao_intraday import FlowMinute, flow_replay


START = datetime(2025, 12, 5, 1, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


def tape():
    result = []
    for i in range(21):
        end = START+i*MINUTE
        close = D(101-i if i < 20 else 85)
        result.append(FlowMinute("AP2605", "morning", end, end, close+1, close-1, close,
                                 D(10 if i < 20 else 15), D(1000+i if i < 20 else 1000), False))
    return result


@pytest.mark.parametrize("mirror,side", [(False, "LONG"), (True, "SHORT")])
def test_proxy_uses_prior_extreme_and_absolute_oi_change(mirror, side):
    rows = tape()
    if mirror:
        rows = [replace(b, close=200-b.close, high=200-b.low, low=200-b.high) for b in rows]
    assert not flow_replay(rows, contract="AP2605", as_of=rows[-2].bar_end)
    signal, = flow_replay(rows, contract="AP2605", as_of=rows[-1].bar_end)
    assert (signal.side, signal.volume, signal.open_interest_change) == (side, 15, -19)
    delayed = [*rows[:-1], replace(rows[-1], available_at=rows[-1].bar_end+MINUTE)]
    assert not flow_replay(delayed, contract="AP2605", as_of=signal.bar_end)
    increasing = [*rows[:-1], replace(rows[-1], open_interest=D(1040))]
    assert flow_replay(increasing, contract="AP2605", as_of=signal.bar_end)[0].open_interest_change > 0


@pytest.mark.parametrize("change", [{"volume": D(10)}, {"open_interest": D(1020)}, {"session": "new"}])
def test_proxy_needs_confirmations_and_a_contiguous_session(change):
    rows = tape()
    rows[-1] = replace(rows[-1], **change)
    assert not flow_replay(rows, contract="AP2605", as_of=rows[-1].bar_end)


def test_missing_oi_gap_and_other_contract_fail_closed():
    rows = tape()
    end = rows[-1].available_at
    with pytest.raises(ValueError, match="FLOW_MISSING_MINUTE"):
        flow_replay([*rows[:3], *rows[4:]], contract="AP2605", as_of=end)
    with pytest.raises(ValueError, match="FLOW_INPUT_UNVERIFIED"):
        flow_replay([*rows[:-1], replace(rows[-1], open_interest=None)], contract="AP2605", as_of=end)
    with pytest.raises(ValueError, match="FLOW_OWNER_MISMATCH"):
        flow_replay(rows, contract="AP2701", as_of=end)

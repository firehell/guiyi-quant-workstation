"""A research proxy for intraday reversal + expanding volume + changing open interest."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median

from guiyi_quant.compute.contracts import require_aware

FLOW_PROFILE_ID = "luyao_intraday_reversal_proxy_v1"
LOOKBACK = 20


@dataclass(frozen=True, slots=True)
class FlowMinute:
    contract: str
    session: str
    bar_end: datetime
    available_at: datetime
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    open_interest: Decimal | None
    no_trade: bool


@dataclass(frozen=True, slots=True)
class FlowObservation:
    contract: str
    session: str
    bar_end: datetime
    available_at: datetime
    side: str
    close: Decimal
    volume: Decimal
    open_interest_change: Decimal
    profile_id: str = FLOW_PROFILE_ID


def flow_replay(minutes, *, contract: str, as_of: datetime) -> tuple[FlowObservation, ...]:
    """Process a single physical contract at minute close. No session or missing-minute bridging."""
    require_aware(as_of)
    history = deque(maxlen=LOOKBACK)
    previous = None
    available = None
    observations = []
    for row in minutes:
        require_aware(row.bar_end)
        require_aware(row.available_at)
        if row.bar_end > row.available_at:
            raise ValueError("FLOW_CLOCK_ORDER")
        available = max(available, row.available_at) if available else row.available_at
        if available > as_of:
            break
        if row.contract != contract or not contract or not row.session:
            raise ValueError("FLOW_OWNER_MISMATCH")
        if previous:
            if row.bar_end <= previous.bar_end:
                raise ValueError("FLOW_OUT_OF_ORDER")
            if row.session != previous.session:
                history.clear()
            elif row.bar_end - previous.bar_end != timedelta(minutes=1):
                raise ValueError("FLOW_MISSING_MINUTE")
        previous = row
        if row.no_trade:
            history.clear()
            continue
        facts = (row.high, row.low, row.close, row.volume, row.open_interest)
        if (any(not isinstance(x, Decimal) or not x.is_finite() for x in facts)
                or not 0 < row.low <= row.close <= row.high or row.volume < 0 or row.open_interest < 0):
            raise ValueError("FLOW_INPUT_UNVERIFIED")
        if len(history) == LOOKBACK:
            prior = history[-1]
            side = None
            if prior.low == min(b.low for b in history) and row.close > prior.high:
                side = "LONG"
            elif prior.high == max(b.high for b in history) and row.close < prior.low:
                side = "SHORT"
            if side and row.volume > median(b.volume for b in history):
                oi_change = row.open_interest - prior.open_interest
                oi_baseline = median(abs(b.open_interest - a.open_interest)
                                     for a, b in zip(history, tuple(history)[1:]))
                if abs(oi_change) > oi_baseline:
                    observations.append(FlowObservation(contract, row.session, row.bar_end, available, side,
                                                        row.close, row.volume, oi_change))
        history.append(row)
    return tuple(observations)

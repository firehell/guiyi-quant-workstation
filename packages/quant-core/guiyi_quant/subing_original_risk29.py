"""Owner review 13 timing for the offline Original risk path."""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from .subing_original import exits
from .subing_original_risk27 import TICK
from .subing_original_risk28 import _validate_mark, tail_reason as prior_tail_reason

VERSION = "subing_original_risk29_review13_v1"
LOCAL = timezone(timedelta(hours=8))
TAIL_CLOCK = time(14, 50)
TAIL_REASON = "P14_CURRENT_15M_OR_30M_LOSS_AT_1450"
HANDOVER_REASON = "T6_SIX_FULL_60M_AFTER_HANDOVER_CURRENT_REMAINING_LOSS"
HOUR = timedelta(hours=1)


def tail_reason(
    frequency: str, *, observed_at: datetime, final_session_open: datetime, day_close: datetime,
    remaining_gross: Decimal,
) -> str | None:
    """Check one completed physical minute in the authenticated final session."""
    if day_close.utcoffset() is None:
        raise ValueError("RISK29_TAIL_CLOCK")
    date = day_close.astimezone(LOCAL).date()
    at = datetime.combine(date, TAIL_CLOCK, LOCAL)
    check = at if final_session_open.utcoffset() is not None and final_session_open < at < day_close else None
    if prior_tail_reason(frequency, observed_at=observed_at, final_session_open=final_session_open,
                         day_close=day_close, check_at=check, remaining_gross=remaining_gross):
        return TAIL_REASON
    return None


def full_hour_after_handover(
    *, bar_end: datetime, session_open: datetime, session_close: datetime, handover_at: datetime,
) -> bool:
    """Use an entire schedule-aligned hour owned by the new management period."""
    if (any(at.utcoffset() is None for at in (bar_end, session_open, session_close, handover_at))
            or not session_open < bar_end <= session_close):
        raise ValueError("T6_FULL_HOUR_CLOCK")
    return (bar_end > handover_at
            and (bar_end - session_open) % HOUR == timedelta(0)
            and bar_end - HOUR >= handover_at - TICK)


def handover_duration_reason(*, completed_hours: int, remaining_gross: Decimal) -> str | None:
    _validate_mark(remaining_gross)
    if type(completed_hours) is not int or completed_hours < 0:
        raise ValueError("T6_COMPLETED_HOURS")
    if completed_hours >= 6 and remaining_gross < 0:
        return HANDOVER_REASON
    return None


def clear_obligation(
    *, position_id: str, contract: str, quantity: int, bar_end: datetime,
    reason: str, evidence_ids: tuple[str, ...],
) -> exits.ExitObligation:
    if (not position_id or not contract or type(quantity) is not int or quantity <= 0
            or bar_end.utcoffset() is None or reason not in (TAIL_REASON, HANDOVER_REASON)
            or not evidence_ids or not all(evidence_ids)):
        raise ValueError("RISK29_CLEAR_FACTS")
    return exits.ExitObligation(
        f"{position_id}:{reason}:{bar_end.isoformat()}", position_id, contract,
        "CLEAR", quantity, quantity, bar_end + TICK, (reason,), (VERSION, *evidence_ids),
    )

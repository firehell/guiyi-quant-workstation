"""Offline risk decisions from owner review 12 (P11–P13)."""
from datetime import datetime
from decimal import Decimal

from .subing_original.exits import ExitObligation
from .subing_original_risk27 import TICK

VERSION = "subing_original_risk28_review12_v1"
SIXTY_REASON = "P11_60M_HELD_SIX_OR_MORE_CURRENT_REMAINING_LOSS"
DAILY_REASON = "P11_DAY_THREE_CURRENT_REMAINING_NONPROFIT"
TAIL_REASON = "P12_SHORT_PERIOD_PRE_CLOSE_CURRENT_REMAINING_LOSS"


def _validate_mark(amount: Decimal) -> None:
    if type(amount) is not Decimal or not amount.is_finite():
        raise ValueError("RISK28_REMAINING_GROSS_MARK")


def duration_reason(
    frequency: str, *, completed: int, remaining_gross: Decimal, handed_over: bool = False,
) -> str | None:
    """Interpret only an already verified holding clock and the current open lots."""
    _validate_mark(remaining_gross)
    if type(completed) is not int or completed < 0 or type(handed_over) is not bool:
        raise ValueError("RISK28_COMPLETED_COUNT")
    if handed_over and frequency in ("60m", "1d"):
        return None
    if frequency == "60m" and completed >= 6 and remaining_gross < 0:
        return SIXTY_REASON
    if frequency == "1d" and completed == 3 and remaining_gross <= 0:
        return DAILY_REASON
    return None


def tail_reason(
    frequency: str, *, observed_at: datetime, final_session_open: datetime, day_close: datetime,
    check_at: datetime | None, remaining_gross: Decimal,
) -> str | None:
    """Evaluate a supplied observation time within its already verified final session."""
    _validate_mark(remaining_gross)
    if (any(at.utcoffset() is None for at in (observed_at, final_session_open, day_close))
            or not final_session_open < observed_at <= day_close
            or check_at is not None and (
                check_at.utcoffset() is None or not final_session_open < check_at < day_close)):
        raise ValueError("RISK28_TAIL_CLOCK")
    if frequency in ("15m", "30m") and observed_at == check_at and remaining_gross < 0:
        return TAIL_REASON
    return None


def clear_obligation(
    *, position_id: str, contract: str, quantity: int, bar_end: datetime,
    reason: str, evidence_ids: tuple[str, ...],
) -> ExitObligation:
    if (not position_id or not contract or type(quantity) is not int or quantity <= 0
            or bar_end.utcoffset() is None or reason not in (SIXTY_REASON, DAILY_REASON, TAIL_REASON)
            or not evidence_ids or not all(evidence_ids)):
        raise ValueError("RISK28_CLEAR_FACTS")
    return ExitObligation(
        f"{position_id}:{reason}:{bar_end.isoformat()}", position_id, contract,
        "CLEAR", quantity, quantity, bar_end + TICK, (reason,), (VERSION, *evidence_ids),
    )

"""Classroom-scoped short protection experiments, isolated from the Original holding rules."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from .subing_original.account import SubmitExit
from .subing_original.exits import ExitObligation
from .subing_original_short15 import GivenShortReplay


POLICY = "original_short_classroom_protection_v16"
SOURCE = "C003_R03_JM2405_15M_PERSONAL_MA21_FLATTEN"
ASSUMPTION = "RESEARCH_GIVEN_JM2605_APPLIES_CLASSROOM_JM2405_MA21"
REASON = "CLASSROOM_SHORT_CLOSE_NEWLY_ABOVE_SMA21"


@dataclass(frozen=True)
class Sma21Window:
    contract: str
    frequency: str
    source_sha256: str
    known_at: datetime
    closes: tuple[tuple[datetime, Decimal], ...]


def sma21_pair(window: Sma21Window, frame) -> tuple[Decimal, Decimal]:
    """Use the same 21 completed closes as the classroom MA, independently of EMA21."""
    bar = frame.bar
    points = window.closes
    if ((window.contract, window.frequency) != (bar.contract, bar.frequency)
            or len(window.source_sha256) != 64 or any(c not in "0123456789abcdef" for c in window.source_sha256)
            or window.known_at.utcoffset() is None or not bar.bar_end <= window.known_at <= bar.confirmed_at
            or len(points) != 22 or points[-1] != (bar.bar_end, bar.close) or points[-2][0] != bar.previous_bar_end
            or any(at.utcoffset() is None or not value.is_finite() or value <= 0 for at, value in points)
            or any(previous[0] >= current[0] for previous, current in zip(points, points[1:]))):
        raise ValueError("PROTECTION16_SMA21_PREFIX")
    previous = sum(close for _, close in points[:-1]) / 21
    current = sum(close for _, close in points[1:]) / 21
    return previous, current


class ClassroomShortReplay(GivenShortReplay):
    """Exercise only the given JM 15m classroom scenario on a separate simulated account."""

    def __init__(self, account, day_clock, *, warm_closes: tuple[tuple[datetime, Decimal], ...], source_sha256: str):
        if (day_clock.product, day_clock.contract, day_clock.frequency) != ("jm", "JM2605", "15m"):
            raise ValueError("PROTECTION16_CLASSROOM_SCOPE")
        if (len(warm_closes) != 21 or len(source_sha256) != 64 or any(c not in "0123456789abcdef" for c in source_sha256)
                or any(at.utcoffset() is None or not price.is_finite() or price <= 0 for at, price in warm_closes)
                or any(a[0] >= b[0] for a, b in zip(warm_closes, warm_closes[1:]))
                or warm_closes[-1][0] >= day_clock.sessions[0][0]):
            raise ValueError("PROTECTION16_WARM_PREFIX")
        super().__init__(account, "jm", "JM2605", day_clock)
        self._closes = warm_closes
        self._source_sha256 = source_sha256

    def apply_minute(self, minute):
        super().apply_minute(minute)
        bar = minute.execution.bar
        if bar.bar_end in self.clock.management_ends:
            self._closes = (*self._closes[-21:], (bar.bar_end, bar.close))

    def review_classroom_completed(self, frame):
        reviewed = self.review_completed(frame)
        step, bar = reviewed.holding, frame.bar
        if step.status != "WAIT_EVIDENCE" or self.state.exit_state.last_bar_end != bar.bar_end:
            return reviewed, None
        window = Sma21Window(self.state.contract, self.frequency, self._source_sha256, bar.confirmed_at, self._closes)
        previous, current = sma21_pair(window, frame)
        if not (window.closes[-2][1] <= previous and bar.close > current):
            return reviewed, (previous, current)
        held = self.state.exit_state
        intent = ExitObligation(f"{held.position_id}:{POLICY}:CLEAR:{bar.bar_end.isoformat()}", held.position_id,
                                held.contract, "CLEAR", self.state.quantity, self.state.quantity, bar.confirmed_at,
                                (REASON,), (POLICY, SOURCE, ASSUMPTION, window.source_sha256))
        self.account.apply(SubmitExit(intent))
        self.state = replace(self.state, exit_state=replace(held, pending=intent))
        self.position = replace(self.position, decision=self.state)
        step = replace(step, position=self.position, status="EXIT_INTENT", exit=intent, reasons=intent.reasons)
        return replace(reviewed, holding=step, review_actions=()), (previous, current)

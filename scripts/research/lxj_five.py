"""Five-minute decision bars for the frozen LXJ experiments."""

from dataclasses import replace
from datetime import timedelta
from lxj_management import Context
from lxj_model import turns

MINUTE = timedelta(minutes=1)


def aggregate(minutes):
    """Combine a completed contiguous slice, no observations before an entry fill."""
    first, last = minutes[0], minutes[-1]
    if not 1 <= len(minutes) <= 5 or any(
        m.session != first.session or m.end != first.end + i * MINUTE
        for i, m in enumerate(minutes)
    ):
        raise ValueError("INCOMPLETE_MINUTES")
    return replace(
        last,
        open=first.open,
        high=max(m.high for m in minutes),
        low=min(m.low for m in minutes),
        volume=sum(m.volume for m in minutes),
        turnover=sum(m.turnover for m in minutes),
    )


def bars(minutes, ends):
    pending = []
    for m in minutes:
        pending.append(m)
        if m.end in ends:
            if len(pending) != 5:
                raise ValueError("INCOMPLETE_FIVE")
            yield aggregate(pending)
            pending.clear()
    if pending:
        raise ValueError("PARTIAL_BUCKET")


def exposure(bar, last_fill, minutes):
    if last_fill > bar.end:
        raise ValueError("FILL_AFTER_DECISION")
    if last_fill <= bar.end - 4 * MINUTE:
        return bar
    return aggregate(
        [
            minutes[last_fill + i * MINUTE]
            for i in range(1 + (bar.end - last_fill) // MINUTE)
        ]
    )


class Five(Context):
    """Preserve elapsed 15/30/90-minute windows without changing the pinned 1m model."""

    def __init__(self, multiplier):
        super().__init__(multiplier)
        self.seconds = {}

    def abc(self, *args):
        if len(self.rows) < 18:
            super().abc(*args)

    def step(self, m, tick, live):
        # The base class marks its opening range after 15 observations. In this
        # run only the first three bars define it. Preserve actual confirmed swings.
        ma, signals = super().step(m, True, tick, live)
        if len(self.rows) == 3:
            self.levels.update((self.hi, self.lo))
        if len(self.rows) == 6:
            self.gap = 0
        if len(self.rows) == 14:
            self.before_15 = set(self.levels)
        if len(self.rows) == 15:
            self.levels = self.before_15
            high, low = turns(self.fives)
            if high:
                self.levels.add(self.fives[-3].high)
            if low:
                self.levels.add(self.fives[-3].low)
        return ma, signals

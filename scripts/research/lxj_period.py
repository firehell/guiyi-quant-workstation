"""Confirmed higher-period LXJ observations, using the same five-minute background."""

from dataclasses import replace
from datetime import datetime
from lxj_five import MINUTE, bars
from lxj_management import Context
from lxj_model import turns


def warmup(sessions, start, width):
    count = 0
    for n, day in enumerate(
        sorted((d for d in sessions if d < start), reverse=True), 1
    ):
        for a, b in sessions[day]:
            size = (datetime.fromisoformat(b) - datetime.fromisoformat(a)) // MINUTE
            count += (size + width - 1) // width
        if count >= 200 and n >= 15:
            return day
    raise ValueError("INSUFFICIENT_HISTORY")


def combine(rows):
    return replace(
        rows[-1],
        open=rows[0].open,
        high=max(m.high for m in rows),
        low=min(m.low for m in rows),
        volume=sum(m.volume for m in rows),
        turnover=sum(m.turnover for m in rows),
    )


def first_end(bar, width):
    w = bar.session
    return w.start + (((bar.end - w.start) // MINUTE - 1) // width * width + 1) * MINUTE


def candles(minutes, five_ends, ends, width):
    block = []
    for m in bars(minutes, five_ends):
        if block and (
            block[-1].session != m.session or block[-1].end + 5 * MINUTE != m.end
        ):
            raise ValueError("NONCONTIGUOUS")
        block.append(m)
        if m.end in ends:
            if block[0].end - 4 * MINUTE != first_end(m, width):
                raise ValueError("INCOMPLETE_PERIOD")
            yield combine(block), block
            block = []
    if block:
        raise ValueError("UNFINISHED_PERIOD")


def exposure(bar, last_fill, minutes, width):
    if last_fill > bar.end:
        raise ValueError("FILL_AFTER_DECISION")
    if last_fill <= first_end(bar, width):
        return bar
    return combine(
        [
            minutes[last_fill + i * MINUTE]
            for i in range(1 + (bar.end - last_fill) // MINUTE)
        ]
    )


class Period(Context):
    def __init__(self, multiplier):
        super().__init__(multiplier)
        self.seconds = {}

    def reset(self, m, tick):
        super().reset(m, tick)
        self.elapsed = 0
        self.background = set(self.levels)

    def observe(self, block):
        for five in block:
            self.fives.append(five)
            self.elapsed += 5
            if self.elapsed == 15:
                self.background.update(
                    (max(x.high for x in self.fives), min(x.low for x in self.fives))
                )
            if len(self.fives) >= 5:
                h, l = turns(self.fives)
                if h:
                    self.background.add(self.fives[-3].high)
                if l:
                    self.background.add(self.fives[-3].low)
        self.levels = set(self.background)
        if self.elapsed > 30:
            self.gap = 0

    def abc(self, *args):
        if self.elapsed <= 90:
            super().abc(*args)

    def signals(self, *args):
        self.observe(self.pending)
        self.pending = []
        return super().signals(*args)

    def step(self, bar, block, tick, live):
        self.pending = block
        result = super().step(bar, False, tick, live)
        # The first bar, warmup and zero-volume bars skip Model.signals.
        # Discard Model's 15-observation range and keep the timed one.
        self.observe(self.pending)
        self.bucket.clear()
        return result

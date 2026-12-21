"""Research-only JM signal policies. Submission, fills, rolls and accounting stay native."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from guiyi_quant.newow.product_contracts import ActionKind
from guiyi_quant.newow.trend_band import _page_average

from .codec import digest
from .native_plus import AVAILABILITY, _bar_input
from .native_signal_bars import next_published_open
from .plus_inputs import MINUTE, local
from .rollover_native import NativeRollover, _Leg
from .rollover_trial import _require


@dataclass(frozen=True)
class Lines:
    known: datetime
    trend: Decimal
    yellow: bool
    lower: Decimal
    upper: Decimal

    def touches(self, minute, mode, holding):
        if self.known >= minute.end - MINUTE or minute.volume <= 0:
            return []
        causes = []
        if mode != 'newow_oscillation' and self.yellow == holding:
            if (minute.low < self.trend if holding else minute.high >= self.trend):
                causes.append('trend')
        if mode != 'newow_trend' and (minute.high >= self.upper if holding else minute.low <= self.lower):
            causes.append('oscillation')
        return causes


def lines(history):
    ten = list(history)[-10:]
    _require(len(ten) == 10 and len({b.physical_contract for b in ten}) == 1
             and all(b.completed for b in ten) and all(a.bar_end < b.bar_end for a, b in zip(ten, ten[1:])),
             'JM_LINE_PREFIX_INVALID')
    old = ten[1:]
    typical = tuple((float(b.close) + float(b.high) + float(b.low)) / 3 for b in ten)
    return Lines(local(ten[-1].bar_end) + AVAILABILITY,
                 sum(b.high + b.low + b.close for b in old) / 27,
                 float(ten[-1].close) >= _page_average(typical),
                 min(b.low for b in old), max(b.high for b in old))


class ExtendLeg(_Leg):
    """Carry an intent, never a live order, over the break."""
    def __init__(self, *args):
        super().__init__(*args)
        _require(self.config.product == 'jm' and self.config.signal_frequency == '60m'
                 and self.config.execution_delay_minutes == 0, 'JM_SCOPE')
        self.sessions = tuple(s for s in self.packet.sessions if self.config.start <= s.day <= self.through)
        self.intent = None

    def schedule(self, payload, attempt):
        _require(self.intent is None, 'JM_OVERLAPPING_INTENTS')
        opening = next_published_open(self.sessions, payload.available_at, 0)
        if opening is None:
            attempt['reason'] = 'END_OF_SEGMENT'
            return
        attempt.update(execution_trading_day=self.packet.minutes[opening + MINUTE].session.day.isoformat(),
                       carried=opening >= payload.session[1])
        self.intent = opening, payload, attempt

    def advance(self, at, *, trading):
        payload, count = self.pending, len(self.attempts)
        super().advance(at, trading=trading)
        if len(self.attempts) > count and self.attempts[-1]['reason'] == 'NO_SAME_SESSION_CANDIDATE':
            self.schedule(payload, self.attempts[-1])

    def handle_bar(self, context, bars):
        super().handle_bar(context, bars)
        if self.intent is not None:
            opening, payload, attempt = self.intent
            at = local(self.env.calendar_dt)
            _require(at <= opening and self.outstanding is None, 'JM_CALLBACK_CONFLICT')
            if at == opening:
                self.intent = None
                self.submit(ActionKind(attempt['action']), payload, at, attempt)


class TouchLeg(ExtendLeg):
    def __init__(self, *args):
        super().__init__(*args)
        self.history = deque(maxlen=10)
        self.levels = None
        self.bucket_used = False
        self.trace = []

    def advance(self, at, *, trading):
        if self.pending is None or self.pending.available_at > at:
            return
        bar = self.pending.bar.bar
        self.pending = None
        self.history.append(bar)
        if bar.observation_eligible:
            self.bars.append(dict(at=local(bar.bar_end).isoformat(), contract=self.contract,
                                  trading_day=bar.trading_day.isoformat(), open=str(bar.open),
                                  high=str(bar.high), low=str(bar.low), close=str(bar.close)))
        self.levels = lines(self.history) if len(self.history) == 10 else None
        self.bucket_used = False

    def handle_bar(self, context, bars):
        super().handle_bar(context, bars)
        stamp = local(self.env.calendar_dt)
        row = self.packet.minutes[stamp]
        if not self.config.start <= row.session.day <= self.through:
            return
        _require(self.levels is not None, 'JM_WARMUP')
        if stamp in self.signal_ends:
            self.trace.append(dict(end=stamp.isoformat(), contract=self.contract,
                                   known=self.levels.known.isoformat(), trend=str(self.levels.trend),
                                   yellow=self.levels.yellow, lower=str(self.levels.lower), upper=str(self.levels.upper)))
        if (self.bucket_used or self.intent or self.outstanding or self.index != self.manager.active
                or self.account_as_of > stamp - MINUTE):
            return
        holding = self.witness.open_fill is not None
        reasons = self.levels.touches(row, self.config.strategy_id, holding)
        if not reasons:
            return
        self.bucket_used = True
        payload = _bar_input([row], self.packet.dataset_revision, self.config, self.owner)
        action = 'CLEAR' if holding else 'BUILD'
        when = payload.available_at.isoformat()
        attempt = dict(action=action, contract=self.contract, trading_day=row.session.day.isoformat(),
                       signal_id=digest([self.run_id, self.contract, stamp.isoformat(), action]),
                       signal_bar_end=stamp.isoformat(), signal_available_at=when, effective_after=when,
                       signal_confirmed_at=when, signal_observed_at=stamp.isoformat(), reason='TOUCH',
                       trigger_sources=reasons, line_known_at=self.levels.known.isoformat(),
                       trigger_low=str(row.low), trigger_high=str(row.high), trigger_volume=row.volume)
        self.attempts.append(attempt)
        self.schedule(payload, attempt)


class ExtendRun(NativeRollover):
    leg_type = ExtendLeg

    def result(self, native):
        output = super().result(native)
        _require(all(leg.intent is None for leg in self.legs), 'JM_UNHANDLED_INTENT')
        output['report']['study_policy'] = 'jm60_extend_v1'
        return output


class TouchRun(ExtendRun):
    leg_type = TouchLeg

    def result(self, native):
        output = super().result(native)
        output['report'].update(study_policy='jm60_touch_v1', decision_policy='jm60_touch_v1',
                                lines=[row for leg in self.legs for row in leg.trace])
        return output

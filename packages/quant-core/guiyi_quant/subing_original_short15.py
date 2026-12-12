"""Offline execution of independently confirmed Original short protection."""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal

from . import subing_original_short14 as review
from .subing_original.account import ExecutionMinute, MinuteBatch, OpenRequest, OriginalAccount, SubmitExit, SubmitOpenings
from .subing_original.decision import DecisionState, apply_account_protection, apply_entry_cancellation, apply_fill
from .subing_original.entry import EntryIntent
from .subing_original.holding import PERIODS
from .subing_original_short_holding import OpeningDayHigh, ShortHoldingFrame, ShortPosition, apply_short_fill


POLICY = "subing_original_short_receipt_bridge_v15_3"
GIVEN = "GIVEN_RESEARCH_SHORT"
TICK = timedelta(microseconds=1)
MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class ArchivedDayClock:
    """Endpoints and session windows from the verified execution archive's day proof."""

    trading_day: date
    product: str
    contract: str
    frequency: str
    session_source_sha256: str
    sessions: tuple[tuple[datetime, datetime], ...]
    minute_ends: tuple[datetime, ...]
    management_ends: tuple[datetime, ...]

    def __post_init__(self):
        if (self.frequency not in ("5m", "15m", "30m", "60m") or type(self.trading_day) is not date
                or not self.product or not self.contract
                or len(self.session_source_sha256) != 64 or any(c not in "0123456789abcdef" for c in self.session_source_sha256)
                or not self.sessions
                or any(start.utcoffset() is None or end.utcoffset() is None or start >= end
                       or (end - start) % MINUTE != timedelta(0)
                       for start, end in self.sessions)
                or any(left[1] > right[0] for left, right in zip(self.sessions, self.sessions[1:]))):
            raise ValueError("SHORT15_ARCHIVED_CLOCK_SCOPE")
        width = int(self.frequency[:-1])
        minute_ends, management_ends = [], []
        for start, end in self.sessions:
            count = int((end - start) / MINUTE)
            minute_ends.extend(start + i * MINUTE for i in range(1, count + 1))
            management_ends.extend(start + min(i, count) * MINUTE for i in range(width, count + width, width))
        if self.minute_ends != tuple(minute_ends) or self.management_ends != tuple(management_ends):
            raise ValueError("SHORT15_ARCHIVED_SCHEDULE_CONFLICT")


class GivenShortReplay:
    """Research bridge for a trading-day calendar and minutes bound by the archive loader."""

    def __init__(self, account: OriginalAccount, product: str, contract: str, clock: ArchivedDayClock):
        if (account.policy.products != (product,) or (product, contract) != (clock.product, clock.contract)
                or account.tape or account.positions or account.fills
                or clock.frequency not in PERIODS):
            raise ValueError("SHORT15_REQUIRE_NEW_SCENARIO_ACCOUNT")
        self.account = account
        self.state = DecisionState(product, contract)
        self.clock = clock
        self.frequency = clock.frequency
        self.minutes: dict[datetime, ExecutionMinute] = {}
        self.position = None
        self.anchor = None
        self.opening = None

    def request_given_short(self, *, quantity: int, risk_stop: Decimal) -> OpenRequest:
        account, state = self.account, self.state
        known = account.marks.get(state.contract)
        if (self.opening is not None or known is None or account.last_at != known.execution.bar.bar_end
                or not known.active_rank1):
            raise ValueError("SHORT15_GIVEN_OPENING_CLOCK")
        end = known.execution.bar.bar_end
        trading_day = known.execution.bar.trading_day
        cutoff = known.received_at + TICK
        first_session_open = self.clock.sessions[0][0]
        prefix = tuple(self.minutes.values())
        if (end not in self.clock.management_ends or not first_session_open < end
                or any(not item.active_rank1 or item.received_at > known.received_at for item in prefix)):
            raise ValueError("SHORT15_PRE_ENTRY_DAY_PREFIX_UNPROVEN")
        identity = f"{account.run_id}:{GIVEN}:{end.isoformat()}"
        anchor = OpeningDayHigh(state.product, state.contract, identity, trading_day, end, known.received_at,
                                max(item.execution.bar.high for item in prefix), self.clock.session_source_sha256, True)
        opening = OpenRequest(identity, state.product, state.contract, "SHORT", quantity, cutoff, risk_stop, GIVEN)
        account.apply(SubmitOpenings(cutoff, (opening,)))
        self.opening, self.anchor = opening, anchor
        if state.contract in account.pending_opens:
            intent = EntryIntent(identity, state.product, state.contract, "SHORT", confirmed_at=cutoff,
                                 frequency=self.frequency, bar_end=end, trading_day=trading_day)
            self.state = replace(state, as_of=cutoff, pending_entry=intent)
        return opening

    def apply_minute(self, minute: ExecutionMinute) -> None:
        account, state = self.account, self.state
        bar = minute.execution.bar
        if (bar.product, bar.physical_contract) != (state.product, state.contract):
            raise ValueError("SHORT15_PHYSICAL_MINUTE_IDENTITY")
        index = len(self.minutes)
        active = next((s for s in self.clock.sessions if s[0] < bar.bar_end <= s[1]), None)
        day_close = self.clock.sessions[-1][1]
        if (bar.trading_day != self.clock.trading_day or index >= len(self.clock.minute_ends)
                or bar.bar_end != self.clock.minute_ends[index] or not minute.active_rank1
                or active is None or bar.session_open_at != active[0] or bar.session_close_at not in (active[1], day_close)):
            raise ValueError("SHORT15_ARCHIVED_MINUTE_CLOCK")
        fills, events = len(account.fills), len(account.order_events)
        account.apply(MinuteBatch((minute,)))
        self.minutes[bar.bar_end] = minute
        for event in account.order_events[events:]:
            if state.pending_entry and event.decision_id == state.pending_entry.decision_id and event.status in (
                "REJECTED", "EXPIRED", "CANCELLED",
            ):
                state = apply_entry_cancellation(state, event)
        for fill in account.fills[fills:]:
            if fill.action == "OPEN":
                state = apply_fill(state, fill)
                anchor = self.anchor if self.anchor.trading_day == fill.trading_day else None
                self.position = ShortPosition(state, fill.fill_at, fill.trading_day, anchor)
            else:
                self.position = apply_short_fill(self.position, fill)
                state = self.position.decision
        pending = account.pending_exits.get(state.contract)
        if pending is not None and pending != state.exit_state.pending:
            state = apply_account_protection(state, pending)
            self.position = replace(self.position, decision=state)
        owned = account.positions.get(state.contract)
        if (state.quantity != (owned.quantity if owned else 0)
                or pending != (state.exit_state.pending if state.exit_state else None)):
            raise ValueError("SHORT15_ACCOUNT_RECEIPT_DRIFT")
        self.state = state

    def review_completed(self, frame: ShortHoldingFrame):
        state, bar = self.state, frame.bar
        mark = self.account.marks.get(state.contract)
        ends = self.clock.management_ends
        if (self.position is None or mark is None or bar.bar_end not in ends or self.account.last_at != bar.bar_end
                or mark.execution.bar.bar_end != bar.bar_end or bar.close != mark.execution.bar.close
                or (bar.product, bar.contract, bar.frequency) != (state.product, state.contract, self.frequency)
                or self.account.day != frame.trading_day or bar.confirmed_at != mark.received_at + TICK):
            raise ValueError("SHORT15_MANAGEMENT_CLOCK_OR_CLOSE")
        index = ends.index(bar.bar_end)
        if not index or bar.previous_bar_end != ends[index - 1]:
            raise ValueError("SHORT15_PREVIOUS_MANAGEMENT_BAR")
        previous_end = ends[index - 1]
        previous_mark = self.minutes[previous_end]
        previous_start = previous_mark.execution.bar.session_open_at
        if index > 1:
            previous_start = max(previous_start, ends[index - 2])
        windows = (
            (previous_start, previous_end), (max(mark.execution.bar.session_open_at, previous_end), bar.bar_end),
        )
        spans = []
        for left, right in windows:
            expected = tuple(left + i * MINUTE for i in range(1, int((right - left) / MINUTE) + 1))
            if not expected or expected[-1] != right or any(at not in self.minutes for at in expected):
                raise ValueError("SHORT15_MANAGEMENT_MINUTE_COVERAGE")
            span = tuple(self.minutes[at] for at in expected)
            if any(item.received_at > span[-1].received_at for item in span):
                raise ValueError("SHORT15_MANAGEMENT_MINUTE_COVERAGE")
            spans.append(span)
        if (bar.previous_high != max(item.execution.bar.high for item in spans[0])
                or bar.previous_low != min(item.execution.bar.low for item in spans[0])
                or frame.previous_confirmed_at != previous_mark.received_at + TICK):
            raise ValueError("SHORT15_PREVIOUS_MANAGEMENT_BAR")
        result = review.review_short_holding(self.position, frame)
        if result.holding.status == "EXIT_INTENT":
            self.account.apply(SubmitExit(result.holding.exit))
        self.position = result.holding.position
        self.state = self.position.decision
        return result

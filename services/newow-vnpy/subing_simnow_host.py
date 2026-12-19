"""Foreground SimNow JM pilot. The normal observer remains read-only."""

import argparse
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from queue import Empty, Queue
import signal
import sqlite3
from threading import Event
from types import SimpleNamespace
from time import monotonic, sleep
from zoneinfo import ZoneInfo

import psycopg
from sqlalchemy.exc import SQLAlchemyError

from app.market_data.market_foundation_scope import LIVE_FINALIZATION_DELAY
from app.runtime_handover import runtime_directory
from app.subing_portfolio_journal import source_hashes
from app.simulation_center.config import read_config
from app.simulation_center.readback import Readback, ReadbackError, SECTIONS
from guiyi_quant.simnow_execution.credentials import CredentialError
from guiyi_quant.simnow_execution.settlement import SettlementConfirmation
from guiyi_quant.simnow_execution.supervisor import global_account_lock
from guiyi_quant.subing_decision import _digest
from simulation_observer import (
    PilotUnsent,
    QUERY_INTERVAL,
    QUERY_TIMEOUT,
    build_gateway,
    claim_workdir,
)
from subing_simnow import (
    EXECUTION_PROFILE,
    InstrumentVolume,
    Ledger,
    MARKET_DELAYS,
    MAX_AGE,
    MORNING_POLICY,
    AUTO_MORNING,
    morning_deadline,
    morning_open,
    Pilot,
    PilotError,
    VERSION,
    verify_baseline,
)
from subing_simnow_market import MarketDay, read_completed
from simnow_pilot_projection import execution_projection
from simnow_recovery import Recovery, diagnostic

SHANGHAI = ZoneInfo("Asia/Shanghai")
ALIAS = "simnow-first"
EFFECTIVE_DAY = date(2026, 12, 8)
SAMPLE_INTERVAL = timedelta(seconds=10)
# Only the shared pilot's four read-only sections get a slow-response window.
# Settlement, contract queries and the standalone observer keep their deadlines.
SLOW_QUERY_LIMIT = 20


class Cabinet:
    def __init__(self, gateway, messages, overflow, stop, day, config, pilot):
        self.gateway, self.messages, self.overflow = gateway, messages, overflow
        self.stop, self.day, self.config, self.pilot = stop, day, config, pilot
        self.query_after = monotonic()
        self.state = Readback()
        self.generation = 1
        self.sent_at = monotonic()
        self.native_code = None
        self.recovery = None
        self.outstanding = None

    def receive(self, timeout):
        if self.stop.is_set() or self.overflow.is_set():
            raise PilotError("SUBING_SIMNOW_SESSION_INTERRUPTED")
        if self.recovery:
            self.recovery.check_claim()
            if self.recovery.recovering:
                self.recovery.observe()
        try:
            message = self.messages.get(timeout=timeout)
        except Empty:
            return ()
        match message:
            case ("login_failed", stage, code):
                self.native_code = code
                if stage == "NATIVE_AUTH_REJECTED" and code == 7:
                    raise PilotError("NATIVE_AUTH_NOT_READY")
                raise PilotError(stage)
            case ("disconnected", code):
                self.native_code = code
                raise PilotError("SUBING_SIMNOW_CABINET_DISCONNECTED")
            case ("order_rejected", identity, code):
                if (
                    self.pilot
                    and self.pilot.claim
                    and self.pilot.claim["native_id"] == identity
                    and identity not in self.pilot.rejected
                ):
                    self.pilot.record(
                        "reject",
                        {
                            "native_id": identity,
                            "code": code,
                            "known_at": datetime.now(UTC).isoformat(),
                        },
                    )
                self.state.changed()
            case ("changed",):
                self.state.changed()
        return message

    def login(self):
        self.gateway.connect(self.config)
        deadline = monotonic() + 15
        while monotonic() < deadline:
            message = self.receive(0.25)
            if message and message[0] == "login":
                if message[1] != self.day.strftime("%Y%m%d"):
                    raise PilotError("SUBING_SIMNOW_CABINET_DAY_MISMATCH")
                self.state.login(self.generation, message[1])
                return
        raise PilotError("SUBING_SIMNOW_LOGIN_TIMEOUT")

    @property
    def native_session(self):
        td = self.gateway.td_api
        return dict(front_id=td.frontid, session_id=td.sessionid)

    @property
    def front(self):
        return self.config.front

    @property
    def result(self):
        return {
            "account_fingerprint": self.config.account_id,
            "trading_day": self.state.day,
        }

    @property
    def failed(self):
        return not self.gateway.td_api.login_status

    def query(self, kind):
        if kind not in {"settlement", "confirm"}:
            raise PilotError("SUBING_SIMNOW_SETTLEMENT_QUERY_INVALID")
        while monotonic() < self.query_after:
            self.receive(0.05)
        if self.stop.is_set():
            raise PilotError("SUBING_SIMNOW_SESSION_INTERRUPTED")
        request = self.gateway.pilot_settlement(confirm=kind == "confirm")
        self.query_after = monotonic() + QUERY_INTERVAL
        deadline = monotonic() + QUERY_TIMEOUT
        rows = []
        while monotonic() < deadline:
            match self.receive(0.25):
                case ("settlement", reqid, data, error, last) if reqid == request:
                    if error:
                        break
                    if data:
                        if (
                            data.get("BrokerID") != "9999"
                            or data.get("InvestorID") != self.config.user
                        ):
                            break
                        rows.append(data)
                    if last:
                        return rows
                case ("response_error", reqid, _, _) if reqid == request:
                    break
        raise PilotError("SUBING_SIMNOW_SETTLEMENT_UNPROVEN")

    def settle(self):
        proof = SettlementConfirmation(self, self.config.account_id, self.state.day)
        if not proof.read_confirmed():
            day = str(self.day)
            if day in self.pilot.settlement_attempts:
                raise PilotError("SUBING_SIMNOW_SETTLEMENT_RESULT_UNKNOWN")
            self.pilot.record("settlement_claim", {"day": day}, key=f"settlement:{day}")
            proof.confirm()
            # Audit only. A later login must still pass its own settlement query.
            self.pilot.record("settlement_confirmed", {
                "day": day, "source_id": proof.source_id, "proof": proof.diagnostic,
            }, key=f"confirmed:{day}")
        self.gateway.settled = True

    def instrument(self):
        while monotonic() < self.query_after:
            self.receive(0.05)
        request = self.gateway.pilot_instrument()
        self.query_after = monotonic() + QUERY_INTERVAL
        deadline = monotonic() + QUERY_TIMEOUT
        rows = []
        while monotonic() < deadline:
            match self.receive(0.25):
                case ("instrument", reqid, data, error, last) if reqid == request:
                    if error:
                        break
                    if data:
                        rows.append(data)
                    if last:
                        if len(rows) != 1:
                            break
                        row = rows[0]
                        if (
                            row["InstrumentID"].upper()
                            == self.pilot.target_identity["contract"]
                            and row["ExchangeID"] == "DCE"
                            and row["IsTrading"] == 1
                            and row["VolumeMultiple"] > 0
                            and Decimal(str(row["PriceTick"])) > 0
                        ):
                            return row, InstrumentVolume(
                                row["MinLimitOrderVolume"], row["MaxLimitOrderVolume"]
                            )
                        break
                case ("response_error", reqid, _, _) if reqid == request:
                    break
        raise PilotError("SUBING_SIMNOW_INSTRUMENT_UNPROVEN")

    def drain_query(self):
        # A timeout is local. CTP may still be processing this request. Only its
        # final callback frees this connection for a new, independent round.
        if not self.outstanding:
            return
        section, request = self.outstanding
        until = monotonic() + 0.25
        while monotonic() < until:
            message = self.receive(0.05)
            match message:
                case ("reply", kind, req, _, error, last, _, _) if (kind, req) == self.outstanding:
                    if error:
                        self.native_code = error
                        raise PilotError("SUBING_SIMNOW_NATIVE_QUERY_FAILED")
                    if last:
                        self.outstanding = None
                        diagnostic("LATE_REPLY", generation=self.generation, section=section,
                                   request_id=request, last=True)
                        return
                case ("response_error", req, code, _) if req == request:
                    self.native_code = code
                    raise PilotError("SUBING_SIMNOW_NATIVE_QUERY_FAILED")
        raise PilotError("SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT")

    def sample(self):
        self.drain_query()
        round_limit = monotonic() + MAX_AGE.total_seconds()
        self.state.begin(datetime.now(UTC))
        for section in SECTIONS:
            while monotonic() < self.query_after:
                self.receive(0.05)
            if monotonic() >= round_limit:
                raise PilotError("SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT")
            self.sent_at = monotonic()
            self.native_code = None
            try:
                self.gateway.query(section, self.state)
            except ReadbackError as exc:
                self.native_code = self.gateway.query_code
                # Only the synchronous return of a read-only ReqQry* has these meanings.
                if str(exc) == "NATIVE_QUERY_REJECTED":
                    reason = {
                        -1: "SUBING_SIMNOW_CABINET_DISCONNECTED",
                        -2: "NATIVE_QUERY_BACKLOG",
                        -3: "NATIVE_QUERY_RATE_LIMIT",
                    }.get(self.native_code)
                    if reason:
                        raise PilotError(reason) from None
                raise
            self.query_after = monotonic() + QUERY_INTERVAL
            self.outstanding = self.state.pending
            timeout = SLOW_QUERY_LIMIT if self.pilot is not None else QUERY_TIMEOUT
            deadline = min(round_limit, self.sent_at + timeout)
            slow = False
            while (remaining := deadline - monotonic()) > 0:
                message = self.receive(min(0.25, remaining))
                if self.recovery:
                    self.recovery.check_claim()
                elapsed = monotonic() - self.sent_at
                if not slow and elapsed >= QUERY_TIMEOUT:
                    slow = True
                    diagnostic("SLOW_QUERY", generation=self.generation, section=section,
                               request_id=self.state.pending[1], elapsed_ms=round(elapsed * 1000))
                match message:
                    case (
                        "reply",
                        kind,
                        request,
                        data,
                        error,
                        last,
                        fence,
                        observed_at,
                    ):
                        if self.state.pending != (kind, request):
                            diagnostic("LATE_REPLY", generation=self.generation, section=kind,
                                       request_id=request, last=last)
                            continue
                        self.native_code = error
                        if last:
                            self.outstanding = None
                        if monotonic() >= deadline and not error:
                            raise PilotError("SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT")
                        if self.state.reply(kind, request, data, error, last):
                            break
                    case ("response_error", request, code, _) if self.state.pending == (
                        section,
                        request,
                    ):
                        self.native_code = code
                        raise PilotError("SUBING_SIMNOW_NATIVE_QUERY_FAILED")
            else:
                raise PilotError("SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT")
        snapshot = self.state.complete(self.config.user, observed_at)
        self.gateway.check_fence(fence)
        (capital,) = self.state.rows["account"]
        for key, field in (
            ("frozen_margin", "FrozenMargin"),
            ("frozen_fee", "FrozenCommission"),
            ("previous_balance", "PreBalance"),
        ):
            value = Decimal(str(capital[field]))
            if not value.is_finite() or value < 0:
                raise PilotError("SUBING_SIMNOW_NATIVE_FUNDS_UNPROVEN")
            snapshot["account"][key] = str(value)
        return snapshot, fence

    def stable_sample(self):
        for attempt in range(3):
            try:
                pair = self.sample_pair()
                self.gateway.check_fence(self.sample_fence)
                return pair
            except (PilotError, ReadbackError) as error:
                if not self.recovery or attempt == 2 or str(error) not in {
                    "READBACK_CHANGED", "NATIVE_FENCE_CHANGED", "SUBING_SIMNOW_START_READBACK_CHANGED",
                }:
                    raise
                self.recovery.check_claim()
                diagnostic("PAIR_CHANGED", generation=self.generation, attempt=attempt + 1)

    def sample_pair(self):
        first, first_fence = self.sample()
        second, fence = self.sample()
        self.sample_fence = fence

        def facts(snapshot):
            return (
                snapshot["account"],
                *(
                    sorted(snapshot[k], key=lambda row: row["id"])
                    for k in ("positions", "orders", "fills")
                ),
            )

        if first_fence != fence or facts(first) != facts(second):
            raise PilotError("SUBING_SIMNOW_START_READBACK_CHANGED")
        return first, second


def try_resume_market(cabinet, writer, pilot, market, projection):
    now = datetime.now(UTC)
    if not market.active(now) or cabinet.stop.is_set():
        return None
    since = datetime.fromisoformat(pilot.market_pause["at"])
    try:
        bars = market.recovery_prefix(now, since)
        if not bars:
            return None
        first, second = cabinet.stable_sample()
        writer.publish(first, second)
        projection.flush("RECONCILING")
        for sample in (first, second):
            pilot.check_pause_sample(sample)
        # The prefix must still hold after the native queries. Drain through
        # the activation boundary without emitting a decision or capturing facts.
        cutoff = datetime.now(UTC)
        if not market.active(cutoff) or market.recovery_prefix(cutoff, since) != bars:
            return None
        if list(market.poll(cutoff, cutoff, None)):
            raise PilotError("SIMNOW_MARKET_WARMUP_CONFLICT")
        if market.index < len(market.minutes) and market.minutes[market.index] <= cutoff:
            return None
        market.require_recovery_before(cutoff)
    except PilotError as exc:
        if str(exc) in MARKET_DELAYS:
            return None
        raise
    cabinet.gateway.check_fence(cabinet.sample_fence)
    activated = datetime.now(UTC)
    if (cabinet.stop.is_set() or not market.active(activated)
            or activated.replace(second=0, microsecond=0) != cutoff.replace(second=0, microsecond=0)
            or not timedelta(0) <= activated - datetime.fromisoformat(second["observed_at"]) <= MAX_AGE):
        return None
    pilot.resume_market(bars, first, second, activated)
    cabinet.recovery.ready(activated)
    pilot.checkpoint(second)
    diagnostic("MARKET_RESUMED", day=str(market.day), after=activated.isoformat())
    return activated


def run_session(
    cabinet, writer, pilot, market, registry, expected_balance, *, capture=False, projection=None
):
    if pilot and (cabinet.recovery.recovering or pilot.needs_flat_day(market)):
        market.verify_session()
    if not pilot or cabinet.state.day is None:
        cabinet.login()
    if pilot:
        cabinet.recovery.report("RECONCILING")
    first, second = cabinet.stable_sample()
    if pilot is None or pilot.baseline is None:
        verify_baseline(second, market.day, expected_balance)
    if pilot and pilot.resume_flat_from:
        for snapshot in (first, second):
            verify_baseline(snapshot, market.day, expected_balance)
    writer.publish(first, second)
    if projection:
        projection.flush("RECONCILING")
    if pilot is None:
        print("SUBING_SIMNOW_RESET_VERIFIED", flush=True)
        return
    cabinet.gateway.check_fence(cabinet.sample_fence)
    instrument = None
    if pilot.needs_flat_day(market):
        proof = pilot.flat_day_proof(market, first, second)
        instrument, volume = cabinet.instrument()
        waited = wait_recovery_prefix(market, cabinet.recovery)
        if waited or datetime.now(UTC) - datetime.fromisoformat(second["observed_at"]) > MAX_AGE:
            first, second = cabinet.stable_sample()
            writer.publish(first, second)
            projection.flush("RECONCILING")
            proof = pilot.flat_day_proof(market, first, second)
        market.verify_session()
        now = datetime.now(UTC)
        activation = datetime.fromisoformat(second["observed_at"])
        if (not market.active(now) or cabinet.stop.is_set()
                or not timedelta(0) <= now - activation <= MAX_AGE
                or market.delayed_through and market.delayed_through > activation):
            raise PilotError("SIMNOW_ROLL_SESSION_ENDED")
        market.require_recovery_before(activation)
        cabinet.gateway.check_fence(cabinet.sample_fence)
        reason = "CONTRACT_ROLLED" if pilot.rolling else (
            "QUERY_RECHECKED" if pilot.query_recheck else "DELAYED_PREFIX_WARMED"
        )
        if getattr(pilot, "morning_pending", None):
            evidence = pilot.morning_pending
            if (market.context["sessions"] != evidence["sessions"]
                    or now >= morning_deadline(evidence)
                    or any(morning_bar(market, datetime.fromisoformat(bar["end"])) != bar
                           for bar in evidence["bars"])):
                raise PilotError("SIMNOW_MORNING_HANDOFF_INVALID")
        pilot.resume_flat_day(proof)
        diagnostic(reason, contract=market.contract, day=str(market.day))
    else:
        pilot.start(second)
    pilot.begin_market_day(market, second)
    if not pilot.market_pause:
        try:
            market.require_recovery_before(pilot.activation_after)
        except PilotError as exc:
            if str(exc) not in MARKET_DELAYS:
                raise
            cabinet.recovery.pause_market(str(exc), datetime.now(UTC))
    while not pilot.cabinet(second):
        cabinet.recovery.check_claim()
        first, second = cabinet.stable_sample()
        writer.publish(first, second)
        projection.flush("RECONCILING")
    if pilot.market_pause:
        for sample in (first, second):
            pilot.check_pause_sample(sample)
    if pilot.finished_day == str(market.day):
        raise PilotError("SUBING_SIMNOW_TRADING_DAY_ALREADY_CLOSED")
    if instrument is None:
        instrument, volume = cabinet.instrument()
    cabinet.gateway.bind_pilot_volume(str(market.day), volume)
    pilot.bind_volume(market.day, volume)
    if cabinet.stop.is_set():
        return
    cabinet.settle()
    after = pilot.activation_after
    if pilot.latest:
        after = max(after, datetime.fromisoformat(pilot.latest["technical"]["at"]))
    else:
        after = max(after, datetime.now(UTC))
    if cabinet.recovery.recovering and not pilot.market_pause:
        try:
            wait_recovery_prefix(market, cabinet.recovery)
            market.require_recovery_before(pilot.activation_after)
        except PilotError as exc:
            if str(exc) not in MARKET_DELAYS:
                raise
            cabinet.recovery.pause_market(str(exc), datetime.now(UTC))
        market.verify_session()
    cabinet.gateway.check_fence(cabinet.sample_fence)
    cabinet.recovery.ready(after)
    print(f"SUBING_SIMNOW_EXECUTION_STARTED {market.contract}", flush=True)
    while not cabinet.stop.is_set():
        try:
            sample, fence = cabinet.sample()
        except ReadbackError as exc:
            if str(exc) in {"READBACK_CHANGED", "NATIVE_FENCE_CHANGED"}:
                if cabinet.failed:
                    raise PilotError("SUBING_SIMNOW_CABINET_DISCONNECTED") from None
                cabinet.recovery.check_claim()
                continue
            raise
        writer.publish(sample)
        reconciled = False
        try:
            claimed = pilot.claim
            if not pilot.cabinet(sample):
                cabinet.recovery.check_claim()
                continue
            if claimed:
                if cabinet.recovery.recovering:
                    cabinet.recovery.ready(after)
                fills = [
                    fill
                    for fill in sample["fills"]
                    if fill["order_id"] == claimed["native_id"]
                ]
                order = next(
                    (row for row in sample["orders"] if row["id"] == claimed["native_id"]),
                    None,
                )
                print(
                    json.dumps(
                        {
                            "event": "SIMNOW_ORDER_RECONCILED",
                            "strategy": claimed.get("strategy"),
                            "decision_id": claimed["decision_id"],
                            "native_order_id": claimed["native_id"],
                            "order": order,
                            "fills": fills,
                            "positions": sample["positions"],
                            "observed_at": sample["observed_at"],
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            now = datetime.now(UTC)
            for body in cabinet.recovery.poll(now, after):
                terms = body["execution"]["facts"]
                if Decimal(terms["tick_size"]) != Decimal(
                    str(instrument["PriceTick"])
                ) or Decimal(terms["multiplier"]) != Decimal(instrument["VolumeMultiple"]):
                    raise PilotError("SUBING_SIMNOW_INSTRUMENT_CONFLICT")
                pilot.observe(body, sample, datetime.now(UTC))
            now = datetime.now(UTC)
            cabinet.gateway.check_fence(fence)
            if pilot.market_pause:
                pilot.check_pause_sample(sample)
            pilot.checkpoint(sample)
            reconciled = True
        finally:
            # Even a conflict must leave the last native round visible. No retry on PG failure.
            if projection:
                status = "RECONCILING"
                if reconciled and not pilot.market_pause:
                    status = None if market.active(now) else "WAITING_SESSION"
                projection.flush(status)
        if cabinet.stop.is_set():
            return
        if pilot.market_pause:
            if (cabinet.recovery.auto_morning and now >= datetime.fromisoformat(market.context["day_end"])):
                # A paused close cannot be promoted to a normal day_end or traded at night.
                raise PilotError(pilot.market_pause["reason"])
            resumed = try_resume_market(cabinet, writer, pilot, market, projection)
            if resumed:
                after = resumed
                continue
            if not market.active(now):
                # A late final minute cannot be traded. Keep the pause across the break.
                try:
                    market.recovery_prefix(now, datetime.fromisoformat(pilot.market_pause["at"]))
                    list(market.poll(now, now, registry))
                except PilotError as exc:
                    if str(exc) not in MARKET_DELAYS:
                        raise
                    if now >= datetime.fromisoformat(market.context["day_end"]) + timedelta(minutes=2):
                        raise
        if now >= datetime.fromisoformat(
            market.context["day_end"]
        ) and market.index == len(market.minutes):
            pilot.record(
                "day_end", {"day": str(market.day)}, key=f"day-end:{market.day}"
            )
            return
        if overnight_break(market, now):
            print("SIMNOW_SHARED_SESSION_COMPLETE", flush=True)
            return
        now = datetime.now(UTC)
        if market.active(now) and not cabinet.stop.is_set():
            action = pilot.prepare(sample, now)
            if action:
                action["native_id"] = cabinet.gateway.pilot_identity(
                    str(market.day), pilot.unsent_orders
                )
                projection.status("RECONCILING", None)
                pilot.claim_order(action, now)
                sent_at = datetime.now(UTC)
                try:
                    if (
                        cabinet.stop.is_set()
                        or not market.active(sent_at)
                        or sent_at - datetime.fromisoformat(action["bar_end"]) > MAX_AGE
                        or sent_at - datetime.fromisoformat(sample["observed_at"])
                        > MAX_AGE
                    ):
                        raise PilotUnsent("SUBING_SIMNOW_CLAIM_EXPIRED_UNSENT")
                    cabinet.gateway.submit_pilot(
                        action, str(market.day), fence, pilot.unsent_orders, stop=cabinet.stop
                    )
                except PilotUnsent as exc:
                    pilot.resolve(datetime.now(UTC), unsent=str(exc))
                except ReadbackError as exc:
                    if str(exc) != "SUBING_SIMNOW_SUBMISSION_UNPROVEN":
                        raise
                    # Keep the claim and query its original native identity. Never resend.
                    cabinet.recovery.failed(cabinet, str(exc))
                    cabinet.recovery.transition("RECONCILING")
                continue
        until = datetime.fromisoformat(sample["observed_at"]) + SAMPLE_INTERVAL
        while datetime.now(UTC) < until and not cabinet.stop.is_set():
            if cabinet.receive(0.25):
                break


def overnight_break(market, now):
    """Exit between night and day only after processing the last due endpoint."""
    windows = market.context["sessions"]
    for (_, end), (start, _) in zip(windows, windows[1:]):
        close, reopen = datetime.fromisoformat(end), datetime.fromisoformat(start)
        if close <= now < reopen and reopen - close > timedelta(hours=3):
            return market.index > 0 and market.minutes[market.index - 1] == close
    return False


def verify_live_prefix(market):
    now = datetime.now(UTC)
    rows, _ = read_completed(market.stream, market.day, market.contexts, "0-0")
    due = now - LIVE_FINALIZATION_DELAY
    expected = {
        (end, "jm", frequency)
        for frequency, endpoints in market.ends.items()
        for end in endpoints
        if end <= due
    }
    if any(
        at <= now and event.confirmed_at > now for (at, _, _), event in rows.items()
    ):
        raise PilotError("PORTFOLIO_OBSERVATION_FROM_FUTURE")
    missing = expected - rows.keys()
    if isinstance(market, MarketDay):
        market.load_prefix(missing, now, rows)
    else:
        market.load_recovered_warmup(missing, now)
    market.delayed_through = max(
        (event.confirmed_at for event in rows.values() if not event.notification_eligible),
        default=None,
    )
    last = max(
        (
            at
            for (at, _, frequency), event in rows.items()
            if frequency == "1m" and event.notification_eligible and event.confirmed_at <= now
        ),
        default=None,
    )
    if last is None:
        raise PilotError("SIMNOW_SHARED_AWAITING_FIRST_COMPLETED_MINUTE")
    if any(at >= last and not event.notification_eligible
           for (at, _, _), event in rows.items()):
        raise PilotError("SIMNOW_SHARED_COMPLETED_PREFIX_PENDING")
    if market.active(now) and now - last > timedelta(minutes=2):
        raise PilotError("SIMNOW_SHARED_COMPLETED_MINUTE_STALE")
    if missing:
        print(
            "SIMNOW_SHARED_RECOVERED_WARMUP "
            + ", ".join(
                f"{frequency}@{end.isoformat()}"
                for end, _, frequency in sorted(missing)
            ),
            flush=True,
        )
    print(f"SIMNOW_SHARED_COMPLETED_MINUTE {last.isoformat()}", flush=True)


def wait_recovery_prefix(market, recovery):
    deadline = monotonic() + 480
    waited = False
    while not recovery.stop.is_set():
        try:
            verify_live_prefix(market)
            return waited
        except PilotError as exc:
            if monotonic() >= deadline or str(exc) not in {
                "SIMNOW_SHARED_COMPLETED_MINUTE_STALE",
                "SIMNOW_SHARED_AWAITING_FIRST_COMPLETED_MINUTE",
                "SIMNOW_SHARED_COMPLETED_PREFIX_PENDING",
            }:
                raise
            waited = True
            recovery.wait("RECONCILING", 3)
    raise PilotError("SUBING_SIMNOW_SESSION_INTERRUPTED")


def wait_for_market(day, deadline):
    last_reason = None
    while datetime.now(UTC) < deadline:
        market = None
        try:
            market = MarketDay(day)
            if not market.active(datetime.now(UTC)):
                raise PilotError("SIMNOW_SHARED_WAITING_FOR_OPEN")
            verify_live_prefix(market)
            return market
        except ValueError as exc:
            if market is not None:
                market.close()
            reason = str(exc)
            if reason not in {
                "PORTFOLIO_OWNER_MAPPING_MISSING",
                "PORTFOLIO_INITIAL_PREFIX_INCOMPLETE",
                "SIMNOW_SHARED_WAITING_FOR_OPEN",
                "SIMNOW_SHARED_COMPLETED_PREFIX_PENDING",
                "SIMNOW_SHARED_AWAITING_FIRST_COMPLETED_MINUTE",
                "SIMNOW_SHARED_COMPLETED_MINUTE_STALE",
            }:
                raise
            if reason != last_reason:
                print(f"SIMNOW_SHARED_MARKET_WAIT {reason}", flush=True)
                last_reason = reason
        except Exception:
            if market is not None:
                market.close()
            raise
        sleep(min(15, max(0, (deadline - datetime.now(UTC)).total_seconds())))
    raise PilotError(
        f"SIMNOW_SHARED_MARKET_WAIT_EXPIRED {last_reason or 'NOT_STARTED'}"
    )


def read_dedicated_account(config_path, workdir):
    if workdir != runtime_directory() / "simnow-jm-shared-pilot":
        raise PilotError("SIMNOW_SHARED_WORKDIR_NOT_DEDICATED")
    print("SIMNOW_KEYCHAIN_CHECK", flush=True)
    config = read_config(config_path)
    if config.alias != ALIAS or config.deployment is not None:
        raise PilotError("SUBING_SIMNOW_ACCOUNT_NOT_DEDICATED")
    print("SIMNOW_KEYCHAIN_READY", flush=True)
    return config


def execution_code():
    code = source_hashes()
    root = Path(__file__).resolve().parents[2]
    for dependency in (
        "services/quant-api/app/compute_runtime/owned_live.py",
        "services/quant-api/app/htdy_execution.py",
        "services/quant-api/app/market_data/htdy_observation.py",
        "services/quant-api/app/market_data/market_read_service.py",
        "packages/quant-core/guiyi_quant/htdy_execution.py",
        "packages/quant-core/guiyi_quant/reference_trading/htdy.py",
    ):
        code[dependency] = sha256((root / dependency).read_bytes()).hexdigest()
    for name in (
        "subing_simnow.py",
        "subing_simnow_host.py",
        "subing_simnow_market.py",
        "simulation_observer.py",
        "simnow_pilot_projection.py",
        "simnow_continuous.py",
        "simnow_recovery.py",
        "simnow_statement.py",
    ):
        code[name] = sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
    return _digest(code)


def morning_bar(market, end):
    event = market._verified.get((end, "jm", "1m"))
    if not event:
        raise PilotError("SIMNOW_MORNING_PREFIX_CHANGED")
    return dict(end=end.isoformat(), id=event.observation_id, stream=event.stream_id,
                received=event.raw_received_at.isoformat(), confirmed=event.confirmed_at.isoformat(),
                eligible=event.notification_eligible, original=_digest(event.to_json()))


def finish_morning(pilot, target, market, acknowledgement, projection, factory, stop,
                   generation, opened, statement, evidence):
    # Remain under the original account lock. The pre-open connection is already closed.
    limit = opened + timedelta(minutes=8)
    until = monotonic() + (limit - datetime.now(UTC)).total_seconds()
    bars = None
    while not stop.is_set() and monotonic() < until:
        now = datetime.now(UTC)
        if now >= limit:
            break
        if now >= opened + timedelta(minutes=2) + LIVE_FINALIZATION_DELAY:
            bars = market.recovery_prefix(now, opened)
            if bars:
                break
        stop.wait(2)
    if not bars or stop.is_set() or datetime.now(UTC) >= limit:
        raise PilotError("SIMNOW_MORNING_PREFIX_TIMEOUT")
    engine, cabinet = factory(generation)
    try:
        cabinet.login()
        first, second = cabinet.stable_sample()
        cabinet.gateway.check_fence(cabinet.sample_fence)
        pilot.ledger.publish(first, second)
        projection.flush("MANUAL_REQUIRED")
        if market.recovery_prefix(datetime.now(UTC), opened) != bars:
            raise PilotError("SIMNOW_MORNING_PREFIX_CHANGED")
        evidence["bars"] = [morning_bar(market, end) for end in bars]
        evidence["digest"] = _digest(evidence)
        cabinet.gateway.check_fence(cabinet.sample_fence)
        if stop.is_set():
            raise PilotError("SUBING_SIMNOW_SESSION_INTERRUPTED")
        pilot.reconcile_statement(acknowledgement, target, market, statement, datetime.now(UTC),
                                  morning=evidence)
        print("SIMNOW_MORNING_CLOSE_VERIFIED", flush=True)
    finally:
        engine.close()


def close_interruption(pilot, target, market, acknowledgement, projection, factory, stop, *,
                       cross_day=False, morning=False, automatic=False):
    """Read-only cabinet handoff, never confirm settlement or run the order loop."""
    held = pilot.recovery
    if automatic and (not morning or pilot.rolling or not pilot.auto_morning_eligible() or target != pilot.identity):
        raise PilotError("SIMNOW_MORNING_INELIGIBLE")
    if (not acknowledgement or held.get("hold") != acknowledgement
            or held.get("phase") != "MANUAL_REQUIRED"
            or not automatic and (held.get("failure") or {}).get("reason") != "SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION"
            or not pilot.latest or market.contract != pilot.identity["contract"]
            or (market.context["previous"] if cross_day else str(market.day)) != pilot.latest["technical"]["trading_day"]
            or pilot.halt or pilot.claim or pilot.deferred or (pilot.known_fills and not automatic) or pilot.position_quantity
            or pilot.opening_order or pilot.position_owner or pilot.position_side or pilot.htdy_side
            or pilot.htdy_exit_signal or (not automatic and (pilot.htdy_signal or pilot.htdy_target or pilot.pending_signal))
            or (pilot.model and pilot.model.pending) or stop.is_set()):
        raise PilotError("SIMNOW_DELAYED_CLOSE_UNPROVEN")
    now = datetime.now(UTC)
    if morning:
        first_open = datetime.fromisoformat(market.context["first_open"])
        index = 0 if automatic and first_open.astimezone(SHANGHAI).date() == market.day else 1
        opened = morning_open(market.day, market.context["sessions"], market.context["first_open"],
                              pilot.latest["schedule"]["next_open"], day_index=index)
        if (not cross_day or not opened - timedelta(minutes=15) <= now < opened
                or datetime.fromisoformat(pilot.latest["sessions"][-1][1])
                >= datetime.fromisoformat(market.context["first_open"])):
            raise PilotError("SIMNOW_STATEMENT_WINDOW_INVALID")
        if index:
            verify_live_prefix(market)
        elif any(end <= now for end in market.minutes):
            raise PilotError("SIMNOW_MORNING_SESSION_INVALID")
    elif cross_day:
        deadline = datetime.fromisoformat(market.context["first_open"])
        if not (datetime.fromisoformat(pilot.latest["sessions"][-1][1]) < now < deadline
                and deadline - now <= timedelta(hours=2)):
            raise PilotError("SIMNOW_STATEMENT_WINDOW_INVALID")
    elif (now.astimezone(SHANGHAI).date() != market.day
            or not datetime.fromisoformat(market.context["day_end"]) <= now
            < datetime.fromisoformat(market.context["next_open"])):
        raise PilotError("SIMNOW_DELAYED_CLOSE_WINDOW_INVALID")
    market.verify_session()
    generation = max(held["generation"], pilot.ledger.db.execute(
        "SELECT max(json_extract(payload, '$.generation')) FROM cabinet_samples"
    ).fetchone()[0]) + 1
    if morning and (stop.is_set() or datetime.now(UTC) >= opened):
        raise PilotError("SIMNOW_STATEMENT_WINDOW_INVALID")
    engine, cabinet = factory(generation)
    try:
        cabinet.login()
        if cross_day:
            while monotonic() < cabinet.query_after:
                cabinet.receive(0.05)
            statement = cabinet.gateway.previous_statement(date.fromisoformat(market.context["previous"]), stop)
            cabinet.query_after = monotonic() + QUERY_INTERVAL
        first, second = cabinet.stable_sample()
        cabinet.gateway.check_fence(cabinet.sample_fence)
        pilot.ledger.publish(first, second)
        projection.flush("MANUAL_REQUIRED")
        market.verify_session()
        cabinet.gateway.check_fence(cabinet.sample_fence)
        if stop.is_set():
            raise PilotError("SUBING_SIMNOW_SESSION_INTERRUPTED")
        if morning:
            evidence = dict(policy=MORNING_POLICY, sessions=market.context["sessions"], bars=[],
                            metadata_hash=market.context["metadata_hash"],
                            preopen=[first["observed_at"], second["observed_at"]])
            if automatic:
                evidence.update(policy=AUTO_MORNING, day_index=index)
            pilot.reconcile_statement(acknowledgement, target, market, statement, datetime.now(UTC),
                                      morning=evidence, preflight=True)
            print("SIMNOW_MORNING_PREOPEN_VERIFIED_LOCKED", flush=True)
        elif cross_day:
            pilot.reconcile_statement(acknowledgement, target, market, statement, datetime.now(UTC))
        else:
            if datetime.now(UTC) >= datetime.fromisoformat(market.context["next_open"]):
                raise PilotError("SIMNOW_DELAYED_CLOSE_WINDOW_INVALID")
            pilot.seal_delayed_session(acknowledgement, target, market, datetime.now(UTC))
        if not morning:
            projection.flush("WAITING_SESSION")
    finally:
        engine.close()
    if morning:
        finish_morning(pilot, target, market, acknowledgement, projection, factory, stop,
                       generation + 1, opened, statement, evidence)


def main(argv=None, *, morning_request=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--market-check", action="store_true")
    modes.add_argument("--verify-reset", action="store_true")
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--seal-delayed-from", help="exact held execution digest for one flat close")
    modes.add_argument("--reconcile-statement-from", help="held execution digest, before the next session")
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--expected-balance", type=Decimal)
    parser.add_argument("--account-config", type=Path)
    parser.add_argument("--workdir", type=Path)
    continuation = parser.add_mutually_exclusive_group()
    continuation.add_argument(
        "--adopt-empty-run-from",
        help="original code digest for the existing SimNow ledger before its first order",
    )
    continuation.add_argument(
        "--resume-flat-run-from",
        help="last execution code digest of the existing flat SimNow ledger with no orders",
    )
    parser.add_argument(
        "--facts-registry",
        type=Path,
        default=runtime_directory() / "subing-paper" / "facts",
    )
    parser.add_argument("--capture-facts", action="store_true")
    parser.add_argument("--acknowledge-hold", help="exact operator-reviewed incident id")
    parser.add_argument(
        "--wait-market-until",
        type=datetime.fromisoformat,
        help="read-only pre-open watch, then start only with complete input",
    )
    args = parser.parse_args(argv)
    cross_day = args.reconcile_statement_from is not None
    if morning_request is not None and not cross_day:
        parser.error("morning check requires statement reconciliation")
    if cross_day:
        args.seal_delayed_from = args.reconcile_statement_from
    if args.seal_delayed_from is not None and (
        not args.seal_delayed_from or not args.acknowledge_hold or args.capture_facts or args.wait_market_until
    ):
        parser.error("a delayed close requires an explicit incident and no live options")
    if (args.adopt_empty_run_from or args.resume_flat_run_from) and not args.run:
        parser.error("ledger continuation requires --run")
    if not args.market_check and (
        args.expected_balance is None
        or not args.expected_balance.is_finite()
        or args.expected_balance <= 0
        or not args.account_config
        or not args.workdir
    ):
        parser.error(
            "a positive expected balance, private account config and workdir are required"
        )
    market = None
    try:
        now = datetime.now(UTC)
        if not args.market_check and (
            now.astimezone(SHANGHAI).date() < EFFECTIVE_DAY or args.day < EFFECTIVE_DAY
        ):
            raise PilotError("SUBING_SIMNOW_EFFECTIVE_DAY_NOT_CURRENT")
        config = None
        if args.wait_market_until:
            deadline = args.wait_market_until
            if (
                not args.run
                or deadline.utcoffset() is None
                or not timedelta(0) < deadline - now <= timedelta(hours=2)
            ):
                raise PilotError("SIMNOW_SHARED_MARKET_WAIT_INVALID")
            config = read_dedicated_account(args.account_config, args.workdir)
            market = wait_for_market(args.day, deadline)
        elif args.verify_reset:
            # The cabinet reset can be checked even if the Market prerequisites are missing.
            market = SimpleNamespace(day=args.day, contract=None)
        else:
            market = MarketDay(args.day)
        if args.market_check:
            print(f"SIMNOW_SHARED_RANK1_AND_WARMUP_READY {market.contract}", flush=True)
            verify_live_prefix(market)
            print(f"SIMNOW_SHARED_MARKET_INPUTS_READY {market.contract}")
            return 0
        if args.run and not datetime.fromisoformat(
            market.context["first_open"]
        ) <= datetime.now(UTC) < datetime.fromisoformat(market.context["day_end"]):
            raise PilotError("SUBING_SIMNOW_MARKET_DAY_NOT_CURRENT")
        if args.run and not args.wait_market_until:
            verify_live_prefix(market)
        if version("vnpy") != "4.4.0" or version("vnpy-ctp") != "6.7.7.2":
            raise PilotError("SUBING_SIMNOW_NATIVE_SDK_UNPROVEN")
        if config is None:
            config = read_dedicated_account(args.account_config, args.workdir)
        stop = Event()
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        previous_book = args.workdir / "subing-simnow.sqlite3"
        if (args.run or args.seal_delayed_from) and (previous_book.exists() or previous_book.is_symlink()):
            raise PilotError("SIMNOW_SHARED_PREVIOUS_PILOT_LEDGER_PRESENT")
        if args.seal_delayed_from and not (args.workdir / "jm-shared-simnow.sqlite3").is_file():
            raise PilotError("SIMNOW_DELAYED_CLOSE_UNPROVEN")
        identity = dict(
            version=VERSION,
            run_id=f"{VERSION}:{EFFECTIVE_DAY}",
            day=str(EFFECTIVE_DAY),
            account_key=_digest(config.account_id),
            contract=market.contract,
            code=execution_code() if args.run or args.seal_delayed_from else _digest({}),
            balance=format(args.expected_balance.normalize(), "f"),
            execution_profile=EXECUTION_PROFILE,
        )
        with (
            global_account_lock(config.account_id),
            claim_workdir(args.workdir, config.alias),
            Ledger(
                args.workdir / "jm-shared-simnow.sqlite3",
                account_key=identity["account_key"],
            ) as ledger,
        ):
            pilot = (
                Pilot(
                    ledger,
                    dict(identity, code=args.seal_delayed_from) if args.seal_delayed_from else identity,
                    adopt_empty_from=args.adopt_empty_run_from,
                    resume_flat_from=args.resume_flat_run_from,
                )
                if args.run or args.seal_delayed_from
                else None
            )
            from simnow_continuous import matches_policy, standing_policy
            policy = standing_policy(args.workdir) if pilot else None
            enabled = matches_policy(policy, identity)
            automatic = bool(morning_request and morning_request.get("policy") == AUTO_MORNING)
            if morning_request and "handoff" in morning_request and (
                    not enabled or morning_request["incident"] != policy["after"]
                    or morning_request["handoff"] != policy["pending_sha256"]):
                raise PilotError("SIMNOW_MORNING_APPROVAL_CHANGED")
            if automatic and (not enabled or morning_request["incident"] <= policy["after"]
                              or not pilot.auto_morning_eligible()):
                raise PilotError("SIMNOW_MORNING_INELIGIBLE")
            if pilot and pilot.morning_pending:
                raise PilotError("SIMNOW_MORNING_HANDOFF_INTERRUPTED")
            if morning_request is not None:
                if (identity["code"] != morning_request["code"] or str(market.day) != morning_request["day"]
                        or ledger.db.execute("SELECT max(sequence) FROM events").fetchone()[0]
                        != morning_request["incident"]
                        or sha256((args.workdir / "jm-shared-simnow.sqlite3").read_bytes()).hexdigest()
                        != morning_request["book"]):
                    raise PilotError("SIMNOW_MORNING_APPROVAL_CHANGED")
            with execution_projection(config, args.workdir, ledger, pilot, args.expected_balance,
                                      acknowledgement=args.acknowledge_hold) as projection:
                print(f"SIMNOW_CABINET_READBACK_START {args.day}", flush=True)
                def factory(generation):
                    messages, overflow = Queue(maxsize=8192), Event()
                    engine, gateway = build_gateway(
                        messages, overflow, single_connection=True, subing_contract=market.contract,
                    )
                    cabinet = Cabinet(gateway, messages, overflow, stop, args.day, config, pilot)
                    cabinet.generation = generation
                    return engine, cabinet

                if args.seal_delayed_from:
                    close_interruption(pilot, identity, market, args.acknowledge_hold, projection, factory, stop,
                                       cross_day=cross_day, morning=morning_request is not None,
                                       automatic=automatic)
                    if morning_request is None:
                        return
                    # Continue under the same account, projection and workdir locks with the
                    # same verified market prefix. A crash before query_warmup is fail-closed.
                    if not pilot.morning_pending or stop.is_set():
                        raise PilotError("SIMNOW_MORNING_HANDOFF_INTERRUPTED")
                    args.acknowledge_hold = None
                    args.capture_facts = True
                if pilot is None:
                    engine, cabinet = factory(1)
                    try:
                        run_session(cabinet, ledger, None, market, args.facts_registry, args.expected_balance)
                    finally:
                        engine.close()
                    return

                recovery = Recovery(pilot, market, projection, stop, args.facts_registry, args.capture_facts)
                recovery.auto_morning = enabled

                def session(cabinet):
                    cabinet.recovery = recovery
                    run_session(cabinet, ledger, pilot, market, args.facts_registry,
                                args.expected_balance, capture=args.capture_facts, projection=projection)

                recovery.run(factory, session, args.acknowledge_hold)
    except (PilotError, ReadbackError, CredentialError) as exc:
        parser.exit(1, str(exc) + "\n")
    except ValueError as exc:
        reason = str(exc)
        if (
            reason.startswith("PORTFOLIO_")
            and reason.isascii()
            and reason.replace("_", "").isalnum()
        ):
            parser.exit(1, reason + "\n")
        parser.exit(1, "SUBING_SIMNOW_INPUT_OR_STORAGE_UNAVAILABLE\n")
    except (
        ImportError,
        InvalidOperation,
        KeyError,
        OSError,
        SQLAlchemyError,
        psycopg.Error,
        sqlite3.Error,
    ):
        parser.exit(1, "SUBING_SIMNOW_INPUT_OR_STORAGE_UNAVAILABLE\n")
    finally:
        if isinstance(market, MarketDay):
            market.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

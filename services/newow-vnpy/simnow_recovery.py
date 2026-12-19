"""Bounded recovery for the single-owner JM execution process."""

from datetime import UTC, datetime, timedelta
import json
from time import monotonic
from uuid import uuid4

from app.simulation_center.readback import ReadbackError
from subing_simnow import AUTO_MORNING, MARKET_DELAYS, PilotError

QUERY_DELAYS = (3, 10)
CONNECTION_DELAYS = (15, 60, 180)
QUERY_TRANSIENT = {
    "SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT", "NATIVE_QUERY_BACKLOG", "NATIVE_QUERY_RATE_LIMIT",
}
TRANSIENT = QUERY_TRANSIENT | {
    "SUBING_SIMNOW_CABINET_DISCONNECTED", "SUBING_SIMNOW_LOGIN_TIMEOUT", "NATIVE_AUTH_NOT_READY",
}
UNKNOWN_ORDER_TIMEOUT = timedelta(seconds=35)


def next_attempt(reason, queries, connections):
    if reason in QUERY_TRANSIENT and queries < len(QUERY_DELAYS):
        return "QUERY_RETRY", QUERY_DELAYS[queries]
    if reason in TRANSIENT and connections < len(CONNECTION_DELAYS):
        return "RECONNECTING", CONNECTION_DELAYS[connections]
    return "MANUAL_REQUIRED", None


def diagnostic(event, **fields):
    print("SIMNOW_SHARED " + json.dumps(
        dict(event=event, at=datetime.now(UTC).isoformat(), **fields),
        separators=(",", ":"),
    ), flush=True)


class Recovery:
    """Own retries inside the existing account, ledger and projection locks."""

    def __init__(self, pilot, market, projection, stop, registry, capture):
        self.pilot = pilot
        self.market = market
        self.projection = projection
        self.stop = stop
        self.registry = registry
        self.capture = capture
        previous = pilot.recovery
        self.generation = previous.get("generation", 0)
        self.connections = previous.get("connections", 0)
        self.queries = previous.get("queries", 0)
        self.failure = previous.get("failure")
        self.next_poll = 0
        self.auto_morning = False
        self.manual_claim_check = None
        self.after = None
        if pilot.activation_after and not pilot.resume_flat_from and not pilot.needs_flat_day(market):
            self.after = pilot.activation_after
            if pilot.latest:
                self.after = max(self.after, datetime.fromisoformat(pilot.latest["technical"]["at"]))
            if pilot.audit_through:
                self.after = max(self.after, pilot.audit_through)
            if pilot.deferred:
                self.after = max(self.after, *(datetime.fromisoformat(b["technical"]["at"])
                                               for b in pilot.deferred.values()))
        self.watch_only = self.after is None
        if self.watch_only:
            self.after = datetime.now(UTC)
        self.recovering = False

    def transition(self, phase, *, retry_at=None, hold=None):
        state = dict(phase=phase, generation=self.generation, connections=self.connections,
                     queries=self.queries, failure=self.failure, hold=hold,
                     changed_at=datetime.now(UTC).isoformat(),
                     resume_after=self.pilot.resume_after.isoformat() if self.pilot.resume_after else None)
        if (self.auto_morning and hold and self.failure and self.failure.get("reason") in MARKET_DELAYS
                and not self.watch_only and not self.pilot.rolling
                and self.pilot.auto_morning_eligible(dict(state, morning_policy=AUTO_MORNING))):
            state["morning_policy"] = AUTO_MORNING
        self.pilot.record("connection", state)
        diagnostic(phase, generation=self.generation, connections=self.connections,
                   queries=self.queries, retry_at=retry_at, failure=self.failure, hold=hold)
        self.report(phase, retry_at)

    def report(self, phase, retry_at=None):
        detail = None
        if self.failure:
            detail = dict(self.failure, retries=self.queries, reconnects=self.connections,
                          retry_at=retry_at, evaluations=self.pilot.evaluations,
                          unresolved_order=bool(self.pilot.claim))
        self.projection.status(phase, detail)

    def ready(self, after):
        now = datetime.now(UTC)
        self.after = after
        self.watch_only = False
        self.pilot.resume_execution(now)
        self.manual_claim_check = None
        self.recovering = False
        self.queries = self.connections = 0
        if self.failure and not self.failure.get("recovered_at"):
            self.failure = dict(self.failure, recovered_at=now.isoformat())
        self.transition("RECONCILING")

    def check_claim(self):
        if self.pilot.claim:
            claimed = datetime.fromisoformat(self.pilot.claim["claimed_at"])
            if self.manual_claim_check:
                claimed = max(claimed, self.manual_claim_check)
            if datetime.now(UTC) - claimed > UNKNOWN_ORDER_TIMEOUT:
                raise PilotError("SUBING_SIMNOW_UNKNOWN_ORDER")

    def pause_market(self, reason, now):
        self.pilot.pause_market(reason, self.market.day, now)
        diagnostic("MARKET_PAUSED", reason=reason, day=str(self.market.day))
        self.report("RECONCILING")

    def poll(self, now, after):
        if self.pilot.market_pause:
            return
        try:
            yield from self.market.poll(now, after, self.registry, capture=self.capture)
        except PilotError as exc:
            if str(exc) not in MARKET_DELAYS or self.watch_only or self.pilot.recovery.get("hold"):
                raise
            self.pause_market(str(exc), now)

    def observe(self):
        if (self.after is None or monotonic() < self.next_poll or self.pilot.market_pause
                or self.pilot.recovery.get("hold") and self.failure
                and self.failure["reason"] in MARKET_DELAYS):
            return
        self.next_poll = monotonic() + 1
        now = datetime.now(UTC)
        # A new flat segment has no eligible signals before its own handoff.
        # Later delayed confirmations during bounded retries are still warmup.
        warmup = self.watch_only and not self.pilot.recovery.get("hold") and self.pilot.needs_flat_day(self.market)
        for body in self.poll(now, now if warmup else self.after):
            if self.watch_only:
                self.pilot.watch(body)
            else:
                self.pilot.observe_offline(body, datetime.now(UTC))

    def wait(self, phase, delay):
        remaining = delay
        deadline = datetime.fromisoformat(self.market.context["day_end"])
        report_at = 0
        while not self.stop.is_set():
            now = datetime.now(UTC)
            self.observe()
            if phase != "MANUAL_REQUIRED":
                self.check_claim()
            if now >= deadline:
                if phase == "MANUAL_REQUIRED":
                    return
                raise PilotError("SIMNOW_RECOVERY_DAY_ENDED")
            active = self.market.active(now)
            if active and remaining is not None and remaining <= 0:
                return
            if monotonic() >= report_at:
                due = (now + timedelta(seconds=remaining)).isoformat() if active and remaining is not None else None
                self.report(phase if active or delay is None else "WAITING_SESSION", due)
                report_at = monotonic() + 10
            start = monotonic()
            self.stop.wait(0.5)
            if active and remaining is not None:
                remaining -= monotonic() - start

    def failed(self, cabinet, reason):
        now = datetime.now(UTC)
        pending = cabinet.state.pending
        self.failure = dict(cabinet.state.failure(reason, now),
                            generation=self.generation, section=pending[0] if pending else None,
                            request_id=pending[1] if pending else None,
                            elapsed_ms=round((monotonic() - cabinet.sent_at) * 1000) if pending else None,
                            native_code=cabinet.native_code)
        self.recovering = True

    def hold(self, reason):
        if reason == "SIMNOW_SHARED_CONTRACT_CHANGED":
            self.after = None
        if not self.failure or self.failure["reason"] != reason:
            self.failure = dict(reason=reason, failed_at=datetime.now(UTC).isoformat(),
                                generation=self.generation, missing_sections=[])
        self.transition("MANUAL_REQUIRED", hold=uuid4().hex)
        self.wait("MANUAL_REQUIRED", None)
        raise PilotError(reason)

    def run(self, factory, session, acknowledgement=None):
        previous = self.pilot.recovery
        if previous.get("hold"):
            if acknowledgement != previous["hold"]:
                self.report("MANUAL_REQUIRED")
                raise PilotError("SIMNOW_MANUAL_REQUIRED")
            self.queries = self.connections = 0
            if self.pilot.claim:
                self.manual_claim_check = datetime.now(UTC)
            self.transition("RECONCILING")
        elif acknowledgement:
            raise PilotError("SIMNOW_MANUAL_ACK_MISMATCH")
        if self.market.contract != self.pilot.identity["contract"]:
            if (self.market.contract != self.pilot.target_identity["contract"]
                    or not self.pilot.can_roll(self.market.contract, self.market.context["previous"])):
                self.hold("SIMNOW_SHARED_CONTRACT_CHANGED")
        engine = cabinet = None
        try:
            while not self.stop.is_set():
                if engine is None:
                    self.generation += 1
                    self.transition("RECONCILING")
                    engine, cabinet = factory(self.generation)
                try:
                    session(cabinet)
                    self.transition("STOPPED" if self.stop.is_set() else "WAITING_SESSION")
                    return
                except (PilotError, ReadbackError) as error:
                    if self.stop.is_set():
                        return
                    reason = str(error)
                    if reason in {"NOT_LOGGED_IN", "NATIVE_FENCE_CHANGED",
                                  "SUBING_SIMNOW_EXECUTION_NOT_READY"} and cabinet.failed:
                        reason = "SUBING_SIMNOW_CABINET_DISCONNECTED"
                    self.failed(cabinet, reason)
                    phase, delay = next_attempt(reason, self.queries, self.connections)
                    if phase == "MANUAL_REQUIRED":
                        raise
                    if phase == "QUERY_RETRY":
                        self.queries += 1
                    else:
                        self.connections += 1
                        engine.close()
                        engine = None
                    self.transition(phase, retry_at=(datetime.now(UTC) + timedelta(seconds=delay)).isoformat())
                    self.wait(phase, delay)
        except (PilotError, ReadbackError) as error:
            if engine is not None:
                engine.close()
                engine = None
            if not self.stop.is_set():
                self.hold(str(error))
        finally:
            if engine is not None:
                engine.close()

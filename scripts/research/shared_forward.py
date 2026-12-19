"""Independent paired Paper host. No broker connections, no orders to other systems."""

from contextlib import closing
from datetime import timedelta
from decimal import Decimal as D

from app.subing_model.pipeline import bar
from scripts.research.shared_jm import input_digest
from guiyi_quant.htdy_paper import JMObservation, product, require
from guiyi_quant.htdy_paper.journal import canonical
from guiyi_quant.htdy_paper.local import _wire
from scripts.research.htdy_forward import (
    FORWARD_MAX_DELAY,
    Forward,
    candidate,
    code,
    stamp,
    utc,
)


def probe():
    """Resolve live input identity and warmup only. No terms captures or paper writes."""
    from scripts.research.htdy_forward_feed import SharedFeed
    from scripts.research.shared_jm import JM

    with closing(SharedFeed()) as feed:
        now = utc()
        day, mapping, clocks = feed.schedule(now)
        return dict(
            day=str(day),
            contracts=mapping,
            expected_minutes={p: len(v) for p, v in clocks.items()},
            jm=JM(feed).prepare(day),
            auto_order=False,
        )


class SharedForward(Forward):
    shared = True

    def __init__(self, *args, jm=None, **kwargs):
        super().__init__(*args, **kwargs)
        if jm is None:
            from scripts.research.shared_jm import JM

            jm = JM(self.feed, self.terms_root, verify_input=self.verify_input)
        self.jm = jm
        self.prepared = None
        self.prepare_after = None
        self.history = {}

    def verify_input(self, day, period, end, digest):
        row = self.db.execute(
            "SELECT digest FROM jm_inputs WHERE day=? AND period=? AND endpoint=?",
            (str(day), period, stamp(end)),
        ).fetchone()
        require(row and row["digest"] == digest, "PAPER_JM_ORIGINAL_DRIFT")

    def periods(self, p):
        return {"15m", "30m", "60m"} if p == "jm" else super().periods(p)

    def refresh(self, now):
        super().refresh(now)
        if self.prepared != self.day and (not self.prepare_after or now >= self.prepare_after):
            try:
                proof = self.jm.prepare(self.day)
                with self.db:
                    self.db.execute(
                        "INSERT OR IGNORE INTO jm_warmup VALUES (?,?)", (str(self.day), canonical(proof))
                    )
                    stored = self.db.execute(
                        "SELECT proof FROM jm_warmup WHERE day=?", (str(self.day),)
                    ).fetchone()
                    require(stored and stored[0] == canonical(proof), "PAPER_JM_WARMUP_DRIFT")
                self.latest["jm_warmup"] = proof
                self.prepared = self.day
                self.prepare_after = None
            except Exception as exc:
                self.latest["jm_warmup"] = code(exc)
                self.prepare_after = now + timedelta(minutes=1)

    def status(self):
        if self.prepared != self.day:
            return "WAITING_JM_WARMUP"
        if any(self.latest.get("jm_blocked", {}).values()):
            return "JM_DECISION_BLOCKED"
        if self.ready and set(self.ready.values()) == {"PAPER_WAITING_FIRST_SESSION"}:
            return "WAITING_SESSION"
        return super().status()

    def observe(self, event, p, f, end, now):
        if p != "jm":
            return super().observe(event, p, f, end, now)
        self.db.execute(
            "INSERT INTO jm_inputs VALUES(?,?,?,?)",
            (str(self.day), f, stamp(end), input_digest(bar(event.data))),
        )
        if f != "1m":
            return
        # The feed releases same-clock originals together. V5 protection runs
        # after the designated physical fill; it can differ by actual position.
        for g in self.books:
            signal = None
            source = event.observation_id
            try:
                require(self.prepared == self.day, "PAPER_JM_WARMUP_MISSING")
                require(
                    not any(product(x.contract) == p for x in self.old_positions(g))
                    and end > self.roll_done.get((g, p), self.start),
                    "PAPER_JM_ROLL_BARRIER",
                )
                terms = self.terms(p, now)
                state = self.states[g]
                if g not in self.history or self.history[g][0] != state:
                    self.history[g] = self.books[g].audit()
                replayed, entries = self.history[g]
                require(replayed == state, "PAPER_JM_LEDGER_DRIFT")
                obs = self.jm.evaluate(event, now, state, entries, terms)
                if obs:
                    require(
                        isinstance(obs, JMObservation)
                        and obs.group == g
                        and obs.source_id == source
                        and obs.end == end
                        and obs.day == self.day
                        and obs.contract == self.mapping[p]
                        and obs.reference_price == D(str(event.data["close"]))
                        and obs.seen <= self.clock(),
                        "PAPER_JM_UNBOUND",
                    )
                    require(self.clock() <= end + FORWARD_MAX_DELAY, "FORWARD_LATE_RECEIPT")
                    signal = canonical(_wire(obs))
                self.latest.setdefault("jm_blocked", {}).pop(g, None)
                status = "WAIT" if signal else "NO_SIGNAL"
                if self.persistent_exit(obs):
                    # Persist the obligation before the next callback. A missing
                    # callback may delay an exit but must never discard it.
                    self.commit(g, "defer/signal/" + source, "defer", signal=obs, now=self.clock())
                    status = "DEFER"
            except (ValueError, ArithmeticError, LookupError) as exc:
                reason = code(exc)
                self.latest.setdefault("jm_blocked", {})[g] = reason
                self.fail(f"{g}:jm:{reason}")
                status = "BLOCKED:" + reason
            self.db.execute(
                "INSERT INTO observations VALUES(?,?,?,?,?)",
                (str(self.day), g, source, signal, status),
            )

    def waiting(self):
        def priority(item):
            group, _, obs = item
            held = any(lot.contract == obs.contract for lot in self.states[group].positions)
            return (not held, product(obs.contract), obs.end, group)

        return sorted(super().waiting(), key=priority)

    def persistent_exit(self, obs):
        return isinstance(obs, JMObservation) and obs.action != "OPEN"

    def intent_time(self, p, obs):
        if p != "jm":
            return super().intent_time(p, obs)
        # V5 already created the intent on the signal minute. Reserve now for
        # the first later open with a native submission callback in-session.
        return obs.end

    def resume_exit(self, g, obs):
        now = self.clock()
        clocks = self.clocks["jm"]
        intent = next((t for t in reversed(clocks) if t <= now), None)
        if (
            not intent
            or intent < obs.end
            or now > intent + FORWARD_MAX_DELAY
            or not self.intent_received("jm", intent, now)
            or not candidate(clocks, now, retry=True)
        ):
            return
        self.plan(g, obs, now, "resume/" + stamp(intent))

"""Isolated HTDY and shared-strategy forward cohorts. No broker or outbound order adapter."""

import fcntl
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
from threading import Event
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.market_data.observation_stream import FORWARD_MAX_DELAY
from app.runtime_handover import runtime_directory
from app.simulation_center.htdy_forward_store import (
    FOUR_PROFILE,
    GROUPS,
    PROFILE,
    SHARED_PROFILE,
    books,
    identity,
    open_db,
    recent_value,
    safe_file,
    stamp,
    summary,
)
from guiyi_quant.htdy_paper import FOUR_CAPS, PRODUCTS, SHARED_PRODUCTS, frequencies, product, require
from guiyi_quant.htdy_paper.journal import canonical
from guiyi_quant.htdy_paper.local import _restore, _wire
from guiyi_quant.htdy_paper.execution import INDEPENDENT, can_submit

BASE = runtime_directory() / "htdy-forward"
ROOT = BASE / "accounts"
LIMIT_CONTRACTS = {"PK2703", "UR2703"}
VERIFIED_LIMITS = ("LIMIT_DIRECT", "LIMIT_MATCH")
MINUTE = timedelta(minutes=1)


def utc():
    return datetime.now(UTC)


def code(exc):
    s = str(exc)
    return (
        s
        if isinstance(exc, ValueError) and re.fullmatch(r"[A-Z][A-Z0-9_]{2,100}", s)
        else "UNVERIFIED_" + type(exc).__name__
    )


def private(directory):
    require(
        directory.is_absolute() and directory.resolve() == directory,
        "UNSAFE_FORWARD_ROOT",
    )
    directory.mkdir(mode=0o700, exist_ok=True)
    st = directory.stat()
    require(
        st.st_uid == os.getuid() and not st.st_mode & 0o077,
        "PRIVATE_FORWARD_ROOT_REQUIRED",
    )


def publish(directory, name, obj, *, new=False):
    dst = directory / name
    with NamedTemporaryFile("w", dir=directory, delete=False) as f:
        json.dump(obj, f, ensure_ascii=False, sort_keys=True, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    if new:
        try:
            os.link(f.name, dst)
        finally:
            os.unlink(f.name)
    else:
        os.replace(f.name, dst)


def check_run_binding(profile, revision, pins):
    """A different runtime requires explicit activation and source/target pins."""
    activated = profile["revision"]
    require(
        re.fullmatch("[0-9a-f]{40}", activated or "")
        and re.fullmatch("[0-9a-f]{40}", revision)
        and (profile.get("policy") != FOUR_PROFILE or activated == revision)
        and (
            (not pins and activated == revision)
            or tuple(pins) == (profile["id"], activated, revision)
        ),
        "FORWARD_REVISION_MISMATCH",
    )


def setup(target, revision=None, *, shared=False, four=False):
    require(not (four and shared), "FORWARD_PROFILE_MISMATCH")
    policy = FOUR_PROFILE if four else SHARED_PROFILE if shared else PROFILE
    require(
        target.parent.resolve() == target.parent and not os.path.lexists(target),
        "FORWARD_ALREADY_EXISTS",
    )
    root = Path(mkdtemp(dir=target.parent, prefix=".forward-"))
    private(root)
    for name in ("profile.json", "signals.sqlite", *(g + ".sqlite" for g in policy["frequencies"])):
        require(not os.path.lexists(root / name), "FORWARD_ALREADY_EXISTS")
    profile = dict(
        policy=policy, id=uuid4().hex, activated=stamp(utc()), revision=revision
    )
    publish(root, "profile.json", profile, new=True)
    for book in books(root, profile).values():
        book.initialize()
        require(book.audit() == (book.initial, []), "PAPER_INITIALIZATION_FAILED")
    path = root / "signals.sqlite"
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        CREATE TABLE metadata(profile TEXT NOT NULL);
        CREATE TABLE days(day TEXT PRIMARY KEY,scope TEXT NOT NULL,first_seen TEXT NOT NULL,after_stamp TEXT NOT NULL,issues TEXT NOT NULL,settled INTEGER NOT NULL DEFAULT 0,qualified INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE bars(day TEXT,symbol TEXT,period TEXT,endpoint TEXT,source TEXT UNIQUE,confirmed TEXT,received TEXT,price TEXT,PRIMARY KEY(day,symbol,period,endpoint));
        CREATE TABLE observations(day TEXT,book TEXT,source TEXT,signal TEXT,status TEXT,PRIMARY KEY(book,source));
        CREATE INDEX signal_day ON observations(day,book);
        """)
        if shared:
            db.execute("CREATE TABLE jm_warmup(day TEXT PRIMARY KEY,proof TEXT NOT NULL)")
            db.execute("CREATE TABLE jm_inputs(day TEXT,period TEXT,endpoint TEXT,digest TEXT NOT NULL,"
                       "PRIMARY KEY(day,period,endpoint))")
        db.execute("INSERT INTO metadata VALUES (?)", (canonical(profile),))
    require(not os.path.lexists(target), "FORWARD_ALREADY_EXISTS")
    os.rename(root, target)
    return profile


def limit_checks(provider, root, day, mapping, now):
    checks = {}
    for p, c in mapping.items():
        if c not in LIMIT_CONTRACTS:
            continue
        try:
            status = provider.limit_check(root.parent / "terms", day, c, now)
            require(
                status
                in (
                    *VERIFIED_LIMITS,
                    "LIMIT_PENDING",
                    "LIMIT_DIFFERENCE",
                    "NO_TRADING_TERMS",
                ),
                "FORWARD_LIMIT_STATUS_INVALID",
            )
            checks[p] = status
        except Exception:
            checks[p] = "LIMIT_PENDING"
    return checks


def report(root, *, shared=False, four=False):
    from scripts.research import htdy_forward_terms as provider

    profile = identity(root, shared=shared, four=four)
    with closing(open_db(root, profile, readonly=True)) as db:
        result = {}
        boundaries = set()
        last = db.execute(
            "SELECT day,scope FROM days WHERE settled=1 ORDER BY day DESC LIMIT 1"
        ).fetchone()
        for g, b in books(root, profile).items():
            state, entries = b.audit()
            boundaries.add(execution_start(entries))
            counts = dict(
                db.execute(
                    "SELECT status,count(*) FROM observations WHERE book=? GROUP BY status",
                    (g,),
                )
            )
            result[g] = {
                **summary(state, entries),
                "observations": counts,
                "minute_estimate": recent_value(db, state),
            }
            if last:
                result[g]["last_settlement_fees"] = provider.fee_review(
                    root.parent / "terms",
                    date.fromisoformat(last["day"]),
                    json.loads(last["scope"])["contracts"],
                    entries,
                    utc(),
                )
        row = db.execute("SELECT * FROM days ORDER BY day DESC LIMIT 1").fetchone()
        require(len(boundaries) == 1, "FORWARD_EXECUTION_HISTORY_DIVERGED")
        boundary = boundaries.pop()
        streak = 0
        for q in db.execute(
            "SELECT qualified,day,scope FROM days WHERE settled=1 ORDER BY day DESC"
        ):
            if not q["qualified"] or (boundary and boundary >= min(
                datetime.fromisoformat(times[0]) - MINUTE
                for times in json.loads(q["scope"])["sessions"].values()
            )):
                break
            checks = limit_checks(
                provider,
                root,
                date.fromisoformat(q["day"]),
                json.loads(q["scope"])["contracts"],
                utc(),
            )
            if any(status not in VERIFIED_LIMITS for status in checks.values()):
                break
            streak += 1
        path = root / "heartbeat.json"
        hb = json.loads(safe_file(path).read_bytes()) if path.exists() else {}
        require(
            not hb
            or (
                hb["id"] == profile["id"]
                and hb.get("activated_revision", hb["revision"]) == profile["revision"]
            ),
            "FORWARD_HEARTBEAT_MISMATCH",
        )
        return dict(
            id=profile["id"],
            activated=profile["activated"],
            revision=hb.get("revision", profile["revision"]),
            activated_revision=profile["revision"],
            policy=profile["policy"],
            active_groups=[] if shared else list(result),
            execution_started=stamp(boundary) if boundary else (profile["activated"] if shared or four else None),
            accounts=result,
            paired_days=streak,
            day={k: row[k] for k in row.keys() if k != "scope"} if row else None,
            last_bars={
                p + "." + f: t
                for p, f, t in db.execute(
                    "SELECT symbol,period,MAX(endpoint) FROM bars GROUP BY symbol,period"
                )
            },
            heartbeat=hb,
            heartbeat_fresh=bool(
                hb
                and timedelta(0)
                <= utc() - datetime.fromisoformat(hb["at"])
                < timedelta(seconds=90)
            ),
        )


def execution_start(entries):
    return next((_restore(event["facts"]["now"]) for _, event in entries
                 if event["operation"] == "switch_execution"), None)


def candidate(ends, now, *, retry=False):
    # A retry also needs an actual submission callback within the session.
    # A session restart does not create a synthetic callback at its opening.
    return next((x for x in ends if can_submit(x - MINUTE, now)
                 and (not retry or x - MINUTE in ends)), None)


def execution_boundary(root, now, *, apply=False):
    """Preflight all three journals before appending. Only run() holds the writer lock."""
    profile = identity(root)
    bindings = books(root, profile)
    current = {g: b.audit() for g, b in bindings.items()}
    key = "execution/" + INDEPENDENT
    changed = {g for g, (state, _) in current.items() if state.execution_policy == INDEPENDENT}
    if changed == set(GROUPS):
        return {g: state.execution_policy for g, (state, _) in current.items()}
    # If the host stopped between journals, finish exactly the same boundary
    # before consuming another observation. Never reset or truncate a journal.
    times = set()
    for g in changed:
        state, entries = current[g]
        require(entries[-1][0] == key, "FORWARD_EXECUTION_HISTORY_DIVERGED")
        times.add(state.last_event)
    require(len(times) <= 1, "FORWARD_EXECUTION_HISTORY_DIVERGED")
    at = next(iter(times), now)
    require(at <= now, "FORWARD_EXECUTION_CLOCK_INVALID")
    with closing(open_db(root, profile, readonly=True)) as db:
        require(not db.execute("SELECT 1 FROM observations WHERE status='WAIT' LIMIT 1").fetchone(),
                "FORWARD_EXECUTION_INTENT_PENDING")
    facts = dict(now=at, policy=INDEPENDENT)
    expected = {}
    for g, (state, events) in current.items():
        if g not in changed:
            require(all(k != key for k, _ in events), "FORWARD_EXECUTION_HISTORY_DIVERGED")
            expected[g], _ = state.switch_execution(**facts)
    if apply:
        for g, target in expected.items():
            state, _ = bindings[g].commit(key, "switch_execution", **facts)
            require(state == target == bindings[g].read(), "FORWARD_EXECUTION_SWITCH_FAILED")
        return dict.fromkeys(GROUPS, INDEPENDENT)
    return {g: state.execution_policy for g, (state, _) in current.items()}


class Forward:
    shared = False
    four = False

    def __init__(self, root, feed, provider, clock=utc, *, revision=None, roll=None):
        self.roll = roll
        self.resume_at = clock()
        self.root, self.feed, self.provider, self.clock = root, feed, provider, clock
        self.profile = identity(root, shared=self.shared, four=self.four)
        self.products = tuple(FOUR_CAPS) if self.four else SHARED_PRODUCTS if self.shared else PRODUCTS
        self.revision = revision or self.profile["revision"]
        self.start = datetime.fromisoformat(self.profile["activated"])
        self.books = books(root, self.profile)
        self.db = open_db(root, self.profile)
        # Never silently drop a queued instruction from a retired account.
        waiting = self.db.execute("SELECT DISTINCT book FROM observations WHERE status='WAIT'")
        if any(group not in self.books for (group,) in waiting):
            self.db.close()
            raise ValueError("INACTIVE_FORWARD_GROUP_PENDING")
        self.states = {}
        self.commands = {}
        boundaries = set()
        for g, b in self.books.items():
            state, events = b.audit()
            boundaries.add(execution_start(events))
            self.states[g] = state
            self.commands[g] = {k: v["effect"] for k, v in events}
        require(len(boundaries) == 1, "FORWARD_EXECUTION_HISTORY_DIVERGED")
        self.execution_started = boundaries.pop()
        self.restored_reverse = {
            (g, obs.source_id)
            for g, state in self.states.items()
            for obs in state.reverse
        }
        self.since = None
        self.ready = {}
        self.refresh_at = None
        self.latest = {}
        self.boot = uuid4().hex

    def commit(self, g, key, op, **kwargs):
        if key not in self.commands[g]:
            state, effect = self.books[g].commit(key, op, **kwargs)
            self.states[g] = state
            self.commands[g][key] = effect
        return self.commands[g][key]

    def fail(self, reason):
        self.issues.add(reason)
        self.db.execute(
            "UPDATE days SET issues=? WHERE day=?",
            (canonical(sorted(self.issues)), str(self.day)),
        )

    def periods(self, p):
        return {frequencies(g)[p] for g in self.books}

    def enter(self, day, mapping, clocks, now):
        require(
            set(mapping) == set(clocks) == set(self.products)
            and all(product(c) == p and clocks[p] for p, c in mapping.items()),
            "FORWARD_MAPPING_INVALID",
        )
        scope = canonical(
            dict(
                contracts=mapping,
                sessions={k: [stamp(t) for t in v] for k, v in clocks.items()},
            )
        )
        row = self.db.execute("SELECT * FROM days ORDER BY day DESC LIMIT 1").fetchone()
        if not row or row["day"] != str(day):
            issues = []
            if row:
                previous = date.fromisoformat(row["day"])
                require(
                    day > previous and self.feed.consecutive(previous, day),
                    "FORWARD_DAY_GAP",
                )
                require(row["settled"], "FORWARD_UNSETTLED_ACCOUNT")
            if self.start >= min(v[0] - MINUTE for v in clocks.values()):
                issues.append("PARTIAL_ACTIVATION_DAY")
            with self.db:
                self.db.execute(
                    "INSERT INTO days(day,scope,first_seen,after_stamp,issues) VALUES(?,?,?,?,?)",
                    (
                        str(day),
                        scope,
                        stamp(now),
                        stamp(
                            max(self.start, min(v[0] - MINUTE for v in clocks.values()))
                        ),
                        canonical(issues),
                    ),
                )
            row = self.db.execute(
                "SELECT * FROM days WHERE day=?", (str(day),)
            ).fetchone()
        require(row["scope"] == scope, "FORWARD_SCOPE_CHANGED")
        self.day, self.mapping, self.clocks = day, mapping, clocks
        self.since = None
        self.issues = set(json.loads(row["issues"]))
        self.settled = bool(row["settled"])
        self.end = max(v[-1] for v in clocks.values())
        self.refresh_at = None
        self.ready = {}
        self.latest = {}
        self.expected = {
            (p, f): set(self.feed.signal_ends(day, p, f))
            for p in self.products
            for f in self.periods(p)
        }
        require(all(self.expected.values()), "FORWARD_SIGNAL_SCHEDULE_UNPROVEN")
        self.seen = {
            r[0]
            for r in self.db.execute("SELECT source FROM bars WHERE day=?", (str(day),))
        }
        self.roll_ends = {}
        self.roll_retry = {}
        self.roll_done = {}
        self.old_contracts = set()
        for group, state in self.states.items():
            for key, effect in self.commands[group].items():
                if key.startswith(f"execute/roll/{day}/") and effect:
                    self.record_exit(group, effect)
            self.old_contracts.update(lot.contract for lot in self.old_positions(group))
            require(
                all(x.terms.day == day for x in state.pending), "FORWARD_STALE_ORDER"
            )

        # A journal append can survive a rollback of the observation transaction.
        with self.db:
            if (not self.settled and self.execution_started
                    and self.execution_started >= min(v[0] - MINUTE for v in clocks.values())):
                self.fail("PARTIAL_EXECUTION_POLICY_DAY")
            for g, commands in self.commands.items():
                if any(key.startswith(f"expire/{day}/") for key in commands):
                    self.fail(f"{g}:EXPIRED_INTENT")
        self.since = datetime.fromisoformat(row["after_stamp"])

    @property
    def terms_root(self):
        return self.root.parent / "terms"

    def old_positions(self, group):
        return [
            lot
            for lot in self.states[group].positions
            if self.mapping[product(lot.contract)] != lot.contract
        ]

    def record_exit(self, group, effect):
        fill = _restore(effect)
        self.old_contracts.add(fill["contract"])
        self.roll_done[group, product(fill["contract"])] = fill["known_at"]

    def persistent_exit(self, obs):
        return False

    def expire_missed(self):
        now = self.clock()
        for g, state in self.states.items():
            for order in state.pending:
                end = order.expected_end
                if now > end + FORWARD_MAX_DELAY or end <= self.resume_at:
                    c = order.terms.contract
                    self.commit(
                        g,
                        f"expire/{self.day}/{c}/{stamp(end)}",
                        "expire",
                        contract=c,
                        day=self.day,
                        now=now,
                        expected_end=end,
                    )
                    self.fail(f"{g}:{c}:MISSED_EXECUTION")
            for obs in (*state.deferred, *state.reverse):
                p = product(obs.contract)
                late = (
                    obs.day < self.day and now > self.clocks[p][0] + FORWARD_MAX_DELAY
                )
                if (g, obs.source_id) in self.restored_reverse:
                    self.expire_signal(g, obs, "INTERRUPTED_REVERSE")
                elif obs.contract != self.mapping[p] or (late and not self.persistent_exit(obs)):
                    self.expire_signal(
                        g, obs, "CONTRACT_CHANGED" if not late else "MISSED_INTENT"
                    )

    def expire_signal(self, g, obs, reason):
        self.commit(
            g,
            f"expire/{self.day}/{obs.source_id}",
            "expire",
            contract=obs.contract,
            day=self.day,
            now=self.clock(),
            source_id=obs.source_id,
        )
        self.fail(f"{g}:{obs.contract}:{reason}")

    def reduce_old(self, g, c):
        # A roll is an exit only. Reserve before the assigned minute opens.
        now = self.clock()
        key = (g, c)
        if key in self.roll_retry and now < self.roll_retry[key]:
            return "WAITING_EVIDENCE"
        if c not in self.roll_ends:
            self.roll_ends[c] = self.roll.ends(self.day, c)
        ends = self.roll_ends[c]
        require(
            ends and tuple(ends) == tuple(self.clocks[product(c)]),
            "PAPER_ROLL_SESSION_DRIFT",
        )
        order = next((x for x in self.states[g].pending if x.terms.contract == c), None)
        if order is None:
            # Native four-product rolls create the intent at the first 1m callback.
            if now < (ends[0] if self.four else ends[0] - MINUTE):
                return "WAITING_SESSION"
            retrying = self.states[g].execution_policy == INDEPENDENT and any(
                k.startswith(f"execute/roll/{self.day}/{c}/") and v is None
                for k, v in self.commands[g].items()
            )
            if not candidate(ends, now, retry=retrying):
                return "CARRY_UNFILLED"
            terms = self.roll.load_terms(self.terms_root, self.day, c, now)
            require(
                terms.day == self.day and terms.contract == c, "PAPER_ROLL_TERMS_DRIFT"
            )
            now = self.clock()
            end = candidate(ends, now, retry=retrying)
            if not end:
                return "CARRY_UNFILLED"
            self.commit(
                g,
                f"roll/{c}/{stamp(end)}",
                "roll_close",
                terms=terms,
                successor=self.mapping[product(c)],
                now=now,
                expected_end=end,
            )
            return "ORDERED"
        end = order.expected_end
        require(
            order.decision.role == "ROLL_CLOSE"
            and end in ends
            and order.decision.successor == self.mapping[product(c)],
            "PAPER_ROLL_ORDER_DRIFT",
        )
        if now < end + timedelta(seconds=5):
            return "WAITING_MINUTE"
        if now > end + FORWARD_MAX_DELAY:
            return "MISSED_MINUTE"
        minute = self.roll.minute(self.terms_root, order.terms, end, now, slip=1)
        now = self.clock()
        if now > end + FORWARD_MAX_DELAY:
            return "MISSED_MINUTE"
        effect = self.commit(
            g,
            f"execute/roll/{self.day}/{c}/{stamp(end)}",
            "execute",
            bar=minute,
            retry_end=(candidate(ends, now, retry=True)
                       if self.states[g].execution_policy == INDEPENDENT else None),
            now=now,
        )
        if effect is not None:
            self.record_exit(g, effect)
            return "CLOSED"
        return "NO_FILL"

    def process_rolls(self):
        pending = {}
        for g in self.books:
            for lot in self.old_positions(g):
                c = lot.contract
                try:
                    status = self.reduce_old(g, c)
                except ValueError as exc:
                    reason = code(exc)
                    if not reason.startswith("PAPER_ROLL_"):
                        raise
                    status = reason
                    if reason != "PAPER_ROLL_MINUTE_PENDING":
                        self.roll_retry[g, c] = self.clock() + timedelta(seconds=10)
                if status != "CLOSED":
                    pending[f"{g}/{c}"] = status
        self.latest["roll_pending"] = pending
        self.latest["roll_closed"] = {
            f"{g}/{p}": stamp(t) for (g, p), t in self.roll_done.items()
        }

    def terms(self, p, now):
        loader = self.provider.load_four_terms if self.four else self.provider.load_terms
        spec = loader(
            self.root.parent / "terms", self.day, self.mapping[p], now
        )
        require(
            spec.day == self.day
            and spec.contract == self.mapping[p]
            and spec.known <= now,
            "FORWARD_TERMS_MISMATCH",
        )
        return spec

    def refresh(self, now):
        if self.refresh_at and now < self.refresh_at:
            return
        self.refresh_at = now.replace(second=0, microsecond=0) + MINUTE
        try:
            self.latest["refresh"] = self.provider.refresh(
                self.root.parent / "terms", self.day, self.mapping, now,
                **({"clocks": self.clocks} if self.shared or self.four else {}),
            )
            self.latest.pop("provider", None)
        except Exception as exc:
            self.latest["provider"] = code(exc)
        for p in self.products:
            try:
                self.terms(p, self.clock())
                self.ready[p] = "READY"
            except Exception as exc:
                reason = code(exc)
                observed = self.latest.get("refresh", {}).get(p)
                if (
                    reason == "PAPER_TERMS_MISSING"
                    and observed
                    and observed != "READY"
                    and now < self.end
                ):
                    reason = observed
                self.ready[p] = reason
        self.latest["limit_checks"] = limit_checks(
            self.provider, self.root, self.day, self.mapping, self.clock()
        )
        if now >= self.end:
            self.latest["fee_checks"] = {}
            for p, c in self.mapping.items():
                try:
                    result = self.provider.fee_check(
                        self.terms_root, self.day, c, self.clock()
                    )
                except Exception as exc:
                    result = code(exc)
                self.latest["fee_checks"][p] = result

            for c in sorted(self.old_contracts):
                try:
                    result = self.roll.compare_fees(
                        self.terms_root, self.day, c, self.clock()
                    )
                except Exception as exc:
                    result = code(exc)
                self.latest["fee_checks"][c] = result

    def mark(self, g, now, key, settlement=False):
        values = {}
        sources = []
        state = self.states[g]
        for lot in state.positions:
            p = product(lot.contract)
            if (
                not settlement
                and now < self.clocks[p][0]
                and state.settled_day is not None
                and lot.entered < self.day
            ):
                require(
                    lot.basis == lot.mark
                    and "settle/" + str(state.settled_day) in self.commands[g],
                    "FORWARD_PREOPEN_MARK_UNPROVEN",
                )
                values[lot.contract] = (lot.basis, lot.rate)
                sources.append(
                    [lot.contract, "previous_settlement", str(state.settled_day)]
                )
                continue
            old = lot.contract != self.mapping[p]
            provider = self.roll if old else self.provider
            if old and settlement:
                source = "old_contract_settlement"
            elif old:
                spec = self.roll.load_terms(
                    self.terms_root, self.day, lot.contract, now
                )
                now = self.clock()
                end = next(
                    (
                        x
                        for x in reversed(self.clocks[p])
                        if x + timedelta(seconds=2) <= now
                    ),
                    None,
                )
                require(end is not None, "FORWARD_NO_POSITION_MARK")
                price, source = self.roll.mark(self.terms_root, spec, end, now)
                values[lot.contract] = (price, spec.margin_rate)
                sources.append([source, spec.source_id])
                continue
            else:
                spec = self.terms(p, now)
                source = spec.source_id
            if settlement:
                price = provider.load_settlement(
                    self.root.parent / "terms", self.day, lot.contract, now
                )
                rate = provider.load_settlement_margin(
                    self.root.parent / "terms", self.day, lot.contract, now, lot.signed
                )
                sources.append([lot.contract, str(price), str(rate), source])
            else:
                row = self.db.execute(
                    "SELECT endpoint,price,source FROM bars WHERE day=? AND symbol=? AND period='1m' ORDER BY endpoint DESC LIMIT 1",
                    (str(self.day), p),
                ).fetchone()
                require(row is not None, "FORWARD_NO_POSITION_MARK")
                end = datetime.fromisoformat(row["endpoint"])
                require(
                    not any(end < t <= now - FORWARD_MAX_DELAY for t in self.clocks[p]),
                    "FORWARD_POSITION_MARK_STALE",
                )
                price = D(row["price"])
                rate = spec.margin_rate
                sources.append([row["source"], spec.source_id])
            values[lot.contract] = (price, rate)
        if values or settlement:
            self.commit(
                g,
                key,
                "mark",
                day=self.day,
                at=self.clock(),
                marks=values,
                source_id=sha256(
                    canonical([str(self.day), sources]).encode()
                ).hexdigest(),
                settlement=settlement,
            )

    def plan(self, g, obs, now, stage):
        p = product(obs.contract)
        state = self.states[g]
        key = stage + "/" + obs.source_id
        if key in self.commands[g]:
            return self.commands[g][key][1]["role"]
        if "defer/" + key in self.commands[g]:
            return self.commands[g]["defer/" + key][1]["role"]
        require(self.mapping[p] == obs.contract, "FORWARD_SWITCH_UNPROVEN")
        if any(product(lot.contract) == p for lot in self.old_positions(g)) or (
            (g, p) in self.roll_done and obs.end <= self.roll_done[g, p]
        ):
            self.fail(f"{g}:{p}:ROLL_BARRIER")
            return "BLOCKED:ROLL_BARRIER"
        end = candidate(self.clocks[p], now, retry=self.shared or self.four)
        try:
            spec = self.terms(p, now)
        except ValueError as exc:
            reason = code(exc)
            if reason == "PAPER_TERMS_MISSING" and self.ready.get(p) not in (
                None,
                "READY",
            ):
                reason = self.ready[p]
            self.fail(p + ":" + reason)
            return "BLOCKED:" + reason
        if not end:
            return self.commit(g, "defer/" + key, "defer", signal=obs, now=now)[1][
                "role"
            ]
        try:
            self.mark(g, now, "mark/" + key)
        except ValueError as exc:
            reason = code(exc)
            if not (
                reason.startswith(
                    (
                        "PAPER_ROLL_",
                        "PAPER_TERMS_",
                        "FORWARD_POSITION_MARK_",
                        "FORWARD_NO_POSITION_MARK",
                    )
                )
            ):
                raise
            self.fail(f"{g}:{p}:" + reason)
            # An unavailable mark elsewhere cannot authorize any new risk.
            # A held leg can still flatten its own exact contract.
            held = next(
                (x for x in state.positions if x.contract == obs.contract), None
            )
            if not held or (held.signed > 0) == (obs.directions == ("buy",)):
                return "BLOCKED:" + reason
        now = self.clock()
        if end - MINUTE <= now:
            self.fail(f"{g}:{p}:MISSED_ORDER_WINDOW")
            return "BLOCKED:MISSED_ORDER_WINDOW"
        extra = {}
        if (self.shared or self.four) and p != "jm" and not any(x.contract == obs.contract for x in state.positions):
            # Match the native HTDY leg's prior physical quote at submission.
            # Keep the originating signal unchanged for reverse/deferred identity.
            row = self.db.execute(
                "SELECT endpoint, price, source FROM bars WHERE day=? AND symbol=? AND period='1m' "
                "ORDER BY endpoint DESC LIMIT 1", (str(self.day), p),
            ).fetchone()
            if not row or now - datetime.fromisoformat(row["endpoint"]) > FORWARD_MAX_DELAY:
                self.fail(f"{g}:{p}:NO_RECENT_ENTRY_QUOTE")
                return "BLOCKED:NO_RECENT_ENTRY_QUOTE"
            extra["opening_quote"] = (datetime.fromisoformat(row["endpoint"]), D(row["price"]), row["source"])
        role = self.commit(
            g, key, "plan", signal=obs, terms=spec, now=now, expected_end=end, **extra
        )[1]["role"]
        return role

    def execute(self, event, p, end):
        for g, state in self.states.items():
            pending = next(
                (x for x in state.pending if x.terms.contract == self.mapping[p]), None
            )
            if not pending:
                continue
            if end != pending.expected_end:
                continue
            try:
                bar = self.feed.minute(event, pending.terms, 1)
            except ValueError as exc:
                self.fail(f"{g}:{p}:" + code(exc))
                continue
            now = self.clock()
            if now > end + FORWARD_MAX_DELAY:
                self.fail(f"{g}:{p}:MISSED_EXECUTION")
                continue
            retry = candidate(self.clocks[p], now, retry=state.execution_policy == INDEPENDENT)
            try:
                self.commit(
                    g,
                    "execute/" + event.observation_id,
                    "execute",
                    bar=bar,
                    retry_end=retry,
                    now=now,
                )
            except ValueError as exc:
                if (
                    code(exc) != "PAPER_EXIT_REQUIRES_NEXT_CANDIDATE"
                    or retry is not None
                ):
                    raise
                self.commit(
                    g,
                    f"expire/{self.day}/{pending.terms.contract}/{stamp(end)}",
                    "expire",
                    contract=pending.terms.contract,
                    day=self.day,
                    expected_end=end,
                    now=self.clock(),
                )
                self.fail(f"{g}:{p}:EXIT_UNFILLED")

    def receive(self, event):
        now = self.clock()
        source = event.observation_id
        p, f = event.channel.split(":")[-2:]
        end = datetime.fromisoformat(event.data["bar_end"])
        require(
            event.trading_day == self.day
            and self.mapping[p] == event.data["contract"]
            and end <= event.confirmed_at <= now,
            "FORWARD_ORIGINAL_UNBOUND",
        )
        if end <= self.start:
            return
        if f == "1m" and now > end + FORWARD_MAX_DELAY:
            self.fail(f"{p}:1m:LATE_RECEIPT")
            return
        require(
            end in (self.clocks[p] if f == "1m" else self.expected[p, f]),
            "FORWARD_UNEXPECTED_BAR",
        )
        old = self.db.execute("SELECT * FROM bars WHERE source=?", (source,)).fetchone()
        if old:
            require(
                old["confirmed"] == stamp(event.confirmed_at)
                and old["endpoint"] == stamp(end)
                and old["price"] == str(event.data["close"]),
                "FORWARD_ORIGINAL_CONFLICT",
            )
            return
        self.db.execute(
            "INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)",
            (
                str(self.day),
                p,
                f,
                stamp(end),
                source,
                stamp(event.confirmed_at),
                stamp(now),
                str(event.data["close"]),
            ),
        )
        if f == "1m":
            self.execute(event, p, end)
        self.observe(event, p, f, end, now)

    def observe(self, event, p, f, end, now):
        if f == "1m":
            return
        source = event.observation_id
        groups = [g for g in self.books if frequencies(g)[p] == f]
        try:
            require(now - end <= FORWARD_MAX_DELAY, "FORWARD_LATE_RECEIPT")
            obs = self.feed.signal(event, groups[0], now)
            require(
                obs.source_id == source
                and obs.end == end
                and obs.contract == self.mapping[p],
                "FORWARD_SIGNAL_IDENTITY",
            )
        except ValueError as exc:
            reason = code(exc)
            self.fail(p + ":" + reason)
            for g in groups:
                self.db.execute(
                    "INSERT INTO observations VALUES(?,?,?,?,?)",
                    (str(self.day), g, source, None, "BLOCKED:" + reason),
                )
            return
        for g in groups:
            signal = replace(obs, group=g)
            if self.shared:
                signal = replace(signal, reference_price=D(str(event.data["close"])))
            self.db.execute(
                "INSERT INTO observations VALUES(?,?,?,?,?)",
                (
                    str(self.day),
                    g,
                    source,
                    canonical(_wire(signal)),
                    "WAIT" if obs.directions else "NO_SIGNAL",
                ),
            )

    def intent_time(self, p, obs):
        known = obs.seen
        if self.four:
            known = max(known, obs.end + timedelta(seconds=FOUR_PROFILE["signal_delay_seconds"]))
        return next((t for t in self.clocks[p] if t > known), None)

    def intent_received(self, p, intent, now):
        row = self.db.execute(
            "SELECT confirmed,received FROM bars WHERE day=? AND symbol=? AND period='1m' AND endpoint=?",
            (str(self.day), p, stamp(intent)),
        ).fetchone()
        return (
            row is not None
            and intent
            <= datetime.fromisoformat(row[0])
            <= datetime.fromisoformat(row[1])
            <= now
        )

    def carried(self):
        for g, state in self.states.items():
            for obs in state.reverse:
                result = self.plan(g, obs, self.clock(), "reverse")
                if result.startswith("BLOCKED:"):
                    self.expire_signal(g, obs, result)
            for obs in self.states[g].deferred:
                if self.persistent_exit(obs):
                    self.resume_exit(g, obs)
                elif obs.day < self.day:
                    p = product(obs.contract)
                    at = self.clock()
                    intent = self.clocks[p][0]
                    if (
                        self.intent_received(p, intent, at)
                        and at <= intent + FORWARD_MAX_DELAY
                    ):
                        result = self.plan(g, obs, at, "next")
                        if result.startswith("BLOCKED:"):
                            self.expire_signal(g, obs, result)

    def waiting(self):
        rows = self.db.execute(
            "SELECT book,source,signal FROM observations WHERE status='WAIT' ORDER BY rowid"
        ).fetchall()
        return [(g, source, _restore(json.loads(payload))) for g, source, payload in rows]

    def decisions(self):
        self.carried()
        for g, source, obs in self.waiting():
            now = self.clock()
            require(obs.day == self.day, "FORWARD_CARRIED_WAIT")
            p = product(obs.contract)
            # The native strategy first reacts at the next completed minute.
            intent = self.intent_time(p, obs)
            committed = any(
                prefix + source in self.commands[g]
                for prefix in ("signal/", "defer/signal/")
            )
            if (
                intent
                and not committed
                and now - intent <= FORWARD_MAX_DELAY
                and not self.intent_received(p, intent, now)
            ):
                continue
            if intent and not committed and now - intent > FORWARD_MAX_DELAY:
                self.fail(p + ":MISSED_INTENT")
                result = "BLOCKED:MISSED_INTENT"
            else:
                result = self.plan(g, obs, now, "signal")
            self.db.execute(
                "UPDATE observations SET status=? WHERE book=? AND source=?",
                (result, g, source),
            )

    def settle(self, now):
        if now < self.end + timedelta(minutes=3) or self.settled:
            return
        # A flat book can settle before the exchange publishes its closing tables.
        # Allow the same window as the first dated margin check, even when flat.
        checks = limit_checks(self.provider, self.root, self.day, self.mapping, now)
        self.latest["limit_checks"] = checks
        traded = set()
        for commands in self.commands.values():
            for key, effect in commands.items():
                if effect and key.startswith(
                    (f"execute/{self.day}:", f"execute/roll/{self.day}/")
                ):
                    c = effect["contract"]
                    traded.add(c if c in self.old_contracts else product(c))
        fees = self.latest.get("fee_checks", {})
        if (
            "LIMIT_PENDING" in checks.values()
            or any(fees.get(p) == "FEE_PENDING" for p in traded)
        ) and now < datetime.combine(self.day, time(18, 35), ZoneInfo("Asia/Shanghai")):
            return
        margin_start = getattr(self.provider, "MARGIN_START", None)
        if (
            margin_start
            and any(s.positions for s in self.states.values())
            and now
            < datetime.combine(
                self.day, time(*divmod(margin_start, 100)), ZoneInfo("Asia/Shanghai")
            )
        ):
            # The first dated successor margin capture is scheduled at 18:35.
            self.latest["settlement_wait"] = "AWAITING_DATED_MARGIN"
            return
        self.latest.pop("settlement_wait", None)
        for p in self.products:
            if self.ready.get(p) != "READY":
                self.fail(p + ":TERMS_INCOMPLETE")
            for f in {"1m"} | self.periods(p):
                actual = {
                    datetime.fromisoformat(r[0])
                    for r in self.db.execute(
                        "SELECT endpoint FROM bars WHERE day=? AND symbol=? AND period=?",
                        (str(self.day), p, f),
                    )
                }
                expected = self.clocks[p] if f == "1m" else self.expected[p, f]
                if set(expected) != actual:
                    self.fail(p + ":" + f + ":COVERAGE_GAP")
        for g in self.books:
            for lot in self.old_positions(g):
                self.fail(f"{g}:{lot.contract}:ROLL_UNRESOLVED")
            key = "settle/" + str(self.day)
            if key not in self.commands[g]:
                self.mark(g, now, key, True)
        for p in traded:
            if fees.get(p) != "FEE_MATCH":
                self.fail(f"{p}:" + fees.get(p, "FEE_UNVERIFIED"))
        for p, check in checks.items():
            if check not in VERIFIED_LIMITS:
                self.fail(p + ":" + check)
        self.db.execute(
            "UPDATE days SET settled=1,qualified=? WHERE day=?",
            (int(not self.issues), str(self.day)),
        )
        self.settled = True

    def step(self):
        now = self.clock()
        day, mapping, clocks = self.feed.schedule(now)
        if getattr(self, "day", None) != day or self.since is None:
            self.enter(day, mapping, clocks, now)
        require(
            mapping == self.mapping and clocks == self.clocks, "FORWARD_SCOPE_CHANGED"
        )
        self.refresh(now)
        if self.settled:
            return
        with self.db:
            self.expire_missed()
            self.process_rolls()
        if hasattr(self.feed, "poll_isolated"):
            batch, issues, cursor = self.feed.poll_isolated(
                day, self.since, self.clock(), self.seen, resume_at=self.resume_at
            )
        else:
            batch = self.feed.poll(day, self.since, self.clock())
            issues, cursor = [], batch[-1].confirmed_at if batch else self.since
        require(self.since <= cursor <= self.clock(), "FORWARD_CURSOR_INVALID")
        with self.db:
            for reason in set(issues) - self.issues:
                self.fail(reason)
            for event in batch:
                self.receive(event)
            if cursor != self.since:
                self.db.execute(
                    "UPDATE days SET after_stamp=? WHERE day=?",
                    (stamp(cursor), str(day)),
                )
        self.since = cursor
        self.seen.update(e.observation_id for e in batch)
        with self.db:
            self.decisions()
            self.settle(self.clock())
        self.latest["received"] = len(batch)

    def status(self):
        if self.settled:
            return "SETTLED"
        if self.latest.get("settlement_wait"):
            return "WAITING_SETTLEMENT"
        if self.latest.get("roll_pending"):
            return "RUNNING_ROLL_PENDING"
        if all(value == "READY" for value in self.ready.values()):
            return "RUNNING"
        if self.four and self.ready and set(self.ready.values()) == {"PAPER_WAITING_FIRST_SESSION"}:
            return "RUNNING_WAITING_DAY_SESSION"
        if any(value == "READY" for value in self.ready.values()):
            if all(
                x in ("READY", "PAPER_WAITING_FIRST_SESSION")
                for x in self.ready.values()
            ):
                return "RUNNING_WAITING_DAY_SESSION"
            return "RUNNING_PARTIAL"
        return "OBSERVING_TERMS_BLOCKED"

    def heartbeat(self, status):
        last = self.db.execute(
            "SELECT source FROM bars ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        publish(
            self.root,
            "heartbeat.json",
            dict(
                status=status,
                id=self.profile["id"],
                pid=os.getpid(),
                boot=self.boot,
                revision=self.revision,
                activated_revision=self.profile["revision"],
                execution_policies={g: s.execution_policy for g, s in self.states.items()},
                at=stamp(utc()),
                latest=last[0] if last else None,
                terms=self.ready,
                day=str(getattr(self, "day", "")),
                issues=sorted(getattr(self, "issues", set())),
                **self.latest,
            ),
        )


class FourForward(Forward):
    four = True


def run(root, revision, *, shared=False, four=False):
    from htdy_forward_feed import Feed
    from scripts.research import htdy_forward_terms as provider

    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    if four:
        from scripts.research.htdy_forward_feed import FourFeed
        feed = FourFeed()
        host_class = FourForward
    elif shared:
        from scripts.research.htdy_forward_feed import SharedFeed
        from scripts.research.shared_forward import SharedForward
        feed = SharedFeed()
        host_class = SharedForward
    else:
        feed = Feed()
        execution_boundary(root, utc(), apply=True)
        host_class = Forward
    from scripts.research import htdy_forward_roll as roll

    host = host_class(root, feed, provider, revision=revision, roll=roll)
    try:
        while not stop.is_set():
            try:
                host.step()
                status = host.status()
                delay = 3 if not host.settled else 25
            except Exception as exc:
                status = "BLOCKED:" + code(exc)
                delay = 15
            host.heartbeat(status)
            stop.wait(delay)
    finally:
        host.heartbeat("STOPPED")
        host.db.close()
        feed.close()


def main(cmd, *pins):
    os.umask(0o077)
    four = cmd.startswith("four-")
    if four:
        cmd = cmd.removeprefix("four-")
        require(cmd in {"init", "status", "run"}, "FORWARD_COMMAND_INVALID")
    shared = cmd.startswith("shared-")
    if shared:
        cmd = cmd.removeprefix("shared-")
        require(cmd in {"status", "probe"}, "SHARED_FORWARD_RETIRED")
    base = runtime_directory() / "shared-forward" if shared else BASE
    if four:
        base = runtime_directory() / "htdy-four-forward"
    root = base / "accounts" if shared or four else ROOT
    require(not pins or cmd == "run", "FORWARD_COMMAND_INVALID")
    if cmd == "status":
        print(json.dumps(report(root, shared=shared, four=four), ensure_ascii=False))
        return
    if cmd == "preview-execution":
        print(json.dumps(dict(current=execution_boundary(ROOT, utc()), target=INDEPENDENT)))
        return
    if cmd == "probe":
        from scripts.research.shared_forward import probe
        print(json.dumps(probe()))
        return
    private(base)
    fd = os.open(base / "owner.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+"):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        repo = Path(__file__).resolve().parents[2]
        revision = subprocess.check_output(
            ["/usr/bin/git", "-C", str(repo), "rev-parse", "HEAD"], text=True
        ).strip()
        require(re.fullmatch("[0-9a-f]{40}", revision), "FORWARD_REVISION_INVALID")
        require(cmd in ("init", "run"), "FORWARD_COMMAND_INVALID")
        if cmd == "run":
            check_run_binding(identity(root, shared=shared, four=four), revision, pins)
        if four or shared or cmd == "run":
            require(
                not subprocess.check_output(
                    [
                        "/usr/bin/git",
                        "-C",
                        str(repo),
                        "status",
                        "--porcelain",
                        "--untracked-files=no",
                    ]
                ),
                "FORWARD_TREE_DIRTY",
            )
        if cmd == "init":
            print(json.dumps(setup(root, revision, shared=shared, four=four)))
        elif four:
            run(root, revision, four=True)
        elif shared:
            run(root, revision, shared=True)
        else:
            run(root, revision)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as exc:
        raise SystemExit(code(exc)) from None
